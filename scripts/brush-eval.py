"""Brush（原生 3DGS）导出图的离线评测。

Brush 的 --eval-save-to-disk 会把留出视角渲染成
<export-path>/eval_<step>/frame_000NN.png，NN 是数据集里的源图索引。
本脚本把这些图与 GT 逐张比较，算 PSNR / SSIM / LPIPS，并复用
research-spectral.py 的频域分解得到带限 PSNR（BL-PSNR / f_eff）。

用法：
    .venv\\Scripts\\python.exe scripts\\brush-eval.py --run outputs\\brush\\full30k --data data\\synthetic_tex_ns --out results\\brush_eval.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def load_spectral():
    """research-spectral.py 里有现成的低通/带限实现，按路径导入，避免复制代码。"""
    path = ROOT / "scripts" / "research-spectral.py"
    spec = importlib.util.spec_from_file_location("research_spectral", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def read_frames(data_dir: Path) -> list[dict]:
    """Brush 从 COLMAP 读图，顺序等于 images/ 下文件名的字典序；
    transforms.json 只是 nerfstudio 侧的转写（可能更少帧），所以以磁盘目录为准。"""
    imgs = sorted(p for p in (data_dir / "images").iterdir()
                  if p.suffix.lower() in {".png", ".jpg", ".jpeg"})
    if imgs:
        known = {}
        meta_path = data_dir / "transforms.json"
        if meta_path.exists():
            try:
                for f in json.loads(meta_path.read_text(encoding="utf-8")).get("frames") or []:
                    known[f.get("file_path")] = f.get("transform_matrix")
            except Exception:
                known = {}
        frames = []
        for p in imgs:
            rel = str(p.relative_to(data_dir)).replace("\\", "/")
            frames.append({"file_path": rel, "transform_matrix": known.get(rel)})
        return frames
    meta = json.loads((data_dir / "transforms.json").read_text(encoding="utf-8"))
    return meta.get("frames") or []


def azimuth_of(c2w: np.ndarray) -> float:
    """相机中心在 xz 平面上的方位角（度），与 eval_grid 的约定一致。"""
    x, z = float(c2w[0, 3]), float(c2w[2, 3])
    return (math.degrees(math.atan2(x, z)) + 360.0) % 360.0


def load_rgb(path: Path) -> np.ndarray:
    """统一成 float32 [0,1]：research-spectral.py 的 psnr 假定数据范围是 1.0。"""
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0


def fit(pred: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """把预测图缩放到 GT 尺寸（Brush 渲染分辨率可能与数据集不同）。"""
    h, w = size[1], size[0]
    if pred.shape[1] == w and pred.shape[0] == h:
        return pred
    im = Image.fromarray((pred * 255.0).round().astype(np.uint8)).resize((w, h), Image.BILINEAR)
    return np.asarray(im, dtype=np.float32) / 255.0


def ssim_simple(a: np.ndarray, b: np.ndarray) -> float:
    """优先用 skimage 的通道版 SSIM；缺包时退化成全局 SSIM。"""
    try:
        from skimage.metrics import structural_similarity as sk_ssim

        return float(sk_ssim(a, b, channel_axis=2, data_range=1.0))
    except Exception:
        pass
    x = a.astype(np.float64).mean(axis=2)
    y = b.astype(np.float64).mean(axis=2)
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    mu_x, mu_y = x.mean(), y.mean()
    vx, vy = x.var(), y.var()
    cov = ((x - mu_x) * (y - mu_y)).mean()
    return float(((2 * mu_x * mu_y + c1) * (2 * cov + c2))
                 / ((mu_x ** 2 + mu_y ** 2 + c1) * (vx + vy + c2)))


def lpips_metric(pairs: list[tuple[np.ndarray, np.ndarray]]) -> list[float] | None:
    """venv 里没有 lpips 包，用 torchmetrics 的 LPIPS（与 nerfstudio ns-eval 同一实现）。"""
    try:
        import torch
        from torchmetrics.image.lpip import LearnedPerceptualImagePatchSimilarity as LPIPS

        dev = "cuda" if torch.cuda.is_available() else "cpu"
        net = LPIPS(net_type="alex", normalize=True).to(dev).eval()
        out = []
        with torch.no_grad():
            for gt, pred in pairs:
                def t(a):
                    return torch.from_numpy(
                        a.astype(np.float32)).permute(2, 0, 1)[None].to(dev)
                out.append(float(net(t(gt), t(pred)).item()))
        return out
    except Exception as exc:  # 依赖缺失时降级，不中断评测
        print("[跳过] LPIPS 不可用：%s" % exc)
        return None


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="评测 Brush 导出的留出视角渲染")
    ap.add_argument("--run", required=True, help="Brush 的 --export-path 目录")
    ap.add_argument("--data", required=True, help="数据集目录（含 transforms.json 与 images/）")
    ap.add_argument("--out", required=True, help="输出 json")
    ap.add_argument("--step", type=int, default=None, help="指定 checkpoint 步数，默认取最新")
    ap.add_argument("--bands", type=int, default=6, help="八度带数")
    ap.add_argument("--no-lpips", action="store_true")
    args = ap.parse_args()

    run = Path(args.run) if Path(args.run).is_absolute() else ROOT / args.run
    data = Path(args.data) if Path(args.data).is_absolute() else ROOT / args.data
    out = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out

    steps = {}
    for p in run.glob("eval_*"):
        m = re.fullmatch(r"eval_(\d+)", p.name)
        if m and p.is_dir():
            steps[int(m.group(1))] = p
    if not steps:
        print("没找到 eval_<step> 目录：Brush 需要 --eval-every 与 --eval-save-to-disk")
        return 2
    step = args.step if args.step is not None else max(steps)
    if step not in steps:
        print("没有 eval_%d，现有：%s" % (step, sorted(steps)))
        return 2
    edir = steps[step]

    frames = read_frames(data)
    if not frames:
        print("transforms.json 里没有 frames")
        return 2

    spec = load_spectral()
    fcs = spec.band_freqs(args.bands)

    rows: list[tuple[np.ndarray, np.ndarray]] = []
    meta_rows = []
    # Brush 的 eval 落盘命名跟着数据集走：transforms.json 里 file_path 是 images/DSCF4667.JPG
    # 时，它写 eval_30000/DSCF4667.png，而不是 frame_00001.png。两种都收。
    by_stem = {Path(f["file_path"]).stem: i for i, f in enumerate(frames)}
    for img in sorted(edir.glob("*.png")):
        m = re.fullmatch(r"frame_(\d+)", img.stem)
        if m:
            # Brush 的 eval 帧号是 1-based 的图像序号：frame_00012.png 对应 images/ 里第 12 张
            # （30k/8k 两轮实测：frame_00012 与 images/frame_00012.png 的 PSNR 明显高于其它帧）。
            idx = int(m.group(1)) - 1
        else:
            idx = by_stem.get(img.stem, -1)
        if idx < 0 or idx >= len(frames):
            print("[跳过] 索引越界 %s" % img.name)
            continue
        frame = frames[idx]
        gt_path = data / frame["file_path"]
        if not gt_path.exists():
            print("[跳过] GT 不存在 %s" % gt_path)
            continue
        gt = load_rgb(gt_path)
        pred = fit(load_rgb(img), (gt.shape[1], gt.shape[0]))
        p = spec.psnr(gt, pred)
        # 频域分解只对亮度图定义（research-spectral.py 的 lowpass 是二维 FFT）
        sp = spec.spectrum_metrics(spec.to_luma(gt), spec.to_luma(pred), fcs, [20.0, 30.0])
        tm = frame.get("transform_matrix")
        az = round(azimuth_of(np.array(tm, dtype=np.float64)), 2) if tm else None
        meta_rows.append({
            "index": idx,
            "file": frame["file_path"],
            "azimuth": az,
            "psnr": round(p, 3),
            "ssim": round(ssim_simple(gt, pred), 4),
            "bl_psnr": sp["bl_psnr"],
            "f_eff20": sp.get("f_eff20"),
            "f_eff30": sp.get("f_eff30"),
            "psnr_f": sp["psnr_f"],
            "psnr_band": sp["psnr_band"],
        })
        rows.append((gt, pred))

    if not meta_rows:
        print("没有可评测的渲染图")
        return 2

    lp = None if args.no_lpips else lpips_metric(rows)
    if lp is not None:
        for r, v in zip(meta_rows, lp):
            r["lpips"] = round(v, 4)

    def agg(key: str) -> dict:
        vals = [r[key] for r in meta_rows if r.get(key) is not None]
        if not vals:
            return {"mean": None, "std": None, "n": 0}
        return {"mean": round(float(np.mean(vals)), 4),
                "std": round(float(np.std(vals)), 4), "n": len(vals)}

    summary = {k: agg(k) for k in ("psnr", "ssim", "lpips", "bl_psnr", "f_eff20")}

    def rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT)).replace("\\", "/")
        except ValueError:
            return str(p)

    payload = {
        "tech": "brush",
        "run": rel(run),
        "step": step,
        "data": rel(data),
        "protocol": "held-out %d of %d views (eval-split)" % (len(meta_rows), len(frames)),
        "band_freqs": fcs,
        "summary": summary,
        "views": meta_rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("Brush %d 步 · 留出 %d 视角 · %s" % (step, len(meta_rows), payload["protocol"]))
    print("PSNR %.2f ± %.2f | SSIM %.3f | LPIPS %.3f | BL-PSNR %.2f | f_eff20 %.3f"
          % (summary["psnr"]["mean"], summary["psnr"]["std"],
             summary["ssim"]["mean"] or 0.0,
             (summary["lpips"]["mean"] or 0.0),
             summary["bl_psnr"]["mean"] or 0.0,
             summary["f_eff20"]["mean"] or 0.0))
    print("→ %s" % out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
