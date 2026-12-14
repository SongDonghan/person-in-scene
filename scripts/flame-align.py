#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把拟合好的 FLAME 头（person2 COLMAP 世界）对齐到 Anny 本地空间的扫描头 scan-head.glb。

做三件事：
  1. 读 `data/anny/flame1/fit.npz` 的 verts（世界单位），换成米（÷ scale）
  2. 用「FLAME 的 up/forward」和 36 个偏航角候选 + ICP（Umeyama 相似变换）去贴
     `data/anny/person1/scan-head.glb`（glTF Y-up → Anny Z-up：x, −z, y）
  3. 输出 `data/anny/flame1/aligned.npz`：verts_anny (5023,3) 米、T 的 s/R/t、ICP 残差

用法：.venv/Scripts/python.exe scripts/flame-align.py
"""
import argparse
import io
import sys
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def umeyama(src, dst, with_scale=True):
    """dst ≈ s R src + t (vector 列约定，返回 R 对行向量用 src @ R.T)."""
    n = src.shape[0]
    mu_s = src.mean(0); mu_d = dst.mean(0)
    xs = src - mu_s; xd = dst - mu_d
    H = xs.T @ xd / n
    U, S, Vt = np.linalg.svd(H)
    D = np.eye(3)
    if np.linalg.det(U @ Vt) < 0:
        D[2, 2] = -1
    # 行向量用法：dst ≈ s (src @ R.T) + t → R = V D Uᵀ（与 flame-fit 的 procrustes 同约定）
    R = Vt.T @ D @ U.T
    s = (S * np.diag(D)).sum() / (xs ** 2).sum(1).mean() if with_scale else 1.0
    t = mu_d - s * (R @ mu_s)
    return s, R, t


def rot_axis_angle(axis, ang):
    axis = np.asarray(axis, float); axis = axis / (np.linalg.norm(axis) + 1e-12)
    K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + np.sin(ang) * K + (1 - np.cos(ang)) * K @ K


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", default=str(ROOT / "data/anny/flame1/fit.npz"))
    ap.add_argument("--head", default=str(ROOT / "data/anny/person1/scan-head.glb"))
    ap.add_argument("--out", default=str(ROOT / "data/anny/flame1/aligned.npz"))
    args = ap.parse_args()

    f = np.load(args.fit)
    V = f["verts"].astype(np.float64)
    sf = float(f["scale"])
    V = V / sf if False else V / sf  # 转成米
    # FLAME 模板的 up 在拟合后的世界里
    rot = f["rot"].astype(np.float64); ang = np.linalg.norm(rot)
    if ang > 1e-12:
        Rf = rot_axis_angle(rot / ang, ang)
    else:
        Rf = np.eye(3)
    up_w = Rf @ np.array([0.0, 1.0, 0.0])
    fwd_w = Rf @ np.array([0.0, 0.0, 1.0])

    scene = trimesh.load(args.head, process=False)
    g = list(scene.geometry.values())[0]
    W = np.asarray(g.vertices, float)
    # glTF Y-up -> Anny Z-up
    W = np.stack([W[:, 0], -W[:, 2], W[:, 1]], 1)
    print("scan-head anny-space bounds", W.min(0).round(3), W.max(0).round(3), "n", len(W))

    tree = cKDTree(W)
    # 先对齐 up
    ax = np.cross(up_w, np.array([0.0, 0.0, 1.0])); sn = np.linalg.norm(ax)
    cs = float(np.dot(up_w, [0, 0, 1]))
    Rup = rot_axis_angle(ax, np.arctan2(sn, cs)) if sn > 1e-9 else np.eye(3)
    V1 = V @ Rup.T
    print("after up-align: bounds", V1.min(0).round(3), V1.max(0).round(3))

    best = None
    tgt_c = W.mean(0)
    for yaw in range(0, 360, 15):
        Rz = rot_axis_angle([0, 0, 1], np.deg2rad(yaw))
        X = V1 @ Rz.T
        # 用质心粗对齐 + ICP
        s, R, t = 1.0, np.eye(3), tgt_c - X.mean(0)
        Xa = X * s + t
        for it in range(25):
            d, idx = tree.query(Xa)
            keep = d < np.percentile(d, 85)
            s2, R2, t2 = umeyama(Xa[keep], W[idx[keep]] if False else W[idx[keep]])
            # 注意：我们把相似变换迭在 Xa 上（增量）
            Xa = s2 * (Xa @ R2.T) + t2
        d, _ = tree.query(Xa)
        med = float(np.median(d))
        if best is None or med < best[0]:
            best = (med, yaw, Xa.copy())
        print("yaw", yaw, "median dist (m)", round(med, 4))
    med, yaw, Xa = best
    print("BEST yaw", yaw, "median", med)
    # refine final similarity from V (original meters) to Xa via Umeyama on all
    s, R, t = umeyama(V * 0 + V, Xa)   # 只是把 fit 米坐标 → Anny 坐标的整体相似变换
    Xf = s * (V @ R.T) + t
    d, _ = tree.query(Xf)
    print("final: s", round(s, 4), "R", R.round(4).tolist(), "t", t.round(4).tolist())
    print("dist to scan-head: mean %.4f median %.4f p90 %.4f (m)" % (d.mean(), np.median(d), np.percentile(d, 90)))

    np.savez(args.out, verts_anny=Xf.astype(np.float32), s=s, R=R, t=t, yaw=yaw,
             dist_mean=d.mean(), dist_median=np.median(d), dist_p90=np.percentile(d, 90),
             betas=f["betas"], rot=f["rot"], scale_fit=sf)
    print("saved", args.out)


if __name__ == "__main__":
    main()
