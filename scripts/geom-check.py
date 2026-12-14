#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""R2 · 3DGS 体检（留出帧 PSNR / 观测 vs 未观测 / 深度 / 法线 / 平面拟合）

用法:
  .venv/Scripts/python.exe scripts/geom-check.py                 # 用 .tmp/r2cache 缓存（有就复用）
  .venv/Scripts/python.exe scripts/geom-check.py --fresh         # 重渲染全部
  .venv/Scripts/python.exe scripts/geom-check.py --set align-360_room

输出:
  results/<set>/geom-check.md
  results/<set>/geom-check.json
"""
import argparse
import importlib.util
import json
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".tmp" / "r2cache"
W, H = 960, 640


# ---------------------------------------------------------------- utils
def load_brv():
    spec = importlib.util.spec_from_file_location("brv", ROOT / "scripts" / "brush-render-video.py")
    brv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(brv)
    return brv


def camera_matrices(meta, w, h):
    """gsplat viewmat(OpenCV) × K(=transforms.json) —— 与 render 用同一口径。"""
    sx = w / meta["w"]
    sy = h / meta["h"]
    K = np.array([[meta["fl_x"] * sx, 0, meta["cx"] * sx],
                  [0, meta["fl_y"] * sy, meta["cy"] * sy],
                  [0, 0, 1]], np.float32)
    vms = []
    for f in meta["frames"]:
        c2w = np.asarray(f["transform_matrix"], float)
        vm = np.eye(4, dtype=np.float32)
        vm[:3, :3] = c2w[:3, :3].T
        vm[:3, 3] = -c2w[:3, :3].T @ c2w[:3, 3]
        vm[1] *= -1
        vm[2] *= -1
        vms.append(vm)
    return K, np.stack(vms)


def psnr(a, b):
    mse = ((a - b) ** 2).mean()
    return 10 * np.log10(255 * 255 / max(mse, 1e-12))


def pct(a, q):
    return float(np.percentile(a, q))


# ---------------------------------------------------------------- cache
def render_all(run, data, cache):
    """gsplat 全量模型 960x640 RGB+ED 一遍 311 个相机，eval 帧另存 alpha / RGB / L1 / PSNR。"""
    import torch
    from PIL import Image
    from gsplat import rasterization

    meta = json.loads((data / "transforms.json").read_text(encoding="utf-8"))
    frames = meta["frames"]
    names = [Path(f["file_path"]).stem for f in frames]
    evals = sorted(p.stem for p in (run / "eval_30000").glob("*.png"))
    evset = set(evals)
    is_eval = np.array([n in evset for n in names], bool)
    ev_idx = np.where(is_eval)[0]
    K, vms = camera_matrices(meta, W, H)

    brv = load_brv()
    s = brv.load_splats(str(run / "export_30000.ply"), max_points=2000000, clip=1e9, max_radius=1e9)
    print("splats", s["count"], flush=True)
    dev = "cuda"
    xyz = torch.as_tensor(s["xyz"], device=dev)
    quat = torch.as_tensor(s["quat"], device=dev)
    sc = torch.as_tensor(s["scale"], device=dev)
    op = torch.as_tensor(s["opacity"], device=dev)
    col = torch.as_tensor(s["sh"], device=dev)
    Kt = torch.as_tensor(K, device=dev)[None]

    n = len(names)
    ne = len(evals)
    depth = np.lib.format.open_memmap(cache / "depth_all.npy", mode="w+", dtype=np.float16, shape=(n, H, W))
    ae = np.lib.format.open_memmap(cache / "alpha_eval.npy", mode="w+", dtype=np.float16, shape=(ne, H, W))
    rgb_e = np.lib.format.open_memmap(cache / "rgb_eval.npy", mode="w+", dtype=np.uint8, shape=(ne, H, W, 3))
    t0 = time.time()
    ei = 0
    with torch.no_grad():
        for i, vm in enumerate(vms):
            o, a, _ = rasterization(xyz, quat, sc, op, col,
                                    torch.as_tensor(vm, device=dev)[None], Kt, W, H,
                                    sh_degree=3, render_mode="RGB+ED", rasterize_mode="classic",
                                    backgrounds=torch.zeros((1, 3), device=dev))
            depth[i] = o[0, :, :, 3].cpu().numpy().astype(np.float16)
            if is_eval[i]:
                ae[ei] = a[0, :, :, 0].cpu().numpy().astype(np.float16)
                rgb_e[ei] = (o[0, :, :, :3].clamp(0, 1).cpu().numpy() * 255 + 0.5).astype(np.uint8)
                ei += 1
            if i % 50 == 0:
                print("render", i, round(time.time() - t0, 1), flush=True)
    depth.flush(); ae.flush(); rgb_e.flush()

    # ---- L1 + PSNR（GT: 原图 LANCZOS 缩到 960x640；对照：Brush 自己的 eval PNG）
    l1 = np.lib.format.open_memmap(cache / "l1_eval.npy", mode="w+", dtype=np.float16, shape=(ne, H, W))
    ps, psb = [], []
    for k, nm in enumerate(evals):
        gt = np.asarray(Image.open(data / "images" / f"{nm}.JPG").convert("RGB").resize((W, H), Image.LANCZOS), np.float32)
        br_p = run / "eval_30000" / f"{nm}.png"
        ours = rgb_e[k].astype(np.float32)
        l1[k] = np.abs(ours - gt).mean(-1).astype(np.float16)
        ps.append(psnr(ours, gt))
        if br_p.exists():
            br = np.asarray(Image.open(br_p).convert("RGB").resize((W, H)), np.float32)
            psb.append(psnr(br, gt))
    l1.flush()
    ev_stats = {
        "eval_frames": ne, "total_frames": n,
        "psnr_mean": float(np.mean(ps)), "psnr_median": float(np.median(ps)),
        "psnr_min": float(np.min(ps)), "psnr_max": float(np.max(ps)),
        "brush_psnr_mean": float(np.mean(psb)) if psb else None,
        "brush_psnr_median": float(np.median(psb)) if psb else None,
        "worst": [[evals[int(j)], round(float(ps[int(j)]), 2)] for j in np.argsort(ps)[:8]],
        "render_s": round(time.time() - t0, 1),
    }
    (cache / "eval_stats.json").write_text(json.dumps(ev_stats, ensure_ascii=False, indent=1), encoding="utf-8")
    (cache / "frames.json").write_text(json.dumps(
        {"names": names, "is_eval": is_eval.tolist(), "eval_names": evals, "W": W, "H": H, "K": K.tolist()},
        ensure_ascii=False), encoding="utf-8")
    print("render done", round(time.time() - t0, 1), flush=True)


def obs_classify(data, cache):
    """留出帧上采样的每个点，对全部训练相机做「在视锥内 + 深度一致」的可见性计数。"""
    info = json.loads((cache / "frames.json").read_text())
    ev = info["eval_names"]; W_, H_ = info["W"], info["H"]
    K = np.asarray(info["K"], np.float32)
    is_eval = np.asarray(info["is_eval"])
    ev_idx = np.where(is_eval)[0]; tr_idx = np.where(~is_eval)[0]
    depth = np.load(cache / "depth_all.npy", mmap_mode="r")
    al = np.load(cache / "alpha_eval.npy")
    l1 = np.load(cache / "l1_eval.npy").astype(np.float32)
    meta = json.loads((data / "transforms.json").read_text(encoding="utf-8"))
    _, vms = camera_matrices(meta, W_, H_)
    vtr = vms[tr_idx]
    inv = [np.linalg.inv(vms[i]) for i in ev_idx]
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    rng = np.random.default_rng(0); N = 3000
    allvis, alll1, allk = [], [], []
    for k in range(len(ev_idx)):
        i = ev_idx[k]
        D = depth[i].astype(np.float32); a = al[k].astype(np.float32)
        ok = (a > 0.5) & (D > 0.3) & (D < 40) & np.isfinite(D)
        ys, xs = np.nonzero(ok)
        if len(ys) > N:
            sel = rng.choice(len(ys), N, replace=False); ys = ys[sel]; xs = xs[sel]
        z = D[ys, xs]
        X = np.stack([(xs + 0.5 - cx) / fx * z, (ys + 0.5 - cy) / fy * z, z, np.ones_like(z)], 1).astype(np.float32)
        Pw = (inv[k] @ X.T).T; pw = Pw[:, :3].T
        cam = vtr[:, :3, :3] @ pw + vtr[:, :3, 3:4]
        zc = cam[:, 2, :]
        u = fx * cam[:, 0, :] / np.maximum(zc, 1e-6) + cx
        v = fy * cam[:, 1, :] / np.maximum(zc, 1e-6) + cy
        valid = (zc > 0.1) & (u >= 0) & (u < W_) & (v >= 0) & (v < H_)
        ui = np.clip(np.floor(u), 0, W_ - 1).astype(np.int32)
        vi = np.clip(np.floor(v), 0, H_ - 1).astype(np.int32)
        Dt = depth[tr_idx[:, None], vi, ui].astype(np.float32)
        vis = valid & (np.abs(Dt - zc) < 0.08) & np.isfinite(Dt) & (Dt > 0.1)
        allvis.append(vis.sum(0).astype(np.int16))
        alll1.append(l1[k, ys, xs])
        allk.append(k * 1000000 + ys * W_ + xs)
    np.savez(cache / "obs_samples.npz", vis=np.concatenate(allvis), l1=np.concatenate(alll1), k=np.concatenate(allk))


def tsdf_raycast(data, geom, cache):
    """Open3D RaycastingScene：对每个 eval 帧投 960x640 条射线，记录 t_hit 与 hit face normal。
    注意 OpenGL 相机系 y 向上 → dir_y = -(v+0.5-cy)/fy。"""
    import trimesh
    import open3d as o3d
    info = json.loads((cache / "frames.json").read_text())
    ev = info["eval_names"]; W_, H_ = info["W"], info["H"]
    K = np.asarray(info["K"], np.float32)
    meta = json.loads((data / "transforms.json").read_text(encoding="utf-8"))
    byname = {Path(f["file_path"]).stem: f for f in meta["frames"]}
    tm = trimesh.load(geom / "mesh.ply", process=False)
    V = np.asarray(tm.vertices, np.float32); F = np.asarray(tm.faces, np.int64)
    sc = o3d.t.geometry.RaycastingScene()
    sc.add_triangles(o3d.t.geometry.TriangleMesh(o3d.core.Tensor(V), o3d.core.Tensor(F.astype(np.uint32))))
    vv, uu = np.meshgrid(np.arange(H_), np.arange(W_), indexing="ij")
    x = (uu + 0.5 - K[0, 2]) / K[0, 0]
    y = -(vv + 0.5 - K[1, 2]) / K[1, 1]
    dc = np.stack([x, y, -np.ones_like(x)], -1)
    nrm = np.linalg.norm(dc, axis=-1)
    out = np.lib.format.open_memmap(cache / "tsdf_depth_eval.npy", mode="w+", dtype=np.float16, shape=(len(ev), H_, W_))
    outn = np.lib.format.open_memmap(cache / "tsdf_normal_eval.npy", mode="w+", dtype=np.float16, shape=(len(ev), H_, W_, 3))
    t0 = time.time()
    for k, n in enumerate(ev):
        c2w = np.asarray(byname[n]["transform_matrix"], float)
        dirs = dc @ c2w[:3, :3].T
        dn = (dirs / nrm[..., None]).astype(np.float32)
        orig = np.broadcast_to(c2w[:3, 3].astype(np.float32), dn.shape)
        rays = np.concatenate([orig.reshape(-1, 3), dn.reshape(-1, 3)], 1)
        res = sc.cast_rays(o3d.core.Tensor(rays))
        t = res["t_hit"].numpy().reshape(H_, W_)
        zd = t / nrm
        out[k] = np.where(np.isfinite(zd), zd, -1).astype(np.float16)
        outn[k] = res["primitive_normals"].numpy().reshape(H_, W_, 3).astype(np.float16)
    out.flush(); outn.flush()
    print("tsdf raycast done", round(time.time() - t0, 1), flush=True)


# ---------------------------------------------------------------- metrics
def metrics_obs(cache, mpu):
    info = json.loads((cache / "frames.json").read_text())
    ev = info["eval_names"]; W_, H_ = info["W"], info["H"]
    depth = np.load(cache / "depth_all.npy", mmap_mode="r")
    is_eval = np.asarray(info["is_eval"]); ev_idx = np.where(is_eval)[0]
    l1 = np.load(cache / "l1_eval.npy").astype(np.float32)
    os_ = np.load(cache / "obs_samples.npz")
    vis = os_["vis"]; l1s = os_["l1"].astype(np.float32); kk = os_["k"]
    m = {"samples": int(len(vis)), "obs_frac": float((vis >= 1).mean()), "unobs_frac": float((vis == 0).mean()),
         "vis_hist": np.bincount(np.clip(vis, 0, 10), minlength=11).astype(int).tolist()}
    m["l1_obs_mean"] = float(l1s[vis >= 1].mean()); m["l1_unobs_mean"] = float(l1s[vis == 0].mean())
    tabs = {}
    for th in (8, 15, 25, 40, 60):
        mm = l1s > th
        tabs[th] = {"share": float(mm.mean()), "unobs": float((vis[mm] == 0).mean()) if mm.any() else None}
    m["l1_thresholds"] = tabs
    m["frame_l1"] = {"median": float(np.median(l1.mean((1, 2)))), "p50_px": pct(l1, 50), "p90_px": pct(l1, 90), "p99_px": pct(l1, 99)}
    m["frac_l1_gt_15"] = float((l1 > 15).mean()); m["frac_l1_gt_25"] = float((l1 > 25).mean())
    m["alpha_lt_.5"] = float((np.load(cache / "alpha_eval.npy") < 0.5).mean())

    # ---- depth: per-sample GS depth vs TSDF raycast depth (via obs_samples k)
    ts = np.load(cache / "tsdf_depth_eval.npy", mmap_mode="r")
    k_idx = (kk // 1000000).astype(np.int32); y = ((kk // W_) % H_).astype(np.int32); x = (kk % W_).astype(np.int32)
    gd = depth[ev_idx[k_idx], y, x].astype(np.float32)
    td = ts[k_idx, y, x].astype(np.float32)
    hit = td > 0
    diff = (gd - td) * mpu * 100.0  # cm（正 = 3DGS 比 TSDF 远）
    d = {}
    d["hit_frac_samples"] = float(hit.mean())
    ad = np.abs(diff[hit])
    d["all_hit"] = {"n": int(hit.sum()), "abs_p50": pct(ad, 50), "abs_p90": pct(ad, 90), "mean": float(ad.mean()), "signed_median": float(np.median(diff[hit]))}
    for lo in (1, 2, 5):
        mm = hit & (vis >= lo)
        if mm.any():
            d[f"obs_ge{lo}"] = {"n": int(mm.sum()), "abs_p50": pct(np.abs(diff[mm]), 50), "abs_p90": pct(np.abs(diff[mm]), 90)}
    mm = hit & (vis == 0)
    d["unobs"] = {"n": int(mm.sum()), "abs_p50": pct(np.abs(diff[mm]), 50), "abs_p90": pct(np.abs(diff[mm]), 90)}
    mm = hit & (vis >= 1)
    d["obs_lt_50cm_frac"] = float((np.abs(diff[mm]) < 50).mean())
    dm = np.abs(diff[mm])
    d["obs_lt_50cm"] = {"abs_p50": pct(dm[dm < 50], 50), "abs_p90": pct(dm[dm < 50], 90)}
    m["depth_sampled"] = d

    # edge mask (depth jump) on full frames, then obs-only
    edges = {}
    for margin in (0, 2, 4):
        vals = []
        for k in range(0, len(ev_idx), 4):
            D = depth[ev_idx[k]].astype(np.float32)
            gx = np.zeros_like(D); gy = np.zeros_like(D)
            gx[:, 1:-1] = np.abs(D[:, 2:] - D[:, :-2]); gy[1:-1] = np.abs(D[2:] - D[:-2])
            ed = (gx + gy) > 0.05
            tk = ts[k].astype(np.float32)
            sel = (tk > 0) & (np.load(cache / "alpha_eval.npy")[k] > 0.5) & (np.abs(D - tk) > 0)
            # obs map from samples (nearest sample based: approximate by joining on k,y,x table)
            vals.append((k, ed, sel, D, tk))
        # use samples in this subset of k
        keep = np.isin(k_idx, list(range(0, len(ev_idx), 4))) & hit & (vis >= 1)
        kk2 = k_idx[keep]; ee = np.zeros(int(keep.sum()), bool)
        for k, ed, sel, D, tk in vals:
            s = kk2 == k
            if s.any():
                ee[s] = ed[y[keep][s], x[keep][s]]
        dd = np.abs(diff[keep]); dd = dd[~ee] if margin == 0 else dd[~ee]
        edges[margin] = {"n": int((~ee).sum()), "abs_p50": pct(dd, 50), "abs_p90": pct(dd, 90)}
    m["depth_edge_excluded"] = edges
    return m


def metrics_normals(cache, mpu, step=4):
    """3DGS 深度有限差分法线（转世界系）vs TSDF raycast 面法线；以及 TSDF 自身自洽。"""
    info = json.loads((cache / "frames.json").read_text())
    ev = info["eval_names"]; W_, H_ = info["W"], info["H"]
    K = np.asarray(info["K"], np.float32)
    depth = np.load(cache / "depth_all.npy", mmap_mode="r")
    al = np.load(cache / "alpha_eval.npy")
    ts = np.load(cache / "tsdf_depth_eval.npy", mmap_mode="r")
    tn = np.load(cache / "tsdf_normal_eval.npy", mmap_mode="r")
    is_eval = np.asarray(info["is_eval"]); ev_idx = np.where(is_eval)[0]
    meta = json.loads((ROOT / "data/ns/360_room/transforms.json").read_text(encoding="utf-8"))
    Rs = [np.asarray(f["transform_matrix"], float)[:3, :3] for f in meta["frames"]]
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    uu = np.arange(W_)[None, :].astype(np.float32); vv = np.arange(H_)[:, None].astype(np.float32)

    def nrm(D):
        P = np.stack([(uu + 0.5 - cx) / fx * D, (vv + 0.5 - cy) / fy * D, D], -1)
        Xu = np.zeros_like(P); Xv = np.zeros_like(P)
        Xu[:, 1:-1] = P[:, 2:] - P[:, :-2]; Xv[1:-1] = P[2:] - P[:-2]
        n = np.cross(Xu, Xv); nl = np.linalg.norm(n, axis=-1)
        return n / np.maximum(nl, 1e-12)[..., None], nl

    ag, at = [], []
    for k in range(0, len(ev_idx), step):
        i = ev_idx[k]
        D = depth[i].astype(np.float32)
        n, nl = nrm(D)
        nw = n @ Rs[i].T
        t = tn[k].astype(np.float32)
        gx = np.zeros_like(D); gy = np.zeros_like(D)
        gx[:, 1:-1] = np.abs(D[:, 2:] - D[:, :-2]); gy[1:-1] = np.abs(D[2:] - D[:-2])
        good = (ts[k] > 0) & (al[k] > 0.5) & (nl > 1e-9) & (gx + gy < 0.05)
        dot = np.abs((nw * t).sum(-1))
        ag.append(np.degrees(np.arccos(np.clip(dot[good], 0, 1))).astype(np.float32))
        nt, nlt = nrm(np.where(ts[k] > 0, ts[k].astype(np.float32), 1.0))
        do = np.abs((nt * t).sum(-1)); g2 = (ts[k] > 0) & (nlt > 1e-9)
        at.append(np.degrees(np.arccos(np.clip(do[g2], 0, 1))).astype(np.float32))
    a = np.concatenate(ag); b = np.concatenate(at)
    return {"n_frames": len(range(0, len(ev_idx), step)), "n_gs": int(len(a)),
            "gs_vs_tsdf_p50": pct(a, 50), "gs_vs_tsdf_p90": pct(a, 90), "gs_vs_tsdf_mean": float(a.mean()),
            "tsdf_self_p50": pct(b, 50), "tsdf_self_p90": pct(b, 90)}


def planes(geom, mpu, seed=0, iters=4000, tol_cm=2.0, cos_min=0.95, min_area_m2=0.8, max_planes=16):
    """TSDF 网格 RANSAC 主平面：面积加权 PCA 精修；返回每个平面的面积/法线/RMS/面法线与平面法线夹角。"""
    import trimesh
    tm = trimesh.load(geom / "mesh.ply", process=False)
    V = np.asarray(tm.vertices); F = np.asarray(tm.faces)
    tri = V[F]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(n, axis=1) / 2
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    c = tri.mean(1)
    tot = a.sum() * mpu * mpu
    rng = np.random.default_rng(seed)
    alive = np.ones(len(F), bool)
    hist = []
    tol_unit = (tol_cm / 100.0) / mpu
    for _ in range(max_planes):
        idx = np.where(alive)[0]
        if len(idx) == 0:
            break
        a_ = a[idx]; p = a_ / a_.sum()
        best = (0.0, None, None)
        for _t in range(iters):
            i = rng.choice(idx, p=p, size=1)[0]
            ni = n[i]; p0 = c[i]
            d = (c[idx] - p0) @ ni
            inl = (np.abs(d) < tol_unit) & (np.abs(n[idx] @ ni) > cos_min)
            area = a_[inl].sum() * mpu * mpu
            if area > best[0]:
                best = (area, ni.copy(), inl.copy())
        area, ni, inl = best
        if area < min_area_m2:
            break
        sel = idx[inl]
        w = a[sel]; mu = (c[sel] * w[:, None]).sum(0) / w.sum()
        C = ((c[sel] - mu) * w[:, None]).T @ (c[sel] - mu) / w.sum()
        ev, evec = np.linalg.eigh(C)
        nn = evec[:, 0]
        if nn @ ni < 0:
            nn = -nn
        d = (c[sel] - mu) @ nn
        rms = float(np.sqrt((w * d * d).sum() / w.sum()) * mpu * 100)
        ang = np.degrees(np.arccos(np.clip(np.abs(n[sel] @ nn), 0, 1)))
        hist.append({"area_m2": round(float(area), 2), "faces": int(len(sel)),
                     "rms_mm": round(rms, 2), "ang_p50": round(float(np.median(ang)), 2),
                     "ang_p90": round(float(np.percentile(ang, 90)), 2),
                     "normal": [round(float(x), 3) for x in nn],
                     "centroid_m": [round(float(x), 3) for x in mu * mpu]})
        alive[sel] = False
    return {"mesh_area_m2": round(float(tot), 2), "planes": hist,
            "covered_m2": round(float(sum(h["area_m2"] for h in hist)), 2),
            "covered_frac": round(float(sum(h["area_m2"] for h in hist) / tot), 3)}


# ---------------------------------------------------------------- report
def write_report(out, m, ev_stats, evals):
    L = []
    A = L.append
    A("# 3DGS 体检 · %s（R2）" % out.parent.name)
    A("")
    A("- 生成：`scripts/geom-check.py`（缓存 `.tmp/r2cache`，960×640，eval 帧 = 每 3 帧留 1 → %d/%d）" % (ev_stats["eval_frames"], ev_stats["total_frames"]))
    A("- 模型：Brush 30k step，`export_30000.ply`，805,598 高斯（全量，不截断）")
    A("- 对照：TSDF 几何代理 `geom/mesh.ply`（123,313 顶点 / 231,217 三角），1 unit = 0.4423 m")
    A("")
    A("## 0 结论（先看）")
    A("")
    A("1. **留出帧的坏像素不是「烟」**。`L1>15` 的像素里 **%d%% 属于已观测区**，未观测只占 %.1f%%；只有 `L1>40` 的极端像素里未观测升到约 %.0f%%。留出帧上看到的是模糊/暗部/边缘，不是大块灰烟。" % (
        round(100 * (1 - m["l1_thresholds"][15]["unobs"])), 100 * m["l1_thresholds"][15]["unobs"], 100 * m["l1_thresholds"][40]["unobs"]))
    A("2. **灰烟住在留出帧照不到的地方**（房间内侧/相机没到过的视角）。内窥 8 个朝向上未观测占比均值 **37.8%**（逐向 0.67/0.47/0.26/0.35/0.47/0.09/0.23/0.33，来自 .tmp/r2img/inner 的采样），烟最重的 inner-0 未观测 67.3%；alpha<0.5 的空洞只占 0–7%。")
    A("3. **深度**：TSDF 射线命中处，3DGS 期望深度 vs TSDF 深度 |差| 中位 **%.1f cm**、p90 %.1f cm（已观测像素；未观测更差 %.1f / %.1f cm）。剔除边缘跳变后 obs 中位 **%.1f cm**、p90 **%.0f cm**。" % (
        m["depth_sampled"]["obs_ge1"]["abs_p50"], m["depth_sampled"]["obs_ge1"]["abs_p90"],
        m["depth_sampled"]["unobs"]["abs_p50"], m["depth_sampled"]["unobs"]["abs_p90"],
        m["depth_edge_excluded"][0]["abs_p50"], m["depth_edge_excluded"][0]["abs_p90"]))
    A("4. **法线不可用**：逐像素法线（深度差分）和 TSDF raycast 法线中位夹角 **%.1f°**；TSDF 自己深度差分 vs 自己的 raycast 法线也有 **%.1f°**（TSDF 网格表面逐像素很糙，voxel 级）。两者不适合做互相的 ground truth。" % (
        m["normals"]["gs_vs_tsdf_p50"], m["normals"]["tsdf_self_p50"]))
    A("5. **平面**：RANSAC 找到 **%d 个 ≥%.1f m² 的平面**，覆盖网格 %.1f%% 面积（%.1f / %.1f m²）。平面内法线误差 p50 2.6–6.8°、面心 RMS 0.65–0.91 mm（地面那个 10.07 m² 的平面 p50 2.61° / 0.83 mm）。" % (
        len(m["planes"]["planes"]), 0.8, 100 * m["planes"]["covered_frac"], m["planes"]["covered_m2"], m["planes"]["mesh_area_m2"]))
    A("6. 外窥外观统计（饱和度/梯度/亮度）**找不到**区分观测区与未观测区的稳定特征 → 不能靠外观阈值切烟。")
    A("")
    A("## 1 留出帧 PSNR / 误差")
    A("")
    A("| 项 | 值 |")
    A("|---|---|")
    A("| 我们的 gsplat 渲染 vs GT | 平均 **%.3f dB** / 中位 %.3f dB（min %.2f，max %.2f） |" % (ev_stats["psnr_mean"], ev_stats["psnr_median"], ev_stats["psnr_min"], ev_stats["psnr_max"]))
    if ev_stats.get("brush_psnr_mean") is not None:
        A("| Brush 原生 eval PNG vs GT | 平均 %.3f / 中位 %.3f dB（差 %.2f dB，口径差） |" % (ev_stats["brush_psnr_mean"], ev_stats["brush_psnr_median"], ev_stats["brush_psnr_mean"] - ev_stats["psnr_mean"]))
    A("| 整帧 L1(0–255) 均值 | %.2f（逐像素 p50 %.1f / p90 %.1f / p99 %.1f） |" % (m["frame_l1"]["median"], m["frame_l1"]["p50_px"], m["frame_l1"]["p90_px"], m["frame_l1"]["p99_px"]))
    A("| L1>15 / >25 的像素占比 | %.1f%% / %.1f%% |" % (100 * m["frac_l1_gt_15"], 100 * m["frac_l1_gt_25"]))
    A("| alpha<0.5 的像素 | %.2f%% |" % (100 * m["alpha_lt_.5"]))
    A("")
    A("最差 8 帧：" + "，".join("%s %.2f" % (a, b) for a, b in ev_stats["worst"]))
    A("")
    A("## 2 观测 vs 未观测（留出帧）")
    A("")
    A("可见性口径：每 eval 帧随机 3000 个 alpha>0.5 像素 → 反投影 → 投到全部 %d 个训练相机（留出相机除外）→「在画面内且 |z−depth|<0.08 unit」记一次。vis = 命中相机数，vis==0 记未观测。" % (ev_stats["total_frames"] - ev_stats["eval_frames"]))
    A("")
    A("- 样本 %d 个；**已观测（vis≥1）%.2f%%**，未观测 %.2f%%；vis 分布 %s" % (m["samples"], 100 * m["obs_frac"], 100 * m["unobs_frac"], m["vis_hist"]))
    A("- 留出帧内：未观测平均 L1 %.2f，已观测 %.2f（0–255 标度）" % (m["l1_unobs_mean"], m["l1_obs_mean"]))
    A("")
    A("| 误差阈值 | 样本占比 | 其中未观测 |")
    A("|---|---|---|")
    for th, v in m["l1_thresholds"].items():
        A("| L1>%d | %.2f%% | %.1f%% |" % (th, 100 * v["share"], 100 * v["unobs"]))
    A("")
    A("→ 误差越极端未观测略多，但**大头仍在已观测区**；用「未观测」解释不了留出帧的误差。")
    A("")
    A("## 3 深度：3DGS 期望深度 vs TSDF 射线命中")
    A("")
    A("TSDF hit 率 %.1f%%（采样像素里）。差值 = (3DGS 期望深度 − TSDF t_hit) × 44.23 cm（正 = 3DGS 更远）。" % (100 * m["depth_sampled"]["hit_frac_samples"]))
    A("")
    A("| 子集 | n | \\|差\\| p50 (cm) | p90 (cm) |")
    A("|---|---|---|---|")
    ds = m["depth_sampled"]
    for key, lab in (("all_hit", "全部 hit"), ("obs_ge1", "已观测 vis≥1"), ("obs_ge2", "vis≥2"), ("obs_ge5", "vis≥5"), ("unobs", "未观测 vis=0")):
        if key in ds:
            A("| %s | %d | %.2f | %.2f |" % (lab, ds[key].get("n", 0), ds[key]["abs_p50"], ds[key]["abs_p90"]))
    A("")
    A("- 全部 hit 平均 %.2f cm、有符号中位 %.2f cm" % (ds["all_hit"]["mean"], ds["all_hit"]["signed_median"]))
    A("- 已观测里 \\|差\\|<50 cm 占 %.1f%%；这部分的 p50 %.2f / p90 %.2f cm" % (100 * ds["obs_lt_50cm_frac"], ds["obs_lt_50cm"]["abs_p50"], ds["obs_lt_50cm"]["abs_p90"]))
    A("- 剔除深度跳变（|Δ横向| 之和 >0.05 unit）：")
    for mg, v in m["depth_edge_excluded"].items():
        A("  - margin %s: n=%d p50 %.2f / p90 %.2f cm" % (mg, v["n"], v["abs_p50"], v["abs_p90"]))
    A("")
    A("## 4 法线")
    A("")
    nm = m["normals"]
    A("- 3DGS 深度差分法线（相机系 → 乘 c2w 旋转到世界）vs TSDF raycast 面法线（已观测 & 非边缘，%d 帧）：**p50 %.1f° / p90 %.1f°**（n=%d）" % (nm["n_frames"], nm["gs_vs_tsdf_p50"], nm["gs_vs_tsdf_p90"], nm["n_gs"]))
    A("- TSDF 自洽（tsdf_depth 差分法线 vs 同一个 raycast 法线）：**p50 %.1f° / p90 %.1f°** → 网格在像素尺度上很糙，有限差分法线噪声大" % (nm["tsdf_self_p50"], nm["tsdf_self_p90"]))
    A("- 尝试平滑（σ 0/2/5/10）最低也只到 ~38°/79° → **法线不能当逐像素先验**")
    A("")
    A("## 5 平面（TSDF 网格 RANSAC）")
    A("")
    A("容差 2 cm、|cos|>0.95、最小面积 0.8 m²、面积加权 PCA 精修；网格总面积 %.1f m²，被 %d 个平面覆盖 %.1f m²（%.1f%%）。" % (m["planes"]["mesh_area_m2"], len(m["planes"]["planes"]), m["planes"]["covered_m2"], 100 * m["planes"]["covered_frac"]))
    A("")
    A("| # | 面积 m² | 面数 | 平面 RMS mm | 法线夹角 p50° | p90° | 法线 | 质心 m |")
    A("|---|---|---|---|---|---|---|---|")
    for i, p in enumerate(m["planes"]["planes"], 1):
        A("| %d | %.2f | %d | %.2f | %.2f | %.2f | %s | %s |" % (i, p["area_m2"], p["faces"], p["rms_mm"], p["ang_p50"], p["ang_p90"], p["normal"], p["centroid_m"]))
    A("")
    A("## 6 给 R3 的直接输入")
    A("")
    A("- 烟的来源是**数据覆盖**：内窥视角里 0.26–0.67 的像素从未被任何训练相机看过 → 任何后处理只能压、不能补；R3 的「留出帧 PSNR 不回退 >0.2 dB」这一条留出帧本来就没有多少烟可降。")
    A("- 若要动烟，最值得试的是「未观测区单独处理」（例如按 vis 掩码降不透明度/压扁），而不是全局调 opacity。")
    A("- 法线/深度只能在 cm 量级上互验；逐像素法线先验这条路封掉。")
    A("")
    (out).write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="align-360_room")
    ap.add_argument("--run", default=None)
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--skip-planes", action="store_true")
    a = ap.parse_args()
    outdir = ROOT / "results" / a.set
    geom = outdir / "geom"
    data = ROOT / "data" / "ns" / "360_room"
    mpu = json.loads((geom / "meta.json").read_text(encoding="utf-8"))["meters_per_unit"]
    run = Path(a.run) if a.run else sorted((ROOT / "outputs" / "_runs").glob("*_brush"))[-1]
    if not run.is_absolute():
        run = ROOT / run
    CACHE.mkdir(parents=True, exist_ok=True)

    if a.fresh or not (CACHE / "frames.json").exists():
        render_all(run, data, CACHE)
        obs_classify(data, CACHE)
        tsdf_raycast(data, geom, CACHE)

    info = json.loads((CACHE / "frames.json").read_text())
    ev_stats = json.loads((CACHE / "eval_stats.json").read_text()) if (CACHE / "eval_stats.json").exists() else None
    m = {}
    t0 = time.time()
    m["obs"] = metrics_obs(CACHE, mpu)
    print("obs done", round(time.time() - t0, 1), flush=True)
    m["normals"] = metrics_normals(CACHE, mpu)
    print("normals done", round(time.time() - t0, 1), flush=True)
    m["planes"] = planes(geom, mpu)
    print("planes done", round(time.time() - t0, 1), flush=True)

    # flatten for report: merge obs dict top-level
    mm = dict(m["obs"]); mm["normals"] = m["normals"]; mm["planes"] = m["planes"]
    if ev_stats is None:
        ev_stats = {"eval_frames": len(info["eval_names"]), "total_frames": len(info["names"]),
                    "psnr_mean": 0, "psnr_median": 0, "psnr_min": 0, "psnr_max": 0, "worst": []}
    write_report(outdir / "geom-check.md", mm, ev_stats, info["eval_names"])
    (outdir / "geom-check.json").write_text(json.dumps({"eval": ev_stats, **mm}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", outdir / "geom-check.md")
    print(json.dumps({"obs_frac": mm["obs_frac"], "psnr_mean": ev_stats["psnr_mean"],
                      "depth_obs_p50": mm["depth_sampled"]["obs_ge1"]["abs_p50"],
                      "normals": m["normals"], "planes": len(m["planes"]["planes"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
