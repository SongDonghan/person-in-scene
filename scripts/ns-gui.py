"""NeRF 训练控制台（本地网页版）。

替代原来的 Streamlit 版：自带一个零依赖的 HTTP 服务 + 手写前端，卖点是
**训练过程中能看到画面一点点变清晰** —— 后台常驻 scripts/ns-preview.py，
每出现一个新 checkpoint 就把固定视角渲成 PNG，前端做成时间轴。

启动：
    pwsh -File scripts\start-gui.ps1
或：
    .venv\Scripts\python.exe scripts\ns-gui.py --port 8501
然后用浏览器打开 http://127.0.0.1:8501（start-gui.ps1 会自动打开）。
"""
from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import json
import mimetypes
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
GUI_DIR = ROOT / "scripts" / "gui"
RUNS = ROOT / "outputs" / "_runs"
RESULTS = ROOT / "results"
RENDERS = RESULTS / "renders"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PY = Path(sys.executable)

WORKERS: dict[str, subprocess.Popen] = {}   # run_dir -> ns-preview 进程
LIVE_ENABLED = True
JOB: dict = {}                              # 长任务（渲染视频）状态
GPU_CACHE = {"at": 0.0, "data": None}
SAFE_NAME = re.compile(r"^[\w.\-]+$")
CAPTURE = ROOT / "data" / "capture"          # 采集页的落地目录（原始素材先收在这里）

# 真值点云只有一份：results/pointcloud_scene/gt.bin 与 run 里的 preview/live/gt.bin
# 都是从 data/eval_grid_120（合成球场景）的深度反投影出来的。只有在同一场景上
# 训练，「真值」才能和预测对上；换成别的数据集时必须只给预测（见坑 29）。
GT_DATA = "data/eval_grid_120"
GT_SCENES = ("data/synthetic_tex", "data/synthetic_tex_ns",
             "data/eval_grid_120", "data/eval_grid_smooth_120")


def norm_data(value) -> str:
    """数据集路径归一化：去掉仓库前缀、统一正斜杠、去尾部斜杠。"""
    s = str(value or "").replace("\\", "/").strip().rstrip("/")
    root = str(ROOT).replace("\\", "/").rstrip("/") + "/"
    if s.lower().startswith(root.lower()):
        s = s[len(root):]
    return s


def gt_matches(data_rel) -> bool:
    """当前 run 的数据集是否和真值点云同一个场景。"""
    d = norm_data(data_rel)
    return any(d == s or d.startswith(s + "/") for s in GT_SCENES)


def tool_env() -> dict:
    env = dict(os.environ)
    cache = ROOT / "tools" / "cache"
    env.update({
        "TORCH_HOME": str(cache / "torch"),
        "HF_HOME": str(cache / "hf"),
        "MPLCONFIGDIR": str(cache / "mpl"),
        "XDG_CACHE_HOME": str(cache / "xdg"),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "TORCH_CUDA_ARCHITECTURES": "120",
        # gsplat 的 CUDA kernel 预编译在仓库内 .torch-extensions（见 docs/DEVELOPMENT.md 坑 9），
        # 少了这两项，子进程会退回 %LOCALAPPDATA% 重编并撞 PermissionError / 找不到 cl。
        "TORCH_EXTENSIONS_DIR": str(ROOT / ".torch-extensions"),
        "CUDA_HOME": str(ROOT / "tools" / "cuda-12.8"),
        "CUDA_PATH": str(ROOT / "tools" / "cuda-12.8"),
        "TEMP": str(ROOT / ".tmp"),
        "TMP": str(ROOT / ".tmp"),
    })
    for key in ("TORCH_HOME", "HF_HOME", "MPLCONFIGDIR", "XDG_CACHE_HOME"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    return env


# ------------------------------------------------------------------ 进程工具
def spawn(cmd: list, log: Path | None = None) -> subprocess.Popen:
    fh = None
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        fh = log.open("ab")
    return subprocess.Popen(
        [str(c) for c in cmd], cwd=str(ROOT), env=tool_env(),
        stdout=fh or subprocess.DEVNULL, stderr=subprocess.STDOUT if fh else subprocess.DEVNULL,
        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
    )


def is_alive(pid, run_dir: Path | None = None) -> bool:
    """进程存活探测：沙箱里 tasklist / OpenProcess 都会被拒，
    所以改用「状态文件是否还在被刷新」判断（ns-run 每 0.4 s 写一次 status.json）。

    必须传入 run_dir：latest_run_dir() 在切换实验的一瞬间可能指向旧 run，
    会导致 pid 对不上、预览工作进程永远起不来。
    """
    rd = run_dir or latest_run_dir()
    if not rd:
        return False
    try:
        st = read_status(rd) or {}
        if st.get("pid") != pid:
            return False
        return time.time() - (rd / "status.json").stat().st_mtime < 8.0
    except Exception:
        return False


def kill_tree(pid) -> None:
    """结束进程树。

    受限环境里 taskkill 常被拒（ERROR: Access denied），而 PowerShell 的
    Stop-Process 往往仍可用，所以两条路都走一遍。真正属于自己的 Popen 子进程
    优先用 p.terminate()，那条路径最稳。
    """
    for cmd in (
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        ["powershell", "-NoProfile", "-Command", "Stop-Process -Id %d -Force" % pid],
    ):
        try:
            subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=20)
        except Exception:
            pass


def stop_worker(p) -> None:
    """停掉自己的 ns-preview 子进程：Popen.terminate 是父子关系内最稳的路径。"""
    if p is None or p.poll() is not None:
        return
    try:
        p.terminate()
        p.wait(timeout=10)
    except Exception:
        try:
            p.kill()
        except Exception:
            kill_tree(p.pid)


# ------------------------------------------------------------------ 状态读取
def latest_run_dir() -> Path | None:
    files = sorted(RUNS.glob("*/status.json"), key=lambda p: p.stat().st_mtime)
    return files[-1].parent if files else None


def read_status(run_dir: Path) -> dict | None:
    try:
        return json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def gpu_info() -> dict:
    now = time.time()
    if GPU_CACHE["data"] and now - GPU_CACHE["at"] < 2.5:
        return GPU_CACHE["data"]
    data = {"name": "GPU", "mem_used": 0, "mem_total": 0, "util": 0}
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=12, creationflags=NO_WINDOW,
        ).stdout.strip().splitlines()
        if out:
            name, used, total, util = [x.strip() for x in out[0].split(",")]
            data = {"name": name, "mem_used": int(float(used)),
                    "mem_total": int(float(total)), "util": int(float(util))}
    except Exception:
        pass
    GPU_CACHE.update(at=now, data=data)
    return data


def datasets() -> list:
    root = ROOT / "data"
    found = set()
    for pat in ("*/transforms.json", "*/*/transforms.json", "*/transforms_train.json", "*/*/transforms_train.json"):
        for p in root.glob(pat):
            found.add(str(p.parent.relative_to(ROOT)).replace("\\", "/"))
    return sorted(found)


def has_images(d: Path) -> bool:
    img = d / "images"
    if not img.is_dir():
        return False
    for f in img.iterdir():
        if f.suffix.lower() in (".jpg", ".jpeg", ".png"):
            return True
    return False


def dataset_caps(rel: str) -> dict:
    """每种技术在某个数据集上能不能跑——前端据此把不可选项置灰。

    blender：只有 transforms_train.json（Blender 的 train/test 拆分），
             nerfstudio / Brush / mininerf 都读不了；
    brush：  必须有 COLMAP 初始化点云（sparse_pc.ply 或 spare/colmap 的 images.bin），
             只有 transforms.json 的目录它起不来；
    mininerf：只认 transforms.json + images/。
    """
    d = ROOT / rel
    blender = not (d / "transforms.json").exists() and (d / "transforms_train.json").exists()
    pts = (d / "sparse_pc.ply").exists()
    if not pts:
        for pat in ("colmap/sparse/*/images.bin", "sparse/0/images.bin", "sparse/images.bin"):
            if list(d.glob(pat)):
                pts = True
                break
    return {
        "parser": "blender-data" if blender else "nerfstudio-data",
        "splatfacto": True,
        "blender": blender,
        "brush": (not blender) and pts and has_images(d),
        "mininerf": (not blender) and has_images(d),
    }


def dataset_caps_all() -> dict:
    return {rel: dataset_caps(rel) for rel in datasets()}


def preview_state(run_dir: Path | None) -> dict:
    if run_dir is None:
        return {"entries": [], "base": "", "worker": False}
    pdir = run_dir / "preview"
    idx = pdir / "index.json"
    entries = []
    if idx.exists():
        try:
            entries = json.loads(idx.read_text(encoding="utf-8"))
        except Exception:
            entries = []
    worker = run_dir.name in WORKERS and WORKERS[run_dir.name].poll() is None
    return {
        "entries": [e for e in entries if e.get("files")],
        "base": "/preview?run=%s" % run_dir.name,
        "worker": worker,
    }


def dp2_state() -> dict:
    """深度先验（Depth Pro 2）评测结果：scripts/dp2-eval.py 写 results/dp2-<model>.json。

    GUI 只读 JSON，不碰日志。判据按「整场一个尺度」算（deploy_abs_rel）：
    COLMAP 给出的就是一整场相似变换，逐帧单独拟合的数字只是诊断上界。
    """
    models = []
    for p in sorted(RESULTS.glob("dp2-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        s = d.get("summary") or {}
        if not s:
            continue
        m = s.get("metrics") or {}
        models.append({
            "model": s.get("model") or p.stem,
            "frames": s.get("frames"),
            "spf": s.get("seconds_per_frame"),
            "threshold": s.get("threshold_abs_rel"),
            "raw": m.get("raw"),
            "global": m.get("global_median"),
            "lsq": m.get("global_lsq"),
            "per_frame": m.get("per_frame_median"),
            "deploy": s.get("deploy_abs_rel"),
            "verdict": s.get("verdict"),
            "note": s.get("verdict_note"),
            "file": p.name,
        })
    ok = [r for r in models if r.get("verdict") == "wire"]
    seed_ab = None
    p_ab = RESULTS / "dp2-seed-ab.json"
    if p_ab.exists():
        try:
            ab = json.loads(p_ab.read_text(encoding="utf-8"))
            seed_ab = {
                "verdict": ab.get("verdict"),
                "note": ab.get("verdict_note"),
                "steps": ab.get("steps_compared"),
                "match_step": ab.get("seed_match_step"),
                "speedup": ab.get("speedup"),
                "base_final": ab.get("base_final_train_psnr"),
                "seed_final": ab.get("seed_final_train_psnr"),
                "seed_early": ab.get("seed_early_min_1k"),
                "base_early": ab.get("base_early_min_1k"),
                "points": (ab.get("seed") or {}).get("points"),
                "scale": (ab.get("seed") or {}).get("scale"),
                "control": ab.get("control"),
                "plot": ab.get("plot"),
            }
        except Exception:
            seed_ab = None
    return {
        "models": models,
        "seed_ab": seed_ab,
        "ok": len(ok),
        "threshold": (models[0].get("threshold") if models else 0.15),
        "reference": 0.5005,
        "note": "判定按整场一个尺度（COLMAP 给出的就是一整场相似变换），低于阈值才谈得上替几何；"
                "逐帧单独拟合的数字只是上界，多视角融合时用不了。",
    }


def lab_state() -> dict:
    """实验室页：TripoSR 与深度先验，两个没进主路径的技术。

    只读现成产物：outputs/_ff 里的单图生成目录，和 scripts/dp2-eval.py 写的
    results/dp2-*.json。指标一律在脚本里算完，这里不重算。
    """
    runs = ff_runs()
    head = runs[0] if runs else {}
    return {
        "triposr": {
            "runs": len(runs),
            "latest": head.get("at"),
            "splats": head.get("splats"),
            "seconds": head.get("seconds"),
        },
        "dp2": dp2_state(),
    }


def live_eval_state(run_dir: Path | None) -> dict:
    """实时评测历史：ns-preview.py 每个 checkpoint 追加一行到 preview/live.jsonl。"""
    if run_dir is None:
        return {"run": None, "points": []}
    p = run_dir / "preview" / "live.jsonl"
    pts = []
    if p.exists():
        try:
            for line in p.read_text(encoding="utf-8").splitlines()[-400:]:
                line = line.strip()
                if line:
                    pts.append(json.loads(line))
        except Exception:
            pts = []
    return {"run": run_dir.name, "points": pts}


WORKER_CFG: dict[str, str] = {}   # run_dir -> 这个 worker 拿到的 config.yml


def run_started_ts(run_dir: Path) -> float:
    """run 目录的创建时间（Windows 上 st_ctime 就是创建时间；POSIX 上取 min 更保守）。

    不能用 st_mtime：run 目录里一旦新建 preview/ 之类，mtime 就会往后跳，
    拿它当「启动时间」会把本轮自己写出的 config.yml 也判成过期。
    """
    try:
        s = run_dir.stat()
        return min(s.st_ctime, s.st_mtime)
    except OSError:
        return 0.0


def ensure_preview_worker(run_dir: Path, status: dict) -> None:
    """训练跑起来、config 出现后，拉起中间产物渲染进程（每个 run 一个）。"""
    if not LIVE_ENABLED:
        return
    name = run_dir.name
    cfg = status.get("config")
    if not cfg or not Path(cfg).exists():
        return
    # status.json 的 config 由 ns-run 的后台线程搜（按 mtime 取最新）。训练刚启动时
    # 新实验目录还没建，它会先拿到上一轮的 config.yml：那时起 worker 只会盯旧目录的
    # nerfstudio_models，实时预览就卡在上一轮最后一个 checkpoint（本轮实测踩到）。
    # 这里用 run 目录的创建时间兜底，只认本轮写出的 config。
    try:
        if Path(cfg).stat().st_mtime < run_started_ts(run_dir) - 60.0:
            return
    except OSError:
        return
    proc = WORKERS.get(name)
    if proc and proc.poll() is None:
        if WORKER_CFG.get(name) == str(cfg):
            return
        # config 换了（上一轮实验被误用）：停掉旧 worker，下面用新 config 重启
        stop_worker(proc)
        WORKERS.pop(name, None)
    WORKER_CFG[name] = str(cfg)
    if not is_alive(status.get("pid"), run_dir):
        return
    log = run_dir / "preview" / "worker.log"
    WORKERS[name] = spawn(
        [PY, ROOT / "scripts" / "ns-preview.py", "--load-config", cfg,
         "--out-dir", run_dir / "preview", "--views", "3", "--res-scale", "0.6"],
        log=log,
    )


FINALS: dict[str, subprocess.Popen] = {}   # run_dir -> 收尾补渲进程
FINAL_TRIED: set[str] = set()


def last_preview_step(run_dir: Path) -> int:
    p = run_dir / "preview" / "live.jsonl"
    try:
        lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return int(json.loads(lines[-1]).get("step") or 0) if lines else 0
    except Exception:
        return 0


def final_ckpt_step(status: dict) -> int:
    cfg = Path(str(status.get("config") or ""))
    if not str(cfg) or not cfg.exists():
        return 0
    best = 0
    for p in (cfg.parent / "nerfstudio_models").glob("*.ckpt"):
        try:
            best = max(best, int(p.stem.split("-")[-1]))
        except ValueError:
            pass
    return best


def ensure_final_preview(run_dir: Path, status: dict) -> None:
    """训练结束/被停之后补渲最后一版：流式 worker 可能正好死在收尾那一步，
    或者被 do_stop 提前停掉，实时预览就永远停在倒数第二个 checkpoint。"""
    name = run_dir.name
    if not LIVE_ENABLED or name in FINAL_TRIED:
        return
    proc = FINALS.get(name)
    if proc and proc.poll() is None:
        return
    final = final_ckpt_step(status)
    if final <= 0:
        return
    if last_preview_step(run_dir) >= final:
        FINAL_TRIED.add(name)
        return
    cfg = str(status.get("config") or "")
    try:
        if Path(cfg).stat().st_mtime < run_started_ts(run_dir) - 60.0:
            return
    except OSError:
        return
    FINAL_TRIED.add(name)
    FINALS[name] = spawn(
        [PY, ROOT / "scripts" / "ns-preview.py", "--load-config", cfg,
         "--out-dir", run_dir / "preview", "--views", "3", "--res-scale", "0.6", "--once"],
        log=run_dir / "preview" / "final.log",
    )


def watcher() -> None:
    while True:
        try:
            rd = latest_run_dir()
            if rd:
                st = read_status(rd) or {}
                if st.get("state") in ("running", "starting"):
                    ensure_preview_worker(rd, st)
                else:
                    stop_worker(WORKERS.pop(rd.name, None))
                    ensure_final_preview(rd, st)
        except Exception:
            pass
        time.sleep(3.0)


# ------------------------------------------------------------- Brush（无 config 分支）
def latest_ply(run_dir: Path):
    """Brush 只写 export_<step>.ply，取步数最大的那个。"""
    best, best_step = None, -1
    for p in run_dir.glob("export_*.ply"):
        try:
            step = int(p.stem.rsplit("_", 1)[-1])
        except ValueError:
            continue
        if step > best_step:
            best, best_step = p, step
    return best


_SPLAT_FILLING: set = set()


def splat_step_convert(run_dir: Path, step: int, data: str = "") -> bool:
    """把某一版 export_%05d.ply 转成 32 字节/点的新格式（fmt 2）写回 step 目录。"""
    ply = run_dir / ("export_%05d.ply" % step)
    d = run_dir / "preview" / "splat" / ("step_%06d" % step)
    if not ply.exists():
        return False
    d.mkdir(parents=True, exist_ok=True)
    cmd = [str(PY), str(ROOT / "scripts" / "brush_splat.py"), str(ply), "--out", str(d),
           "--max-points", "0"]  # 0 = 全量，不再抽稀到 40 万（2026-12-16）
    if data:
        cmd += ["--data", data]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=tool_env(), timeout=600)
    except Exception:
        return False
    return proc.returncode == 0


def _splat_fill(run_dir: Path, steps: list, data: str) -> None:
    try:
        for step in steps:
            splat_step_convert(run_dir, step, data)
    finally:
        _SPLAT_FILLING.discard(str(run_dir))


def splat_steps(run_dir: Path) -> list:
    """训练期间每导出一版 PLY 就转一份 bin，这里列出已有的版本（按步数升序）。

    fmt 1 的老 bin（24 字节/点、没有四元数与 SH）不能给 WebGL2 查看器用，
    所以见到就重转：最新那一版当场转（用户马上能看到最新云），其余的丢给后台线程
    慢慢补，前端每 5 s 轮询一次就能陆续看到。
    """
    st = read_status(run_dir) or {}
    data = str(st.get("data") or "")

    def scan():
        # 两类来源合并：Brush 每导出一版 export_*.ply 就要转一次；
        # splatfacto 没有 PLY，preview worker 直接写 splat/step_* 目录，照收。
        dirs = {}
        for d in (run_dir / "preview" / "splat").glob("step_*"):
            try:
                dirs[int(d.name.split("_", 1)[1])] = d
            except ValueError:
                continue
        plies = {}
        for ply in sorted(run_dir.glob("export_*.ply")):
            try:
                plies[int(ply.stem.split("_", 1)[1])] = ply
            except ValueError:
                continue
        items, stale = [], []
        for step in sorted(set(plies) | set(dirs)):
            d = dirs.get(step)
            binp, metap = (d / "splat.bin", d / "meta.json") if d else (None, None)
            if d is None or not (binp.exists() and metap.exists()):
                # 只有 Brush 的 PLY 能现场转；splatfacto 的目录缺了要等下一次预览
                if step in plies:
                    stale.append(step)
                continue
            try:
                meta = json.loads(metap.read_text(encoding="utf-8"))
            except Exception:
                stale.append(step)
                continue
            # 40 万上限时代转的 fmt3 缓存没有 max_points 字段 → 判过期，重转为全量
            if (meta.get("bytes") != binp.stat().st_size or meta.get("fmt") != 3
                    or (step in plies and meta.get("max_points") != 0)):
                stale.append(step)
                continue
            items.append({"step": step, "file": "splat/%s/splat.bin" % d.name,
                          "bytes": meta["bytes"], "count": meta.get("count"),
                          "center": meta.get("center"), "radius": meta.get("radius"),
                          "up": meta.get("up"), "views": meta.get("views"),
                          # 真实内参（fl_y/h/w）要原样带出去：前端拿它算视场，否则按 45°
                          # 画出来比原照片宽一截，同一机位永远叠不上。
                          "fl_y": meta.get("fl_y"), "h": meta.get("h"), "w": meta.get("w"),
                          "title": meta.get("title") or meta.get("source") or ("export_%05d" % step)})
        items.sort(key=lambda it: it["step"])
        return items, sorted(stale, reverse=True)

    items, stale = scan()
    if stale and str(run_dir) not in _SPLAT_FILLING:
        newest = stale[0]
        splat_step_convert(run_dir, newest, data)
        rest = stale[1:]
        items, stale = scan()
        if rest:
            _SPLAT_FILLING.add(str(run_dir))
            threading.Thread(target=_splat_fill, args=(run_dir, list(reversed(rest)), data),
                             daemon=True).start()
    return items


def brush_splat(run_dir: Path) -> dict | None:
    """把最新 PLY 转成前端用的紧凑 bin（带缓存），返回 meta。"""
    ply = latest_ply(run_dir)
    if not ply:
        return None
    out = run_dir / "splat"
    binp, metap = out / "splat.bin", out / "meta.json"
    if binp.exists() and metap.exists() and metap.stat().st_mtime >= ply.stat().st_mtime:
        try:
            meta = json.loads(metap.read_text(encoding="utf-8"))
            if (meta.get("bytes") == binp.stat().st_size and meta.get("fmt") == 3
                    and meta.get("max_points") == 0):
                meta["title"] = ply.stem
                return meta
        except Exception:
            pass
    out.mkdir(parents=True, exist_ok=True)
    st = read_status(run_dir) or {}
    cmd = [str(PY), str(ROOT / "scripts" / "brush_splat.py"), str(ply), "--out", str(out),
           "--max-points", "0"]
    if st.get("data"):
        cmd += ["--data", str(st["data"])]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=tool_env(), timeout=600)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "brush_splat.py 失败").strip()[-400:])
    meta = json.loads(metap.read_text(encoding="utf-8"))
    meta["title"] = ply.stem
    return meta


# ------------------------------------------------- 单图 → 3D 前馈（TripoSR）
# 一张图出 3D 的活儿用「主 .venv 的 torch + 隔离 .venv-ff 的 TripoSR 依赖」混合跑：
# RTX 5060 Laptop 是 sm_120（Blackwell），只有主环境的 torch 2.11+cu128 编了对应 kernel；
# .venv-ff 里只装 TripoSR 需要的纯 python 包（transformers/trimesh/omegaconf/...），不装 torch，
# 避免两套 CUDA 扩展互相打烂。ff-env 通过 PYTHONPATH 挂在主解释器后面。
FF_DIR = ROOT / "outputs" / "_ff"
DP2_DIR = RESULTS / "dp2-infer"            # Depth Pro 2 单图深度的产物目录
DP2_PY = ROOT / ".venv-dp2" / "Scripts" / "python.exe"
DP2_LOCK = threading.Lock()
ALIGN_DIR = RESULTS / "align-runs"       # 阶段1 对齐：每次手动跑一个目录
ALIGNJOB: dict = {}                     # 当前在跑的那一次（日志文件句柄也放这里，别让 GC 关掉）
FF_PY = ROOT / ".venv" / "Scripts" / "python.exe"
FF_SITE = ROOT / ".venv-ff" / "Lib" / "site-packages"
FFJOB: dict = {}
FF_LOCK = threading.Lock()


def ff_env() -> dict:
    env = tool_env()
    # TripoSR 的图像编码器权重也放在仓库里，HF 缓存别再落到用户目录
    env["HF_HOME"] = str(ROOT / ".tmp" / "hf-cache")
    # TripoSR 的依赖（transformers/trimesh/omegaconf/einops/skimage/moderngl）
    env["PYTHONPATH"] = str(FF_SITE)
    return env


def ff_spawn(cmd: list, log: Path) -> subprocess.Popen:
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = log.open("ab")
    return subprocess.Popen(
        [str(c) for c in cmd], cwd=str(ROOT), env=ff_env(),
        stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )


def ff_log_tail(set_name: str, n: int = 12) -> list:
    p = FF_DIR / set_name / "ff.log"
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except Exception:
        return []


def ff_runs() -> list:
    """列出 outputs/_ff 下的单图生成结果（新的在前）。"""
    out = []
    if not FF_DIR.exists():
        return out
    for d in sorted(FF_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir():
            continue
        item = {"id": d.name, "at": time.strftime("%m-%d %H:%M", time.localtime(d.stat().st_mtime))}
        imgs = sorted(d.glob("input.*"))
        if imgs:
            item["image"] = "/ff_image?set=%s&f=%s" % (d.name, imgs[0].name)
        item["done"] = (d / "ff.json").exists()
        item["pc"] = (d / "sparse_pc.ply").exists()
        try:
            meta = json.loads((d / "splat" / "meta.json").read_text(encoding="utf-8"))
            item.update(count=meta.get("count"), bytes=meta.get("bytes"), radius=meta.get("radius"))
        except Exception:
            pass
        if (d / "ff.json").exists():
            try:
                summary = json.loads((d / "ff.json").read_text(encoding="utf-8"))
                item["seconds"] = summary.get("seconds")
                item["splats"] = summary.get("splats")
            except Exception:
                pass
        out.append(item)
    return out


# --------------------------------------------------------- 单图点云
# sparse_pc.ply 是 trimesh 写的 binary_little_endian（x,y,z float32 + rgba uchar）。
# 点云查看器要 20 字节/点（xyz | rgb | pad | err u16 | pad2），这里按需转一次并缓存。
PLY_TYPES = {"char": "i1", "uchar": "u1", "short": "<i2", "ushort": "<u2",
             "int": "<i4", "uint": "<u4", "float": "<f4", "double": "<f8"}


def ff_pc_bin(name: str) -> dict | None:
    """把单图生成的 sparse_pc.ply 转成点云查看器要的 20 字节/点，缓存到 set 目录。

    返回 {set,count,center,radius,maxErr,bytes,url}；没有点云时返回 None。
    """
    d = FF_DIR / name
    ply = d / "sparse_pc.ply"
    if not ply.exists():
        return None
    out = d / "pc.bin"
    side = d / "pc.json"
    if out.exists() and side.exists() and out.stat().st_mtime >= ply.stat().st_mtime:
        try:
            return json.loads(side.read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        import numpy as np
        raw = ply.read_bytes()
        end = raw.find(b"end_header")
        nl = raw.find(b"\n", end) if end >= 0 else -1
        if end < 0 or nl < 0:
            return None
        header = raw[:nl].decode("ascii", "replace")
        body = raw[nl + 1:]
        count = 0
        props = []
        fmt = "binary_little_endian"
        for line in header.splitlines():
            t = line.split()
            if not t:
                continue
            if t[0] == "format" and len(t) > 1:
                fmt = t[1]
            elif t[0] == "element" and len(t) > 2 and t[1] == "vertex":
                count = int(t[2])
            elif t[0] == "property" and len(t) > 2:
                props.append((t[2], PLY_TYPES.get(t[1], "u1")))
        if fmt != "binary_little_endian" or not count or not props:
            return None
        dt = np.dtype([(n, t) for n, t in props])
        arr = np.frombuffer(body, dtype=dt, count=count)
        pos = np.stack([arr["x"], arr["y"], arr["z"]], 1).astype(np.float32)
        rgb = np.stack([arr["red"], arr["green"], arr["blue"]], 1).astype(np.uint8)
        rec = np.zeros(count, dtype=np.dtype([("p", "<f4", (3,)), ("c", "u1", (3,)),
                                             ("pad1", "u1"), ("e", "<u2"), ("pad2", "u1", (2,))]))
        rec["p"] = pos
        rec["c"] = rgb
        out.write_bytes(rec.tobytes())
        center = ((pos.min(0) + pos.max(0)) / 2.0).astype(float).tolist()
        radius = float(np.linalg.norm(pos - np.array(center, dtype=np.float32), axis=1).max()) or 1.0
        info = {"set": name, "count": int(count),
                "center": [round(v, 4) for v in center], "radius": round(radius, 4),
                "maxErr": 1.0, "bytes": out.stat().st_size,
                "url": "/ff_pc.bin?set=" + quote(name)}
        side.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        return info
    except Exception as exc:
        print("[pointcloud] %s 转换失败：%s" % (name, exc))
        return None


def ff_job_state() -> dict:
    """当前/最近一次单图生成任务的状态（前端每 1.5 s 轮询）。"""
    jid = FFJOB.get("id")
    if not jid:
        runs = ff_runs()
        return {"state": "done" if runs else "idle", "set": runs[0]["id"] if runs else "", "log": []}
    proc = FFJOB.get("proc")
    alive = proc is not None and proc.poll() is None
    d = FF_DIR / jid
    done = (d / "ff.json").exists()
    if alive:
        state = "running"
    elif done:
        state = "done"
    else:
        state = "error"
    res = {"state": state, "set": jid, "log": ff_log_tail(jid)}
    if done:
        try:
            summary = json.loads((d / "ff.json").read_text(encoding="utf-8"))
            res.update(seconds=summary.get("seconds"), splats=summary.get("splats"), meta=summary.get("meta"))
        except Exception:
            pass
    return res


def ff_start(image_name: str, data_b64: str, opts: dict | None = None) -> dict:
    """把上传的图落盘，拉起 scripts/ff-init.py（子进程按创建时间建目录）。

    opts 是前端「单图」分段暴露的那几个旋钮：分辨率、高斯数、前景占比、阈值、分块、种子、
    不抠背景。没传就退回 ff-init.py 自己的默认值，老调用方式不受影响。
    """
    opts = opts or {}
    global FFJOB
    with FF_LOCK:
        proc = FFJOB.get("proc")
        if proc is not None and proc.poll() is None:
            return {"error": "上一张图还在生成，等它跑完"}
        if not FF_PY.exists():
            return {"error": "缺 .venv-ff（单图前馈的隔离环境），先按 docs/DEVELOPMENT.md 装一个"}
        payload = data_b64.split(",", 1)[-1]
        raw = base64.b64decode(payload)
        ext = (Path(image_name or "input.png").suffix or ".png").lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            ext = ".png"
        set_name = time.strftime("%Y%m%d-%H%M%S") + "_ff"
        d = FF_DIR / set_name
        d.mkdir(parents=True, exist_ok=True)
        img = d / ("input" + ext)
        img.write_bytes(raw)
        log = d / "ff.log"
        cmd = [FF_PY, ROOT / "scripts" / "ff-init.py", "--image", img, "--out", d]
        try:
            if opts.get("resolution"):
                cmd += ["--resolution", str(int(opts["resolution"]))]
            if opts.get("points"):
                cmd += ["--points", str(int(opts["points"]))]
            if opts.get("fg_ratio"):
                cmd += ["--fg-ratio", str(float(opts["fg_ratio"]))]
            if opts.get("threshold"):
                cmd += ["--threshold", str(float(opts["threshold"]))]
            if opts.get("chunk"):
                cmd += ["--chunk", str(int(opts["chunk"]))]
            if opts.get("seed"):
                cmd += ["--seed", str(int(opts["seed"]))]
        except Exception:
            return {"error": "参数不合法：分辨率/高斯数/分块/种子要整数，前景占比与阈值要小数"}
        if opts.get("no_bg"):
            cmd.append("--no-remove-bg")
        p = ff_spawn(cmd, log)
        FFJOB = {"id": set_name, "proc": p, "image": img.name, "at": time.time()}
        return {"ok": True, "set": set_name}

# ---- Depth Pro 2 单图深度：产物在 results/dp2-infer/，一次生成一个目录
def dp2_runs() -> list:
    """results/dp2-infer 下每次生成一个目录，读 meta 给实验室页列出来。"""
    out = []
    if not DP2_DIR.exists():
        return out
    for d in sorted(DP2_DIR.iterdir(), key=lambda x: x.name, reverse=True):
        if not d.is_dir() or not SAFE_NAME.match(d.name):
            continue
        metas = sorted(d.glob("*-meta.json"))
        if not metas:
            continue
        try:
            meta = json.loads(metas[0].read_text(encoding="utf-8"))
        except Exception:
            continue
        meta = dict(meta)
        meta["set"] = d.name
        meta["urls"] = {k: "/results/dp2-infer/%s/%s" % (d.name, v)
                        for k, v in (meta.get("files") or {}).items()}
        out.append(meta)
    return out


def align_runs() -> list:
    """阶段1 的硬对位结果：results/align-<dataset>/{align.png,composite.json}。

    由 scripts/scene-meta.py → person-meta.py → studio-align.py 一条链产出。
    这里只读现成产物、拼 URL，不重算几何。
    """
    out = []
    dirs = []
    if RESULTS.exists():
        # 早期直接落在 results/align-<dataset>/ 的那几张，保留；旧的按名字升序
        dirs += [d for d in sorted(RESULTS.iterdir(), key=lambda x: x.name)
                 if d.is_dir() and d.name.startswith("align-") and d.name != ALIGN_DIR.name]
    if ALIGN_DIR.exists():
        # 页面上手动跑的，新的在前
        dirs += [d for d in sorted(ALIGN_DIR.iterdir(), key=lambda x: x.name, reverse=True) if d.is_dir()]
    for d in dirs:
        png = d / "align.png"
        cj = d / "composite.json"
        if not png.exists() or not cj.exists():
            continue
        try:
            comp = json.loads(cj.read_text(encoding="utf-8"))
        except Exception:
            continue
        sc = comp.get("scene") or {}
        pe = comp.get("person") or {}
        ca = comp.get("camera") or {}
        gr = comp.get("ground") or {}
        ds_name = Path(str(sc.get("dataset") or "")).name
        tail = d.name[len(ds_name) + 1:] if d.name.startswith(ds_name + "-") else ""
        label = ds_name
        if len(tail) == 15 and tail[8] == "-":
            label = "%s · %s:%s" % (ds_name, tail[9:11], tail[11:13])
        url_base = "/results/align-runs/%s" % d.name if d.parent == ALIGN_DIR else "/results/%s" % d.name
        out.append({
            "name": d.name,
            "dataset": ds_name,
            "label": label,
            "image": "%s/align.png" % url_base,
            "composite": "%s/composite.json" % url_base,
            "points": sc.get("point_count"),
            "frame": ca.get("frame_index"),
            "source_image": Path(str(ca.get("image") or "")).name,
            "camera_height_m": ca.get("height_m"),
            "distance_m": ca.get("distance_to_person_m"),
            "person_glb": Path(str(pe.get("glb") or "")).name,
            "person_height_m": pe.get("height_m"),
            "meters_per_unit": (comp.get("scale") or {}).get("meters_per_unit"),
            "scale_source": (comp.get("scale") or {}).get("source"),
            "ground_rms_m": gr.get("rms_m"),
            "yaw_deg": (comp.get("placement") or {}).get("yaw_deg"),
            "render": ca.get("render_size"),
        })
    return out


def align_options() -> dict:
    """「新建」页要的下拉：能跑的场景（有 transforms.json + 点云）与人物 glb。"""
    scenes = []
    ns = ROOT / "data" / "ns"
    if ns.exists():
        for d in sorted(ns.iterdir(), key=lambda x: x.name):
            if not d.is_dir():
                continue
            tj = d / "transforms.json"
            pc = d / "sparse_pc.ply"
            if not tj.exists() or not pc.exists():
                continue
            frames = 0
            try:
                frames = len(json.loads(tj.read_text(encoding="utf-8")).get("frames") or [])
            except Exception:
                frames = 0
            scenes.append({"name": d.name, "path": "data/ns/" + d.name, "frames": frames})
    persons = []
    anny = ROOT / "data" / "anny"
    if anny.exists():
        for d in sorted(anny.iterdir(), key=lambda x: x.name):
            if not d.is_dir():
                continue
            for g in sorted(d.glob("*_fit_tex.glb")):
                persons.append({"name": d.name, "file": g.name,
                                "path": "data/anny/%s/%s" % (d.name, g.name)})
    return {"scenes": scenes, "persons": persons}


def align_log(set_name: str) -> dict:
    """「运行」页轮询：返回这次跑的 stdout 与状态。"""
    if not SAFE_NAME.match(set_name or ""):
        return {"error": "set 名字不合法"}
    d = ALIGN_DIR / set_name
    txt = ""
    f = d / "align.log"
    if f.exists():
        try:
            txt = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            txt = ""
    proc = ALIGNJOB.get("proc")
    running = bool(ALIGNJOB.get("set") == set_name and proc is not None and proc.poll() is None)
    return {"set": set_name, "log": txt[-8000:], "running": running,
            "done": (d / "align.png").exists(), "at": ALIGNJOB.get("at")}


def align_start(body: dict) -> dict:
    """收一组参数，后台跑 scripts/align-run.py（场景 → 人物 → 硬对位），日志进 run 目录。"""
    proc = ALIGNJOB.get("proc")
    if proc is not None and proc.poll() is None:
        return {"error": "上一次对位还在跑，等它出结果"}
    ds = str(body.get("dataset") or "").strip()
    person = str(body.get("person") or "").strip()
    if not ds or not person:
        return {"error": "要选场景和人物"}
    d = (ROOT / ds).resolve()
    p = (ROOT / person).resolve()
    try:
        d.relative_to(ROOT.resolve())
        p.relative_to(ROOT.resolve())
    except Exception:
        return {"error": "路径必须在仓库里"}
    if not (d / "transforms.json").exists():
        return {"error": "这个场景没有 transforms.json"}
    if not p.exists():
        return {"error": "没有这个人物 glb"}
    try:
        cam_h = float(body.get("camera_height") or 1.6)
        fill = float(body.get("fill") or 0.55)
        dist = float(body.get("distance") or 0)
        raw_yaw = body.get("yaw")
        yaw = float(raw_yaw) if raw_yaw not in (None, "") else None
        raw_frame = body.get("frame")
        frame = int(raw_frame) if raw_frame not in (None, "") else -1
        width = int(body.get("width") or 896)
    except Exception:
        return {"error": "相机高度 / 占画比 / 距离 / 朝向 / 帧号 / 宽度要数字"}
    set_name = "%s-%s" % (d.name, time.strftime("%Y%m%d-%H%M%S"))
    run_dir = ALIGN_DIR / set_name
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "align.log", "wb")
    cmd = [str(FF_PY), str(ROOT / "scripts" / "align-run.py"),
           "--dataset", str(d), "--person", str(p), "--out", str(run_dir),
           "--camera-height", "%.3f" % cam_h, "--fill", "%.3f" % fill,
           "--width", str(width)]
    if dist > 0:
        cmd += ["--distance", "%.3f" % dist]
    if yaw is not None:
        cmd += ["--yaw", "%.3f" % yaw]
    if frame >= 0:
        cmd += ["--frame", str(frame)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=tool_env(),
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    ALIGNJOB.clear()
    ALIGNJOB.update({"set": set_name, "proc": proc, "log": log, "at": time.time()})
    return {"ok": True, "set": set_name}


COMP_CACHE: dict = {}


def comp_run_dir(set_name: str):
    """对齐结果目录（results/align-runs/<set>，或早期落在 results/align-<ds> 的那几张）。"""
    if not SAFE_NAME.match(set_name or ""):
        return None
    for base in (ALIGN_DIR, RESULTS):
        d = base / set_name
        if (d / "composite.json").exists():
            return d
    return None


def comp_options() -> dict:
    """「新建」页：能当场景的对位结果 + 能当动作的人物 glb。"""
    runs = [r for r in align_runs() if r.get("composite")]
    actions = []
    anny = ROOT / "data" / "anny"
    if anny.exists():
        for d in sorted(anny.iterdir(), key=lambda x: x.name):
            if not d.is_dir():
                continue
            for g in sorted(d.glob("*.glb")):
                # 只列带贴图的成品（*_fit_tex.glb）：中间文件 dance_hiphop.glb / walk.glb 没 uv 图，
                # 合成出来是一尊灰石膏像。
                # *_flame.glb = FLAME 头替换版（scripts/flame-head.py 产物），同样带贴图，一并列出。
                if g.name.startswith("scan-head") or not (g.name.endswith("_fit_tex.glb") or g.name.endswith("_flame.glb")):
                    continue
                actions.append({"name": g.name, "path": "data/anny/%s/%s" % (d.name, g.name),
                                "person": d.name})
    return {"runs": runs, "actions": actions}


def comp_scene_pack(d: Path):
    """点云 → 32 字节/高斯；composite.json 比 splat.bin 新才重打。"""
    out = d / "comp"
    binp, metap = out / "splat.bin", out / "meta.json"
    cj = d / "composite.json"
    fresh = binp.exists() and metap.exists() and binp.stat().st_mtime >= cj.stat().st_mtime
    log = []
    if not fresh:
        t0 = time.time()
        r = subprocess.run([str(FF_PY), str(ROOT / "scripts" / "comp-pack.py"),
                            "--composite", str(cj), "--out", str(out)],
                           cwd=str(ROOT), env=tool_env(), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=900)
        log = [ln for ln in (r.stdout or "").strip().splitlines() if ln][-6:]
        if r.returncode != 0:
            raise RuntimeError(((r.stdout or "")[-300:] + (r.stderr or "")[-300:]).strip())
        log.insert(0, "-- 打包点云 %.1f s" % (time.time() - t0))
    return binp, json.loads(metap.read_text(encoding="utf-8")), log


def comp_depth_pack(d: Path):
    """DP2 深度挡板：<run>/comp/depth.bin + depth.json；composite 比它新才重跑。

    有它之后遮挡不再靠稀疏点云当挡板（那玩意儿会把人切出一个个小洞），
    前端铺一张贴着机位的深度网格，人物在同一个深度缓冲里被连续地切。
    """
    out = d / "comp"
    binp, metap = out / "depth.bin", out / "depth.json"
    cj = d / "composite.json"
    fresh = binp.exists() and metap.exists() and binp.stat().st_mtime >= cj.stat().st_mtime
    log = []
    if not fresh:
        if not DP2_PY.exists():
            return None, None, ["-- 缺 .venv-dp2，跳过深度挡板（退回稀疏点云遮挡）"]
        t0 = time.time()
        r = subprocess.run([str(DP2_PY), str(ROOT / "scripts" / "dp2-depth.py"),
                            "--composite", str(cj), "--out", str(out)],
                           cwd=str(ROOT), env=tool_env(), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=1200)
        log = [ln for ln in (r.stdout or "").strip().splitlines() if ln][-4:]
        if r.returncode != 0:
            tail = ((r.stdout or "")[-200:] + (r.stderr or "")[-300:]).strip()
            return None, None, log + ["-- 深度挡板失败：" + tail]
        log.insert(0, "-- 生成深度挡板 %.1f s" % (time.time() - t0))
    return binp, json.loads(metap.read_text(encoding="utf-8")), log


def comp_payload(set_name: str, action: str) -> dict:
    """给 /lab/comp 一帧合成要的全部东西：高斯 URL、人物 URL、机位、摆放与动作。"""
    d = comp_run_dir(set_name)
    if d is None:
        return {"error": "没有这次对位结果"}
    try:
        comp = json.loads((d / "composite.json").read_text(encoding="utf-8"))
        _binp, meta, log = comp_scene_pack(d)
    except Exception as exc:
        return {"error": "点云打包失败：%s" % exc}
    pe = comp.get("person") or {}
    rel = (action or pe.get("glb") or "").replace("\\", "/")
    p = (ROOT / rel).resolve()
    try:
        p.relative_to(ROOT.resolve())
    except Exception:
        return {"error": "人物路径必须在仓库里"}
    if not p.exists():
        return {"error": "没有这个动作 glb"}
    ca = comp.get("camera") or {}
    pl = comp.get("placement") or {}
    sc = comp.get("scale") or {}
    gl = comp.get("ground") or {}
    depth = None
    try:
        _dbin, dmeta, dlog = comp_depth_pack(d)
        log = log + dlog
        if dmeta:
            depth = {"url": "/comp/depth.bin?set=" + quote(d.name), "meta": dmeta}
    except Exception as exc:
        log = log + ["-- 深度挡板异常：%s" % exc]
    # 几何代理（阶段 1 产物）：多视一致的 mesh，是真正的「深度权威」，
    # 比单帧 DP2 深度挡板多一个好处——漫游到别的机位也成立。
    geom = None
    try:
        gdir = d / "geom"
        if (gdir / "mesh.bin").exists():
            gm = {}
            gmetap = gdir / "meta.json"
            if gmetap.exists():
                gm = json.loads(gmetap.read_text(encoding="utf-8"))
            mesh_info = gm.get("mesh") or {}
            dchk = gm.get("depth_check") or {}
            geom = {
                "url": "/comp/geom.bin?set=" + quote(d.name),
                "vertices": mesh_info.get("vertices"),
                "triangles": mesh_info.get("triangles"),
                "voxel_cm": gm.get("voxel_cm"),
                "depth_check": dchk,
                "ground": gm.get("ground") or {},
            }
            log = log + ["几何代理 %s 三角形 · 中位深度误差 %.1f cm · 地面 RMS %s cm"
                         % (mesh_info.get("triangles"),
                            (dchk.get("err_m_p50") or 0) * 100,
                            "—" if not (gm.get("ground") or {}).get("rms_m")
                            else "%.2f" % ((gm.get("ground") or {})["rms_m"] * 100))]
    except Exception as exc:
        log = log + ["-- 几何代理异常：%s" % exc]
    # 场景高斯的三档优先级：Brush 真训出来的 > DP2 融合点云 > composite 稀疏点。
    # 前两者都是「数据」，但只有 Brush 那档是学出来的外观；DP2 融合点近看是一团糊，
    # 所以只要训练产物在就优先用它（results/<align>/comp/brush/ 由 brush-to-comp.py 生成）。
    scene_url = "/comp/splat.bin?set=" + quote(d.name)
    brush_dir = d / "comp" / "brush"
    fused_dir = d / "comp" / "fused"
    # 先判文件在不在、再读 meta：顺序反了会把「没有 brush 目录」的 FileNotFoundError
    # 当成「brush 坏了」，一路掉到 fused 档，看起来像是优先级没生效。
    if (brush_dir / "splat.bin").exists():
        try:
            bmeta = json.loads((brush_dir / "meta.json").read_text(encoding="utf-8"))
            scene_url = "/comp/brush.bin?set=" + quote(d.name)
            meta = bmeta
            log = log + ["训练高斯 %d 点 · %s · 视点球半径 %.2f 单位"
                         % (bmeta.get("count") or 0,
                            bmeta.get("brush_ply") or "brush",
                            bmeta.get("radius") or 0)]
        except Exception as exc:
            log = log + ["-- 训练高斯 meta 读不了：%s" % exc]
    elif (fused_dir / "splat.bin").exists():
        try:
            fmeta = json.loads((fused_dir / "meta.json").read_text(encoding="utf-8"))
            scene_url = "/comp/fused.bin?set=" + quote(d.name)
            meta = fmeta
            log = log + ["稠密点云 %d 点 · DP2 %d 帧融合 · 5 cm 格密度 p50 %.1f"
                         % (fmeta.get("count") or 0, fmeta.get("frames") or 0,
                            (fmeta.get("cell_density_p50_p75_p90_p99") or [0])[0])]
        except Exception as exc:
            log = log + ["-- 稠密点云 meta 读不了：%s" % exc]
    return {
        "set": d.name,
        "log": log,
        "scene": {"url": scene_url, "count": meta.get("count"),
                  "bytes": meta.get("bytes"), "point_m": meta.get("point_m"), "meta": meta},
        "person": {"url": "/comp/person.glb?p=" + quote(rel), "name": p.name,
                   "height_m": pe.get("height_m"), "origin": pl.get("origin_unit") or [0, 0, 0],
                   "rotation": pl.get("rotation") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                   "units_per_meter": sc.get("units_per_meter") or 1.0,
                   "foot_y": gl.get("person_foot_unit"), "yaw_deg": pl.get("yaw_deg")},
        "photo": ("/comp/photo?set=" + quote(d.name)) if ca.get("image") else None,
        "depth": depth,
        "geom": geom,
        "camera": {"c2w": ca.get("c2w"), "width": ca.get("width"), "height": ca.get("height"),
                   "fl_x": ca.get("fl_x"), "fl_y": ca.get("fl_y"), "cx": ca.get("cx"), "cy": ca.get("cy"),
                   "frame_index": ca.get("frame_index"), "render_size": ca.get("render_size") or [896, 597],
                   "distance": ca.get("distance_to_person_m") or 3.4},
        "meters_per_unit": sc.get("meters_per_unit"),
    }



COMPOSEJOB: dict = {}


def compose_options() -> dict:
    """「合成场景」新建页：已重建的场景（data/ns）+ 已重建的人物 glb + 默认机位参数。"""
    base = align_options()
    brush = {}
    try:
        for sp in sorted(RUNS.glob("*/status.json")):
            try:
                st = json.loads(sp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if st.get("model") != "brush" or st.get("state") != "finished":
                continue
            name = Path(str(st.get("data") or "")).name
            step = int(st.get("step") or 0)
            if name and (name not in brush or step >= brush[name][1]):
                brush[name] = (sp.parent.name, step)
    except Exception:
        pass
    scenes = []
    for s in base.get("scenes") or []:
        b = brush.get(s["name"])
        scenes.append({
            "name": s["name"], "path": s["path"], "frames": s.get("frames") or 0,
            "recon": "brush" if b else "sparse",
            "brush_run": b[0] if b else None, "brush_step": b[1] if b else None,
        })
    return {
        "scenes": scenes,
        "persons": comp_options()["actions"],
        "defaults": {"camera_height": 1.6, "fill": 0.55, "width": 896, "samples": 260000},
    }


def compose_start(body: dict) -> dict:
    """「合成场景」：选场景 + 选人物 → 后台跑 scripts/compose-run.py（六步，含接 Brush 外观）。"""
    proc = COMPOSEJOB.get("proc")
    if proc is not None and proc.poll() is None:
        return {"error": "上一次合成还在跑，等它出结果"}
    aproc = ALIGNJOB.get("proc")
    if aproc is not None and aproc.poll() is None:
        return {"error": "静态对位还在跑，等它结束再合成"}
    scene = str(body.get("scene") or "").strip()
    person = str(body.get("person") or "").strip()
    if not scene or not person:
        return {"error": "要选场景和人物"}
    if scene.startswith("data/ns/"):
        scene = scene[len("data/ns/"):]
    if not SAFE_NAME.match(scene):
        return {"error": "场景名不合法"}
    sd = ROOT / "data" / "ns" / scene
    if not (sd / "transforms.json").exists() or not (sd / "sparse_pc.ply").exists():
        return {"error": "这个场景没有重建数据（transforms.json + sparse_pc.ply）"}
    p = (ROOT / person).resolve()
    try:
        p.relative_to(ROOT.resolve())
    except Exception:
        return {"error": "人物路径必须在仓库里"}
    if not p.exists() or p.suffix.lower() != ".glb":
        return {"error": "没有这个人物 glb"}
    try:
        raw_ch = body.get("camera_height")
        raw_fill = body.get("fill")
        raw_dist = body.get("distance")
        raw_yaw = body.get("yaw")
        raw_frame = body.get("frame")
        raw_width = body.get("width")
        raw_samples = body.get("samples")
        cam_h = float(raw_ch) if raw_ch not in (None, "") else 1.6
        fill = float(raw_fill) if raw_fill not in (None, "") else 0.55
        dist = float(raw_dist) if raw_dist not in (None, "") else 0.0
        yaw = float(raw_yaw) if raw_yaw not in (None, "") else None
        frame = int(float(raw_frame)) if raw_frame not in (None, "") else -1
        width = int(float(raw_width)) if raw_width not in (None, "") else 896
        samples = int(float(raw_samples)) if raw_samples not in (None, "") else 260000
    except Exception:
        return {"error": "相机高度 / 占画比 / 距离 / 朝向 / 帧号 / 宽度 / 采样要数字"}
    if not (0.6 <= cam_h <= 2.6):
        return {"error": "相机高度要在 0.6–2.6 m"}
    if not (0.2 <= fill <= 0.95):
        return {"error": "占画比要在 0.2–0.95"}
    if dist < 0 or dist > 20:
        return {"error": "距离要在 0–20 m（0 = 自动）"}
    if not (320 <= width <= 1600):
        return {"error": "输出宽度要在 320–1600"}
    if not (10000 <= samples <= 1000000):
        return {"error": "采样要在 10000–1000000"}
    set_name = "%s-%s" % (scene, time.strftime("%Y%m%d-%H%M%S"))
    run_dir = ALIGN_DIR / set_name
    n = 1
    while run_dir.exists():
        n += 1
        set_name = "%s-%s-%d" % (scene, time.strftime("%Y%m%d-%H%M%S"), n)
        run_dir = ALIGN_DIR / set_name
    run_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(FF_PY), str(ROOT / "scripts" / "compose-run.py"),
           "--scene", str(sd), "--person", str(p), "--out", str(run_dir),
           "--camera-height", "%.3f" % cam_h, "--fill", "%.3f" % fill,
           "--width", str(width), "--samples", str(samples)]
    if dist > 0:
        cmd += ["--distance", "%.3f" % dist]
    if yaw is not None:
        cmd += ["--yaw", "%.3f" % yaw]
    if frame >= 0:
        cmd += ["--frame", str(frame)]
    log = open(run_dir / "compose.log", "wb")
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=tool_env(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    COMPOSEJOB.clear()
    COMPOSEJOB.update({"set": set_name, "proc": proc, "log": log, "at": time.time()})
    return {"ok": True, "set": set_name}


def compose_status(set_name: str) -> dict:
    """「合成场景 · 运行」页轮询：progress.json + log 尾巴 + 是否还在跑。"""
    if not SAFE_NAME.match(set_name or ""):
        return {"error": "set 名字不合法"}
    d = ALIGN_DIR / set_name
    if not d.exists():
        d2 = comp_run_dir(set_name)
        if d2 is None:
            return {"error": "没有这次合成"}
        d = d2
    prog = None
    pf = d / "progress.json"
    if pf.exists():
        try:
            prog = json.loads(pf.read_text(encoding="utf-8"))
        except Exception:
            prog = None
    proc = COMPOSEJOB.get("proc") if COMPOSEJOB.get("set") == set_name else None
    running = bool(proc is not None and proc.poll() is None)
    if prog is None:
        if (d / "composite.json").exists():
            # 老的对位结果没有 progress.json：直接当已完成
            return {"set": set_name, "state": "done", "steps": [], "values": [],
                    "progress": 100, "elapsed_s": 0, "running": False, "log": ""}
        if proc is not None and proc.poll() is not None:
            return {"set": set_name, "state": "failed",
                    "error": "合成进程退出（exit %s），没有写进度" % proc.returncode,
                    "steps": [], "values": [], "progress": 0, "running": False, "log": ""}
        return {"set": set_name, "state": "running", "steps": [], "values": [],
                "progress": 0, "running": running, "log": ""}
    prog["running"] = running
    if prog.get("state") == "running" and not running:
        if proc is not None and proc.poll() is not None:
            prog["state"] = "failed"
            prog["error"] = prog.get("error") or ("合成进程退出（exit %s）" % proc.returncode)
        elif time.time() - pf.stat().st_mtime > 600:
            prog["state"] = "failed"
            prog["error"] = prog.get("error") or "进度文件超过 10 分钟没更新（服务可能重启过）"
    lf = d / "compose.log"
    if lf.exists():
        try:
            prog["log"] = lf.read_text(encoding="utf-8", errors="replace")[-8000:]
        except Exception:
            prog["log"] = ""
    return prog


def dp2_infer(image_name: str, data_b64: str, model: str) -> dict:
    """收一张图，跑 scripts/dp2-infer.py，回彩色深度图那几件产物。"""
    model = (model or "S").upper()
    if model not in ("S", "B"):
        return {"error": "模型只有 S 和 B 两档"}
    if not DP2_PY.exists():
        return {"error": "缺 .venv-dp2（Depth Pro 2 要 python>=3.11 + torch）"}
    if not DP2_LOCK.acquire(blocking=False):
        return {"error": "上一张还在算，等它出结果"}
    try:
        payload = data_b64.split(",", 1)[-1]
        raw = base64.b64decode(payload)
        if not raw:
            return {"error": "没有收到图片"}
        ext = (Path(image_name or "input.png").suffix or ".png").lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            ext = ".png"
        set_name = time.strftime("%Y%m%d-%H%M%S") + "_dp2"
        d = DP2_DIR / set_name
        d.mkdir(parents=True, exist_ok=True)
        img = d / ("input" + ext)
        img.write_bytes(raw)
        cmd = [str(DP2_PY), str(ROOT / "scripts" / "dp2-infer.py"),
               "--image", str(img), "--out", str(d), "--model", model]
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=str(ROOT), env=tool_env(),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=600)
        txt = proc.stdout.decode("utf-8", "replace")
        (d / "infer.log").write_text(txt, encoding="utf-8")
        metas = sorted(d.glob("*-meta.json"))
        if not metas:
            return {"error": "没出结果：" + txt[-400:]}
        meta = json.loads(metas[0].read_text(encoding="utf-8"))
        meta["set"] = set_name
        meta["urls"] = {k: "/results/dp2-infer/%s/%s" % (set_name, v)
                        for k, v in (meta.get("files") or {}).items()}
        meta["total_seconds"] = round(time.time() - t0, 2)
        return dict(ok=True, **meta)
    except subprocess.TimeoutExpired:
        return {"error": "跑超过 10 分钟，算失败"}
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        DP2_LOCK.release()


def ds_frames(data_rel: str) -> list:
    """按 transforms.json 的帧序列出图片（帧号就是 views-subset 的 --index）。"""
    d = (ROOT / data_rel).resolve()
    tj = d / "transforms.json"
    frames = []
    try:
        obj = json.loads(tj.read_text(encoding="utf-8"))
        for i, fr in enumerate(obj.get("frames") or []):
            rel = str(fr.get("file_path") or "").replace("\\", "/")
            if not rel:
                continue
            frames.append({"i": i, "file": rel, "name": Path(rel).name,
                           "thumb": "/ds_thumb?data=%s&i=%d" % (quote(data_rel, safe=""), i)})
    except Exception:
        return []
    return frames


def ds_thumb(data_rel: str, i: int, width: int = 260) -> Path | None:
    """数据集图片的缩略图（第一次请求时用 PIL 生成，之后走缓存）。"""
    frames = ds_frames(data_rel)
    if i < 0 or i >= len(frames):
        return None
    src = (ROOT / data_rel).resolve() / frames[i]["file"]
    if not src.is_file():
        return None
    key = hashlib.sha1((str(src) + "|%d" % width + "|" + str(int(src.stat().st_mtime))).encode("utf-8")).hexdigest()
    out = ROOT / ".tmp" / "thumbs" / (key + ".jpg")
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image

        im = Image.open(src)
        im.draft("RGB", (width * 2, width * 2))
        im = im.convert("RGB")
        im.thumbnail((width, width * 2))
        im.save(out, "JPEG", quality=82)
    except Exception:
        return None
    return out


def pick_subset(data_rel: str, picks: list, name: str) -> tuple:
    """按帧号造子集，返回 (相对路径, 错误信息)。"""
    idx = sorted({int(x) for x in picks})
    if not idx:
        return None, "一张都没选"
    frames = ds_frames(data_rel)
    if any(i < 0 or i >= len(frames) for i in idx):
        return None, "帧号越界"
    out = ROOT / "data" / "subsets" / name
    cmd = [PY, ROOT / "scripts" / "views-subset.py",
           "--data", str(ROOT / data_rel), "--out", str(out),
           "--index", ",".join(str(i) for i in idx)]
    try:
        p = subprocess.run([str(c) for c in cmd], cwd=str(ROOT), env=tool_env(),
                           capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
    except Exception as exc:
        return None, "造子集失败：" + str(exc)
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "").strip().splitlines()[-3:]
        return None, "造子集失败：" + " / ".join(tail)
    return str(out.relative_to(ROOT)).replace("\\", "/"), None


def box_w(box) -> int:
    """face-score.json 里的 face_px 是 [x, y, w, h]，页面上只显示脸宽。"""
    if isinstance(box, (list, tuple)) and len(box) >= 3:
        return int(box[2])
    return int(box or 0)


def char_eval() -> dict:
    """评测页的数据：逐帧轮廓 IoU（person-iou.py）+ 围度网格（anny-girth.py）。

    两个脚本把结果写成 JSON 留在 data/anny/ 下，这里只做读取和排序；
    叠图（白=照片 mask、黄=模型剪影外缘）是 person-iou.py --overlay 留下的 PNG，
    有就列出来、没有就空着，不在页面上编数字。
    """
    base = ROOT / "data" / "anny"
    out = {"iou": None, "overlay": [], "girth": None, "threshold": 0.85}
    jf = base / "iou-person2.json"
    if jf.is_file():
        try:
            d = json.loads(jf.read_text(encoding="utf-8"))
            vals = [float(x) for x in (d.get("iou") or [])]
            mean = round(float(d.get("iou_mean") or 0.0), 4)
            cut_names = [str(x) for x in (d.get("truncated") or [])]
            cut = []
            for name in cut_names:
                stem = name.rsplit(".", 1)[0]
                if stem.isdigit():
                    cut.append(int(stem))
            thickness = d.get("thickness_m") or {}
            out["iou"] = {
                "file": jf.name,
                "rig": d.get("rig"),
                "frames": int(d.get("frames") or len(vals)),
                "mean": mean,
                "mean_clean": round(float(d.get("iou_mean_clean") or mean), 4),
                "clean_frames": int(d.get("clean_frames") or 0),
                "min": round(float(d.get("iou_min") or 0.0), 4),
                "max": round(float(d.get("iou_max") or 0.0), 4),
                "raw_mean": round(float(d.get("iou_raw_mean") or 0.0), 4),
                "cut": cut,
                "thickness": {k: round(float(v), 4) for k, v in thickness.items()},
                "method": d.get("method") or "",
                "values": vals,
            }
        except Exception as exc:
            out["iou_error"] = str(exc)
    ov = base / "iou"
    if ov.is_dir():
        values = (out["iou"] or {}).get("values") or []
        for p in sorted(ov.glob("*.png")):
            try:
                idx = int(p.stem)
            except ValueError:
                continue
            item = {"frame": idx, "file": p.name, "bytes": p.stat().st_size}
            if 1 <= idx <= len(values):
                item["iou"] = round(values[idx - 1], 4)
            item["cut"] = idx in set((out["iou"] or {}).get("cut") or [])
            out["overlay"].append(item)
    gf = base / "fit-person2-girth.json"
    if gf.is_file():
        try:
            g = json.loads(gf.read_text(encoding="utf-8"))
            out["girth"] = {
                "file": gf.name,
                "chosen": g.get("chosen") or {},
                "base": g.get("base_phenotypes") or {},
                "grid": g.get("grid") or [],
                "frames": int(g.get("frames") or 0),
                "note": g.get("note") or "",
            }
        except Exception as exc:
            out["girth_error"] = str(exc)
    sf = base / "face-score.json"
    if sf.is_file():
        try:
            s = json.loads(sf.read_text(encoding="utf-8"))
            out["face"] = {
                "file": sf.name,
                "engine": s.get("engine") or "",
                "threshold": round(float(s.get("same_person_threshold") or 0.363), 4),
                "cosine": round(float(s.get("cosine") or 0.0), 4),
                "verdict": s.get("verdict") or "",
                "rmse": round(float(s.get("landmark_rmse_iod") or 0.0), 4),
                "photo_px": box_w((s.get("photo") or {}).get("face_px")),
                "render_px": box_w((s.get("render") or {}).get("face_px")),
                "bound": s.get("texture_bound"),
                "calib": s.get("calib") or {},
                "matched": (s.get("matched") or {}).get("cosine"),
                "matched_scale": (s.get("matched") or {}).get("scale"),
                "head": s.get("head") or {},
            }
            bsf = base / "face-score-base.json"
            if bsf.is_file():
                try:
                    b = json.loads(bsf.read_text(encoding="utf-8"))
                    out["face"]["base"] = {
                        "cosine": round(float(b.get("cosine") or 0.0), 4),
                        "matched": (b.get("matched") or {}).get("cosine"),
                        "render_px": box_w((b.get("render") or {}).get("face_px")),
                        "verdict": b.get("verdict") or "",
                    }
                except Exception as exc:
                    out["face"]["base_error"] = str(exc)
        except Exception as exc:
            out["face_error"] = str(exc)
    hm = base / "head-morph.json"
    if hm.is_file():
        try:
            m = json.loads(hm.read_text(encoding="utf-8"))
            out["head"] = {
                "file": hm.name,
                "params": m.get("params") or {},
                "mode": m.get("mode") or "",
                "note": m.get("note") or "",
            }
        except Exception as exc:
            out["head_error"] = str(exc)
    bf = base / "body-person2.json"
    if bf.is_file():
        try:
            b = json.loads(bf.read_text(encoding="utf-8"))
            out["body"] = {
                "file": bf.name,
                "frames": int(b.get("frames") or 0),
                "chosen": b.get("chosen") or {},
                "girth": {k: round(float(v), 4) for k, v in (b.get("girth_m") or {}).items()},
                "band": b.get("girth_band") or {},
                "sens": b.get("sensitivity") or {},
                "prev": b.get("prev") or {},
                "note": b.get("note") or "",
            }
        except Exception as exc:
            out["body_error"] = str(exc)
    alt = base / "body-person2-w035.json"
    if alt.is_file() and out.get("body"):
        try:
            a = json.loads(alt.read_text(encoding="utf-8"))
            out["body"]["alt"] = {
                "weight": (a.get("chosen") or {}).get("weight"),
                "iou": (a.get("chosen") or {}).get("iou"),
                "thickness_m": (a.get("chosen") or {}).get("thickness_m") or {},
                "girth": {k: round(float(v), 4) for k, v in (a.get("girth_m") or {}).items()},
            }
        except Exception as exc:
            out["body"]["alt_error"] = str(exc)
    return out



CHAR_BUILD: dict = {}



# ---- 采集页（cap.html）：素材落地 + 按真实产物点亮流程
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}
CAP_KINDS = ("person", "scene")


def cap_clean_name(s: str) -> str:
    """只留安全字符：会话名与文件名都不许带路径分隔符。"""
    s = str(s or "").strip().replace("\\", "/").split("/")[-1]
    s = re.sub(r"[^\w.\-\u4e00-\u9fff ]+", "_", s)
    return s[:120]


def cap_kind_of(name: str) -> str:
    f = CAPTURE / name / "kind.txt"
    try:
        k = f.read_text(encoding="utf-8").strip()
    except OSError:
        return "person"
    return k if k in CAP_KINDS else "person"


def _cap_has(root: Path, *rel: str) -> bool:
    """任一候选路径存在（文件非空 / 目录非空）就算有。"""
    for r in rel:
        p = root / r
        try:
            if p.is_file() and p.stat().st_size > 0:
                return True
            if p.is_dir() and any(p.iterdir()):
                return True
        except OSError:
            pass
    return False


def _cap_runs(name: str) -> list[Path]:
    """outputs/_runs 里名字含会话名的训练目录（场景训练走这条）。"""
    out = []
    base = ROOT / "outputs" / "_runs"
    if base.is_dir() and name:
        for d in base.iterdir():
            if d.is_dir() and name.lower() in d.name.lower():
                out.append(d)
    return out


def cap_ns_kind(name: str) -> str:
    """老数据集没有 kind.txt：360_* 是场景，其余当人物。"""
    return "scene" if name.startswith("360_") else "person"


def cap_sessions() -> dict:
    """采集会话 + data/ns 里已有的数据集。两处同名的以 data/capture 为准（那份是原始素材）。"""
    out = []
    if CAPTURE.is_dir():
        for d in sorted(CAPTURE.iterdir(), key=lambda x: x.stat().st_mtime if x.exists() else 0,
                        reverse=True):
            raw = d / "raw"
            if not d.is_dir() or not raw.is_dir():
                continue
            imgs = vids = 0
            total = 0
            for f in raw.iterdir():
                if not f.is_file():
                    continue
                total += f.stat().st_size
                if f.suffix.lower() in VIDEO_EXT:
                    vids += 1
                else:
                    imgs += 1
            if imgs or vids:
                out.append({"name": d.name, "kind": cap_kind_of(d.name),
                            "images": imgs, "videos": vids, "bytes": total, "src": "capture"})

    # data/ns 里已经跑过一截的数据集也列出来，否则运行页对老数据永远是空的
    seen = set(x["name"] for x in out)
    ns_root = ROOT / "data" / "ns"
    if ns_root.is_dir():
        for d in ns_root.iterdir():
            if not d.is_dir() or d.name.startswith(".") or d.name in seen:
                continue
            imgs_dir = d / "images"
            if not imgs_dir.is_dir():
                continue
            n = _cap_count(imgs_dir)
            if not n:
                continue
            total = 0
            for f in imgs_dir.iterdir():
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
            out.append({"name": d.name, "kind": cap_ns_kind(d.name),
                        "images": n, "videos": 0, "bytes": total, "src": "ns"})
    return {"sessions": out}


def _cap_count(d: Path, exts: tuple = (".jpg", ".jpeg", ".png", ".webp")) -> int:
    """目录里某种后缀的文件数（不递归，够用且快）。"""
    if not d.is_dir():
        return 0
    try:
        return sum(1 for f in d.iterdir() if f.is_file() and f.suffix.lower() in exts)
    except OSError:
        return 0


def _cap_registered(*files: Path) -> int:
    """transforms.json 里的已注册相机数；COLMAP 的 sparse 目录按图片数估不了，返回 0。"""
    for f in files:
        try:
            if f.is_file():
                data = json.loads(f.read_text(encoding="utf-8"))
                return len(data.get("frames") or [])
        except Exception:
            continue
    return 0


def _cap_train_pct(runs: list[Path]) -> tuple[float | None, str]:
    """训练进度：优先 outputs/_runs/<会话>/status.json 的 percent / step，取不到就返回 None。"""
    for d in runs:
        for fn in ("status.json", "progress.json"):
            f = d / fn
            try:
                if not f.is_file():
                    continue
                st = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            pct = st.get("percent")
            if pct is None and st.get("total"):
                try:
                    pct = 100.0 * float(st.get("step") or 0) / float(st["total"])
                except Exception:
                    pct = None
            if pct is not None:
                try:
                    p = max(0.0, min(1.0, float(pct) / 100.0))
                except Exception:
                    continue
                step, total = st.get("step"), st.get("total")
                detail = f"{step}/{total} 步" if total else ""
                return p, detail
    return None, ""


def cap_state(name: str = "") -> dict:
    """素材清单 + 流程各步的真实状态与完成度。人物与场景两套步骤。

    每步给 pct（0..1），能用文件数算的就算：抽帧按帧数/素材数、人脸检测按掩膜数/帧数、
    重建按已注册相机数/帧数、训练读 status.json 的 percent；算不出来的只有 0 或 1。
    """
    sessions = cap_sessions()["sessions"]
    if not name:
        name = sessions[0]["name"] if sessions else ""
    name = cap_clean_name(name)
    if not name:
        return {"name": "", "kind": "person", "files": [], "stages": {}, "pct": 0.0}

    root = CAPTURE / name
    # 没有 kind.txt 的老数据集按 360_ 前缀判断
    kind = cap_kind_of(name) if (root / "kind.txt").is_file() else cap_ns_kind(name)
    raw = root / "raw"
    files = []
    if raw.is_dir():
        for f in sorted(raw.iterdir()):
            if f.is_file():
                files.append({"name": f.name,
                              "kind": "video" if f.suffix.lower() in VIDEO_EXT else "image",
                              "bytes": f.stat().st_size})

    ns = ROOT / "data" / "ns" / name
    anny = ROOT / "data" / "anny" / name
    runs = _cap_runs(name)
    stages = {}

    # ---- 判定口径统一：每步只认一组固定产物，capture/ns/anny 三处任一命中即算完成
    p_frames = (ns / "images", root / "frames")
    p_masks = (ns / "masks", root / "masks")
    p_sfm = (ns / "transforms.json", root / "transforms.json")
    p_dense = (ns / "dense", root / "dense")
    p_fused = (ns / "dense" / "fused.ply", root / "dense" / "fused.ply")
    p_clean = (anny / "scan-head.glb", root / "head.glb")
    p_paint = (anny / "face-atlas.png", anny / "face-atlas-mv.png", root / "head.colors.npy",
               root / "face-atlas.png")
    p_fit = (anny / "rig.npz", anny / "fit.json", root / "head-fit.json")
    p_texglb = tuple(sorted(anny.glob("*_fit_tex.glb"))) if anny.is_dir() else ()

    def any_of(paths) -> bool:
        return any((x.is_file() and x.stat().st_size > 0) or (x.is_dir() and any(x.iterdir()))
                   for x in paths if x.exists())

    n_raw_img = sum(1 for f in files if f["kind"] == "image")
    n_raw_vid = len(files) - n_raw_img
    n_frames = _cap_count(root / "frames") or _cap_count(ns / "images")
    n_masks = _cap_count(root / "masks") or _cap_count(ns / "masks")
    n_reg = _cap_registered(root / "transforms.json", ns / "transforms.json")
    train_p, train_detail = _cap_train_pct(runs)

    def mark(key: str, done: bool, ready: bool, pct: float | None = None,
             detail: str = "") -> None:
        if pct is None:
            pct = 1.0 if done else 0.0
        pct = round(max(0.0, min(1.0, float(pct))), 4)
        # 已完成的一步就是 100%：帧数/掩膜数按素材数算出来的比例只是过程量，
        # 不然会看到「已生成 10%」这种自相矛盾的组合
        if done and pct < 1.0:
            pct = 1.0
        # 产物在长出来但还没齐（比如训练到 42%）就是「运行中」，别还挂着「待输入」
        if done:
            state = "done"
        elif 0.0 < pct < 1.0:
            state = "running"
        else:
            state = "ready" if ready else "todo"
        stages[key] = {"state": state, "pct": pct, "detail": detail}

    # data/ns 里的老数据集素材在 ns/images，没有 raw/ 也算收过素材
    has_raw = bool(files) or n_frames > 0
    mark("intake", has_raw, False, 1.0 if has_raw else 0.0,
         (f"{n_raw_img} 图 / {n_raw_vid} 视频" if files else (f"{n_frames} 帧（data/ns）" if n_frames else "")))

    done_frames = any_of(p_frames)
    frame_target = n_raw_img or 0
    frames_pct = None
    if done_frames:
        frames_pct = min(1.0, n_frames / frame_target) if frame_target else 1.0
    # 帧数比素材多时（从视频抽出来的）只报帧数，别写成「120/3 帧」那种看不懂的比例
    frame_detail = ""
    if n_frames:
        frame_detail = (f"{n_frames}/{frame_target} 帧" if frame_target and n_frames <= frame_target
                        else f"{n_frames} 帧")
    mark("frames", done_frames, has_raw, frames_pct, frame_detail)

    done_sfm = any_of(p_sfm)
    sfm_pct = None
    if done_sfm:
        sfm_pct = min(1.0, n_reg / n_frames) if (n_reg and n_frames) else 1.0
    mark("sfm", done_sfm, done_frames or has_raw, sfm_pct,
         (f"{n_reg}/{n_frames} 相机" if (n_reg and n_frames) else ""))

    if kind == "scene":
        # 没有 OpenMVS 的时候，COLMAP 稀疏点云（sparse_pc.ply）就是训练用的初始点，也算这一步完成
        done_dense = any_of(p_dense) or any_of((ns / "dense" / "points3d.ply", root / "dense" / "points3d.ply",
                                                ns / "sparse_pc.ply", root / "sparse_pc.ply"))
        mark("dense", done_dense, done_sfm)
        # 只认 runs 下真的有点云的目录；以前写 _cap_has(d, ".", "point_cloud")，d/"." 恒为非空目录，会把刚建目录当成训完了
        done_train = any((d / "point_cloud").is_dir() and any((d / "point_cloud").iterdir())
                         for d in runs) or _cap_has(ns, "point_cloud")
        mark("train", done_train, done_dense, (1.0 if done_train else (train_p or 0.0)), train_detail)
        # 预览认「真的有可分片加载的高斯」（preview/splat/step_*），光有 preview 目录不算
        view = ""
        for d in sorted(runs, key=lambda p: p.stat().st_mtime):
            if any((d / "preview" / "splat").glob("step_*")):
                view = d.name
        done_preview = bool(view)
        mark("preview", done_preview, done_train, None, view)
    else:
        done_detect = any_of(p_masks)
        detect_pct = None
        if done_detect:
            detect_pct = min(1.0, n_masks / n_frames) if (n_masks and n_frames) else 1.0
        mark("detect", done_detect, done_frames or has_raw, detect_pct,
             (f"{n_masks}/{n_frames} 帧" if (n_masks and n_frames) else ""))
        # 稠密重建=head-build.py 出的封闭网格（head.glb）；网格清理=head-fit.py 对齐后
        # 的 scan-head.glb。两步都能在运行页单独点「跑」，产物也认 person-build 顺手做的
        done_dense = (any_of(p_fused) or any_of((anny / "head.glb", root / "head.glb"))
                      or any_of((anny / "scan-head.glb",)))
        mark("dense", done_dense, done_sfm)
        done_clean = any_of(p_clean) or any_of((anny / "head-anat.glb",))
        mark("clean", done_clean, done_dense)
        # 上色有两条路：烘焙出顶点色，或者贴图图集/贴图版 GLB
        # 上色与绑骨都在 person-build 一步里，所以只要位姿齐了就能跑；
        done_paint = any_of(p_paint) or bool(p_texglb)
        mark("paint", done_paint, done_sfm)
        done_fit = any_of(p_fit)
        mark("fit", done_fit, done_sfm)

    overall = sum(v["pct"] for v in stages.values()) / max(1, len(stages))
    out = {"name": name, "kind": kind, "files": files, "stages": stages,
           "pct": round(overall, 4), "run": cap_run_proc(name)}
    if kind == "scene":
        out["view"] = view
    return out


def cap_log(name: str = "") -> dict:
    """运行页的命令行输出：取这个会话最新改动的一个日志文件，返回尾部若干行。"""
    name = cap_clean_name(name)
    if not name:
        return {"text": "", "source": "", "size": 0, "mtime": 0}
    root = CAPTURE / name
    ns = ROOT / "data" / "ns" / name
    cands: list[Path] = []
    for base in (root, ns):
        if not base.is_dir():
            continue
        for fn in ("run.log", "build.log", "train.log"):
            f = base / fn
            if f.is_file():
                cands.append(f)
        logs = base / "logs"
        if logs.is_dir():
            cands.extend(x for x in logs.iterdir() if x.is_file() and x.suffix == ".log")
    for d in _cap_runs(name):
        for fn in ("train.log", "run.log"):
            f = d / fn
            if f.is_file():
                cands.append(f)
    if not cands:
        return {"text": "", "source": "", "size": 0, "mtime": 0}
    best = max(cands, key=lambda x: x.stat().st_mtime)
    try:
        st = best.stat()
        with best.open("r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-240:]
        rel = str(best.relative_to(ROOT)).replace("\\", "/")
        return {"text": "".join(lines), "source": rel, "size": st.st_size,
                "mtime": int(st.st_mtime)}
    except OSError as e:
        return {"text": "", "source": "", "size": 0, "mtime": 0, "error": str(e)}


# ---- 采集页的「跑」：一次起一个 cap-run.py 子进程，输出直接追加到 run.log
CAP_RUNNING: dict[str, dict] = {}
CAP_RUN_LOCK = threading.Lock()


def cap_run_proc(name: str) -> dict:
    """读内存注册表：进程还活着返回 {step,pid,started}，结束了就把状态收掉。"""
    with CAP_RUN_LOCK:
        cur = CAP_RUNNING.get(name)
        if not cur:
            return {}
        p = cur.get("proc")
        if p is not None and p.poll() is None:
            return {"step": cur["step"], "pid": p.pid, "started": cur["started"]}
        code = p.returncode if p is not None else None
        CAP_RUNNING.pop(name, None)
        return {"step": cur["step"], "pid": 0, "started": cur["started"],
                "finished": True, "code": code}


def cap_run_start(name: str, step: str = "auto") -> dict:
    """起一步。并发时只允许一个会话在跑，同一个会话不许叠跑。"""
    name = cap_clean_name(name)
    if not name:
        return {"error": "先选会话"}
    if not (CAPTURE / name).is_dir() and not (ROOT / "data" / "ns" / name).is_dir():
        return {"error": f"没有会话 {name}"}
    if cap_run_proc(name):
        return {"error": "这一步还在跑，等它结束"}
    with CAP_RUN_LOCK:
        busy = [k for k, v in CAP_RUNNING.items()
                if v.get("proc") is not None and v["proc"].poll() is None]
    if busy:
        return {"error": f"{busy[0]} 正在跑，等它结束再起新的（同时只跑一个，免得抢 GPU）"}
    step = (step or "auto").strip()
    log = CAPTURE / name / "run.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(PY), str(ROOT / "scripts" / "cap-run.py"), "--name", name, "--step", step]
    with log.open("a", encoding="utf-8") as lf:
        lf.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  {step}  =====\n")
        lf.flush()
        # 子进程的中文输出统一走 utf-8：Windows 默认 GBK，写进 utf-8 的 run.log 会变成乱码
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        p = subprocess.Popen([str(c) for c in cmd], cwd=str(ROOT), stdout=lf,
                             stderr=subprocess.STDOUT, bufsize=1, env=env)
    with CAP_RUN_LOCK:
        CAP_RUNNING[name] = {"proc": p, "step": step, "started": int(time.time())}
    return {"ok": True, "name": name, "step": step, "pid": p.pid,
            "log": str(log.relative_to(ROOT)).replace("\\", "/")}


def char_datasets() -> dict:
    """新建页：data/ns 下每个目录做到哪一步、data/anny 下已建成的人。"""
    ns = ROOT / "data" / "ns"
    reg = {}
    regp = ROOT / "data" / "anny" / "people.json"
    if regp.is_file():
        try:
            reg = json.loads(regp.read_text(encoding="utf-8"))
        except Exception:
            reg = {}
    rows = []
    if ns.is_dir():
        for d in sorted((p for p in ns.iterdir() if p.is_dir()), key=lambda p: p.name):
            imgs = d / "images"
            n_img = len([p for p in imgs.glob("*")]) if imgs.is_dir() else 0
            out = ROOT / "data" / "anny" / d.name
            glbs = sorted(p.name for p in out.glob("*.glb")) if out.is_dir() else []
            rows.append({
                "name": d.name,
                "images": n_img,
                "transforms": (d / "transforms.json").is_file(),
                "masks": (d / "masks" / "index.json").is_file(),
                "keypoints": (d / "keypoints.json").is_file(),
                "joints3d": (d / "joints3d.json").is_file(),
                "built": reg.get(d.name),
                "glbs": glbs,
                # 只有 people.json 里登记过的人才真有骨架和动作片（person-build 第 5 步之后）。
                # head1 这种只重建了扫描头的数据集也会有一堆 *.glb，点「打开」会去要
                # dance_hiphop_fit_tex.glb 然后 404，所以前端要靠这个字段判断能不能进播放页。
                "person": bool(reg.get(d.name)),
            })
    # 人物数据集排在前面：data/ns 里还躺着 360_* 这类场景数据集，它们也有人像图数量但没人，
    # 点「生成」会白跑一遍分割。已经有 mask/关节/3D 或建过的人先出。
    def rank(r):
        hit = 1 if (r["masks"] or r["keypoints"] or r["joints3d"] or r["built"] or r["glbs"]) else 0
        return (-hit, r["name"])
    rows.sort(key=rank)
    return {"ok": True, "datasets": rows, "people": reg}


def char_build_start(name: str) -> dict:
    """跑 person-build.py：一条命令出全套 GLB。同一个人同时只允许一条。"""
    name = (name or "").strip()
    if not SAFE_NAME.match(name) or ".." in name:
        return {"ok": False, "error": "名字不合法"}
    if not (ROOT / "data" / "ns" / name / "images").is_dir():
        return {"ok": False, "error": "找不到 data/ns/" + name + "/images"}
    if not (ROOT / "data" / "ns" / name / "transforms.json").is_file():
        return {"ok": False, "error": "缺 transforms.json，三角化要 COLMAP 相机"}
    cur = CHAR_BUILD.get(name)
    if cur and cur["proc"].poll() is None:
        return {"ok": False, "error": "这个人的流水线还在跑"}
    log = ROOT / "data" / "anny" / ("build-" + name + ".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "w", encoding="utf-8")
    cmd = [sys.executable, str(ROOT / "scripts" / "person-build.py"), "--name", name]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT)
    CHAR_BUILD[name] = {"proc": proc, "log": log, "at": time.time(), "fh": fh}
    return {"ok": True, "name": name}


def char_build_state(name: str) -> dict:
    name = (name or "").strip()
    if not SAFE_NAME.match(name) or ".." in name:
        return {"ok": False, "error": "名字不合法"}
    cur = CHAR_BUILD.get(name)
    running = bool(cur and cur["proc"].poll() is None)
    code = None
    if cur and cur["proc"].poll() is not None:
        code = cur["proc"].returncode
    log = ROOT / "data" / "anny" / ("build-" + name + ".log")
    text = ""
    if log.is_file():
        try:
            text = log.read_text(encoding="utf-8", errors="replace")[-8000:]
        except Exception:
            text = ""
    out = ROOT / "data" / "anny" / name
    glbs = []
    if out.is_dir():
        for p in sorted(out.glob("*.glb")):
            glbs.append({"name": p.name, "bytes": p.stat().st_size,
                         "url": "/anny/" + name + "/" + p.name})
    return {"ok": True, "running": running, "exit": code, "log": text, "glbs": glbs}

CHAR_CACHE = {"at": 0.0, "data": None}


def char_info() -> dict:
    """人物模块的面板数据：Anny 静止骨架的统计 + 磁盘上已经重定向好的 GLB。

    时长不写死在页面里：GLB 的 JSON chunk 里每个动画采样器的 input accessor 有 max，
    直接读出来，重跑 mixamo-retarget.py 之后这里自动跟着变。
    """
    now = time.time()
    if CHAR_CACHE["data"] and now - CHAR_CACHE["at"] < 5.0:
        return CHAR_CACHE["data"]
    out = {"rig": None, "bones": [], "clips": [], "fit": None}
    rig = ROOT / "data" / "anny" / "rig-rest.npz"
    if rig.is_file():
        try:
            import numpy as np
            d = np.load(rig, allow_pickle=True)
            v = d["vertices"]
            w = d["bone_weights"]
            lo, hi = v.min(axis=0), v.max(axis=0)
            out["rig"] = {
                "bones": int(len(d["labels"])),
                "verts": int(v.shape[0]),
                "faces": int(d["faces"].shape[0]),
                "influences": int(w.shape[1]),
                "size": [round(float(x), 3) for x in (hi - lo)],
                "bytes": rig.stat().st_size,
            }
            out["bones"] = [str(x) for x in d["labels"].tolist()]
        except Exception as exc:
            out["rig_error"] = str(exc)
    # 量测版体型：anny-fit.py 写出的 phenotype 解，配 anny-fit.glb 与 *_fit.glb
    fit_json = ROOT / "data" / "anny" / "fit-person2.json"
    fit_glb = ROOT / "data" / "anny" / "anny-fit.glb"
    if fit_json.is_file():
        try:
            fit = json.loads(fit_json.read_text(encoding="utf-8"))
            out["fit"] = {
                "file": fit_json.name,
                "phenotypes": fit.get("phenotypes") or {},
                "pinned": fit.get("pinned") or {},
                "rel_rms": fit.get("rel_rms"),
                "height_model_m": fit.get("height_model_m"),
                "height_target_m": fit.get("height_target_m"),
                "segments_model_m": fit.get("segments_model_m") or {},
                "segments_target_m": fit.get("segments_target_m") or {},
                "glb": fit_glb.name if fit_glb.is_file() else None,
                "glb_bytes": fit_glb.stat().st_size if fit_glb.is_file() else None,
            }
        except Exception as exc:
            out["fit_error"] = str(exc)
    out["eval"] = char_eval()
    for key, label in (("dance_hiphop", "舞蹈"), ("walk", "走路"), ("idle_fight", "待机")):
        glb = ROOT / "data" / "anny" / (key + ".glb")
        if not glb.is_file():
            continue
        st = glb.stat()
        item = {"key": key, "label": label, "glb": glb.name, "bytes": st.st_size,
                "mtime": int(st.st_mtime), "duration": None, "keys": 0, "channels": 0}
        try:
            raw = glb.read_bytes()[: 1 << 20]
            jlen = struct.unpack("<I", raw[12:16])[0]
            meta = json.loads(raw[20:20 + jlen])
            anim = (meta.get("animations") or [{}])[0]
            spans = set()
            for smp in anim.get("samplers") or []:
                acc = meta["accessors"][smp["input"]]
                if acc.get("max"):
                    spans.add((round(float(acc["max"][0]), 3), int(acc.get("count") or 0)))
            if spans:
                item["duration"], item["keys"] = max(spans)
            item["channels"] = len(anim.get("channels") or [])
        except Exception as exc:
            item["error"] = str(exc)
        fbx = ROOT / "data" / "mixamo" / (key + "_noskin.fbx")
        if fbx.is_file():
            item["fbx"] = fbx.name
            item["fbx_bytes"] = fbx.stat().st_size
        out["clips"].append(item)
    CHAR_CACHE.update(at=now, data=out)
    return out


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ns-gui/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音
        pass

    # ---- helpers
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path, cache: str = "no-store"):
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() in (".ttf", ".otf", ".woff2"):
            ctype = {".ttf": "font/ttf", ".otf": "font/otf", ".woff2": "font/woff2"}[path.suffix.lower()]
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def cap_upload(self, u) -> dict:
        """原始字节落到 data/capture/<会话>/raw/<文件名>；请求体就是文件本身。"""
        q = parse_qs(u.query)
        name = cap_clean_name((q.get("name") or [""])[0])
        fname = cap_clean_name((q.get("file") or [""])[0])
        if not name or not fname:
            return {"error": "会话名与文件名都必填"}
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {"error": "空文件"}
        raw = self.rfile.read(n)
        d = CAPTURE / name / "raw"
        d.mkdir(parents=True, exist_ok=True)
        (d / fname).write_bytes(raw)
        # 会话类型只在第一次（或显式带 kind 时）定下来，后面上传沿用
        kind = ((q.get("kind") or [""])[0] or "").strip()
        kf = CAPTURE / name / "kind.txt"
        if kind in CAP_KINDS:
            kf.write_text(kind, encoding="utf-8")
        elif not kf.exists():
            kf.write_text("person", encoding="utf-8")
        return {"ok": True, "name": name, "file": fname, "bytes": len(raw)}

    def body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    # ---- 评测数据（只读 results/，不需要 GPU）
    def eval_payload(self) -> dict:
        def load(name):
            p = RESULTS / name
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None

        def clean(o):
            if isinstance(o, float):
                return o if o == o and abs(o) != float("inf") else None
            if isinstance(o, dict):
                return {k: clean(v) for k, v in o.items()}
            if isinstance(o, list):
                return [clean(v) for v in o]
            return o

        def summary(d, key):
            return clean((d or {}).get(key))

        def names(sub):
            p = RENDERS / sub
            try:
                return sorted(x.name for x in p.iterdir() if x.suffix == ".png")
            except Exception:
                return []

        cross = load("cross_30k_grid120.json")
        spectral = load("spectral_30k.json")
        geo = load("geometry_30k_grid120.json")
        pc = load("pointcloud_30k.json")

        out = {"images": {"grid": names("grid120_30k"), "geometry": names("geometry_30k")}}

        if cross:
            out["cross"] = {
                "summary": clean(cross.get("summary")),
                "seen": clean(cross.get("summary_seen")),
                "unseen": clean(cross.get("summary_unseen")),
                "views": [
                    {"az": v.get("azimuth"), "psnr": v.get("psnr"),
                     "ssim": v.get("ssim"), "seen": bool(v.get("seen"))}
                    for v in cross.get("views") or []
                ],
            }

        if spectral:
            out["spectral"] = {
                "band_freqs": spectral.get("band_freqs"),
                "summary": clean(spectral.get("summary")),
                "seen": clean(spectral.get("summary_seen")),
                "unseen": clean(spectral.get("summary_unseen")),
            }

        if geo:
            out["geometry"] = {
                "summary": clean(geo.get("summary")),
                "seen": clean(geo.get("summary_seen")),
                "unseen": clean(geo.get("summary_unseen")),
                "views": [
                    {"az": v.get("azimuth"), "abs_rel": v.get("abs_rel"),
                     "delta1": v.get("delta1"), "normal": v.get("normal_deg_s2"),
                     "seen": abs((v.get("azimuth") or 0.0) % 12.0) < 1e-6}
                    for v in geo.get("views") or []
                ],
            }

        if pc:
            out["pointcloud"] = {
                "gt_points": pc.get("gt_points"),
                "runs": clean(pc.get("runs")),
            }

        cmp = load("tech_compare.json")
        if cmp:
            out["compare"] = {
                "note": cmp.get("note"),
                "rows": clean(cmp.get("rows") or []),
            }

        # 本次 run 自己的点云（来自 preview/live.jsonl 的最后一个检查点）。
        # 评测页签的「点云」不再读 results/pointcloud_scene（那是合成球场景的固定结果），
        # 否则训练花朵/花园时点云页签永远顶着那个球。
        rd = latest_run_dir()
        out["runcloud"] = None
        if rd:
            try:
                pts = live_eval_state(rd).get("points") or []
                last = None
                for rec in reversed(pts):
                    if rec.get("cloud") and rec["cloud"].get("pred"):
                        last = rec
                        break
                if last:
                    c = last["cloud"]
                    base = "/preview?run=" + quote(rd.name) + "&f="
                    spec = {
                        "run": rd.name,
                        "step": last.get("step"),
                        "center": c.get("center") or [0, 0, 0],
                        "radius": c.get("radius") or 4.0,
                        "maxErr": c.get("maxErr") or 4.0,
                        "pred": {"url": base + quote(c["pred"]["file"]),
                                 "bytes": c["pred"].get("bytes", 0),
                                 "count": c["pred"].get("count", 0)},
                        "gt": None,
                    }
                    if c.get("gt"):
                        spec["gt"] = {"url": base + quote(c["gt"]["file"]),
                                      "bytes": c["gt"].get("bytes", 0),
                                      "count": c["gt"].get("count", 0)}
                    out["runcloud"] = spec
            except Exception:
                out["runcloud"] = None

        # 真值点云的归属：前端据此决定要不要给「真值」「叠合」「误差」三个按钮

        st = read_status(rd) if rd else None
        run_data = norm_data((st or {}).get("data"))
        out["gt"] = {"dataset": GT_DATA, "run": rd.name if rd else "",
                     "run_data": run_data, "match": gt_matches(run_data)}
        # 旧 run 的 preview/live/gt.bin 可能还是合成球的残留：数据集不匹配就不给真值
        if out.get("runcloud") and not out["gt"]["match"]:
            out["runcloud"]["gt"] = None

        # 本次 run 自己的评测视图：ns-preview.py 每个 checkpoint 追加一行 live.jsonl，
        # 里面是「左真值、右预测」的并排图。实拍数据集没有 120 视角那套固定评测，
        # 评测页签用它，才不会一直顶着合成球的旧结果。
        out["own"] = None
        if rd:
            try:
                recs = [r for r in (live_eval_state(rd).get("points") or []) if r.get("view")]
                recs.sort(key=lambda r: r.get("step") or 0)
                if recs:
                    base = "/preview?run=" + quote(rd.name) + "&f="
                    views = []
                    for rec in recs[-24:]:
                        item = {"step": rec.get("step"), "psnr": rec.get("psnr"),
                                "bl_psnr": rec.get("bl_psnr"), "abs_rel": rec.get("abs_rel"),
                                "view": base + quote(rec["view"])}
                        if rec.get("geo"):
                            item["geo"] = base + quote(rec["geo"])
                        views.append(item)
                    ost = read_status(rd) or {}
                    out["own"] = {"run": rd.name, "data": norm_data(ost.get("data")),
                                  "state": ost.get("state"), "step": ost.get("step"),
                                  "total": ost.get("total"), "views": views}
            except Exception:
                out["own"] = None

        return out

    # ---- GET
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/":
            # 开始页：人物 / 场景两条路线的入口，每次回来都能重新选
            return self.send_file(GUI_DIR / "home.html")
        if u.path == "/home.js":
            return self.send_file(GUI_DIR / "home.js")
        if u.path in ("/ws", "/index.html"):
            # 工作台本体（js 里拼出来的路径都用 /index.html 的相对形式，别删这个别名）
            return self.send_file(GUI_DIR / "index.html")
        if u.path == "/style.css":
            return self.send_file(GUI_DIR / "style.css")
        if u.path == "/app.js":
            return self.send_file(GUI_DIR / "app.js")
        if u.path == "/pointcloud.js":
            return self.send_file(GUI_DIR / "pointcloud.js")
        if u.path == "/splat":
            return self.send_file(GUI_DIR / "splat.html")
        if u.path == "/splat.js":
            return self.send_file(GUI_DIR / "splat.js")
        if u.path == "/ff":
            return self.send_file(GUI_DIR / "ff.html")
        if u.path == "/pick":
            return self.send_file(GUI_DIR / "pick.html")
        if u.path == "/pc":
            # 单图生成结果的稀疏点云（sparse_pc.ply 转成的 20 字节/点 bin）
            return self.send_file(GUI_DIR / "pc.html")
        if u.path == "/source.js":
            # 单图与少图两个面板共用这一份（/ff、/pick 薄壳页与工作台「新建」页都引它）
            return self.send_file(GUI_DIR / "source.js")
        if u.path == "/dock.js":
            # 停靠栏：导航 / 数据来源 / 评测分组共用一块玻璃底与同一颗会走的胶囊
            return self.send_file(GUI_DIR / "dock.js")
        if u.path == "/glass.js":
            # 液态玻璃交互层：卡片光标光斑、边框提亮，小卡 2° 内倾斜
            return self.send_file(GUI_DIR / "glass.js")
        if u.path == "/panes.js":
            # 工作台四个分区（运行/漫游/评测/新建）的切换与 hash 路由
            return self.send_file(GUI_DIR / "panes.js")
        if u.path == "/splat-view.js":
            return self.send_file(GUI_DIR / "splat-view.js")
        if u.path == "/char":
            # 人物动作预览页（Anny 骨架 + Mixamo 重定向后的 GLB）
            return self.send_file(GUI_DIR / "char.html")
        if u.path == "/char.js":
            return self.send_file(GUI_DIR / "char.js")
        if u.path == "/char-info.js":
            # 人物模块的骨架 / 重定向两个页签由它填数（动作页签归 char.js）
            return self.send_file(GUI_DIR / "char-info.js")
        if u.path == "/cap":
            # 采集页：把手机拍的图/视频收进来，按「真实产物」点亮流程步骤
            return self.send_file(GUI_DIR / "cap.html")
        if u.path == "/cap.js":
            return self.send_file(GUI_DIR / "cap.js")
        if u.path.startswith("/fonts/"):
            name = unquote(u.path[len("/fonts/"):]).replace("\\", "/")
            base = (GUI_DIR / "fonts").resolve()
            if not SAFE_NAME.match(name) or ".." in name:
                return self.send_error(400)
            f = (base / name).resolve()
            try:
                f.relative_to(base)
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="public, max-age=86400")

        if u.path.startswith("/vendor/three/"):
            rel = unquote(u.path[len("/vendor/three/"):]).replace("\\", "/")
            base = (GUI_DIR / "vendor" / "three").resolve()
            f = (base / rel).resolve()
            try:
                f.relative_to(base)
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="public, max-age=86400")
        if u.path.startswith("/anny/"):
            name = unquote(u.path[len("/anny/"):]).replace("\\", "/")
            base = (ROOT / "data" / "anny").resolve()
            # 新建页把人放在 data/anny/<名字>/ 下，所以要允许多一层子目录；
            # 逐段校验，别让 ../ 混进来。
            if ".." in name or not all(SAFE_NAME.match(seg) for seg in name.split("/") if seg):
                return self.send_error(400)
            f = (base / name).resolve()
            try:
                f.relative_to(base)
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="public, max-age=300")
        if u.path.startswith("/iou/"):
            # person-iou.py --overlay 留下的轮廓叠图（data/anny/iou/*.png）
            name = unquote(u.path[len("/iou/"):]).replace("\\", "/")
            base = (ROOT / "data" / "anny" / "iou").resolve()
            if not SAFE_NAME.match(name) or ".." in name:
                return self.send_error(400)
            f = (base / name).resolve()
            try:
                f.relative_to(base)
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="public, max-age=300")
        if u.path == "/api/splat":
            run = (q.get("run") or [""])[0]
            if not SAFE_NAME.match(run):
                return self.send_json({"error": "run 参数不合法"})
            try:
                meta = brush_splat(RUNS / run)
            except Exception as exc:
                return self.send_json({"error": str(exc)})
            if not meta:
                return self.send_json({"error": "这个 run 没有 export_*.ply（Brush 每 5000 步导出一次）"})
            return self.send_json(meta)
        if u.path == "/api/splat_steps":
            run = (q.get("run") or [""])[0]
            if not SAFE_NAME.match(run):
                return self.send_json({"error": "run 参数不合法"})
            try:
                steps = splat_steps(RUNS / run)
            except Exception as exc:
                return self.send_json({"error": str(exc)})
            return self.send_json({"run": run, "steps": steps})
        if u.path == "/api/ff_runs":
            return self.send_json({"runs": ff_runs(), "job": ff_job_state()})
        if u.path == "/api/ff_steps":
            name = (q.get("set") or [""])[0]
            if not SAFE_NAME.match(name):
                return self.send_json({"error": "set 参数不合法"})
            d = FF_DIR / name
            steps = []
            try:
                meta = json.loads((d / "splat" / "meta.json").read_text(encoding="utf-8"))
                steps.append({"step": 1, "file": "splat/splat.bin", "bytes": meta.get("bytes"),
                              "count": meta.get("count"), "center": meta.get("center"),
                              "radius": meta.get("radius"), "up": meta.get("up"),
                              "title": "单图生成"})
            except Exception:
                pass
            return self.send_json({"set": name, "steps": steps})
        if u.path == "/api/ff.bin":
            name = (q.get("set") or [""])[0]
            if not SAFE_NAME.match(name):
                return self.send_error(400)
            return self.send_file(FF_DIR / name / "splat" / "splat.bin", cache="no-store")
        if u.path == "/api/ff_pc":
            name = (q.get("set") or [""])[0]
            if not SAFE_NAME.match(name):
                return self.send_json({"error": "set 参数不合法"})
            info = ff_pc_bin(name)
            if not info:
                return self.send_json({"error": "这个场景没有稀疏点云（sparse_pc.ply）"})
            return self.send_json(info)
        if u.path == "/ff_pc.bin":
            name = (q.get("set") or [""])[0]
            if not SAFE_NAME.match(name):
                return self.send_error(400)
            if not ff_pc_bin(name):
                return self.send_error(404)
            return self.send_file(FF_DIR / name / "pc.bin", cache="no-store")
        if u.path == "/ff_image":
            name = (q.get("set") or [""])[0]
            fname = (q.get("f") or [""])[0].replace("\\", "/")
            if not SAFE_NAME.match(name) or ".." in fname:
                return self.send_error(400)
            return self.send_file(FF_DIR / name / fname, cache="public, max-age=3600")
        if u.path == "/api/splat.bin":
            run = (q.get("run") or [""])[0]
            if not SAFE_NAME.match(run):
                return self.send_error(400)
            return self.send_file(RUNS / run / "splat" / "splat.bin", cache="no-store")
        if u.path == "/api/dataset_frames":
            data = (q.get("data") or [""])[0]
            d = (ROOT / data).resolve()
            if not str(d).startswith(str((ROOT / "data").resolve())):
                return self.send_json({"error": "数据集必须在 data/ 下"})
            frames = ds_frames(data)
            return self.send_json({"data": data, "count": len(frames), "frames": frames})
        if u.path == "/ds_thumb":
            data = (q.get("data") or [""])[0]
            try:
                i = int((q.get("i") or ["-1"])[0])
            except ValueError:
                return self.send_error(400)
            d = (ROOT / data).resolve()
            if not str(d).startswith(str((ROOT / "data").resolve())):
                return self.send_error(403)
            f = ds_thumb(data, i)
            if f is None:
                return self.send_error(404)
            return self.send_file(f, cache="public, max-age=86400")
        if u.path == "/api/cap/state":
            return self.send_json(cap_state((q.get("name") or [""])[0]))
        if u.path == "/api/cap/sessions":
            return self.send_json(cap_sessions())
        if u.path == "/api/cap/log":
            return self.send_json(cap_log((q.get("name") or [""])[0]))
        if u.path == "/api/char/info":
            return self.send_json(char_info())
        if u.path == "/api/char/datasets":
            return self.send_json(char_datasets())
        if u.path == "/api/char/build":
            return self.send_json(char_build_state((q.get("name") or [""])[0]))
        if u.path == "/api/state":
            return self.send_json(self.state_payload())
        if u.path == "/api/log":
            return self.send_json(self.log_payload())
        if u.path == "/api/preview":
            rd = latest_run_dir()
            return self.send_json(preview_state(rd))
        if u.path == "/api/eval_live":
            return self.send_json(live_eval_state(latest_run_dir()))
        if u.path == "/api/eval":
            return self.send_json(self.eval_payload())
        if u.path == "/api/dp2":
            return self.send_json(dp2_state())
        if u.path == "/lab":
            # 实验室：没进主路径的两条技术，各自给一个真入口
            return self.send_file(GUI_DIR / "lab.html")
        if u.path == "/lab.js":
            return self.send_file(GUI_DIR / "lab.js")
        if u.path == "/lab/dp2":
            return self.send_file(GUI_DIR / "dp2.html")
        if u.path == "/dp2.js":
            return self.send_file(GUI_DIR / "dp2.js")
        if u.path == "/select.js":
            # 自绘下拉：/ws、/lab、/ff、/pick 共用一份，别各写一版
            return self.send_file(GUI_DIR / "select.js")
        if u.path == "/themes.css":
            # 15 套 Bloom 配色（生成物，源在 .tmp/gen-themes.mjs，别手改）
            return self.send_file(GUI_DIR / "themes.css")
        if u.path == "/silk.css":
            # 视觉十九版：丝绸背景底与主题面板的样式
            return self.send_file(GUI_DIR / "silk.css")
        if u.path == "/silk.js":
            # 动态丝绸背景（WebGL 片元着色器，零依赖、按屏率和可见性限流）
            return self.send_file(GUI_DIR / "silk.js")
        if u.path == "/theme.js":
            # 主题切换：读写 data-bloom / data-mode，注入右上角主题按钮与 15 色面板
            return self.send_file(GUI_DIR / "theme.js")
        if u.path == "/numflow.js":
            # 机械滚轮数字：自动接管 .num，逐位竖直滚动
            return self.send_file(GUI_DIR / "numflow.js")
        if u.path == "/api/lab":
            return self.send_json(lab_state())
        if u.path == "/api/dp2/infer/runs":
            return self.send_json({"runs": dp2_runs()})
        if u.path == "/align":
            # 阶段1「对齐」的结果页：人站在地板上的那几张硬对位图
            return self.send_file(GUI_DIR / "align.html")
        if u.path == "/align.js":
            return self.send_file(GUI_DIR / "align.js")
        if u.path == "/api/align":
            return self.send_json({"runs": align_runs()})
        if u.path == "/api/align/runs":
            return self.send_json({"runs": align_runs()})
        if u.path == "/api/align/options":
            return self.send_json(align_options())
        if u.path == "/api/align/log":
            return self.send_json(align_log((q.get("set") or [""])[0]))
        if u.path == "/lab/comp":
            # 阶段2「遮挡」：高斯场景 + 会动的人物，同一帧互相遮挡
            return self.send_file(GUI_DIR / "comp.html")
        if u.path == "/comp-view.js":
            return self.send_file(GUI_DIR / "comp-view.js")
        if u.path == "/comp.js":
            return self.send_file(GUI_DIR / "comp.js")
        if u.path == "/api/comp/options":
            return self.send_json(comp_options())
        if u.path == "/api/comp/scene":
            return self.send_json(comp_payload((q.get("set") or [""])[0],
                                               unquote((q.get("action") or [""])[0])))
        if u.path == "/api/compose/options":
            return self.send_json(compose_options())
        if u.path == "/api/compose/status":
            return self.send_json(compose_status((q.get("set") or [""])[0]))
        if u.path == "/comp/splat.bin":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            return self.send_file(d / "comp" / "splat.bin", cache="no-store")
        if u.path == "/comp/depth.bin":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            return self.send_file(d / "comp" / "depth.bin", cache="no-store")
        if u.path == "/comp/fused.bin":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            return self.send_file(d / "comp" / "fused" / "splat.bin", cache="no-store")
        if u.path == "/comp/geom.bin":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            return self.send_file(d / "geom" / "mesh.bin", cache="no-store")
        if u.path == "/comp/brush.bin":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            return self.send_file(d / "comp" / "brush" / "splat.bin", cache="no-store")
        if u.path == "/comp/photo":
            d = comp_run_dir((q.get("set") or [""])[0])
            if d is None:
                return self.send_error(404)
            try:
                comp = json.loads((d / "composite.json").read_text(encoding="utf-8"))
                img = (comp.get("camera") or {}).get("image") or ""
            except Exception:
                img = ""
            if not img:
                return self.send_error(404)
            try:
                f = Path(img).resolve()
                f.relative_to((ROOT / "data").resolve())
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="max-age=3600")
        if u.path == "/comp/person.glb":
            rel = unquote((q.get("p") or [""])[0]).replace("\\", "/")
            f = (ROOT / rel).resolve()
            try:
                f.relative_to((ROOT / "data").resolve())
            except Exception:
                return self.send_error(403)
            if not f.exists():
                return self.send_error(404)
            return self.send_file(f, cache="no-store")
        if u.path == "/api/viewer_status":
            return self.send_json(self.do_viewer_status())
        if u.path == "/api/viewers":
            return self.send_json({"busy": listening_ports(range(7007, 7027))})
        if u.path.startswith("/results/"):
            rel = unquote(u.path[len("/results/"):]).replace("\\", "/")
            if ".." in rel:
                return self.send_error(400)
            f = (RESULTS / rel).resolve()
            try:
                f.relative_to(RESULTS.resolve())
            except Exception:
                return self.send_error(403)
            return self.send_file(f, cache="no-store")
        if u.path == "/preview":
            run = (q.get("run") or [""])[0]
            name = (q.get("f") or [""])[0].replace("\\", "/")
            if not SAFE_NAME.match(run) or ".." in name:
                return self.send_error(400)
            f = RUNS / run / "preview" / name
            try:
                f.resolve().relative_to((RUNS / run / "preview").resolve())
            except Exception:
                return self.send_error(403)
            # 点云 bin 每步都会重写，不能给浏览器长缓存
            return self.send_file(f, cache="no-store" if name.endswith(".bin") else "public, max-age=86400")
        self.send_error(404)

    def state_payload(self) -> dict:
        rd = latest_run_dir()
        run = None
        if rd:
            st = read_status(rd) or {}
            run = {k: st.get(k) for k in (
                "state", "model", "experiment", "percent", "step", "total", "psnr",
                "psnr_history", "elapsed_s", "eta_s", "updated_at", "data")}
            run["run_dir"] = str(rd)
            run["alive"] = is_alive(st.get("pid"))
        job = None
        if JOB.get("proc") is not None:
            p = JOB["proc"]
            tail = JOB.get("tail", [])
            job = {"name": JOB.get("name", "任务"), "running": p.poll() is None,
                   "ok": p.poll() == 0, "tail": tail[-12:]}
        return {"run": run, "gpu": gpu_info(), "datasets": datasets(),
                "dataset_caps": dataset_caps_all(), "job": job}

    def log_payload(self) -> dict:
        rd = latest_run_dir()
        if not rd:
            return {"text": "", "size": 0, "mtime": 0, "run": ""}
        log = rd / "train.log"
        if not log.exists():
            return {"text": "", "size": 0, "mtime": 0, "run": rd.name}
        st = log.stat()
        try:
            with log.open("r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-220:]
        except Exception:
            lines = []
        return {"text": "".join(lines), "size": st.st_size,
                "mtime": int(st.st_mtime), "run": rd.name}

    # ---- POST
    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/cap/upload":
            # 请求体就是文件原始字节，必须先走这里：body_json() 会把 body 读空
            return self.send_json(self.cap_upload(u))
        body = self.body_json()
        if u.path == "/api/cap/run":
            return self.send_json(cap_run_start(str(body.get("name") or ""),
                                                str(body.get("step") or "auto")))
        if u.path == "/api/start":
            return self.send_json(self.do_start(body))
        if u.path == "/api/stop":
            return self.send_json(self.do_stop())
        if u.path == "/api/render_video":
            return self.send_json(self.do_video(body))
        if u.path == "/api/viewer":
            return self.send_json(self.do_viewer())
        if u.path == "/api/viewer_status":
            return self.send_json(self.do_viewer_status())
        if u.path == "/api/ff_refine":
            return self.send_json(self.ff_refine(body))
        if u.path == "/api/ff_start":
            return self.send_json(ff_start(str(body.get("name") or ""),
                                            str(body.get("data") or ""), body))
        if u.path == "/api/align/run":
            return self.send_json(align_start(body))
        if u.path == "/api/compose/run":
            return self.send_json(compose_start(body))
        if u.path == "/api/dp2/infer":
            return self.send_json(dp2_infer(str(body.get("name") or ""),
                                            str(body.get("data") or ""),
                                            str(body.get("model") or "S")))
        if u.path == "/api/pick_start":
            return self.send_json(self.pick_start(body))
        if u.path == "/api/viewer_stop":
            return self.send_json(self.do_viewer_stop())
        if u.path == "/api/char/build":
            return self.send_json(char_build_start(str(body.get("name") or "")))
        self.send_error(404)

    def pick_start(self, body: dict) -> dict:
        """按用户挑的帧造子集，然后走正常训练链路（do_start）。"""
        data = str(body.get("dataset") or "").replace("\\", "/")
        picks = body.get("picks") or []
        if not data:
            return {"error": "先选数据集"}
        d = (ROOT / data).resolve()
        if not str(d).startswith(str((ROOT / "data").resolve())):
            return {"error": "数据集必须在 data/ 下"}
        if not isinstance(picks, list) or not picks:
            return {"error": "至少挑一张图"}
        try:
            iters = int(body.get("iters") or 3000)
        except Exception:
            return {"error": "迭代数不合法"}
        # 子集目录名带上图数，同名的加序号，免得覆盖上一次的产物
        base = Path(data).name + "_pick%02d" % len(picks)
        name, n = base, 1
        while (ROOT / "data" / "subsets" / name).exists():
            n += 1
            name = "%s-%d" % (base, n)
        sub, err = pick_subset(data, picks, name)
        if err:
            return {"error": err}
        # 预览步长与分辨率都由前端传；没传就还按原来的「迭代的三分之一」走
        try:
            prev = int(body.get("preview_every") or 0)
        except Exception:
            prev = 0
        if prev <= 0:
            prev = max(200, int(round(iters / 3.0)))
        try:
            res_scale = float(body.get("res_scale") or 1.0)
        except Exception:
            res_scale = 1.0
        res = self.do_start({
            "dataset": sub, "model": "splatfacto", "iters": iters,
            "exp": "splatfacto-" + name, "all_frames": len(picks) <= 3,
            "preview_every": prev, "res_scale": res_scale, "live": True,
        })
        if res.get("error"):
            return res
        res.update({"subset": sub, "picks": sorted({int(x) for x in picks}), "iters": iters})
        return res
    def ff_refine(self, body: dict) -> dict:
        """把某一版单图前馈结果转成可训练的小数据集，再用它微调 splatfacto。

        前馈只给一个物体、没有多视角图；ff-views.py 用 gsplat 从前馈高斯重建一圈
        环绕视角（白底），并把同一批高斯点写成 sparse_pc.ply 当初始点，于是
        「前馈点云当初始点 + 少图微调」这条链对单图也成立了。
        """
        raw = str(body.get("set") or "").strip()
        if not raw or not SAFE_NAME.match(raw):
            return {"error": "先挑一版生成结果"}
        d = (FF_DIR / raw).resolve()
        if not (d / "splat" / "meta.json").is_file():
            return {"error": "这一版还没有 splat.bin，等前馈跑完"}
        try:
            iters = int(body.get("iters") or 1500)
        except Exception:
            return {"error": "迭代数不合法"}
        try:
            views = max(8, min(64, int(body.get("views") or 24)))
        except Exception:
            views = 24
        out = ROOT / "data" / "ff" / raw
        cmd = [PY, ROOT / "scripts" / "ff-views.py", "--set", raw,
               "--out", str(out), "--views", str(views), "--size", "256"]
        try:
            proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                                  errors="replace", timeout=600, env=tool_env())
        except Exception as exc:
            return {"error": "转数据集失败：%s" % exc}
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            return {"error": "转数据集失败：" + " / ".join(tail)}
        res = self.do_start({
            "dataset": "data/ff/" + raw, "model": "splatfacto", "iters": iters,
            "exp": "splatfacto-ff-" + raw, "all_frames": True,
            "preview_every": max(150, int(round(iters / 3.0))), "live": True,
        })
        if res.get("error"):
            return res
        res.update({"set": raw, "dataset": "data/ff/" + raw, "iters": iters})
        return res

    def do_start(self, body: dict) -> dict:
        global LIVE_ENABLED
        global_start = LIVE_ENABLED
        LIVE_ENABLED = bool(body.get("live", True))
        try:
            data = body.get("dataset") or ""
            model = body.get("model") or "splatfacto"
            ddir = (ROOT / data).resolve()
            if ROOT.resolve() / "data" not in ddir.parents and ddir != (ROOT / "data").resolve():
                return {"error": "数据集必须在 data/ 下：" + data}
            if not ((ddir / "transforms.json").exists() or (ddir / "transforms_train.json").exists()):
                return {"error": "数据集不存在：" + data}
            caps = dataset_caps(data)
            if model == "brush" and not caps["brush"]:
                return {"error": "Brush 跑不了这个数据集：它需要 COLMAP 初始化点云（"
                                 "sparse_pc.ply 或 colmap/sparse 下的 images.bin），当前目录只有位姿文件。"}
            if model == "mininerf" and not caps["mininerf"]:
                return {"error": "mininerf 只认 transforms.json + images/，当前目录是 Blender 的 "
                                 "transforms_train.json 拆分，改用 splatfacto。"}
            iters = int(body.get("iters") or 30000)
            res = float(body.get("res_scale") or 1.0)
            exp = body.get("exp") or (model + "-" + Path(data).name)

            # Brush / mininerf 不是 nerfstudio，走各自的包装启动器：
            # 它们自己写同构的 status.json，所以 /api/state、/api/log 不用改。
            if model in ("brush", "mininerf"):
                if model == "brush":
                    cmd = [PY, ROOT / "scripts" / "brush-run.py",
                           "--data", data, "--iters", str(iters),
                           "--experiment-name", exp]
                    # 最大分辨率：GUI 传的是「最大分辨率 × 分辨率缩放」后的最终像素宽；
                    # 不传（0）走老口径 640 × res。
                    mr = int(body.get("max_resolution") or 0)
                    if mr:
                        if mr < 128 or mr > 4096:
                            return {"error": "最大分辨率要在 128–4096 之间"}
                        cmd += ["--max-resolution", str(mr)]
                    else:
                        cmd += ["--max-resolution", str(int(640 * res))]
                    # 高斯上限：只有 Brush 有 --max-splats；不填（0）= 用启动器默认 1500000。
                    ms = int(body.get("max_splats") or 0)
                    if ms:
                        if ms < 10000 or ms > 4000000:
                            return {"error": "高斯上限要在 10000–4000000 之间（8 GB 显存建议 ≤ 1500000）"}
                        cmd += ["--max-splats", str(ms)]
                    # 致密化停止步：0 = 启动器自动取总步数的一半。Brush 自带 15000 是绝对步数，
                    # 总步数一长（90000）就在 1/6 处停止长高斯 → PSNR 卡墙。
                    gs = int(body.get("growth_stop_iter") or 0)
                    if gs:
                        if gs < 100 or gs > iters:
                            return {"error": "增长停止步要在 100–%d 之间（0 = 自动取总步数一半）" % iters}
                        cmd += ["--growth-stop-iter", str(gs)]
                    # 评测留出间隔：Brush 默认 3（留 1/3 的图），改成 8 后训练视图更多。
                    es = int(body.get("eval_split_every") or 0)
                    if es:
                        if es < 2 or es > 50:
                            return {"error": "评估留出间隔要在 2–50 之间（Tanks & Trucks 惯例 8）"}
                        cmd += ["--eval-split-every", str(es)]
                else:
                    cmd = [PY, ROOT / "scripts" / "mininerf-run.py",
                           "--data", data, "--iters", str(iters),
                           "--experiment-name", exp,
                           "--downscale", str(1 if res >= 0.75 else 2)]
                proc = spawn(cmd)
                return {"ok": True, "pid": proc.pid}

            # Blender 数据集用 transforms_train.json，走 blender-data；其余一律 nerfstudio-data。
            parser = "blender-data" if (ddir / "transforms_train.json").exists() else "nerfstudio-data"
            cmd = [PY, ROOT / "scripts" / "ns-run.py",
                   "--model", model, "--data", data, "--iters", str(iters),
                   "--res-scale", str(res), "--experiment-name", exp, "--vis", "tensorboard",
                   "--parser", parser]
            if body.get("all_frames", True):
                cmd.append("--all-frames")
            if LIVE_ENABLED:
                cmd += ["--extra=--steps-per-save", "--extra=" + str(int(body.get("preview_every") or 1000))]
            proc = spawn(cmd)
            return {"ok": True, "pid": proc.pid}
        except Exception as exc:
            LIVE_ENABLED = global_start
            return {"error": str(exc)}

    def do_stop(self) -> dict:
        rd = latest_run_dir()
        if not rd:
            return {"error": "没有正在运行的训练"}
        st = read_status(rd) or {}
        pid = st.get("pid")

        # 首选：写 stop.flag，让 ns-run.py 自己终止子进程（父杀子永远允许，
        # 而外部 taskkill 在受限沙箱/权限下会被拒绝，还会留下占显存的孤儿）。
        (rd / "stop.flag").write_text(str(time.time()), encoding="utf-8")
        deadline = time.time() + 25
        while time.time() < deadline:
            time.sleep(0.5)
            if not is_alive(pid, rd):
                break

        if is_alive(pid, rd):  # 兜底：stop.flag 没被消费（启动器已死），硬杀
            kill_tree(pid)
        stop_worker(WORKERS.pop(rd.name, None))
        return {"ok": True, "graceful": not is_alive(pid)}

    def do_video(self, body: dict) -> dict:
        if JOB.get("proc") is not None and JOB["proc"].poll() is None:
            return {"error": "已有渲染任务在跑"}
        rd = latest_run_dir()
        if not rd:
            return {"error": "还没有训练记录"}
        st = read_status(rd) or {}
        exp = st.get("experiment") or "render"
        if st.get("model") == "brush":
            ply = latest_ply(rd)
            if not ply:
                return {"error": "还没有 export_*.ply（Brush 每 5000 步导出，30k 约 25 分钟）"}
            out = ROOT / "renders" / (str(exp) + "_orbit.mp4")
            log = rd / "render_video.log"
            # 时长控速：默认 10 s（36°/s）。数据集路径必须传进去——brush-render-video 用
            # transforms.json 的真实内参 + 相机位姿（实拍数据的 up 不一定是世界 Z）。
            seconds = float(body.get("seconds") or 10.0)
            cmd = [PY, ROOT / "scripts" / "brush-render-video.py", "--ply", ply,
                   "--output-path", out, "--seconds", str(seconds)]
            data = str(st.get("data") or "").strip()
            if data:
                cmd += ["--data", data]
            proc = spawn(cmd, log=log)
            JOB.update(proc=proc, name="渲染环绕视频 → " + out.name, log=log, tail=[])
            threading.Thread(target=self._tail_job, args=(log,), daemon=True).start()
            return {"ok": True, "output": str(out)}
        cfg = st.get("config")
        if not cfg or not Path(cfg).exists():
            return {"error": "找不到 config.yml（训练还没写出配置？）"}
        out = ROOT / "renders" / (str(exp) + "_orbit.mp4")
        log = rd / "render_video.log"
        # 一圈的角度固定，时长决定镜头速度：默认 10 s（36°/s），原来 240 帧只有 8 s、偏快
        seconds = float(body.get("seconds") or 10.0)
        proc = spawn([PY, ROOT / "scripts" / "ns-video.py", "--load-config", cfg,
                      "--output-path", out, "--seconds", str(seconds), "--turns", "1"],
                     log=log)
        JOB.update(proc=proc, name="渲染环绕视频 → " + out.name, log=log, tail=[])
        threading.Thread(target=self._tail_job, args=(log,), daemon=True).start()
        return {"ok": True, "output": str(out)}

    @staticmethod
    def _tail_job(log: Path) -> None:
        while JOB.get("proc") and JOB["proc"].poll() is None:
            try:
                JOB["tail"] = log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
            except Exception:
                pass
            time.sleep(1.5)

    def do_viewer_stop(self) -> dict:
        """停掉由上面这个 GUI 拉起的 viewer（它没有窗口，用户自己也关不掉）。"""
        proc = JOB.get("viewer_proc")
        if proc is None:
            return {"ok": True, "stopped": False}
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            pass
        JOB["viewer_proc"] = None
        JOB["viewer_url"] = None
        JOB["viewer_port"] = None
        JOB["viewer_run"] = None
        return {"ok": True, "stopped": True}

    def do_viewer(self) -> dict:
        """把 nerfstudio 的 viser 漫游服务拉起来，并把浏览器指到确定的地址。

        两个坑：
        1) viser 默认随机端口（日志里 0.0.0.0:49164 这种），所以这里固定端口；
        2) 浏览器不能由服务端 webbrowser.open 打开 —— 用户若已有「以提升权限运行」
           的 Edge 实例，系统会弹「现有实例正在以提升的权限运行，是否用普通权限重启」。
           现在只把地址交给前端，由前端在自己的浏览器上下文里 window.open。
        """
        rd = latest_run_dir()
        if not rd:
            return {"error": "还没有训练记录"}
        st = read_status(rd) or {}
        if st.get("model") == "brush":
            try:
                meta = brush_splat(rd)
            except Exception as exc:
                return {"error": str(exc)}
            if not meta:
                return {"error": "还没有 export_*.ply"}
            url = "http://127.0.0.1:%d/splat?run=%s" % (self.server.server_address[1], rd.name)
            JOB["viewer_url"] = url
            JOB["viewer_port"] = None
            return {"ok": True, "url": url, "kind": "splat", "ready": True}
        cfg = st.get("config")
        if not cfg or not Path(cfg).exists():
            return {"error": "找不到 config.yml（训练还没写出配置？）"}
        exe = ROOT / ".venv" / "Scripts" / "ns-viewer.exe"
        if not exe.exists():
            return {"error": "缺少 ns-viewer.exe（.venv 里没装 nerfstudio）"}

        # 每次点都换一个新的 viewer 进程：旧进程还跑着上一次 run 的 config，
        # 留着它就会「卡在之前训练的数据集上」。先把自己拉起的那个停掉。
        self.do_viewer_stop()
        port = free_port(7007)
        if not port:
            busy = listening_ports(range(7007, 7027))
            who = "、".join("%d(pid %d)" % (b["port"], b["pid"]) for b in busy) or "7007-7026"
            return {"error": "7007-7026 端口都被占了（%s）。这些是别的会话遗留的 ns-viewer，"
                             "本进程没有权限结束它们，请在任务管理器里结束 ns-viewer.exe 再试。" % who}
        log = rd / "viewer.log"
        out = log.open("a", encoding="utf-8", errors="replace")
        out.write("\n===== %s  ns-viewer --viewer.websocket-port %d =====\n" % (time.strftime("%H:%M:%S"), port))
        out.flush()
        proc = spawn([exe, "--load-config", cfg, "--viewer.websocket-port", str(port)], log=log)
        JOB["viewer_proc"] = proc
        # 带上 v=<时间戳>：同一个端口反复起 viewer 时避免浏览器拿旧页面
        url = "http://127.0.0.1:%d/?v=%d" % (port, int(time.time()))

        def wait_open() -> None:
            deadline = time.time() + 90.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    try:
                        out.write("[viewer] 进程已退出（code=%s），末尾日志见 viewer.log\n" % proc.returncode)
                        out.flush()
                    except Exception:
                        pass
                    return
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        pass
                    try:
                        out.write("[viewer] 服务就绪，等前端打开 %s\n" % url)
                        out.flush()
                    except Exception:
                        pass
                    return
                except OSError:
                    time.sleep(0.5)

        JOB["viewer_url"] = url
        JOB["viewer_port"] = port
        JOB["viewer_run"] = rd.name
        threading.Thread(target=wait_open, daemon=True).start()
        return {"ok": True, "url": url, "kind": "viewer", "port": port, "run": rd.name,
                "ready": False}

    def do_viewer_status(self) -> dict:
        """前端轮询用：viewer 端口通了没。返回 ready 后由前端 window.open。"""
        url = JOB.get("viewer_url")
        if not url:
            return {"ready": False, "url": None}
        proc = JOB.get("viewer_proc")
        if proc is not None and proc.poll() is not None:
            return {"ready": False, "url": url,
                    "error": "viewer 进程已退出（code=%s），看运行目录的 viewer.log" % proc.returncode}
        run = JOB.get("viewer_run")
        port = JOB.get("viewer_port")
        if not port:
            # brush 的 /splat 页由 GUI 自己提供，不需要端口探活
            return {"ready": True, "url": url, "run": run}
        # 端口通还不够：必须确认这个端口上是「我们自己刚起的」那个 ns-viewer。
        # 旧 viewer 会让端口一直通（free_port 现在会跳过它们，这里只是兜底）。
        if port_open(int(port), 0.4) and (proc is None or proc.poll() is None):
            return {"ready": True, "url": url, "port": port, "run": run}
        return {"ready": False, "url": url, "port": port, "run": run}


def port_open(port: int, timeout: float = 0.3) -> bool:
    """port 上是不是已经有人在听（连得上就算被占）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def free_port(preferred: int) -> int:
    """从 preferred 起找一个真正空闲的本地端口。

    Windows 的坑：别人监听在 0.0.0.0:7007 时，bind("127.0.0.1", 7007) 仍然成功
    （地址不同就不算冲突）。旧实现只靠这个 bind 判断，于是新 viewer 被指到 7007、
    自己的进程 bind 失败，浏览器连进去却是「上一个训练」的 viewer —— 表现就是
    「viewer 不会自动刷新，卡在之前训练的数据集上」。所以这里三重判断：
    先 connect 探测（有人在听就跳过），再通配 bind + listen（和 ns-viewer 一样绑 0.0.0.0）。
    """
    for port in range(preferred, preferred + 20):
        if port_open(port):
            continue                      # 有人在听，换下一个
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", port))
            s.listen(1)
            return port
        except OSError:
            # 没人监听却 bind 不上，通常是上一个 viewer 退出留下的 TIME_WAIT。
            # ns-viewer（socketserver）带 SO_REUSEADDR，能正常绑上，所以这里放行。
            return port
        finally:
            s.close()
    return 0


def listening_ports(ports) -> list:
    """[7007..7026] 里谁在监听，返回 [{"port": p, "pid": 123}]（pid 可能为 0=取不到）。"""
    out = []
    try:
        raw = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                             text=True, errors="replace", timeout=10).stdout
    except Exception:
        raw = ""
    pids = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 5 or "LISTENING" not in line:
            continue
        addr, pid = parts[1], parts[-1]
        try:
            p = int(addr.rsplit(":", 1)[1])
        except ValueError:
            continue
        if p in ports and pid.isdigit():
            pids.setdefault(p, int(pid))
    for p in ports:
        if p in pids or port_open(p):
            out.append({"port": p, "pid": pids.get(p, 0)})
    return out


def shutdown_children() -> None:
    """GUI 退出时带走自己拉起的 viewer / 训练尾随进程。

    否则关掉 GUI（或被 kill）以后 ns-viewer 还在跑：它一直占着 7007，
    下一次点「漫游」就会开在一个被旧进程占住的端口上，浏览器看到的是旧场景。
    """
    for key in ("viewer_proc", "proc"):
        p = JOB.get(key)
        if p is None or p.poll() is not None:
            continue
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            pass


def main() -> int:
    atexit.register(shutdown_children)
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8501)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    threading.Thread(target=watcher, daemon=True).start()
    # Windows 的 http.server 默认允许 SO_REUSEADDR，端口被旧进程占着时新进程会「静默绑定成功」，
    # 于是同一个端口上堆了好几个版本，请求轮流落到旧代码上。关掉它，冲突就直接报错。
    class OneServer(ThreadingHTTPServer):
        allow_reuse_address = False

    srv = OneServer(("127.0.0.1", args.port), Handler)
    url = "http://127.0.0.1:%d" % args.port
    print("[GUI] %s（Ctrl+C 退出；训练在独立进程里跑，关掉页面不中断）" % url)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[GUI] 退出")
    finally:
        for p in WORKERS.values():
            stop_worker(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
