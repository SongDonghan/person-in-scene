#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FLAME 拟合：454 个三维特征点（MediaPipe FaceMesh 478 的前 68 个）→ shape / 全局姿态 / 尺度。

用法:
    .venv/Scripts/python.exe scripts/flame-fit.py --out data/anny/flame1/fit.npz

输出（--out 的 .npz + 同名 .json）:
    betas (n_shape,)  表情=0、jaw=0、只解身份
    rot (3,) 轴角（FLAME 根关节，全局头部姿态）
    trans (3,)        COLMAP 世界单位
    scale (scalar)    FLAME 米 → COLMAP 单位
    output 里还有带姿态的 5023 顶点 (N,3) → 这是「在 person2 COLMAP 世界里的 FLAME 头」
"""
import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
_spec = importlib.util.spec_from_file_location("flame_model", str(HERE / "flame-model.py"))
fm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fm)


def procrustes(src, dst):
    """dst ≈ s R src + t. src/dst (N,3) numpy. 返回 s(float), R(3,3), t(3,)."""
    src = np.asarray(src, np.float64); dst = np.asarray(dst, np.float64)
    cs, cd = src.mean(0), dst.mean(0)
    xs, xd = src - cs, dst - cd
    H = xs.T @ xd
    U, S, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    D = np.diag([1, 1, d])
    R = Vt.T @ D @ U.T
    s = (S * np.array([1, 1, d])).sum() / (xs ** 2).sum()
    t = cd - s * (R @ cs)
    return float(s), R, t


def rotvec_to_mat(r):
    return fm.rodrigues(np.asarray(r, np.float64))


def init_from_pairs(l68, pairs, P):
    """Procrustes 初始化：拿 MP↔68 的语义对做相似变换。"""
    A = l68[pairs[:, 1]]
    B = P[pairs[:, 0]]
    s, R, t = procrustes(A, B)
    return s, R, t


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--landmarks", default=str(ROOT / "data/anny/face-landmarks3d.json"))
    ap.add_argument("--out", default=str(ROOT / "data/anny/flame1/fit.npz"))
    ap.add_argument("--shape", type=int, default=20)
    ap.add_argument("--iters", type=int, default=2500)
    ap.add_argument("--topo", default="chamfer")
    ap.add_argument("--wchamfer", type=float, default=0.15)
    ap.add_argument("--lr-beta", type=float, default=0.01)
    args = ap.parse_args()

    torch.manual_seed(0)
    DT = torch.float32
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    m = fm.load_flame()
    fi, bc = fm.load_landmark_embedding()
    faces = m["f"]
    fi_t = torch.as_tensor(fi).long().to(dev)
    bc_t = torch.as_tensor(bc, dtype=DT).to(dev)

    d = json.load(open(args.landmarks, encoding="utf-8"))
    P_all = np.asarray(d["points"], np.float64)
    ok = np.asarray(d["ok"], bool)
    P = P_all[ok]
    sel = np.where(ok)[0]
    print("landmarks used", len(P), "range", P.min(0).round(3), P.max(0).round(3))

    l68 = fm.landmarks68(m["v_template"], faces, fi, bc)   # numpy (68,3)

    # 语义对照（MediaPipe 478 前 68 → iBUG 68）
    pairs = np.array([[k, v] for k, v in fm.MP_TO_68.items() if ok[k]], np.int64)
    Psel = P[np.isin(sel, pairs[:, 0])]
    # 上面 np.isin 的顺序按 sel 排序，重建 index map
    idx_of = {int(k): i for i, k in enumerate(sel)}
    T = P[[idx_of[int(k)] for k in pairs[:, 0]]]
    A = l68[pairs[:, 1]]

    # 68 点镜像映射（只对我们用到的语义点：36<->45, 39<->42, 48<->54, 51<->57 ...）
    mir68 = np.arange(68)
    mir68[36], mir68[45] = 45, 36
    mir68[39], mir68[42] = 42, 39
    mir68[48], mir68[54] = 54, 48
    mir68[51], mir68[57] = 57, 51
    mir68[27] = 27; mir68[30] = 30; mir68[8] = 8

    best = None
    for flip in (False, True):
        idx_pairs_try = pairs[:, 1].copy() if not flip else mir68[pairs[:, 1]]
        A2 = l68[idx_pairs_try]; T2 = T.copy()
        s, R, t = procrustes(A2, T2)
        res = np.linalg.norm(s * (A2 @ R.T) + t - T2, axis=1).mean()
        print("flip", flip, "s", round(s, 5), "resid(unit)", round(float(res), 5), "detR", round(float(np.linalg.det(R)), 3))
        if best is None or res < best[0]:
            best = (res, flip, s, R, t, idx_pairs_try)
    res, flip, s, R, t, idx_pairs = best

    # 参数
    rv = _mat_to_rotvec(R)
    rot = torch.tensor(rv, dtype=DT, device=dev, requires_grad=True)
    tr = torch.tensor(t, dtype=DT, device=dev, requires_grad=True)
    ls = torch.tensor(float(np.log(s)), dtype=DT, device=dev, requires_grad=True)
    betas = torch.zeros(args.shape, dtype=DT, device=dev, requires_grad=True)
    zeros = torch.zeros(5, 3, dtype=DT, device=dev)

    Ptor = torch.as_tensor(P, dtype=DT, device=dev)
    Ti = torch.as_tensor(T, dtype=DT, device=dev)

    opt = torch.optim.Adam([
        {"params": [rot], "lr": 0.01},
        {"params": [tr], "lr": 0.005},
        {"params": [ls], "lr": 0.005},
        {"params": [betas], "lr": args.lr_beta},
    ])
    t0 = time.time()
    for it in range(args.iters):
        opt.zero_grad()
        v = fm.forward(m, shape=betas, expr=None, pose=None)
        v2 = torch.exp(ls) * (v @ fm.rodrigues(rot).T) + tr
        # 68 点
        tri = torch.as_tensor(faces[fi_t]).to(dev) if False else None
        l = (v2[torch.as_tensor(faces[fi], dtype=torch.long).to(dev)] * bc_t[:, :, None]).sum(1)
        lm_pred = l[idx_pairs]
        lm_loss = ((lm_pred - Ti) ** 2).sum(1).mean()
        # chamfer
        D = torch.cdist(Ptor, v2).min(1).values.mean()
        if it % 200 == 0:
            print("iter", it, "scale", round(float(torch.exp(ls)), 4), "lm(dist) ", round(float(lm_loss.sqrt()), 4),
                  "chamfer", round(float(D), 4), "beta0", betas[:3].detach().cpu().numpy().round(2), "t", (time.time() - t0))
        loss = lm_loss * 1.0 + D * args.wchamfer + 0.0005 * (betas ** 2).sum()
        loss.backward()
        opt.step()
        if it == 1:
            pass
    with torch.no_grad():
        v = fm.forward(m, shape=betas, expr=None, pose=None)
        v2 = torch.exp(ls) * (v @ fm.rodrigues(rot).T) + tr
        l = (v2[torch.as_tensor(faces[fi], dtype=torch.long).to(dev)] * bc_t[:, :, None]).sum(1)
        lm_err = (l[idx_pairs] - Ti).norm(dim=1)
        allmin = torch.cdist(Ptor, v2).min(1).values
        mm = 1000.0 / float(torch.exp(ls))
        print("final: lm err mean(mm) %.2f median %.2f | chamfer p50 %.2f p90 %.2f" % (
            float(lm_err.mean()) * mm, float(lm_err.median()) * mm, float(allmin.median()) * mm, float(allmin.quantile(0.9)) * mm))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out, betas=betas.detach().cpu().numpy(), rot=rot.detach().cpu().numpy(),
             trans=tr.detach().cpu().numpy(), scale=np.array(float(torch.exp(ls))), verts=v2.detach().cpu().numpy(),
             flip=flip, pairs_idx=idx_pairs)
    meta = {"n_shape": args.shape, "flip": bool(flip), "scale": float(torch.exp(ls)), "trans": tr.detach().cpu().numpy().tolist(),
            "rot": rot.detach().cpu().numpy().tolist(), "lm_err_unit_mean": float(lm_err.mean()), "lm_err_unit_median": float(lm_err.median()),
            "chamfer_unit_p50": float(allmin.median()), "chamfer_unit_p90": float(allmin.quantile(0.9)),
            "iters": args.iters, "landmark_src": args.landmarks}
    json.dump(meta, open(out.with_suffix(".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", out)


def _mat_to_rotvec(R):
    """旋转矩阵 → 轴角。"""
    c = np.clip((np.trace(R) - 1) / 2, -1, 1)
    th = np.arccos(c)
    if th < 1e-8:
        return np.zeros(3)
    w = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2 * np.sin(th))
    return w * th


if __name__ == "__main__":
    main()
