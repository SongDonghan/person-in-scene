"""给 Brush 导出的 PLY 渲染环绕视频（不依赖 nerfstudio）。

以前这里手写了一个「点精灵 + 3x3 采样 + 最近深度」的小光栅器，效果就是一团稀疏点云：
每个高斯被压成 1.2~24 px 的圆点、按像素最近深度硬切、不排序也不做 alpha 合成，
所以 400k 点铺不满屏幕、背景一块块透出来。

现在改成直接用 gsplat（nerfstudio 的 splatfacto 后端就是它）做正规 3DGS 光栅化：
EWA 投影（各向异性协方差）、按深度排序的 alpha 合成、tile 级并行。输入是 Brush PLY 里的
原样参数——xyz / scale(exp) / rot(四元数) / opacity(sigmoid) / SH 直流项颜色。

相机：绕着「高不透明度核」的中心转一圈，抬高 30°，半径来自核的 p85（裁掉浮空长尾）。
真实内参从数据集的 transforms.json 读（Brush 训练用的就是它），所以 FOV 与画幅跟训练一致。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

# gsplat 的 CUDA kernel 是预编译好的，产物在仓库内 .torch-extensions（见 docs/DEVELOPMENT.md 坑 9）。
# TORCH_EXTENSIONS_DIR 必须在 import torch 之前生效，否则会退回 C:\Users\<name>\AppData\
# Local\torch_extensions 重新编译，再撞 gsplat/cuda/_backend.py 的 shutil.rmtree() PermissionError。
ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("TORCH_EXTENSIONS_DIR", str(ROOT / ".torch-extensions"))
os.environ.setdefault("TORCH_CUDA_ARCHITECTURES", "120")
_CUDA = ROOT / "tools" / "cuda-12.8"
if _CUDA.exists():
    os.environ["CUDA_HOME"] = str(_CUDA)
    os.environ["CUDA_PATH"] = str(_CUDA)
    os.environ["PATH"] = ";".join([
        str(ROOT / ".venv" / "Scripts"), str(_CUDA / "bin"), str(_CUDA / "nvvm" / "bin"),
        os.environ.get("PATH", ""),
    ])

import numpy as np
import torch
from PIL import Image

if _CUDA.exists():
    try:  # sitecustomize 已把 CUDA_HOME 固化成系统路径，这里强制改回仓库内的那份
        from torch.utils import cpp_extension as _ce

        _ce.CUDA_HOME = str(_CUDA)
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brush_splat import read_ply, filtered  # noqa: E402

def _preload_gsplat_cuda():
    """直接挂载仓库内预编译的 gsplat_cuda.pyd，绕开 JIT。

    gsplat 1.4 的 gsplat/cuda/_backend.py 只认 gsplat_cuda.so / .lib，Windows 上产物是 .pyd，
    于是它判定「没编译过」→ shutil.rmtree(build_dir) 撞 PermissionError（受限账户写不了
    %LOCALAPPDATA%\torch_extensions），或退到重新编译要求 nvcc/cl。把 pyd 以模块名
    gsplat_cuda 载入再登记成 gsplat.csrc，_backend 的 from gsplat import csrc 就直接命中。
    """
    pyd = ROOT / ".torch-extensions" / "gsplat_cuda" / "gsplat_cuda.pyd"
    if not pyd.exists():
        return
    import importlib.util

    try:
        spec = importlib.util.spec_from_file_location("gsplat_cuda", str(pyd))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["gsplat_cuda"] = mod
        spec.loader.exec_module(mod)
        sys.modules["gsplat.csrc"] = mod
        print("[brush-video] gsplat CUDA kernel 命中仓库内缓存", flush=True)
    except Exception as exc:  # pragma: no cover
        print("[brush-video] 预载 gsplat_cuda.pyd 失败，退回 JIT：%s" % exc, flush=True)


_preload_gsplat_cuda()

try:
    from gsplat import rasterization
except Exception as exc:  # pragma: no cover
    raise SystemExit("需要 gsplat（nerfstudio 的依赖）：%s" % exc)


def load_splats(ply: str, max_points: int = 900000, clip: float = 2.2, max_radius: float = 0.5):
    # max_radius 是「单个高斯的半径上限」（场景单位）。Brush 的导出里有一小撮半径几十倍的
    # 巨型高斯（360_room：p95 0.08 但 p98 8.45），它们就是环绕视频里那层灰烟，
    # 0.5 的默认值（≈2 m）根本拦不住，拍室内要压到 0.1 量级。
    s = filtered(read_ply(ply), max_radius=max_radius)
    xyz = s["xyz"]
    # Brush 训练里留了大量浮空长尾（实测 360_garden 30k：整云 p90 距离 400+，而真正的花园半径只有 ~11）。
    # 中心用「高不透明度核」的中位数，半径用核的 p85，只保留 clip 倍半径内的点；否则镜头只能看到一片草皮。
    core = s["opacity"] > 0.3
    center = np.median(xyz[core] if core.sum() > 100 else xyz, axis=0)
    d = np.linalg.norm(xyz - center, axis=1)
    ref = core if core.sum() > 100 else np.ones(len(xyz), bool)
    radius = float(np.percentile(d[ref], 85))
    keep = d <= max(radius * clip, 1e-6)
    if keep.sum() >= 512:
        s = {k: (v[keep] if isinstance(v, np.ndarray) and len(v) == s["count"] else v)
             for k, v in s.items()}
        s["count"] = int(keep.sum())
    if s["count"] > max_points:
        rng = np.random.default_rng(0)
        idx = rng.choice(s["count"], max_points, replace=False)
        s = {k: (v[idx] if isinstance(v, np.ndarray) and len(v) == s["count"] else v)
             for k, v in s.items()}
        s["count"] = len(idx)
    s["center"] = center
    s["scene_radius"] = radius
    return s


def read_intrinsics(data_dir: str | None, out_w: int, out_h: int) -> dict:
    """从数据集的 transforms.json 取真实内参；按输出分辨率等比缩放。"""
    if data_dir:
        p = Path(data_dir)
        if p.is_dir():
            p = p / "transforms.json"
        if p.is_file():
            try:
                meta = json.loads(p.read_text(encoding="utf-8"))
                w = float(meta.get("w") or 0)
                h = float(meta.get("h") or 0)
                if w > 0 and h > 0:
                    fl = float(meta.get("fl_x") or meta.get("fl_y") or 0)
                    if fl <= 0:
                        fov = float(meta.get("camera_angle_x") or 0)
                        fl = 0.5 * w / math.tan(fov * 0.5) if fov > 0 else 0
                    if fl > 0:
                        sx = out_w / w
                        sy = out_h / h
                        return {"fx": fl * sx, "fy": float(meta.get("fl_y") or fl) * sy,
                                "cx": float(meta.get("cx") or w / 2) * sx,
                                "cy": float(meta.get("cy") or h / 2) * sy,
                                "src_w": int(w), "src_h": int(h), "source": str(p)}
            except Exception as exc:
                print("[brush-video] 读内参失败，退回 --fov：%s" % exc, flush=True)
    f = 0.5 * out_w / math.tan(math.radians(50.0) * 0.5)
    return {"fx": f, "fy": f, "cx": out_w / 2.0, "cy": out_h / 2.0,
            "src_w": out_w, "src_h": out_h, "source": "default fov 50"}


def guess_data_dir(ply: str) -> str:
    """--data 没传时，从 PLY 位置猜数据集：outputs/_runs/<run>/export_*.ply 旁边的 status.json。

    GUI 的老进程可能只传 --ply（没跟着升级），这里兜一层；拿不到就返回空串，退回包围球估轨迹。
    """
    st = Path(ply).resolve().parent / "status.json"
    try:
        meta = json.loads(st.read_text(encoding="utf-8"))
    except Exception:
        return ""
    data = str(meta.get("data") or "").strip().replace("\\", "/")
    if not data:
        return ""
    p = Path(data)
    if not p.is_absolute():
        p = ROOT / data
    return str(p) if p.is_dir() else ""


def read_poses(data_dir: str | None):
    """从 transforms.json 的相机位姿反推「这一圈绕着什么转、哪个方向是上」。

    Brush 训练用的就是这份 transforms.json，所以位姿和 PLY 在同一个坐标系里。硬把世界 Z 当上
    会翻车：360_garden 的相机中心平面法线相对 Z 偏了 28°，用 Z 当 up 画出来的地表是斜的。
    这里用中心平面的 PCA 法线当上（用相机自己的 up 定符号），环半径/高度取相机中位数。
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
    pos, ups = [], []
    for f in meta.get("frames") or []:
        m = np.asarray(f.get("transform_matrix"), np.float64)
        if m.shape != (4, 4):
            continue
        pos.append(m[:3, 3])
        ups.append(m[:3, 1])
    if len(pos) < 8:
        return None
    P = np.asarray(pos)
    U = np.asarray(ups)
    center = P.mean(axis=0)
    rel = P - center
    _, vecs = np.linalg.eigh(rel.T @ rel)
    up = vecs[:, 0]
    up /= np.maximum(np.linalg.norm(up), 1e-9)
    if float(np.dot(up, U.mean(axis=0))) < 0:
        up = -up
    axis = np.array([1.0, 0.0, 0.0]) if abs(up[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = axis - up * float(np.dot(axis, up))
    e1 /= np.maximum(np.linalg.norm(e1), 1e-9)
    e2 = np.cross(up, e1)
    h = rel @ up
    rad = np.hypot(rel @ e1, rel @ e2)
    elev = np.degrees(np.arctan2(h, np.maximum(rad, 1e-6)))
    return {
        "center": center + up * float(np.median(h)),
        "up": up, "e1": e1, "e2": e2,
        "radius": float(np.median(rad)),
        "elev": float(np.median(elev)),
        "frames": len(P),
        "tilt": float(np.degrees(np.arccos(min(1.0, abs(float(up[2])))))),
        "source": str(p),
    }


def look_at(pos, target, up=(0.0, 0.0, 1.0)):
    f = np.asarray(target, np.float64) - np.asarray(pos, np.float64)
    f /= np.linalg.norm(f)
    r = np.cross(f, np.asarray(up, np.float64))
    r /= np.linalg.norm(r)
    d = np.cross(f, r)  # OpenCV：y 朝下
    return r, d, f


def render_frame(pos, target, splats, intr, w, h, device, exposure=1.0, bg=(8, 8, 12),
                 up=(0.0, 0.0, 1.0), gamma=1.0, rasterize_mode="classic"):
    r, d, f = look_at(pos, target, up=up)
    R = np.stack([r, d, f], axis=1)  # 相机三轴在世界系下（列向量）
    vm = np.eye(4, dtype=np.float32)
    vm[:3, :3] = R.T
    vm[:3, 3] = -R.T @ np.asarray(pos, np.float64)

    K = np.array([[intr["fx"], 0.0, intr["cx"]],
                  [0.0, intr["fy"], intr["cy"]],
                  [0.0, 0.0, 1.0]], dtype=np.float32)
    if splats.get("sh") is not None:
        colors = torch.as_tensor(splats["sh"] * exposure, device=device)
        sh_degree = 3
    else:
        colors = torch.as_tensor(np.clip(splats["rgb"] * exposure, 0.0, 1.0), device=device)
        sh_degree = None
    out, alpha, _ = rasterization(
        torch.as_tensor(splats["xyz"], device=device),
        torch.as_tensor(splats["quat"], device=device),
        torch.as_tensor(splats["scale"], device=device),
        torch.as_tensor(splats["opacity"], device=device),
        colors,
        torch.as_tensor(vm, device=device)[None],
        torch.as_tensor(K, device=device)[None],
        int(w), int(h),
        sh_degree=sh_degree,
        render_mode="RGB",
        rasterize_mode=rasterize_mode,
        backgrounds=torch.tensor([[c / 255.0 for c in bg]], device=device, dtype=torch.float32),
    )
    # Brush 的 f_dc 存的就是「显示值」（它训练时直接拿 PNG 的 0..1 当目标，没做线性化），
    # 所以这里绝不能再 pow(1/2.2)：那会把中调整体抬亮、对比度压平，画面看着就是「糊 + 发灰」。
    # 实测同一组 GT 视角 PSNR：不转 27.45 dB，转 1/2.2 只有 11.94 dB。
    img = out[0].clamp(0, 1)
    if gamma and abs(gamma - 1.0) > 1e-6:
        img = img.pow(gamma)
    return (img.mul(255).byte().cpu().numpy())


def main() -> int:
    ap = argparse.ArgumentParser(description="Brush PLY 环绕视频（gsplat 3DGS 光栅化）")
    ap.add_argument("--ply", required=True)
    ap.add_argument("--output-path", required=True)
    ap.add_argument("--data", default="", help="数据集目录或 transforms.json，用来取真实内参")
    ap.add_argument("--num-frames", type=int, default=0, help="<=0 时按 --seconds 算")
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--width", type=int, default=0, help="0 = 按数据集画幅（最长边上限 1280）")
    ap.add_argument("--height", type=int, default=0)
    ap.add_argument("--max-dim", type=int, default=1280)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--elev", type=float, default=-1.0,
                    help="环绕相机的仰角（度）。<0 = 用训练相机的仰角中位数（站得太高会看到训练视角外的浮空拖影）")
    ap.add_argument("--dist-scale", type=float, default=0.0, help="0 = 有 transforms.json 用 1.0，否则 2.2")
    ap.add_argument("--clip", type=float, default=2.2, help="保留核心半径的多少倍（裁浮空长尾）")
    ap.add_argument("--max-radius", type=float, default=0.5,
                    help="单个高斯的半径上限（场景单位）；室内建议 0.1–0.15，否则会起灰烟")
    ap.add_argument("--exposure", type=float, default=1.0)
    ap.add_argument("--gamma", type=float, default=1.0,
                    help="额外 gamma。Brush 的颜色已是显示值，默认 1.0（不做变换）；填 2.2 只会发灰")
    ap.add_argument("--aa", action="store_true",
                    help="用 antialiased（Mip-Splatting 抗锯齿）而不是 classic 光栅模式；实测 classic 更清晰")
    ap.add_argument("--preview", default="")
    args = ap.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.time()
    splats = load_splats(args.ply, clip=args.clip, max_radius=args.max_radius)
    data_dir = args.data or guess_data_dir(args.ply)
    poses = read_poses(data_dir)
    if poses:
        center = poses["center"]
        up, e1, e2 = poses["up"], poses["e1"], poses["e2"]
        dist = poses["radius"] * (args.dist_scale or 1.0)
        print("[brush-video] 相机轨迹取自 %s（%d 台）：环半径 %.2f m，up 与世界 Z 差 %.1f°"
              % (poses["source"], poses["frames"], poses["radius"], poses["tilt"]), flush=True)
    else:
        center = splats["center"]
        up, e1, e2 = np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
        dist = splats["scene_radius"] * (args.dist_scale or 2.2)
        print("[brush-video] 没有 transforms.json 位姿，用高斯云自身包围球估轨迹（up=世界 Z）", flush=True)

    # 画幅：优先跟数据集一致，最长边压到 max_dim
    src_w, src_h = args.width, args.height
    if not (src_w and src_h):
        intr_probe = read_intrinsics(data_dir, 1000, 1000)
        src_w, src_h = intr_probe["src_w"], intr_probe["src_h"]
        if src_w <= 1000 and src_h <= 1000 and intr_probe["source"] == "default fov 50":
            src_w, src_h = 1280, 720
    scale = min(1.0, args.max_dim / float(max(src_w, src_h)))
    w = int(round(src_w * scale))
    h = int(round(src_h * scale))
    # libx264 + yuv420p 要求宽高都是偶数（360_garden 是 1297x840 → 1280x829 会直接编不出来）
    w -= w % 2
    h -= h % 2
    intr = read_intrinsics(data_dir, w, h)
    frames = args.num_frames if args.num_frames > 0 else max(1, int(round(args.seconds * args.fps)))
    print("[brush-video] %d splats, center %s, radius %.2f, dist %.2f, %dx%d, %d 帧 @ %d fps, device %s"
          % (splats["count"], np.round(center, 2), splats["scene_radius"], dist, w, h, frames,
             args.fps, device), flush=True)
    print("[brush-video] 内参 fx %.1f fy %.1f cx %.1f cy %.1f 来自 %s"
          % (intr["fx"], intr["fy"], intr["cx"], intr["cy"], intr["source"]), flush=True)

    elev_deg = args.elev if args.elev >= 0 else (poses["elev"] if poses else 20.0)
    elev = math.radians(elev_deg)
    print("[brush-video] 环绕仰角 %.1f°（%s）" % (elev_deg, "跟训练相机一致" if args.elev < 0 else "命令行指定"), flush=True)

    def cam_pos(yaw):
        # 环在数据自己的水平面上（e1/e2），高度沿数据自己的 up —— 实拍数据的 up 不一定是 Z
        return center + dist * (math.cos(yaw) * e1 + math.sin(yaw) * e2) + dist * math.tan(elev) * up

    frames_dir = Path(args.output_path).with_suffix("")
    frames_dir = frames_dir.parent / (frames_dir.name + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    if args.preview:
        img = render_frame(cam_pos(0.0), center, splats, intr, w, h, device, args.exposure, up=up,
                           gamma=args.gamma, rasterize_mode="antialiased" if args.aa else "classic")
        Image.fromarray(img).save(args.preview)
        print("[brush-video] preview ->", args.preview, flush=True)
        return 0

    for i in range(frames):
        yaw = 2 * math.pi * i / frames
        img = render_frame(cam_pos(yaw), center, splats, intr, w, h, device, args.exposure, up=up,
                           gamma=args.gamma, rasterize_mode="antialiased" if args.aa else "classic")
        Image.fromarray(img).save(frames_dir / ("frame_%04d.png" % i))
        if i % 20 == 0:
            print("[brush-video] frame %d/%d  %.1fs" % (i + 1, frames, time.time() - t0), flush=True)

    out = Path(args.output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(args.fps),
           "-i", str(frames_dir / "frame_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", "18", str(out)]
    subprocess.run(cmd, check=True)
    print("[brush-video] done %s (%.1fs)" % (out, time.time() - t0), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
