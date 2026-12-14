"""采集前先自检：一组照片够不够重建、有没有拍废。

为什么需要它：ROADMAP §3.1 的十七条采集标准里，有五条是「当场就能判」的——
帧数、重叠、清晰、曝光、白平衡。等回工作室再发现少拍了一圈，代价是整场重拍。
这个脚本只做这五条里的可计算部分，输出一张表 + JSON，拍完当场跑一遍。

判据（本机口径，和 ROADMAP-LOCAL §3 的 10 条合成可验判据对齐）：
  帧数       ≥ 120（绕拍一圈 + 俯拍 + 近距的合计下限）
  重叠       相邻帧块级 SSIM（**参考值，不参与判定**：同一次绕拍里文件名顺序
             不等于环拍顺序，SSIM 低不代表真没重叠；要用它得先按机位重排）
  清晰       拉普拉斯方差 ≥ 60（0–255 灰度尺度；缩到 256 px 算会把糊图算成 0）
  曝光       平均亮度 0.18–0.72，过曝（≥0.98）与欠曝（≤0.02）像素合计 < 8%
  白平衡     所有帧的 R/G 与 B/G 比值标准差 < 0.06（同一场必须同一个 WB）

用法：
  .venv\\Scripts\\python.exe scripts\\capture-check.py --dir data/ns/360_room/images
  .venv\\Scripts\\python.exe scripts\\capture-check.py --dir <场次> --json out.json

退出码：0 = 全过；1 = 有不过项（脚本仍会把表打全）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}


def load_gray(path: Path, long_edge: int) -> tuple[np.ndarray, np.ndarray]:
    im = Image.open(path)
    im = im.convert("RGB")
    w, h = im.size
    k = long_edge / max(w, h)
    if k < 1:
        im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    gray = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    return gray, a


def laplacian_var(gray: np.ndarray) -> float:
    """3×3 拉普拉斯方差。必须在长边 ≥ 800 的图上算：缩到 256 之后室内细节
    全被平均掉，糊图和不糊图的方差都接近 0，判据就失去意义。"""
    k = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float32)
    g = gray
    out = (k[0, 0] * g[:-2, :-2] + k[0, 1] * g[:-2, 1:-1] + k[0, 2] * g[:-2, 2:]
           + k[1, 0] * g[1:-1, :-2] + k[1, 1] * g[1:-1, 1:-1] + k[1, 2] * g[1:-1, 2:]
           + k[2, 0] * g[2:, :-2] + k[2, 1] * g[2:, 1:-1] + k[2, 2] * g[2:, 2:])
    return float(out.var())


def _box_mean(x: np.ndarray, win: int) -> np.ndarray:
    """11×11 均值滤波（积分图实现），给块级 SSIM 用。"""
    pad = win // 2
    xp = np.pad(x, pad, mode="edge")
    c = np.cumsum(np.cumsum(xp, axis=0), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = (c[win:, win:] - c[:-win, win:] - c[win:, :-win] + c[:-win, :-win])
    return s / (win * win)


def ssim_small(a: np.ndarray, b: np.ndarray, win: int = 11) -> float:
    """块级 SSIM（均值/方差用盒滤波），衡量相邻帧「还看得到同一片墙」。
    早先一版用整图均值/方差，两张构图完全不同的照片也能得 0.98，判据形同虚设。"""
    if a.shape != b.shape:
        h = min(a.shape[0], b.shape[0])
        w = min(a.shape[1], b.shape[1])
        a = a[:h, :w]
        b = b[:h, :w]
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    mu_a = _box_mean(a, win)
    mu_b = _box_mean(b, win)
    va = _box_mean(a * a, win) - mu_a ** 2
    vb = _box_mean(b * b, win) - mu_b ** 2
    cov = _box_mean(a * b, win) - mu_a * mu_b
    num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
    den = (mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2)
    return float(np.mean(num / np.maximum(den, 1e-8)))


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="采集自检：帧数/重叠/清晰/曝光/白平衡")
    ap.add_argument("--dir", required=True, help="图片目录")
    ap.add_argument("--min-frames", type=int, default=120)
    ap.add_argument("--min-ssim", type=float, default=0.55)
    ap.add_argument("--min-sharp", type=float, default=60.0)
    ap.add_argument("--json", default=None, help="把结果另存一份 JSON")
    args = ap.parse_args()

    root = Path(args.dir)
    if not root.is_dir():
        print("[错误] 不是目录：%s" % root)
        return 2
    files = sorted([p for p in root.iterdir() if p.suffix.lower() in EXTS])
    if not files:
        print("[错误] 目录里没有图片：%s" % root)
        return 2

    rows = []
    thumbs = []
    rgbs = []
    for p in files:
        try:
            # 大图算清晰度（拉普拉斯方差对分辨率敏感），小图算重叠与色彩统计
            big_gray, _ = load_gray(p, 900)
            gray, rgb = load_gray(p, 256)
        except Exception as exc:
            print("[跳过] %s：%s" % (p.name, exc))
            continue
        rows.append({
            "name": p.name,
            "width": Image.open(p).size[0],
            "height": Image.open(p).size[1],
            "luma": float(gray.mean()),
            "sharp": laplacian_var(big_gray * 255.0),
            "clip_hi": float((rgb >= 0.98).all(axis=2).mean()),
            "clip_lo": float((rgb <= 0.02).all(axis=2).mean()),
            "wb_rg": float(rgb[..., 0].mean() / max(1e-6, rgb[..., 1].mean())),
            "wb_bg": float(rgb[..., 2].mean() / max(1e-6, rgb[..., 1].mean())),
        })
        thumbs.append(gray)
        rgbs.append(rgb)

    n = len(rows)
    if n == 0:
        print("[错误] 一张都没读进来")
        return 2

    links = [ssim_small(thumbs[i], thumbs[i + 1]) for i in range(n - 1)]
    breaks = [round(float(v), 3) for v in links if v < args.min_ssim]
    sharp = np.array([r["sharp"] for r in rows])
    luma = np.array([r["luma"] for r in rows])
    clip_hi = np.array([r["clip_hi"] for r in rows])
    clip_lo = np.array([r["clip_lo"] for r in rows])
    wb_rg = np.array([r["wb_rg"] for r in rows])
    wb_bg = np.array([r["wb_bg"] for r in rows])
    blurry = [r["name"] for r in rows if r["sharp"] < args.min_sharp]

    def verdict(ok: bool) -> str:
        return "过" if ok else "不过"

    checks = [
        ("帧数", n, "≥ %d" % args.min_frames, n >= args.min_frames),
        ("清晰度 p10", round(float(np.percentile(sharp, 10)), 1),
         "≥ %.0f" % args.min_sharp, float(np.percentile(sharp, 10)) >= args.min_sharp),
        ("亮度中位", round(float(np.median(luma)), 3), "0.18–0.72",
         0.18 <= float(np.median(luma)) <= 0.72),
        ("过曝像素中位", round(float(np.median(clip_hi)) * 100, 2), "< 8 %",
         float(np.median(clip_hi)) < 0.08),
        ("欠曝像素中位", round(float(np.median(clip_lo)) * 100, 2), "< 8 %",
         float(np.median(clip_lo)) < 0.08),
        ("WB R/G 标准差", round(float(wb_rg.std()), 3), "< 0.06", float(wb_rg.std()) < 0.06),
        ("WB B/G 标准差", round(float(wb_bg.std()), 3), "< 0.06", float(wb_bg.std()) < 0.06),
    ]

    print("\n采集自检 · %s" % root)
    print("%-18s %-12s %-12s %s" % ("项", "实测", "判据", "结论"))
    print("-" * 56)
    for name, val, need, ok in checks:
        print("%-18s %-12s %-12s %s" % (name, val, need, verdict(ok)))
    # 重叠只报数，不判定
    print("%-18s %-12s %-12s %s" % ("相邻重叠 SSIM 中位",
                                    round(float(np.median(links)), 3) if links else "—",
                                    "参考", "—"))
    print("%-18s %-12s %-12s %s" % ("低重叠帧对", len(breaks), "参考", "—"))
    if blurry:
        print("\n糊帧 %d 张：%s%s" % (len(blurry), ", ".join(blurry[:8]),
                                     " …" if len(blurry) > 8 else ""))
    if breaks:
        print("断裂处（相邻帧对不上）：%s" % breaks[:10])

    passed = all(ok for _n, _v, _need, ok in checks) and not blurry
    print("\n%s" % ("全部通过，可以进 COLMAP。" if passed
                    else "有不过项：先补拍/重拍再进 COLMAP，别指望训练阶段能救。"))

    if args.json:
        Path(args.json).write_text(json.dumps({
            "dir": str(root), "frames": n, "checks": [
                {"name": c[0], "value": c[1], "need": c[2], "ok": c[3]} for c in checks],
            "blurry": blurry, "breaks": breaks, "per_frame": rows,
        }, indent=1, ensure_ascii=False), encoding="utf-8")
        print("JSON → %s" % args.json)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
