"""Brush 训练启动器：把 brush_app.exe 包装成 GUI 认识的 status.json。

Brush 的关键限制（见 docs/DEVELOPMENT.md）：非 tty 下 stdout 是空的，拿不到
loss/PSNR，所以进度只能从产物文件名推断——export_<step>.ply 与 eval_<step>/
目录名里的步数就是它的真实进度。

预览帧来自 Brush 自己写的 eval 渲染图（前提是加 --eval-save-to-disk），
所以预览条的节奏由 --eval-every 决定。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner_compat import (ROOT, draw_bar, human, new_run_dir, push_preview,
                          snapshot, write_status)
import brush_live


def _live_hist(run_dir: Path) -> list:
    """读 preview/live.jsonl 里的 PSNR，给 status.json 的 psnr_history 用。"""
    p = run_dir / "preview" / "live.jsonl"
    out = []
    if p.exists():
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]:
                try:
                    r = json.loads(line)
                    if isinstance(r.get("psnr"), (int, float)):
                        out.append({"step": r.get("step"), "psnr": r.get("psnr")})
                except Exception:
                    pass
        except OSError:
            pass
    return out


def _live_loop(run_dir: Path, data_root: Path, log, stop_evt) -> None:
    """后台线程：每出现新的 eval_<step> 就补一条 live.jsonl（不挡进度轮询）。"""
    while not stop_evt.is_set():
        try:
            brush_live.update(run_dir, data_root, log)
        except Exception as exc:
            try:
                log.write("[brush] 实时评测失败：%s\n" % exc)
                log.flush()
            except Exception:
                pass
        stop_evt.wait(2.0)


def parse_step(name: str, prefix: str):
    m = re.fullmatch(prefix + r"_(\d+)", name)
    return int(m.group(1)) if m else None


def _camera_views(data: str, want: int = 32) -> list:
    """取前 want 个训练相机的位姿（3x4 行主序，12 个数）。

    /splat 页没有真实位姿时会退化成「场景中心 + 1.35 半径」的一个点，那一点常常正好落在
    墙里，高斯屏幕半径按 1/z 放大，于是满屏面条。把位姿塞进 meta，页面就从这个位置开机。
    """
    if not data:
        return []
    try:
        tf = json.loads((ROOT / data / "transforms.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    frames = tf.get("frames") or []
    if not frames:
        return []
    step = max(1, len(frames) // want)
    out = []
    for i in range(0, len(frames), step):
        m = frames[i].get("transform_matrix")
        if m:
            out.append([round(float(v), 6) for row in m[:3] for v in row])
    return out[:want]


def make_splat(run_dir: Path, ply: Path, step: int, log) -> bool:
    """把一次 export 的 PLY 转成 GUI 实时区块能直接画的高斯云（24 字节/点）。

    Brush 没有内部状态接口，export_*.ply 是训练期间唯一能拿到的高斯快照，
    所以「训练中的 3D 预览」粒度就等于导出粒度（默认 iters/10）。
    """
    out = run_dir / "preview" / "splat" / ("step_%06d" % step)
    metap = out / "meta.json"
    if metap.exists():
        try:
            old = json.loads(metap.read_text(encoding="utf-8"))
            # 旧格式（24 字节/点、或包围球取点云）要重转，前端只认 fmt 3；
            # 2026-12-16 前转的 fmt 3 被 40 万上限抽稀过（无 max_points 字段），也要重转成全量。
            if old.get("fmt") == 3 and old.get("max_points") == 0:
                return True
        except Exception:
            pass
    out.mkdir(parents=True, exist_ok=True)
    data = ""
    try:
        data = str(json.loads((run_dir / "status.json").read_text(encoding="utf-8")).get("data") or "")
    except Exception:
        data = ""
    cmd = [sys.executable, str(ROOT / "scripts" / "brush_splat.py"), str(ply), "--out", str(out),
           "--max-points", "0"]
    if data:
        cmd += ["--data", data]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        log.write("[brush] 点云转换失败（%s）：%s\n"
                  % (ply.name, (proc.stderr or proc.stdout or "").strip()[-300:]))
        log.flush()
        return False
    try:
        meta = json.loads(metap.read_text(encoding="utf-8"))
    except Exception:
        return False
    meta["title"] = ply.stem
    if not meta.get("views"):
        views = _camera_views(data)
        if views:
            meta["views"] = views
            meta["view_count"] = len(views)
    metap.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    log.write("[brush] %s → 高斯云 %d 点（%.1fs）\n"
              % (ply.stem, meta.get("count") or 0, time.time() - t0))
    log.flush()
    return True


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="Brush 训练（GUI 兼容启动器）")
    ap.add_argument("--data", required=True, help="数据集目录（需含 sparse_pc.ply 或 colmap/）")
    ap.add_argument("--iters", type=int, default=30000)
    ap.add_argument("--experiment-name", default=None)
    ap.add_argument("--max-resolution", type=int, default=640)
    ap.add_argument("--eval-every", type=int, default=None,
                    help="默认取总步数的 1/10（最少 500）")
    ap.add_argument("--max-splats", type=int, default=1500000,
                    help="高斯上限；8 GB 显存下 1.5 M 是实测安全线")
    ap.add_argument("--growth-stop-iter", type=int, default=None,
                    help="致密化停止步；不填 = 总步数的一半（Brush 自带默认 15000 是绝对步数，不随总步数变）")
    ap.add_argument("--eval-split-every", type=int, default=8,
                    help="每 N 张留 1 张做评测；默认 8（Brush 自带默认 3 会留出 1/3 的图）")
    ap.add_argument("--echo", action="store_true")
    args = ap.parse_args()

    data_root = ROOT / args.data
    if not (data_root / "images").is_dir():
        print("[错误] 不是数据集目录：%s" % data_root)
        return 2
    if not ((data_root / "sparse_pc.ply").exists() or (data_root / "colmap").is_dir()):
        print("[错误] Brush 需要 COLMAP 初始化点云：%s 缺少 sparse_pc.ply / colmap/" % data_root)
        return 2

    exp = args.experiment_name or ("brush-" + data_root.name)
    run_dir = new_run_dir("brush", exp)
    status_path = run_dir / "status.json"
    log_path = run_dir / "train.log"
    # 评测点决定预览帧与进度粒度：默认让它落在总步数的 2.5% 以内（最多 500 步），
    # 否则短训时 GUI 在前几分钟完全没有画面，看起来像没启动。
    eval_every = args.eval_every or max(100, min(500, args.iters // 40))
    export_every = max(1000, args.iters // 10)
    # 致密化停止步：Brush 的 --growth-stop-iter 默认 15000（绝对步数，不跟 --total-steps 走）。
    # 总步数拉到 90000 时它会在 1/6 处停止长高斯 → 后面 PSNR 卡墙（2026-12-16 实测）。
    growth_stop = args.growth_stop_iter or max(1000, args.iters // 2)
    if growth_stop > args.iters:
        print("[提示] 增长停止步 %d 超过总步数，按 %d 处理" % (growth_stop, args.iters))
        growth_stop = args.iters

    exe = ROOT / "tools" / "brush" / "brush_app.exe"
    if not exe.exists():
        print("[错误] 找不到 %s" % exe)
        return 2

    cmd = [
        str(exe), str(data_root),
        "--total-steps", str(args.iters),
        "--max-resolution", str(args.max_resolution),
        "--eval-every", str(eval_every),
        "--eval-save-to-disk",
        "--export-every", str(export_every),
        "--export-path", str(run_dir),
        "--export-name", "export_{iter}.ply",
        "--max-splats", str(args.max_splats),
        "--growth-stop-iter", str(growth_stop),
        "--eval-split-every", str(args.eval_split_every),
    ]
    base = {"model": "brush", "data": str(args.data).replace("\\", "/"),
            "iters": args.iters, "experiment": exp, "run_dir": str(run_dir),
            "log_path": str(log_path), "cmd": cmd,
            "growth_stop_iter": growth_stop, "eval_split_every": args.eval_split_every}

    started = time.time()
    write_status(status_path, snapshot("starting", step=0, total=args.iters,
                                       elapsed=0.0, psnr=None, history=[],
                                       last_line="", pid=None, **base))
    print("[目录] %s" % run_dir)
    print("[命令] %s" % " ".join(cmd))

    log = log_path.open("w", encoding="utf-8", errors="replace")
    log.write("[brush] 总步数 %d，致密化停止 %d 步，评测间隔 %d，留出间隔每 %d 张，导出间隔 %d\n"
              % (args.iters, growth_stop, eval_every, args.eval_split_every, export_every))
    log.write("[brush] Brush 在非 tty 下不输出 loss，进度按 eval/export 产物步数推断\n")
    log.flush()
    # 子进程输出（含参数错误）落盘：以前丢进 DEVNULL，失败时日志里看不到原因。
    out_path = run_dir / "brush.out.log"
    out_fh = out_path.open("wb")
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=out_fh,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    base["pid"] = proc.pid
    write_status(status_path, snapshot("running", step=0, total=args.iters,
                                       elapsed=0.0, psnr=None, history=[],
                                       last_line="预热，第一个评测点在第 %d 步" % eval_every, **base))

    stop_flag = run_dir / "stop.flag"
    step = 0
    seen_evals = set()
    seen_splats = set()
    stopped = False
    last_note = 0.0
    live_stop = threading.Event()
    live_thread = threading.Thread(target=_live_loop, args=(run_dir, data_root, log, live_stop),
                                   name="brush-live-eval", daemon=True)
    live_thread.start()
    while proc.poll() is None:
        if stop_flag.exists():
            stopped = True
            print("\n[停止] 收到 stop.flag，结束 Brush 进程 ...")
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
            break

        exports = [s for s in (parse_step(p.stem, "export") for p in run_dir.glob("export_*.ply")) if s]
        evals = [s for s in (parse_step(p.name, "eval") for p in run_dir.glob("eval_*")) if s]
        new_step = max(exports + evals + [0])
        if new_step > step:
            step = new_step
            log.write("[brush] 产物推进到 %d 步（%.1f%%）\n"
                      % (step, 100.0 * step / max(1, args.iters)))
            log.flush()
        ply_map = {}
        for p in run_dir.glob("export_*.ply"):
            s = parse_step(p.stem, "export")
            if s:
                ply_map[s] = p
        if ply_map:
            newest = max(ply_map)
            if newest not in seen_splats:
                seen_splats.add(newest)
                make_splat(run_dir, ply_map[newest], newest, log)

        for ev in sorted(evals):
            if ev in seen_evals:
                continue
            seen_evals.add(ev)
            shots = sorted((run_dir / ("eval_%d" % ev)).glob("*.png"))
            if shots:
                push_preview(run_dir, ev, shots[0])

        hist = _live_hist(run_dir)
        snap = snapshot("running", step=step, total=args.iters,
                        elapsed=time.time() - started,
                        psnr=(hist[-1]["psnr"] if hist else None), history=hist,
                        last_line="Brush 第 %d 步" % step, **base)
        write_status(status_path, snap)
        now = time.time()
        if now - last_note > 1.0:
            sys.stdout.write(draw_bar(snap) + "   ")
            sys.stdout.flush()
            last_note = now
        time.sleep(1.0)

    live_stop.set()
    live_thread.join(timeout=30)
    try:
        brush_live.update(run_dir, data_root, log)
    except Exception:
        pass
    code = proc.wait()
    elapsed = time.time() - started
    try:
        out_fh.close()
    except Exception:
        pass
    if code != 0:
        try:
            tail = out_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-8:]
            if tail:
                log.write("[brush] 子进程输出（末 %d 行）：\n  %s\n" % (len(tail), "\n  ".join(tail)))
                log.flush()
        except Exception:
            pass
    if stopped:
        code = -2
    state = "finished" if code == 0 else ("stopped" if code == -2 else "failed")
    for ev in sorted(seen_evals):
        shots = sorted((run_dir / ("eval_%d" % ev)).glob("*.png"))
        if shots:
            push_preview(run_dir, ev, shots[0])
    ply_map = {}
    for p in run_dir.glob("export_*.ply"):
        s = parse_step(p.stem, "export")
        if s:
            ply_map[s] = p
    if ply_map:
        make_splat(run_dir, ply_map[max(ply_map)], max(ply_map), log)
    hist = _live_hist(run_dir)
    log.close()
    final = snapshot(state, step=(args.iters if code == 0 else step), total=args.iters,
                     elapsed=elapsed, psnr=(hist[-1]["psnr"] if hist else None), history=hist,
                     last_line="Brush 结束（%s）" % state, exit_code=code, **base)
    if code == 0:
        final["percent"] = 100.0
        final["eta_s"] = 0.0
    write_status(status_path, final)
    print("\n[%s] 退出码 %s，用时 %s，日志 %s" % (state, code, human(elapsed), log_path))
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
