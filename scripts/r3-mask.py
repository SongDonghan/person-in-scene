#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""R3 灰烟治理 v1：未观测高斯可见性掩码 → 降 opacity → 复测

对每个 sentinel（默认只做 360_treehill）：
  1. 读该场景最新 Brush 导出（全部高斯，不裁剪）与 sentinel-check 缓存
     （depth_all / frames.json / obs_samples.npz）
  2. 逐高斯判「是否被训练相机看到」：把高斯中心投影到全部训练相机，
     存在至少一个相机满足 |z - D_train| < REL_TOL × z（相对 2%，与 sentinel-check v1 同尺）
     → 已观测；否则 → 未观测（掩码）
  3. 未观测高斯的 opacity × factor（0 / 0.05 / 0.25 逐个试），只重渲留出帧：
     留出 PSNR（对 GT LANCZOS 960×H）、alpha<0.5 空洞率、观测分类（同 sentinel-check 的 3000 采样）
  4. 结果写 .tmp/r3/<ds>.json，掩码 .tmp/r3/<ds>_unseen.npy

用法：
  cmd /c "call scripts\_env.bat && .venv\Scripts\python.exe scripts\r3-mask.py --datasets 360_treehill"
"""
import argparse
import importlib.util
import json
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".tmp" / "sentinel-check"
OUT = ROOT / ".tmp" / "r3"
REL_TOL = 0.02  # 相对深度容差（2026-12-17：旧版固定 2%×中位深度在室外远区太紧）


def _mod(name, fname):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / fname)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def load_scene(ds):
    sc = _mod("sentinel_check", "sentinel-check.py")
    c = CACHE / ds
    info = json.loads((c / "frames.json").read_text(encoding="utf-8"))
    st = json.loads((c / "eval_stats.json").read_text(encoding="utf-8"))
    meta = json.loads((ROOT / "data" / "ns" / ds / "transforms.json").read_text(encoding="utf-8"))
    W, H = info["W"], info["H"]
    K, vms = sc.camera_matrices(meta, W, H)
    ply = ROOT / "outputs" / "_runs" / st["run"] / st["export"]
    brv = sc.load_brv()
    s = brv.load_splats(str(ply), max_points=2_000_000, clip=1e9, max_radius=1e9)
    depth = np.load(c / "depth_all.npy", mmap_mode="r")
    z = np.load(c / "obs_samples.npz")
    return dict(sc=sc, c=c, info=info, st=st, meta=meta, W=W, H=H, K=K, vms=vms,
                ply=ply, s=s, depth=depth, tol=float(z["tol"]), med=float(z["med_d"]))


def compute_unseen(ctx, chunk=50000):
    """逐高斯：是否被至少一个训练相机看到（投影进视锥 + 与 depth_all 深度一致）。"""
    info = ctx["info"]
    W, H = ctx["W"], ctx["H"]
    K = ctx["K"]
    fx, fy, cx, cy = float(K[0, 0]), float(K[1, 1]), float(K[0, 2]), float(K[1, 2])
    is_eval = np.asarray(info["is_eval"])
    tr_idx = np.where(~is_eval)[0]
    xyz = ctx["s"]["xyz"].astype(np.float32)
    N = len(xyz)
    tol = ctx["tol"]
    depth = ctx["depth"]
    seen = np.zeros(N, bool)
    t0 = time.time()
    for i0 in range(0, N, chunk):
        p = xyz[i0:i0 + chunk]
        acc = np.zeros(len(p), bool)
        for ci in tr_idx:
            vm = ctx["vms"][ci]
            Rm = vm[:3, :3]
            t = vm[:3, 3]
            pc = p @ Rm.T + t
            z = pc[:, 2]
            inv = 1.0 / np.maximum(z, 1e-6)
            u = fx * pc[:, 0] * inv + cx
            v = fy * pc[:, 1] * inv + cy
            inb = (z > 0.05) & (u >= 0) & (u < W - 1) & (v >= 0) & (v < H - 1)
            if not inb.any():
                continue
            ui = np.clip(u.astype(np.int32), 0, W - 1)
            vi = np.clip(v.astype(np.int32), 0, H - 1)
            D = depth[ci][vi, ui].astype(np.float32)
            ok = inb & (np.abs(D - z) < REL_TOL * z) & (D > 0.05)
            acc |= ok
            if acc.all():
                break
        seen[i0:i0 + chunk] = acc
        print("  mask", i0 + len(p), "/", N, "seen %.3f" % (seen[:i0 + len(p)].mean()),
              round(time.time() - t0, 1), "s", flush=True)
    return seen


def _psnr(a, b):
    mse = ((a - b) ** 2).mean()
    return float(10 * np.log10(255 * 255 / max(mse, 1e-12)))


def render_eval_treated(ctx, op_np, tag):
    """用给定 opacity 重渲全部留出帧：PSNR / alpha 空洞 / 观测分类 / L1。"""
    import torch
    from PIL import Image
    from gsplat import rasterization

    info, st = ctx["info"], ctx["st"]
    W, H = ctx["W"], ctx["H"]
    s = ctx["s"]
    dev = "cuda"
    xyz = torch.as_tensor(s["xyz"], device=dev)
    quat = torch.as_tensor(s["quat"], device=dev)
    sc_ = torch.as_tensor(s["scale"], device=dev)
    op = torch.as_tensor(op_np.astype(np.float32), device=dev)
    col = torch.as_tensor(s["sh"], device=dev)
    Kt = torch.as_tensor(ctx["K"], device=dev)[None]
    is_eval = np.asarray(info["is_eval"])
    ev_idx = np.where(is_eval)[0]
    tr_idx = np.where(~is_eval)[0]
    names = info["names"]
    ev_names = info["eval_names"]
    vtr = ctx["vms"][tr_idx]
    depth = ctx["depth"]
    tol = ctx["tol"]
    K = ctx["K"]
    fx, fy, cx, cy = float(K[0, 0]), float(K[1, 1]), float(K[0, 2]), float(K[1, 2])
    rng = np.random.default_rng(0)
    ps, alpha_lo, l1_all, vis_all = [], [], [], []
    t0 = time.time()
    with torch.no_grad():
        for k, i in enumerate(ev_idx):
            o, a, _ = rasterization(xyz, quat, sc_, op, col, torch.as_tensor(ctx["vms"][i], device=dev)[None],
                                    Kt, W, H, sh_degree=3, render_mode="RGB+ED", rasterize_mode="classic",
                                    backgrounds=torch.zeros((1, 3), device=dev))
            rgb = (o[0, :, :, :3].clamp(0, 1).cpu().numpy() * 255 + 0.5).astype(np.uint8)
            al = a[0, :, :, 0].cpu().numpy().astype(np.float32)
            D = o[0, :, :, 3].cpu().numpy().astype(np.float32)
            gt = np.asarray(Image.open(ROOT / "data" / "ns" / info["dataset"] / "images" /
                                       (Path(names[i]).stem + ".jpg")).convert("RGB").resize((W, H), Image.LANCZOS),
                            np.float32)
            ps.append(_psnr(rgb.astype(np.float32), gt))
            alpha_lo.append(float((al < 0.5).mean()))
            l1 = np.abs(rgb.astype(np.float32) - gt).mean(-1)
            ok = (al > 0.5) & (D > 0.05) & (D < 1e4) & np.isfinite(D)
            ys, xs = np.nonzero(ok)
            if len(ys) == 0:
                continue
            if len(ys) > 3000:
                sel = rng.choice(len(ys), 3000, replace=False)
                ys, xs = ys[sel], xs[sel]
            z = D[ys, xs]
            inv_c2w = np.linalg.inv(ctx["vms"][i])
            X = np.stack([(xs + 0.5 - cx) / fx * z, (ys + 0.5 - cy) / fy * z, z, np.ones_like(z)], 1).astype(np.float32)
            pw = (inv_c2w @ X.T).T[:, :3].T
            cam = vtr[:, :3, :3] @ pw + vtr[:, :3, 3:4]
            zc = cam[:, 2, :]
            u = fx * cam[:, 0, :] / np.maximum(zc, 1e-6) + cx
            v = fy * cam[:, 1, :] / np.maximum(zc, 1e-6) + cy
            valid = (zc > 0.05) & (u >= 0) & (u < W) & (v >= 0) & (v < H)
            ui = np.clip(np.floor(u), 0, W - 1).astype(np.int32)
            vi = np.clip(np.floor(v), 0, H - 1).astype(np.int32)
            Dt = depth[tr_idx[:, None], vi, ui].astype(np.float32)
            vis = valid & (np.abs(Dt - zc) < REL_TOL * zc) & np.isfinite(Dt) & (Dt > 0.05)
            vis_all.append(vis.sum(0).astype(np.int16))
            l1_all.append(l1[ys, xs].astype(np.float32))
            if k % 10 == 0:
                print("   ", tag, "frame", k, "/", len(ev_idx), round(time.time() - t0, 1), "s", flush=True)
    vis = np.concatenate(vis_all)
    l1s = np.concatenate(l1_all)
    res = {
        "tag": tag, "psnr_mean": round(float(np.mean(ps)), 3), "psnr_median": round(float(np.median(ps)), 3),
        "alpha_lo_mean": float(np.mean(alpha_lo)), "alpha_lo_per_frame": [round(float(x), 4) for x in alpha_lo],
        "obs_frac": float((vis >= 1).mean()), "n_samples": int(len(vis)),
        "l1_mean": float(l1s.mean()), "l1_unobs": float(l1s[vis == 0].mean()) if (vis == 0).any() else None,
        "l1_obs": float(l1s[vis >= 1].mean()) if (vis >= 1).any() else None,
        "bad_unobs_share_l1_15": float((vis[l1s > 15] == 0).mean()) if (l1s > 15).any() else None,
        "s": round(time.time() - t0, 1),
    }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="+", default=["360_treehill"])
    ap.add_argument("--factors", nargs="+", type=float, default=[0.0, 0.05, 0.25])
    ap.add_argument("--reuse-mask", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for ds in a.datasets:
        t0 = time.time()
        ctx = load_scene(ds)
        ctx["info"]["dataset"] = ds
        print(ds, "splats", ctx["s"]["count"], "export", ctx["ply"].name,
              "tol", ctx["tol"], "med", ctx["med"], flush=True)
        mp = OUT / f"{ds}_unseen.npy"
        if a.reuse_mask and mp.exists():
            seen = ~np.load(mp)
        else:
            seen = compute_unseen(ctx)
            np.save(mp, ~seen)
        op0 = ctx["s"]["opacity"].astype(np.float32).copy()
        N = len(op0)
        res = {"dataset": ds, "run": ctx["st"]["run"], "export": ctx["ply"].name, "splats": int(N),
               "tol": ctx["tol"], "rel_tol": REL_TOL, "med_depth": ctx["med"],
               "seen_frac": float(seen.mean()), "unseen_frac": float((~seen).mean()),
               "unseen_opacity_mass": float(op0[~seen].sum() / max(op0.sum(), 1e-9)),
               "baseline": {"psnr_mean": ctx["st"]["psnr_ours_mean"], "obs_frac": None},
               "variants": []}
        z = np.load(ctx["c"] / "obs_samples.npz")
        res["baseline"]["obs_frac"] = float((z["vis"] >= 1).mean())
        res["baseline"]["alpha_lo_mean"] = float(z["alpha_lo"].mean())
        print(ds, "seen %.4f unseen %.4f opmass %.4f" % (seen.mean(), (~seen).mean(), res["unseen_opacity_mass"]), flush=True)
        for f in a.factors:
            op = op0.copy()
            op[~seen] *= f
            r = render_eval_treated(ctx, op, f"factor={f}")
            res["variants"].append(r)
            print(ds, json.dumps(r, ensure_ascii=False), flush=True)
            (OUT / f"{ds}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("done", ds, round(time.time() - t0, 1), "s", flush=True)


if __name__ == "__main__":
    main()
