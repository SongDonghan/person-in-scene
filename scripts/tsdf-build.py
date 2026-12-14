"""阶段 1 几何代理：多视 DP2 深度 + COLMAP 位姿 → TSDF → mesh（写深度 / 落地 / 碰撞的唯一权威）。

为什么需要逐帧校正：DP2 是单目相对深度，全局 scale（comp/depth.json 的 2.07）只是把
单帧锚到场景单位；311 帧逐帧比值的 p10–p90 在 0.80–1.39，直接融合会把墙抹成 20–40 cm
厚的壳。这里先用 COLMAP 稀疏点云给每帧拟合 z = a·d + b（鲁棒裁剪三轮），把系统性
偏差压到中位 2–3 %，再做 TSDF 融合。

为什么不用 ScalableTSDFVolume：本机 open3d 0.20.0 的该实现在合成平面上也返回 0 个
三角形（静默失败），UniformTSDFVolume 正常。房间包围盒（稀疏点 p1–p99）在 3 cm 体素下
约 12 M 格，显存/内存都够，所以用定长体素场。

用法（仓库根目录）：
    .venv/Scripts/python.exe scripts/tsdf-build.py \
        --composite results/align-360_room/composite.json \
        --out results/align-360_room/geom --voxel-cm 3

产物：
    mesh.ply / mesh.glb     可视化与外部工具
    mesh.bin                运行时 z-prepass（见下 format 注释）
    meta.json               融合统计、逐帧校正表、深度一致性验收
    lod.json                运行时索引（体素、包围盒、地面、LOD 入口）
    plan.png                俯视高度图（快速看房间轮廓有没有塌）

mesh.bin 布局（小端）：
    magic  b"NSM1"
    u32    version = 1
    u32    vertex_count
    u32    index_count
    u32    flags     bit0 = 有法线，bit1 = 有顶点色
    f32[6] bounds    minx,miny,minz,maxx,maxy,maxz
    f32[3*N]        positions
    f32[3*N]        normals   （flags bit0）
    u8 [3*N]        colors    （flags bit1，sRGB）
    u32[3*F]        indices
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import struct
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / rel)
    mod = importlib.util.module_from_spec(spec)          # type: ignore[union-attr]
    spec.loader.exec_module(mod)                        # type: ignore[union-attr]
    return mod


def load_frames(data: Path):
    tf = json.loads((data / "transforms.json").read_text(encoding="utf-8"))
    w, h = int(tf["w"]), int(tf["h"])
    fx = float(tf.get("fl_x") or 0)
    fy = float(tf.get("fl_y") or fx)
    cx = float(tf.get("cx") or (w - 1) * 0.5)
    cy = float(tf.get("cy") or (h - 1) * 0.5)
    out = []
    for f in tf.get("frames") or []:
        m = np.array(f["transform_matrix"], dtype=np.float64).reshape(4, 4)
        out.append({
            "path": data / f["file_path"],
            "name": Path(f["file_path"]).stem,
            "c2w": m,
            "fx": float(f.get("fl_x") or fx),
            "fy": float(f.get("fl_y") or fy),
            "cx": float(f.get("cx") or cx),
            "cy": float(f.get("cy") or cy),
            "w": int(f.get("w") or w),
            "h": int(f.get("h") or h),
        })
    return out


def project(points_w: np.ndarray, fr: dict):
    """世界点 → 该帧像素 + 沿光轴深度（场景单位，与 DP2 深度同向）。"""
    w2c = np.linalg.inv(fr["c2w"])
    p = points_w @ w2c[:3, :3].T + w2c[:3, 3]
    z = -p[:, 2]                       # 相机朝 -z，与 dp2-depth.py 的 d=-q[:,2] 一致
    u = p[:, 0] / np.maximum(z, 1e-6) * fr["fx"] + fr["cx"]
    v = -p[:, 1] / np.maximum(z, 1e-6) * fr["fy"] + fr["cy"]
    return u, v, z


def fit_affine(fr: dict, depth_raw: np.ndarray, scale: float, pts: np.ndarray):
    """鲁棒拟合 z_sparse ≈ a·(depth_raw·scale) + b；点太少或病态时退回全局 scale。"""
    u, v, z = project(pts, fr)
    ok = (z > 0.3) & (z < 80.0) & (u >= 0) & (u < fr["w"]) & (v >= 0) & (v < fr["h"])
    if ok.sum() < 50:
        return 1.0, 0.0, 0.0, int(ok.sum()), "few"
    ui = np.clip(u[ok].astype(np.int64), 0, fr["w"] - 1)
    vi = np.clip(v[ok].astype(np.int64), 0, fr["h"] - 1)
    d = depth_raw[vi, ui].astype(np.float64) * scale
    m = np.isfinite(d) & (d > 0.3)
    if m.sum() < 50:
        return 1.0, 0.0, 0.0, int(m.sum()), "few"
    zz, dd = z[ok][m], d[m]
    A = np.c_[dd, np.ones_like(dd)]
    coef, *_ = np.linalg.lstsq(A, zz, rcond=None)
    res = zz - A @ coef
    for _ in range(3):                 # 裁掉 20 % 残差最大的点（边缘、遮挡、动态物）
        keep = np.abs(res) <= np.percentile(np.abs(res), 80.0)
        if keep.sum() < 50:
            break
        coef, *_ = np.linalg.lstsq(A[keep], zz[keep], rcond=None)
        res = zz - A @ coef
    a, b = float(coef[0]), float(coef[1])
    if not (0.3 < a < 3.0) or abs(b) > 5.0:
        return 1.0, 0.0, 0.0, int(m.sum()), "reject"
    med = float(np.median(zz))
    rel = float(np.median(np.abs(res)) / max(med, 1e-6))
    return a, b, rel, int(m.sum()), "ok"


def bilateral(d: np.ndarray, valid: np.ndarray, radius: int = 1, sigma_s: float = 1.2,
              sigma_r: float = 0.02):
    """深度域联合双边：只在 valid 内取邻域，按深度差压权，保住门窗边不被抹圆。"""
    if radius <= 0 or not valid.any():
        return d
    wsum = np.zeros_like(d, dtype=np.float32)
    acc = np.zeros_like(d, dtype=np.float32)
    h, w = d.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            ys = slice(max(dy, 0), h + min(dy, 0))
            xs = slice(max(dx, 0), w + min(dx, 0))
            ys2 = slice(max(-dy, 0), h + min(-dy, 0))
            xs2 = slice(max(-dx, 0), w + min(-dx, 0))
            nb = d[ys2, xs2]
            nbv = valid[ys2, xs2]
            diff = np.abs(nb - d[ys, xs])
            wgt = np.exp(-(dx * dx + dy * dy) / (2.0 * sigma_s * sigma_s)
                         - (diff * diff) / (2.0 * sigma_r * sigma_r)) * nbv
            acc[ys, xs] += wgt * nb
            wsum[ys, xs] += wgt
    out = np.where(wsum > 1e-6, acc / np.maximum(wsum, 1e-6), d).astype(np.float32)
    out[~valid] = 0.0
    return out


def neighbor_lists(frames, k: int = 6, min_base: float = 0.15, max_base: float = 3.0):
    """按相机中心距离取邻居，要求基线不太小（太小视差不够）、不太大（太大遮挡多）。"""
    pos = np.array([f["c2w"][:3, 3] for f in frames])
    out = []
    for i in range(len(frames)):
        dist = np.linalg.norm(pos - pos[i], axis=1)
        order = np.argsort(dist)
        picked = [int(j) for j in order if j != i and min_base <= dist[j] <= max_base][:k]
        out.append(picked)
    return out


def multiview_masks(frames, corr, metric_depths, scale: float, neighbors, thresh: float,
                    min_votes: int):
    """把每帧深度投到邻居视角做一致性投票；票数不足的像素视为「单视幻觉」，不融合。"""
    masks = []
    t0 = time.time()
    for i, fr in enumerate(frames):
        d = metric_depths[i]
        valid = d > 0
        if not neighbors[i] or valid.sum() < 1000:
            masks.append(valid)
            continue
        vv, uu = np.nonzero(valid)
        z = d[vv, uu].astype(np.float32)
        x = (uu.astype(np.float32) - fr["cx"]) / fr["fx"] * z
        y = -(vv.astype(np.float32) - fr["cy"]) / fr["fy"] * z
        cam_pts = np.stack([x, y, -z], 1)                      # 相机朝 -z
        world = cam_pts @ fr["c2w"][:3, :3].T + fr["c2w"][:3, 3]
        votes = np.zeros(len(z), dtype=np.int16)
        for j in neighbors[i]:
            if corr[j]["how"] != "ok":
                continue
            u, v, zj = project(world, frames[j])
            ok = (zj > 0.2) & (u >= 0) & (u < frames[j]["w"] - 1) & (v >= 0) & (v < frames[j]["h"] - 1)
            if not ok.any():
                continue
            ui = np.clip(np.rint(u[ok]).astype(np.int64), 0, frames[j]["w"] - 1)
            vi = np.clip(np.rint(v[ok]).astype(np.int64), 0, frames[j]["h"] - 1)
            dn = metric_depths[j][vi, ui]
            hit = (dn > 0) & (np.abs(dn - zj[ok]) / np.maximum(zj[ok], 1e-6) < thresh)
            votes[ok] += hit.astype(np.int16)
        keep = np.zeros(valid.shape, dtype=bool)
        keep[vv, uu] = votes >= min_votes
        masks.append(keep)
        if (i + 1) % 50 == 0 or i + 1 == len(frames):
            print("  一致性 %d/%d 帧 · %.0f s" % (i + 1, len(frames), time.time() - t0), flush=True)
    kept = sum(int(m.sum()) for m in masks)
    total = sum(int(f["w"] * f["h"]) for f in frames)
    print("  一致性投票后保留 %.1f%% 像素（阈值 %.2f，至少 %d 票）"
          % (100.0 * kept / max(total, 1), thresh, min_votes))
    return masks


def main() -> int:
    for stream in (sys.stdout, sys.stderr):      # GBK 控制台装不下 ³/×，统一走 UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="阶段 1 几何代理：多视深度 → TSDF → mesh")
    ap.add_argument("--composite", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voxel-cm", type=float, default=3.0)
    ap.add_argument("--trunc-cm", type=float, default=0.0, help="0 = 3×体素")
    ap.add_argument("--depth-dir", default="", help="逐帧 depth .npy 缓存目录")
    ap.add_argument("--margin-cm", type=float, default=20.0, help="包围盒外扩")
    ap.add_argument("--max-frames", type=int, default=0)
    ap.add_argument("--min-component", type=int, default=2000, help="小于该三角形数的连通块剔除")
    ap.add_argument("--no-align", action="store_true", help="跳过逐帧仿射校正（对照用）")
    ap.add_argument("--no-consist", action="store_true", help="跳过深度滤波与多视一致性（对照用）")
    ap.add_argument("--consist-thresh", type=float, default=0.06, help="邻居深度相对误差阈值")
    ap.add_argument("--consist-votes", type=int, default=2, help="至少几帧同意才融合")
    ap.add_argument("--consist-neighbors", type=int, default=6, help="每帧参与投票的邻居数")
    args = ap.parse_args()

    import open3d as o3d
    from PIL import Image

    t_all = time.time()
    comp_path = Path(args.composite).resolve()
    comp = json.loads(comp_path.read_text(encoding="utf-8"))
    data = (ROOT / comp["scene"]["dataset"]).resolve()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    mpu = float(comp["scale"]["meters_per_unit"])          # 1 场景单位 = mpu 米
    scale = json.loads((comp_path.parent / "comp" / "depth.json").read_text(encoding="utf-8"))["scale"]
    depth_dir = Path(args.depth_dir) if args.depth_dir else comp_path.parent / "comp" / "fused" / "frames"

    frames = load_frames(data)
    if args.max_frames:
        frames = frames[: args.max_frames]
    missing = [f["name"] for f in frames if not (depth_dir / (f["name"] + "-depth.npy")).exists()]
    if missing:
        raise SystemExit("缺 %d 帧深度缓存，首例 %s（先跑 dp2-fuse.py）" % (len(missing), missing[0]))

    vox_unit = (args.voxel_cm / 100.0) / mpu
    trunc_unit = ((args.trunc_cm or args.voxel_cm * 3.0) / 100.0) / mpu
    trunc_unit = max(trunc_unit, vox_unit * 1.5)

    sm = _load("scene_meta", "scene-meta.py")
    pts, _rgb = sm.read_ply(ROOT / comp["scene"]["points"])
    lo = np.percentile(pts, 1.0, axis=0)
    hi = np.percentile(pts, 99.0, axis=0)
    margin = (args.margin_cm / 100.0) / mpu
    lo, hi = lo - margin, hi + margin
    side = float(np.max(hi - lo))
    origin = (lo + hi) * 0.5 - side * 0.5
    res = int(math.ceil(side / vox_unit))
    vox_unit = side / res                                   # 实际体素边长
    print("场景 %s" % data.name)
    print("  包围盒 %.1f×%.1f×%.1f 单位（%.2f×%.2f×%.2f m）· 立方体边长 %.2f 单位"
          % (*(hi - lo), *((hi - lo) * mpu), side))
    print("  体素 %.2f cm（%.4f 单位）· 截断 %.1f cm · 分辨率 %d³ = %.1f M 格 · 约 %.0f MB"
          % (args.voxel_cm, vox_unit, trunc_unit * mpu * 100, res, res ** 3 / 1e6, res ** 3 * 11 / 1e6))

    # ---- 1. 逐帧仿射校正 ----
    t0 = time.time()
    corr = []
    for i, fr in enumerate(frames):
        raw = np.load(depth_dir / (fr["name"] + "-depth.npy"))
        a, b, rel, n, how = fit_affine(fr, raw, scale, pts)
        corr.append({"i": i, "name": fr["name"], "a": a, "b": b, "rel": rel, "n": n, "how": how})
        if (i + 1) % 50 == 0 or i + 1 == len(frames):
            print("  校正 %d/%d 帧 · %.0f s" % (i + 1, len(frames), time.time() - t0), flush=True)
    okc = [c for c in corr if c["how"] == "ok"]
    rels = np.array([c["rel"] for c in okc]) if okc else np.array([0.0])
    print("  校正：%d/%d 帧可用 · 中位相对残差 %.3f · p90 %.3f"
          % (len(okc), len(corr), float(np.median(rels)), float(np.percentile(rels, 90))))

    # ---- 2. 深度滤波 + 多视一致性（压 p90 尾部与墙面碎壳）----
    t0 = time.time()
    metric = []
    for i, (fr, c) in enumerate(zip(frames, corr)):
        raw = np.load(depth_dir / (fr["name"] + "-depth.npy")).astype(np.float32) * scale
        d = raw * c["a"] + c["b"]
        d[~np.isfinite(d)] = 0.0
        d[(d <= 0.2) | (d > 2.0 * side)] = 0.0
        if not args.no_consist and c["how"] == "ok":
            d = bilateral(d, d > 0, radius=1, sigma_r=0.02 * float(np.median(d[d > 0]) if (d > 0).any() else 1.0))
        metric.append(d)
    masks = [d > 0 for d in metric]
    if not args.no_consist:
        neighbors = neighbor_lists(frames, k=args.consist_neighbors)
        masks = multiview_masks(frames, corr, metric, scale, neighbors,
                                args.consist_thresh, args.consist_votes)
    print("  预处理完成 · %.0f s" % (time.time() - t0))

    # ---- 3. TSDF 融合 ----
    t0 = time.time()
    ct = o3d.pipelines.integration.TSDFVolumeColorType.RGB8
    vol = o3d.pipelines.integration.UniformTSDFVolume(
        length=side, resolution=res, sdf_trunc=trunc_unit, color_type=ct,
        origin=origin.reshape(3, 1))
    S = np.diag([1.0, -1.0, -1.0, 1.0])       # 相机约定 y 上 / 朝 -z → 视觉 y 下 / 朝 +z
    used = 0
    skipped = 0
    for i, (fr, c) in enumerate(zip(frames, corr)):
        d = metric[i].copy()
        d[~masks[i]] = 0.0
        rgb = np.asarray(Image.open(fr["path"]).convert("RGB"))
        if rgb.shape[:2] != d.shape:
            rgb = np.asarray(Image.fromarray(rgb).resize((d.shape[1], d.shape[0]), Image.BILINEAR))
        rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
            o3d.geometry.Image(rgb), o3d.geometry.Image(d),
            depth_scale=1.0, depth_trunc=2.0 * side, convert_rgb_to_intensity=False)
        intr = o3d.camera.PinholeCameraIntrinsic(fr["w"], fr["h"], fr["fx"], fr["fy"], fr["cx"], fr["cy"])
        if c["how"] != "ok":
            skipped += 1                      # 位姿/稀疏点不足的帧不参与融合，避免拉歪墙面
            continue
        vol.integrate(rgbd, intr, S @ np.linalg.inv(fr["c2w"]))
        used += 1
        if used % 25 == 0 or i + 1 == len(frames):
            print("  融合 %d/%d 帧（跳过 %d）· %.0f s" % (used, len(frames), skipped, time.time() - t0), flush=True)
    print("  融合完成：%d 帧，%.0f s" % (used, time.time() - t0))

    # ---- 3. 提面 + 清理 ----
    t0 = time.time()
    mesh = vol.extract_triangle_mesh()
    print("  提面 %d 三角形 / %d 顶点 · %.1f s" % (len(mesh.triangles), len(mesh.vertices), time.time() - t0))
    mesh.remove_duplicated_vertices()
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    mesh.compute_vertex_normals()

    # 地面以下裁掉（TSDF 会把地板下方也填出薄壳）
    g = comp.get("ground") or {}
    n = np.asarray(g.get("normal") or [0, 1, 0], dtype=np.float64)
    nn = np.linalg.norm(n)
    n = n / nn if nn > 0 else np.array([0.0, 1.0, 0.0])
    off = float(g.get("offset_unit") or 0.0)
    v = np.asarray(mesh.vertices)
    # composite.json 的约定是「n·x + offset = 0」（人物脚点代入 ≈ 0），不是 n·x = offset
    sdist = v @ n + off
    keep = sdist > (-2.0 * args.voxel_cm / 100.0 / mpu)
    if len(v) and (~keep).any():
        mesh.remove_vertices_by_mask(~keep)
        print("  裁掉地面以下顶点 %d" % int((~keep).sum()))

    bb = o3d.geometry.AxisAlignedBoundingBox(lo, hi)
    mesh = mesh.crop(bb)
    mesh.compute_vertex_normals()

    # 连通块剔除（面积阈值换成三角形数，避免小体素下的噪声块）
    if len(mesh.triangles) > args.min_component:
        clusters, counts, _areas = mesh.cluster_connected_triangles()
        clusters = np.asarray(clusters)
        counts = np.asarray(counts)
        drop = counts[clusters] < args.min_component
        mesh.remove_triangles_by_mask(drop)
        mesh.remove_unreferenced_vertices()
        mesh.compute_vertex_normals()
        print("  连通块剔除 %d 三角形，剩 %d" % (int(drop.sum()), len(mesh.triangles)))

    # ---- 4. 验收读数 ----
    v = np.asarray(mesh.vertices)
    f = np.asarray(mesh.triangles)
    if len(f) == 0:
        raise SystemExit("TSDF 没提出任何三角形：查深度尺度或位姿约定")
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(mesh))

    rng = np.random.default_rng(0)
    probe = frames if len(frames) <= 12 else [frames[i] for i in rng.choice(len(frames), 12, replace=False)]
    val = []
    for fr in probe:
        c = corr[[x["name"] for x in corr].index(fr["name"])]
        raw = np.load(depth_dir / (fr["name"] + "-depth.npy")).astype(np.float64) * scale
        d = raw * c["a"] + c["b"]
        step = 24
        vs = np.arange(0, fr["h"], step)
        us = np.arange(0, fr["w"], step)
        vv, uu = np.meshgrid(vs, us, indexing="ij")
        dirs = np.stack([(uu - fr["cx"]) / fr["fx"],
                         -(vv - fr["cy"]) / fr["fy"],
                         -np.ones_like(uu, dtype=np.float64)], axis=-1)
        dirs = dirs @ fr["c2w"][:3, :3].T
        dn = np.linalg.norm(dirs, axis=-1, keepdims=True)
        dirs_u = dirs / dn
        orig = np.broadcast_to(fr["c2w"][:3, 3], dirs_u.shape)
        rays = np.concatenate([orig.reshape(-1, 3), dirs_u.reshape(-1, 3)], axis=1)
        t_hit = scene.cast_rays(o3d.core.Tensor(rays.astype(np.float32)))["t_hit"].numpy()
        # 欧氏距离 → 沿光轴：方向已归一化，forward 分量 = 1/|(x,y,-1)|
        t_axis = t_hit.reshape(vv.shape) / dn[..., 0]
        dsub = d[vs][:, us]
        valid = np.isfinite(dsub) & (dsub > 0.3)
        hit = np.isfinite(t_axis) & (t_axis > 0)
        both = valid & hit
        if both.sum() < 50:
            continue
        err = np.abs(t_axis[both] - dsub[both])
        rel = err / dsub[both]
        val.append({
            "frame": fr["name"],
            "pixels": int(valid.sum()),
            "hit_rate": float(hit[valid].mean()) if valid.any() else 0.0,
            "abs_rel_p50": float(np.median(rel)),
            "err_m_p50": float(np.median(err) * mpu),
            "err_m_p90": float(np.percentile(err, 90) * mpu),
        })
    if val:
        agg = {
            "frames": len(val),
            "hit_rate_p50": float(np.median([x["hit_rate"] for x in val])),
            "abs_rel_p50": float(np.median([x["abs_rel_p50"] for x in val])),
            "err_m_p50": float(np.median([x["err_m_p50"] for x in val])),
            "err_m_p90": float(np.median([x["err_m_p90"] for x in val])),
        }
    else:
        agg = {"frames": 0}

    # 地面平整度：只统计「面朝上、贴地 10 cm」的顶点，墙脚与家具侧壁不算
    sdist = v @ n + off
    nrm_v = np.asarray(mesh.vertex_normals) if mesh.has_vertex_normals() else None
    floorish = (np.abs(nrm_v @ n) > 0.85) if nrm_v is not None else np.ones(len(v), dtype=bool)
    band = (np.abs(sdist) < (0.10 / mpu)) & floorish
    ground = {"normal": n.tolist(), "offset_unit": off, "band_vertices": int(band.sum())}
    if band.sum() > 100:
        sd = sdist[band]
        ground["rms_m"] = float(np.sqrt(np.mean(sd ** 2)) * mpu)
        ground["p95_m"] = float(np.percentile(np.abs(sd), 95) * mpu)
        ground["area_m2"] = float(band.sum() * (vox_unit * mpu) ** 2)
    else:
        ground["rms_m"] = None

    # ---- 5. 导出 ----
    colors = None
    if mesh.has_vertex_colors():
        colors = np.clip(np.asarray(mesh.vertex_colors) * 255.0, 0, 255).astype(np.uint8)
    nrm = np.asarray(mesh.vertex_normals).astype(np.float32) if mesh.has_vertex_normals() else None

    o3d.io.write_triangle_mesh(str(out / "mesh.ply"), mesh, write_vertex_colors=colors is not None)

    bounds = np.concatenate([v.min(0), v.max(0)]).astype(np.float32)
    flags = (1 if nrm is not None else 0) | (2 if colors is not None else 0)
    with open(out / "mesh.bin", "wb") as fh:
        fh.write(b"NSM1")
        fh.write(struct.pack("<IIII", 1, len(v), len(f), flags))
        fh.write(bounds.tobytes())
        fh.write(np.ascontiguousarray(v, dtype=np.float32).tobytes())
        if nrm is not None:
            fh.write(np.ascontiguousarray(nrm, dtype=np.float32).tobytes())
        if colors is not None:
            fh.write(np.ascontiguousarray(colors, dtype=np.uint8).tobytes())
        fh.write(np.ascontiguousarray(f.reshape(-1), dtype=np.uint32).tobytes())

    try:
        import trimesh
        tm = trimesh.Trimesh(vertices=v, faces=f, vertex_colors=colors, process=False)
        tm.export(out / "mesh.glb")
    except Exception as exc:                      # 可视化是附赠品，不该让主产物失败
        print("  glb 导出跳过：%s" % exc)

    meta = {
        "source": "tsdf-build",
        "scene": comp["scene"]["dataset"],
        "composite": str(comp_path.relative_to(ROOT)).replace("\\", "/"),
        "meters_per_unit": mpu,
        "scale": scale,
        "voxel_cm": args.voxel_cm,
        "voxel_unit": vox_unit,
        "trunc_cm": trunc_unit * mpu * 100,
        "resolution": res,
        "side_unit": side,
        "origin": origin.tolist(),
        "frames_total": len(frames),
        "frames_used": used,
        "frames_skipped": skipped,
        "align": {
            "method": "affine-robust" if not args.no_align else "none",
            "ok": len(okc),
            "abs_rel_p50": float(np.median(rels)),
            "abs_rel_p90": float(np.percentile(rels, 90)),
            "per_frame": corr,
        },
        "mesh": {
            "vertices": int(len(v)), "triangles": int(len(f)),
            "bounds": bounds.tolist(),
            "bytes_bin": int((out / "mesh.bin").stat().st_size),
        },
        "depth_check": agg,
        "ground": ground,
        "seconds": round(time.time() - t_all, 1),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    lod = {
        "version": 1,
        "mesh": "mesh.bin",
        "voxel_cm": args.voxel_cm,
        "meters_per_unit": mpu,
        "bounds": {"min": bounds[:3].tolist(), "max": bounds[3:].tolist()},
        "vertices": int(len(v)),
        "triangles": int(len(f)),
        "ground": ground,
        "lod": [{"level": 0, "mesh": "mesh.bin", "triangles": int(len(f))}],
    }
    (out / "lod.json").write_text(json.dumps(lod, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---- 6. 俯视高度图（快速看轮廓） ----
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        up = n
        ref = np.array([1.0, 0.0, 0.0]) if abs(up @ np.array([1.0, 0.0, 0.0])) < 0.9 else np.array([0.0, 0.0, 1.0])
        e1 = np.cross(up, ref); e1 /= np.linalg.norm(e1)
        e2 = np.cross(up, e1)
        x = v @ e1; y = v @ e2; hgt = (v @ up + off) * mpu
        sel = hgt < 3.2
        fig, ax = plt.subplots(figsize=(7, 7), dpi=110)
        sc = ax.scatter(x[sel], y[sel], c=np.clip(hgt[sel], 0.0, 2.5), s=0.15, cmap="viridis", linewidths=0)
        ax.set_aspect("equal"); ax.set_title("geometry proxy · height above ground (m)")
        ax.set_xlabel("m"); ax.set_ylabel("m")
        fig.colorbar(sc, ax=ax, shrink=0.8)
        fig.tight_layout(); fig.savefig(out / "plan.png"); plt.close(fig)
    except Exception as exc:
        print("  plan.png 跳过：%s" % exc)

    print("\n网格 %d 三角形 / %d 顶点 · %.1f MB"
          % (len(f), len(v), (out / "mesh.bin").stat().st_size / 1e6))
    print("深度一致性：命中 %.0f%% · abs_rel p50 %.3f · 中位误差 %.1f cm · p90 %.1f cm"
          % (agg.get("hit_rate_p50", 0) * 100, agg.get("abs_rel_p50", 0),
             agg.get("err_m_p50", 0) * 100, agg.get("err_m_p90", 0) * 100))
    print("地面：带内顶点 %d · RMS %s cm"
          % (ground["band_vertices"], "—" if ground.get("rms_m") is None else "%.2f" % (ground["rms_m"] * 100)))
    print("总耗时 %.0f s → %s" % (time.time() - t_all, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
