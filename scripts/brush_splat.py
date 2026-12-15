"""Brush 导出 PLY 的读取与转换。

Brush 的 export_<step>.ply 是标准 3DGS 二进制 PLY（SH degree 3）：每个顶点 62 个 float，
属性顺序按字母序（f_dc_0..2、f_rest_0..44、opacity、rot_0..3、scale_0..2、x、y、z）。
本模块把「训练参数」翻译成可视化需要的东西：

    rgb     = clamp(0.2820948 * f_dc + 0.5)      # SH 直流项 → 颜色
    opacity = sigmoid(opacity)                    # 0..1
    scale   = exp(scale_0..2)                     # 世界单位（米）
    radius  = max(scale)                          # 单一半径，供点精灵 / 光栅器用

同时提供 `export_bin()`：把高斯压成 24 字节/点的紧凑二进制（xyz f32、rgb u8、
pad、radius f32、opacity u8、pad），给前端 WebGL 查看器直接上传。
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

SH_C0 = 0.28209479177387814
# 32 字节/点：xyz f32(12) | scale f32×3(12) | quat int8×4(4，w,x,y,z) | rgb u8×3 | opacity u8
# 前端的真实 3DGS 渲染器需要各向异性协方差（scale + 四元数），只给单一半径画出来就是
# 一团圆点，看着「糊」而且没有边缘。
STRIDE = 32
FMT = 3  # 二进制布局版本：meta.json 里带 fmt，前端据此拒绝旧格式（3 = 包围球取相机位）


def read_ply(path: str | Path) -> dict:
    raw = Path(path).read_bytes()
    marker = b"end_header\n"
    if marker not in raw:
        raise ValueError("不是二进制 PLY（找不到 end_header）")
    end = raw.index(marker) + len(marker)
    header = raw[:end].decode("ascii", "replace").splitlines()
    n = 0
    names: list[str] = []
    for line in header:
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "element" and parts[1] == "vertex":
            n = int(parts[2])
        elif len(parts) >= 3 and parts[0] == "property" and parts[1] == "float":
            names.append(parts[2])
    if not n:
        raise ValueError("PLY 里没有 vertex 元素")
    need = n * len(names) * 4
    if len(raw) - end < need:
        raise ValueError("PLY 数据段长度不足：header 说 %d 个顶点 / %d 个 float" % (n, len(names)))
    arr = np.frombuffer(raw[end:end + need], dtype="<f4").reshape(n, len(names))
    col = {name: arr[:, i] for i, name in enumerate(names)}

    xyz = np.stack([col["x"], col["y"], col["z"]], axis=1).astype(np.float32)
    rgb = np.stack([col["f_dc_0"], col["f_dc_1"], col["f_dc_2"]], axis=1)
    rgb = np.clip(rgb * SH_C0 + 0.5, 0.0, 1.0).astype(np.float32)
    if "opacity" in col:
        op = 1.0 / (1.0 + np.exp(-col["opacity"].astype(np.float32)))
    else:
        op = np.ones(n, dtype=np.float32)
    if {"scale_0", "scale_1", "scale_2"} <= set(col):
        scale = np.exp(np.stack([col["scale_0"], col["scale_1"], col["scale_2"]], axis=1)).astype(np.float32)
    else:
        scale = np.full((n, 3), 0.01, dtype=np.float32)
    radius = np.max(scale, axis=1).astype(np.float32)
    # 3DGS 的旋转是四元数 (w, x, y, z)，Brush 的 PLY 里就是 rot_0..rot_3 这个顺序。
    # 光栅器需要它，否则只能用各向同性圆点，视角一变就会碎成稀疏点。
    if {"rot_0", "rot_1", "rot_2", "rot_3"} <= set(col):
        quat = np.stack([col["rot_0"], col["rot_1"], col["rot_2"], col["rot_3"]], axis=1).astype(np.float32)
        quat /= np.maximum(np.linalg.norm(quat, axis=1, keepdims=True), 1e-8)
    else:
        quat = np.zeros((n, 4), np.float32)
        quat[:, 0] = 1.0
    # 完整 SH（degree 3）：视角相关的高光/反射都在这 45 个系数里。只留直流项会把
    # 镜面地板、玻璃、车漆拍平成一片死灰——这也是「糊」的一部分观感来源。
    sh = None
    rest_names = ["f_rest_%d" % i for i in range(45)]
    if all(nm in col for nm in rest_names):
        rest = np.stack([col[nm] for nm in rest_names], axis=1)  # (n, 45) 按 R/G/B 各 15 个
        sh = np.zeros((n, 16, 3), dtype=np.float32)
        sh[:, 0, :] = np.stack([col["f_dc_0"], col["f_dc_1"], col["f_dc_2"]], axis=1)
        sh[:, 1:, :] = rest.reshape(n, 3, 15).transpose(0, 2, 1)
    return {"xyz": xyz, "rgb": rgb, "opacity": op.astype(np.float32),
            "scale": scale, "radius": radius, "quat": quat, "sh": sh, "count": int(n)}


def filtered(splats: dict, min_opacity: float = 0.02, max_radius: float = 0.5) -> dict:
    keep = (splats["opacity"] >= min_opacity) & np.isfinite(splats["xyz"]).all(axis=1)
    keep &= (splats["radius"] > 0) & (splats["radius"] < max_radius)
    if not keep.any():
        keep = np.ones(splats["count"], dtype=bool)
    out = {k: (v[keep] if isinstance(v, np.ndarray) and len(v) == splats["count"] else v)
           for k, v in splats.items()}
    out["count"] = int(keep.sum())
    return out


def camera_frame(data_dir: str | Path | None) -> dict | None:
    """从 transforms.json 反推「相机围绕什么转、转多大圈」。

    高斯云的坐标是 COLMAP 尺度（任意单位），但训练相机的环半径是确定的：
    person2 的相机环半径只有 3.5，而点云里浮空长尾一直甩到 60。若拿点云分位数当包围球，
    镜头会退到 55 单位外，每颗高斯投到屏幕上不足 1 像素 —— 画面就是「一层灰雾」。
    所以包围球一律用相机位：中心取相机均值，半径取相机到中心的中位距离。
    """
    if not data_dir:
        return None
    p = Path(data_dir)
    if p.is_dir():
        p = p / "transforms.json"
    if not p.is_file():
        return None
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    pos = []
    for f in meta.get("frames") or []:
        m = np.asarray(f.get("transform_matrix"), np.float64)
        if m.shape == (4, 4):
            pos.append(m[:3, 3])
    if len(pos) < 8:
        return None
    P = np.asarray(pos)
    center = P.mean(axis=0)
    d = np.linalg.norm(P - center, axis=1)
    return {"center": center, "radius": float(np.median(d)), "n": int(len(pos))}


def camera_up(data_dir: str | Path | None) -> np.ndarray:
    """数据集相机的「上」方向：中心平面 PCA 法线，符号对齐相机自己的 up。

    3DGS 世界坐标来自 COLMAP，世界 Z 不一定是上（360_garden 差 28°）。前端飞行相机
    要是拿 Z 当 up，走两步地平线就歪了，所以把这个方向一起发给它。
    """
    up = np.array([0.0, 0.0, 1.0])
    if not data_dir:
        return up
    p = Path(data_dir)
    if p.is_dir():
        p = p / "transforms.json"
    if not p.is_file():
        return up
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return up
    pos, ups = [], []
    for f in meta.get("frames") or []:
        m = np.asarray(f.get("transform_matrix"), np.float64)
        if m.shape == (4, 4):
            pos.append(m[:3, 3])
            ups.append(m[:3, 1])
    if len(pos) < 8:
        return up
    P = np.asarray(pos)
    rel = P - P.mean(axis=0)
    _, vecs = np.linalg.eigh(rel.T @ rel)
    n = vecs[:, 0]
    n /= np.maximum(np.linalg.norm(n), 1e-9)
    if float(np.dot(n, np.asarray(ups).mean(axis=0))) < 0:
        n = -n
    return n


def frame_from_cameras(centers, ups) -> dict | None:
    """从一组相机位姿算查看器要的取景框：中心、环半径、上方向。

    splatfacto 的高斯活在 nerfstudio 的归一化空间里（相机也在这个空间），而
    transforms.json 是数据集原始坐标——两者差一个自动定向的旋转。与其去逆推那个
    旋转（试了 6 种组合都对不上，会把整个房间转 90°），不如直接用**跟高斯同一空间的
    相机**来当取景框：自洽、跟数据集格式无关。
    """
    P = np.asarray(centers, dtype=np.float64)
    U = np.asarray(ups, dtype=np.float64)
    # 少图（3~6 张）也得能算：只要 ≥2 帧就够了，PCA 在近共面的相机环上也能给出法线
    if len(P) < 2:
        return None
    center = P.mean(axis=0)
    d = np.linalg.norm(P - center, axis=1)
    rel = P - center
    _, vecs = np.linalg.eigh(rel.T @ rel)
    n = vecs[:, 0]
    n /= max(float(np.linalg.norm(n)), 1e-9)
    if float(np.dot(n, U.mean(axis=0))) < 0:
        n = -n
    return {"center": center, "radius": float(np.median(d)), "up": n, "n": int(len(P))}


def crop_tail(splats: dict, data_dir: str | Path | None = None, cam: dict | None = None,
              cam_crop: bool = True) -> dict:
    """裁掉浮空长尾（Brush / splatfacto 都有）。

    整云 p90 距离常常是真实场景的几十倍（360_garden 30k：整云 p90 400+，真花园半径 ~11）。
    中心取「高不透明度核」的中位数，只留 2.2 倍核 p85 半径内的点；有相机位姿时再按
    「相机环半径 ×6」裁一次，否则查看器里全是噪点。
    """
    core = splats["opacity"] > 0.3
    center0 = np.median(splats["xyz"][core] if core.sum() > 100 else splats["xyz"], axis=0)
    d0 = np.linalg.norm(splats["xyz"] - center0, axis=1)
    ref = core if core.sum() > 100 else np.ones(len(d0), bool)
    keep = d0 <= max(float(np.percentile(d0[ref], 85)) * 2.2, 1e-6)
    # 有相机位姿时再按「相机环半径」裁一次尾巴：6 倍环半径外的只会是浮空噪点。
    # 但这条规则只对 Brush 成立（相机在场景外围）。splatfacto 的模型空间里相机是绕着
    # 物体走的，房间/背景本来就伸得比相机环远得多（person2：相机环 0.74，点云 p50 3.2），
    # 按环半径裁会砍掉 40% 的点、画面到处是洞 —— 那边传 cam_crop=False。
    cam = cam or camera_frame(data_dir)
    if cam is not None and cam_crop:
        keep &= np.linalg.norm(splats["xyz"] - cam["center"], axis=1) <= cam["radius"] * 6.0
    if keep.sum() >= 512:
        splats = {k: (v[keep] if isinstance(v, np.ndarray) and len(v) == splats["count"] else v)
                  for k, v in splats.items()}
        splats["count"] = int(keep.sum())
    return splats


def pack_splats(splats: dict, out_dir: str | Path, max_points: int = 0,
                seed: int = 0, data_dir: str | Path | None = None,
                source: str = "", frame: dict | None = None) -> dict:
    """把已经裁好尾巴的 splats 写成 32 字节/点的 splat.bin + meta.json。

    max_points=0 表示不抽稀、全量导出（默认）。2026-12-16：此前默认 400000 是
    为弱显卡留的预览上限，但它在漫游页只显示「400000 高斯」，把用户误导成
    「模型只有 40 万高斯」——而 360_room 的 export_30000.ply 实际有 778,960 个。
    改成全量后 meta 里的 count 才是模型真实数量；max_points 也写进 meta，
    老的无此字段的 40 万缓存会被 splat_steps 判为过期并自动重转。
    """
    n = splats["count"]
    idx = np.arange(n)
    if max_points and n > max_points:
        rng = np.random.default_rng(seed)
        idx = np.sort(rng.choice(n, max_points, replace=False))
        n = max_points
    xyz = splats["xyz"][idx]
    scale = splats["scale"][idx]
    quat = splats["quat"][idx]
    rgb = (splats["rgb"][idx] * 255.0 + 0.5).astype(np.uint8)
    opacity = (splats["opacity"][idx] * 255.0 + 0.5).astype(np.uint8)

    buf = np.zeros((n, STRIDE), dtype=np.uint8)
    buf[:, 0:12] = xyz.astype("<f4").view(np.uint8).reshape(n, 12)
    buf[:, 12:24] = scale.astype("<f4").view(np.uint8).reshape(n, 12)
    buf[:, 24:28] = np.clip(np.rint(quat * 127.0), -127, 127).astype(np.int8).view(np.uint8)
    buf[:, 28:31] = rgb
    buf[:, 31] = opacity

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "splat.bin").write_bytes(buf.tobytes())
    center = np.median(xyz, axis=0)
    dist = np.linalg.norm(xyz - center, axis=1)
    up = frame["up"] if frame else camera_up(data_dir)
    cam = frame or camera_frame(data_dir)
    # 包围球优先用相机位（尺度真实、镜头不会退太远）；没有 transforms.json 才退回点云分位数
    view_center = cam["center"] if cam else center
    view_radius = (cam["radius"] * 1.25) if cam else float(np.percentile(dist, 90) * 1.2 + 1e-3)
    meta = {
        "count": int(n),
        "fmt": FMT,
        "up": [round(float(v), 4) for v in up],
        "source": source,
        "center": [round(float(v), 4) for v in view_center],
        "radius": round(float(view_radius), 4),
        "cameras": int(cam["n"]) if cam else 0,
        "ring": round(float(cam["radius"]), 4) if cam else 0.0,
        "radius_p98": round(float(np.percentile(dist, 98)), 4),
        "radius_p50": round(float(np.median(splats["radius"][idx])), 5),
        "radius_p95": round(float(np.percentile(splats["radius"][idx], 95)), 5),
        "stride": STRIDE,
        "bytes": int(buf.nbytes),
        "max_points": int(max_points or 0),
    }
    # 真实内参：/splat 页按 fov=45° 画的话视场比训练相机宽一截，叠不上原照片。
    # 带上 fl_y/h，前端就能把投影还原成拍摄当时的那台相机。
    try:
        tf = json.loads((Path(data_dir) / "transforms.json").read_text(encoding="utf-8")) if data_dir else {}
    except Exception:
        tf = {}
    if tf.get("fl_y") and tf.get("h"):
        meta["fl_y"] = round(float(tf["fl_y"]), 3)
        meta["h"] = int(tf["h"])
        meta["w"] = int(tf.get("w") or 0)
    # 初始机位：没有真实位姿时前端只能退化成「场景中心 + 1.35 半径」的一个点，那一点常常
    # 正好落在墙里；高斯屏幕半径按 1/z 放大，整面墙就被拉成长条面条（2026-12-14 实测）。
    frames = tf.get("frames") or []
    if frames:
        step = max(1, len(frames) // 32)
        views = []
        for i in range(0, len(frames), step):
            m = frames[i].get("transform_matrix")
            if m:
                views.append([round(float(v), 6) for row in m[:3] for v in row])
        if views:
            meta["views"] = views[:32]
            meta["view_count"] = len(meta["views"])
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def export_bin(ply_path: str | Path, out_dir: str | Path, max_points: int = 0,
               seed: int = 0, data_dir: str | Path | None = None) -> dict:
    splats = crop_tail(filtered(read_ply(ply_path)), data_dir)
    return pack_splats(splats, out_dir, max_points, seed, data_dir, Path(ply_path).name)


def main() -> int:
    ap = argparse.ArgumentParser(description="Brush PLY → 紧凑高斯二进制（供 WebGL 查看器）")
    ap.add_argument("ply")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-points", type=int, default=0,
                    help="最多导出多少个高斯；0=全部（默认），否则随机抽稀到该数")
    ap.add_argument("--data", default="", help="数据集目录：用来给前端算「上」方向")
    args = ap.parse_args()
    meta = export_bin(args.ply, args.out, args.max_points, data_dir=args.data)
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
