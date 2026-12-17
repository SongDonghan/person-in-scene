#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""多场景 baseline 体检（R2 通用版 · 不依赖 TSDF）

对每个 sentinel 场景取 Brush 最新 run 的最大 eval 目录 / 最大 export：
  1) gsplat 重渲全部相机（960 宽，高按宽高比）拿 depth，eval 帧另存 alpha / RGB
  2) 留出帧 PSNR（我方 gsplat vs 原图 LANCZOS；对照 Brush 自报的 status.psnr）
  3) 留出帧像素可见性分类（投全部训练相机；深度一致阈值 = 2% × 该点深度 z，
     相对阈值 —— 2026-12-17 改。旧版固定 tol = 2% × 中位深度在室外远区太紧，
     会把实际看过的远景判成未观测：treehill 69.1% → 78.7%）
  4) 报：未观测占比 / 未观测区 L1 / alpha 空洞率 / L1 坏像素落在未观测的比例

用法:
  .venv/Scripts/python.exe scripts/sentinel-check.py --datasets 360_room 360_bonsai 360_treehill tanks_train
  .venv/Scripts/python.exe scripts/sentinel-check.py --datasets 360_room --force
输出: results/sentinel-check/sentinel-check.json + .md, 缓存 .tmp/sentinel-check/<ds>/
"""
import argparse
import importlib.util
import json
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
W = 960
CACHE = ROOT / ".tmp" / "sentinel-check"


def load_brv():
    spec = importlib.util.spec_from_file_location("brv", ROOT / "scripts" / "brush-render-video.py")
    brv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(brv)
    return brv


def camera_matrices(meta, w, h):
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


def find_run(dataset):
    """outputs/_runs 里 data 指向该数据集、且模型是 brush 的最近一个 run。"""
    want = f"data/ns/{dataset}"
    cands = []
    for d in (ROOT / "outputs" / "_runs").glob("*_brush"):
        st = d / "status.json"
        if not st.exists():
            continue
        j = json.loads(st.read_text(encoding="utf-8"))
        if str(j.get("data", "")).replace("\\", "/").rstrip("/") == want:
            cands.append((str(j.get("updated_at", "")), d))
    if not cands:
        raise SystemExit(f"no brush run for {dataset}")
    return sorted(cands)[-1][1]


def latest_eval_dir(run):
    ds = [p for p in run.iterdir() if p.is_dir() and p.name.startswith("eval_") and p.name[5:].isdigit()]
    return max(ds, key=lambda p: int(p.name[5:])) if ds else None


def latest_export(run):
    ps = [p for p in run.iterdir() if p.name.startswith("export_") and p.suffix == ".ply"]
    return max(ps, key=lambda p: int(p.stem.split("_")[1])) if ps else None


def render_eval(dataset, run, cache):
    import torch
    from PIL import Image
    from gsplat import rasterization

    data = ROOT / "data" / "ns" / dataset
    meta = json.loads((data / "transforms.json").read_text(encoding="utf-8"))
    frames = meta["frames"]
    names = [Path(f["file_path"]).stem for f in frames]
    evd = latest_eval_dir(run)
    evals = sorted(p.stem for p in evd.glob("*.png"))
    evset = set(evals)
    is_eval = np.array([n in evset for n in names], bool)
    H = int(round(W * meta["h"] / meta["w"])) // 2 * 2
    K, vms = camera_matrices(meta, W, H)
    ev_idx = np.where(is_eval)[0]
    print(dataset, "frames", len(names), "eval", len(evals), "W,H", W, H, "eval_dir", evd.name, flush=True)

    exp = latest_export(run)
    brv = load_brv()
    s = brv.load_splats(str(exp), max_points=2000000, clip=1e9, max_radius=1e9)
    print(dataset, "splats", s["count"], "export", exp.name, flush=True)
    dev = "cuda"
    xyz = torch.as_tensor(s["xyz"], device=dev)
    quat = torch.as_tensor(s["quat"], device=dev)
    sc = torch.as_tensor(s["scale"], device=dev)
    op = torch.as_tensor(s["opacity"], device=dev)
    col = torch.as_tensor(s["sh"], device=dev)
    Kt = torch.as_tensor(K, device=dev)[None]

    n, ne = len(names), len(evals)
    depth = np.lib.format.open_memmap(cache / "depth_all.npy", mode="w+", dtype=np.float16, shape=(n, H, W))
    ae = np.lib.format.open_memmap(cache / "alpha_eval.npy", mode="w+", dtype=np.float16, shape=(ne, H, W))
    rgb_e = np.lib.format.open_memmap(cache / "rgb_eval.npy", mode="w+", dtype=np.uint8, shape=(ne, H, W, 3))
    t0 = time.time()
    ei = 0
    with torch.no_grad():
        for i, vm in enumerate(vms):
            o, a, _ = rasterization(xyz, quat, sc, op, col, torch.as_tensor(vm, device=dev)[None], Kt, W, H,
                                    sh_degree=3, render_mode="RGB+ED", rasterize_mode="classic",
                                    backgrounds=torch.zeros((1, 3), device=dev))
            depth[i] = o[0, :, :, 3].cpu().numpy().astype(np.float16)
            if is_eval[i]:
                ae[ei] = a[0, :, :, 0].cpu().numpy().astype(np.float16)
                rgb_e[ei] = (o[0, :, :, :3].clamp(0, 1).cpu().numpy() * 255 + 0.5).astype(np.uint8)
                ei += 1
            if i % 100 == 0:
                print("  render", i, round(time.time() - t0, 1), flush=True)
    depth.flush(); ae.flush(); rgb_e.flush()

    # GT + PSNR（原图 LANCZOS 缩到 W×H）
    gt_names = [Path(frames[i]["file_path"]).name for i in ev_idx]
    l1 = np.lib.format.open_memmap(cache / "l1_eval.npy", mode="w+", dtype=np.float16, shape=(ne, H, W))
    ps = []
    for k in range(ne):
        gt = np.asarray(Image.open(data / "images" / gt_names[k]).convert("RGB").resize((W, H), Image.LANCZOS), np.float32)
        ours = rgb_e[k].astype(np.float32)
        l1[k] = np.abs(ours - gt).mean(-1).astype(np.float16)
        ps.append(float(psnr(ours, gt)))
    l1.flush()
    stats = {"dataset": dataset, "run": run.name, "eval_dir": evd.name, "export": exp.name,
             "splats": int(s["count"]), "frames": n, "eval_frames": ne, "W": W, "H": H,
             "psnr_ours_mean": round(float(np.mean(ps)), 3), "psnr_ours_median": round(float(np.median(ps)), 3),
             "psnr_ours_min": round(float(np.min(ps)), 2), "psnr_ours_max": round(float(np.max(ps)), 2),
             "worst": [[evals[int(j)], round(ps[int(j)], 2)] for j in np.argsort(ps)[:6]],
             "render_s": round(time.time() - t0, 1)}
    st = json.loads((run / "status.json").read_text(encoding="utf-8"))
    stats["brush_status_psnr"] = st.get("psnr")
    stats["brush_status_step"] = st.get("step")
    stats["brush_status_total"] = st.get("total")
    (cache / "frames.json").write_text(json.dumps(
        {"names": names, "is_eval": is_eval.tolist(), "eval_names": evals, "W": W, "H": H, "K": K.tolist()},
        ensure_ascii=False), encoding="utf-8")
    (cache / "eval_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


def obs_classify(dataset, cache):
    """留出帧上采样像素 → 投全部训练相机（视锥 + 深度一致）计可见数。"""
    info = json.loads((cache / "frames.json").read_text())
    W_, H_ = info["W"], info["H"]
    K = np.asarray(info["K"], np.float32)
    is_eval = np.asarray(info["is_eval"])
    ev_idx = np.where(is_eval)[0]
    tr_idx = np.where(~is_eval)[0]
    depth = np.load(cache / "depth_all.npy", mmap_mode="r")
    al = np.load(cache / "alpha_eval.npy")
    l1 = np.load(cache / "l1_eval.npy").astype(np.float32)
    meta = json.loads((ROOT / "data" / "ns" / dataset / "transforms.json").read_text(encoding="utf-8"))
    _, vms = camera_matrices(meta, W_, H_)
    vtr = vms[tr_idx]
    inv = [np.linalg.inv(vms[i]) for i in ev_idx]
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    # 深度一致阈值：相对该点深度 2%（v1 = 固定 2%×中位深度，室外远区太紧，已废）
    med_d = float(np.median(depth[ev_idx][np.isfinite(depth[ev_idx])]))
    rel_tol = 0.02
    tol = rel_tol * med_d
    rng = np.random.default_rng(0); N = 3000
    allvis, alll1, allk = [], [], []
    alpha_lo = []
    for k in range(len(ev_idx)):
        i = ev_idx[k]
        D = depth[i].astype(np.float32); a = al[k].astype(np.float32)
        alpha_lo.append(float((a < 0.5).mean()))
        ok = (a > 0.5) & (D > 0.05) & (D < 1e4) & np.isfinite(D)
        ys, xs = np.nonzero(ok)
        if len(ys) == 0:
            continue
        if len(ys) > N:
            sel = rng.choice(len(ys), N, replace=False); ys = ys[sel]; xs = xs[sel]
        z = D[ys, xs]
        X = np.stack([(xs + 0.5 - cx) / fx * z, (ys + 0.5 - cy) / fy * z, z, np.ones_like(z)], 1).astype(np.float32)
        Pw = (inv[k] @ X.T).T
        pw = Pw[:, :3].T
        cam = vtr[:, :3, :3] @ pw + vtr[:, :3, 3:4]
        zc = cam[:, 2, :]
        u = fx * cam[:, 0, :] / np.maximum(zc, 1e-6) + cx
        v = fy * cam[:, 1, :] / np.maximum(zc, 1e-6) + cy
        valid = (zc > 0.05) & (u >= 0) & (u < W_) & (v >= 0) & (v < H_)
        ui = np.clip(np.floor(u), 0, W_ - 1).astype(np.int32)
        vi = np.clip(np.floor(v), 0, H_ - 1).astype(np.int32)
        Dt = depth[tr_idx[:, None], vi, ui].astype(np.float32)
        vis = valid & (np.abs(Dt - zc) < rel_tol * zc) & np.isfinite(Dt) & (Dt > 0.05)
        allvis.append(vis.sum(0).astype(np.int16))
        alll1.append(l1[k, ys, xs])
        allk.append(k * 1000000 + ys * W_ + xs)
    np.savez(cache / "obs_samples.npz", vis=np.concatenate(allvis), l1=np.concatenate(alll1),
             k=np.concatenate(allk), tol=tol, med_d=med_d, alpha_lo=np.float32(alpha_lo))
    vis = np.concatenate(allvis); l1s = np.concatenate(alll1)
    m = {
        "tol": float(tol), "rel_tol": rel_tol, "med_depth": float(med_d), "n_samples": int(len(vis)),
        "obs_frac": float((vis >= 1).mean()),
        "alpha_lo_mean": float(np.mean(alpha_lo)),
        "l1_mean": float(l1s.mean()), "l1_med": float(np.median(l1s)),
        "l1_obs": float(l1s[vis >= 1].mean()) if (vis >= 1).any() else None,
        "l1_unobs": float(l1s[vis == 0].mean()) if (vis == 0).any() else None,
        "bad_frac_l1_15": float((l1s > 15).mean()),
        "bad_unobs_share_l1_15": float((vis[l1s > 15] == 0).mean()) if (l1s > 15).any() else None,
        "bad_frac_l1_25": float((l1s > 25).mean()),
        "bad_unobs_share_l1_25": float((vis[l1s > 25] == 0).mean()) if (l1s > 25).any() else None,
    }
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="+", default=["360_room", "360_bonsai", "360_treehill", "tanks_train"])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    out = ROOT / "results" / "sentinel-check"
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for ds in a.datasets:
        c = CACHE / ds
        c.mkdir(parents=True, exist_ok=True)
        if a.force or not (c / "eval_stats.json").exists():
            run = find_run(ds)
            st = render_eval(ds, run, c)
        else:
            run = ROOT / "outputs" / "_runs" / json.loads((c / "eval_stats.json").read_text())["run"]
            st = json.loads((c / "eval_stats.json").read_text())
        obs = obs_classify(ds, c)
        summary[ds] = {**st, **obs}
        print(ds, json.dumps(summary[ds], ensure_ascii=False), flush=True)
        (out / "sentinel-check.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    # markdown
    lines = ["# 多场景 sentinel 体检（R2 通用版，无 TSDF）", "",
             "| 场景 | 帧/留出 | 步 | 我方 PSNR 均值/中位 | Brush 自报 | 已观测 | 未观测 L1 | alpha<0.5 | L1>15 中未观测占比 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for ds, m in summary.items():
        lines.append("| {ds} | {fr}/{ev} | {st} | {pm:.2f} / {pd:.2f} | {bp} | {ob:.1f}% | {lo} | {al:.2f}% | {bu} |".format(
            ds=ds, fr=m["frames"], ev=m["eval_frames"], st=m["brush_status_step"], pm=m["psnr_ours_mean"],
            pd=m["psnr_ours_median"], bp=m.get("brush_status_psnr"), ob=m["obs_frac"] * 100,
            lo=("%.1f" % m["l1_unobs"]) if m["l1_unobs"] is not None else "—",
            al=m["alpha_lo_mean"] * 100,
            bu=("%.1f%%" % (m["bad_unobs_share_l1_15"] * 100)) if m["bad_unobs_share_l1_15"] is not None else "—"))
    (out / "sentinel-check.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", out / "sentinel-check.md")


if __name__ == "__main__":
    main()
