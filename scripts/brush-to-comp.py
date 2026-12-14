"""把一次 Brush 训练产物接进 /lab/comp：export_<step>.ply → comp/brush/splat.bin。

为什么单独一层：brush_splat.py 只负责「PLY → 32 字节/高斯」的格式转换，
但 comp 页要的是「某次对位结果（align-*）的场景高斯」。这里只做三件事：
挑最新一次导出、按 run 的 status.json 找回数据集、把产物落到
该对位结果的 comp/brush/，并在 meta.json 里留 source=brush 让后端认。
对位结果有两种落盘位置：早期 /align 的 results/<set>，合成向导的 results/align-runs/<set>。

用法：
  .venv\\Scripts\\python.exe scripts\\brush-to-comp.py --run outputs/_runs/20261214-102456_brush \
      --set align-360_room
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def resolve_align_dir(dir_arg, set_arg):
    """对位结果目录：早期 /align 在 results/<set>，合成向导的 set 在 results/align-runs/<set>。"""
    if dir_arg:
        d = Path(dir_arg)
        return d.resolve() if d.is_absolute() else (ROOT / d).resolve()
    if not set_arg:
        return None
    for d in (RESULTS / set_arg, RESULTS / "align-runs" / set_arg):
        if (d / "composite.json").exists():
            return d
    return None


def latest_export(run_dir: Path) -> Path:
    best = None
    best_step = -1
    for p in run_dir.glob("export_*.ply"):
        m = re.fullmatch(r"export_(\d+)", p.stem)
        if not m:
            continue
        step = int(m.group(1))
        if step > best_step:
            best, best_step = p, step
    if best is None:
        raise SystemExit("这个 run 里没有 export_*.ply：%s" % run_dir)
    return best


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="Brush PLY → comp 场景高斯")
    ap.add_argument("--run", required=True, help="outputs/_runs/<brush run>")
    ap.add_argument("--set", default=None, help="对位结果目录名，例如 align-360_room 或 360_room-20261215-002808（results/<set> 或 results/align-runs/<set>）")
    ap.add_argument("--dir", default=None, help="直接给对位结果目录（绝对路径或相对项目根），给了就忽略 --set")
    ap.add_argument("--ply", default=None, help="指定 PLY；默认取步数最大的 export")
    ap.add_argument("--max-points", type=int, default=1500000)
    args = ap.parse_args()

    run_dir = (ROOT / args.run).resolve() if not Path(args.run).is_absolute() else Path(args.run)
    if not run_dir.is_dir():
        return print_err("找不到 run 目录：%s" % run_dir)
    align_dir = resolve_align_dir(args.dir, args.set)
    if align_dir is None or not (align_dir / "composite.json").exists():
        return print_err("不是对位结果目录：%s" % (args.dir or args.set))

    ply = Path(args.ply) if args.ply else latest_export(run_dir)
    if not ply.exists():
        return print_err("找不到 PLY：%s" % ply)

    data = ""
    try:
        data = str(json.loads((run_dir / "status.json").read_text(encoding="utf-8")).get("data") or "")
    except Exception:
        pass

    out = align_dir / "comp" / "brush"
    out.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(ROOT / "scripts" / "brush_splat.py"), str(ply),
           "--out", str(out), "--max-points", str(args.max_points)]
    if data:
        cmd += ["--data", data]
    print("[命令] %s" % " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(proc.stdout or "")
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or "")
        return print_err("brush_splat 失败（退出码 %d）" % proc.returncode)

    metap = out / "meta.json"
    meta = json.loads(metap.read_text(encoding="utf-8"))
    # 尺度：brush_splat 只按 PLY 里的场景单位算，不缺口径；comp 页要用「米」来画点大小、
    # 深度偏置和「N mm」那行日志，所以把 composite 里的 meters_per_unit 与中位半径折算过来。
    try:
        comp = json.loads((align_dir / "composite.json").read_text(encoding="utf-8"))
        # 尺度在 composite.scale 里（顶层没有 meters_per_unit），实测 360_room 是 0.4423 m/单位
        mpu = float((comp.get("scale") or {}).get("meters_per_unit") or 0)
    except Exception:
        mpu = 0.0
    if mpu > 0:
        meta["meters_per_unit"] = mpu
        r50 = meta.get("radius_p50")
        if r50:
            meta["point_m"] = round(float(r50) * mpu, 5)
    meta["source"] = "brush"
    meta["brush_run"] = str(run_dir.relative_to(ROOT)).replace("\\", "/")
    meta["brush_ply"] = ply.name
    meta["title"] = ply.stem
    metap.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print("[完成] %s → %s（%d 点）" % (ply.name, out.relative_to(ROOT), meta.get("count") or 0))
    return 0


def print_err(msg: str) -> int:
    print("[错误] %s" % msg)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
