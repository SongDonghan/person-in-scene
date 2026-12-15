"""Brush 实时评测：把 eval_<step>/ 的留出图与 GT 比出 PSNR，写 preview/live.jsonl。

Brush 在非 tty 下不打印 PSNR，也没有 ns-preview 那种检查点回调；但开训时带了
--eval-save-to-disk，每个 eval-every 步会在 <run>/eval_<step>/ 落一批留出视角 PNG。
这里把它们和 data/images 里的 GT 逐张对比，写一条 live.jsonl 记录（格式同
ns-preview.py 写的），GUI 的「实时」区块就能画出 PSNR 曲线、翻看每一步的留出图。

用法（回填/单独重算）：
    .venv\\Scripts\\python.exe scripts\\brush_live.py --run outputs\\_runs\\20261215-231554_brush
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
IMG_EXT = {".png", ".jpg", ".jpeg"}


def read_rgb(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
    return 10.0 * math.log10(1.0 / max(mse, 1e-12))


def fit(pred: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """把预测图缩放到 GT 尺寸（与 brush-eval.py 的 fit 同口径）。"""
    h, w = size[1], size[0]
    if pred.shape[1] == w and pred.shape[0] == h:
        return pred
    im = Image.fromarray((pred * 255.0).round().astype(np.uint8)).resize((w, h), Image.BILINEAR)
    return np.asarray(im, dtype=np.float32) / 255.0


def eval_steps(run_dir: Path) -> list[int]:
    out = []
    for p in run_dir.glob("eval_*"):
        m = re.fullmatch(r"eval_(\d+)", p.name)
        if m and p.is_dir():
            out.append(int(m.group(1)))
    return sorted(out)


def gt_index(data_dir: Path) -> dict[str, Path]:
    images = data_dir / "images"
    if not images.is_dir():
        return {}
    return {p.stem: p for p in images.iterdir() if p.suffix.lower() in IMG_EXT}


def eval_one(run_dir: Path, data_dir: Path, step: int, idx: dict[str, Path] | None = None) -> dict | None:
    edir = run_dir / ("eval_%d" % step)
    imgs = sorted(edir.glob("*.png"))
    if not imgs:
        return None
    if idx is None:
        idx = gt_index(data_dir)
    vals = []
    for im in imgs:
        gp = idx.get(im.stem)
        if gp is None:
            continue
        gt = read_rgb(gp)
        pred = fit(read_rgb(im), (gt.shape[1], gt.shape[0]))
        vals.append(psnr(gt, pred))
    if not vals:
        return None
    try:
        view = edir / ("live/step_%06d_view.png" % step)
        pdir = run_dir / "preview" / "live"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / ("step_%06d_view.png" % step)).write_bytes(imgs[0].read_bytes())
    except OSError:
        pass
    return {"step": int(step), "ts": round(time.time(), 1), "views": len(vals),
            "psnr": round(float(np.mean(vals)), 3),
            "psnr_std": round(float(np.std(vals)), 3),
            "bl_psnr": None, "abs_rel": None,
            "view": "live/step_%06d_view.png" % step, "source": "brush-eval"}


def _load_live(livep: Path) -> dict[int, dict]:
    recs: dict[int, dict] = {}
    if livep.exists():
        try:
            for line in livep.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line:
                    try:
                        r = json.loads(line)
                        recs[int(r["step"])] = r
                    except Exception:
                        pass
        except OSError:
            pass
    return recs


def update(run_dir: Path, data_dir: Path, log=None, settle: float = 1.2) -> list[dict]:
    """给 run_dir 补写/重算 preview/live.jsonl 里的 eval 步；返回新增或重算的记录。

    Brush 写 eval_<step>/ 是一张一张落盘的。若目录刚出现就立刻数图，会只拿到前
    20~60 张，导致各步 PSNR 的取平均口径不同（实测 400 步只数到 60/96 张）。
    这里只处理「最后一张写完已过 settle 秒」的目录；已有记录的 views 少了也会重算。
    """
    livep = run_dir / "preview" / "live.jsonl"
    livep.parent.mkdir(parents=True, exist_ok=True)
    recs = _load_live(livep)
    todo: list[int] = []
    now = time.time()
    for s in eval_steps(run_dir):
        files = list((run_dir / ("eval_%d" % s)).glob("*.png"))
        if not files:
            continue
        try:
            newest = max(f.stat().st_mtime for f in files)
        except OSError:
            continue
        if now - newest < settle:
            continue
        old = recs.get(s)
        if old is None or int(old.get("views") or 0) != len(files):
            todo.append(s)
    added: list[dict] = []
    if not todo:
        return added
    idx = gt_index(data_dir)
    if not idx:
        if log is not None:
            log.write("[brush] 实时评测跳过：没有找到 GT 图 %s\n" % (data_dir / "images"))
            log.flush()
        return added
    for s in todo:
        rec = eval_one(run_dir, data_dir, s, idx)
        if not rec:
            continue
        recs[s] = rec
        added.append(rec)
        if log is not None:
            log.write("[brush] 实时评测 %d 步：留出 %d 张 · PSNR %.2f dB\n"
                      % (rec["step"], rec["views"], rec["psnr"]))
            log.flush()
    if added:
        livep.write_text("\n".join(json.dumps(recs[k], ensure_ascii=False) for k in sorted(recs)) + "\n",
                         encoding="utf-8")
    return added


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Brush 实时评测：eval_<step> → preview/live.jsonl")
    ap.add_argument("--run", required=True)
    ap.add_argument("--data", default=None, help="数据集目录；默认读 run/status.json 的 data")
    args = ap.parse_args()
    run = Path(args.run)
    if not run.is_absolute():
        run = ROOT / run
    data = args.data
    if not data:
        try:
            data = json.loads((run / "status.json").read_text(encoding="utf-8")).get("data")
        except Exception:
            data = None
    dd = Path(data) if data else None
    if dd is not None and not dd.is_absolute():
        dd = ROOT / dd
    added = update(run, dd)
    for r in added:
        print("step %-6d  views %3d  PSNR %.2f dB (std %.2f)" % (r["step"], r["views"], r["psnr"], r["psnr_std"]))
    print("新增 %d 步 → %s" % (len(added), run / "preview" / "live.jsonl"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
