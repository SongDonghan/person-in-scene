"""F1-⑤ 给 FLAME 眼球 UV 区域画虹膜（sclera + iris + pupil），写回同一张反照率。

输入
  data/anny/flame1/flame-albedo-1024.png      （flame-bake.py 烘出，FG1-③）
  data/anny/flame1/aligned.npz verts_anny     （FLAME 5023 在 Anny 空间的米坐标）
  models/flame/head_template.obj              （UV 5118 vt / 9976 tri）
  models/flame/FLAME_masks.pkl                （left_eyeball / right_eyeball，各 546 顶点）
输出
  data/anny/flame1/flame-albedo-1024.png      （原地覆盖：只改眼球三角覆盖的纹素）
  data/anny/flame1/flame-iris.json            （统计）

做法
  · 眼球是一颗 r=12.9 mm 的完整球（顶点均值中心 = 球心）。默认注视方向取 Anny 空间 -y（脸朝 −y）。
  · 每颗眼球：θ = arccos(单位点 · gaze)。θ<~26° 为虹膜（外圈 limbus 深、内圈棕），θ<~9° 为瞳孔；
    其余是巩膜（偏冷白，越靠边缘越暗一点）。虹膜里加一圈径向纤维花纹（角向噪声），避免纯色塑料感。
  · 只覆盖眼球三角内的纹素，其他区域（脸、头皮、脖子）一个像素都不动。
"""
import json
import pickle
import sys
import numpy as np
from PIL import Image

ROOT = None
try:
    from pathlib import Path
    ROOT = Path(__file__).resolve().parents[1]
except Exception:
    ROOT = Path(r"D:\Document\Github\nerf-scene-demo")

W = 1024
IMG = ROOT / "data/anny/flame1/flame-albedo-1024.png"
OUTMETA = ROOT / "data/anny/flame1/flame-iris.json"


def load_uv(path):
    vt, fuv = [], []
    for ln in open(path, encoding="utf-8", errors="replace"):
        if ln.startswith("vt "):
            p = ln.split()
            vt.append([float(p[1]), float(p[2])])
        elif ln.startswith("f "):
            ff = []
            for token in ln.split()[1:]:
                parts = token.split("/")
                ff.append((int(parts[0]) - 1, int(parts[1]) - 1))
            fuv.append(ff)
    return np.asarray(vt, np.float64), np.asarray(fuv, np.int32)


def smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def iris_color(cosang, angle, side):
    """cosang: 与注视方向夹角余弦; angle: 方位角(rad) 用来加纤维噪声; side: 0/1"""
    theta = np.degrees(np.arccos(np.clip(cosang, -1, 1)))
    # 半径（度）：巩膜 → 角膜缘 → 虹膜 → 瞳孔
    iris_edge = 26.5
    pupil_edge = 9.0
    # 巩膜：偏暖的白，靠外缘略暗
    scl = np.array([0.93, 0.91, 0.88])
    shade = 1.0 - 0.18 * smooth(20.0, 70.0, theta)
    col = scl[None, :] * shade[:, None]
    # 径向纤维：两套角向正弦
    fib = 0.90 + 0.10 * np.sin(angle * 23.0 + side * 1.3) * np.sin(angle * 7.0 + 0.4)
    # 虹膜内圈亮、外圈深
    t = np.clip((theta - pupil_edge) / (iris_edge - pupil_edge), 0, 1)
    inner = np.array([0.46, 0.30, 0.16])
    outer = np.array([0.20, 0.12, 0.07])
    icol = inner[None, :] * (1 - t)[:, None] + outer[None, :] * t[:, None]
    icol = icol * fib[:, None]
    # limbus：虹膜最外一圈更暗
    limb = smooth(0.86, 1.0, t)
    icol = icol * (1.0 - 0.55 * limb)[:, None]
    m = theta < iris_edge
    col[m] = icol[m]
    # 瞳孔
    p = theta < pupil_edge
    col[p] = np.array([0.015, 0.012, 0.010])
    # 瞳孔到虹膜的过渡（一圈亮边）
    rim = np.exp(-((theta - pupil_edge) / 1.1) ** 2) * (theta >= pupil_edge) * 0.35
    col = col + rim[:, None] * np.array([0.30, 0.22, 0.12])[None, :]
    return np.clip(col, 0, 1)


def main():
    im = Image.open(IMG).convert("RGBA")
    arr = np.asarray(im).astype(np.float32) / 255.0
    H = arr.shape[0]
    vt, fuv = load_uv(str(ROOT / "models/flame/head_template.obj"))
    V = np.load(ROOT / "data/anny/flame1/aligned.npz")["verts_anny"].astype(np.float64)
    masks = pickle.load(open(ROOT / "models/flame/FLAME_masks.pkl", "rb"), encoding="latin1")
    vf = fuv[:, :, 0]
    out = arr.copy()
    stats = {}
    for side, nm in enumerate(("left_eyeball", "right_eyeball")):
        ids = np.asarray(masks[nm]).astype(int)
        sel_ids = np.zeros(V.shape[0], bool)
        sel_ids[ids] = True
        c = V[ids].mean(0)
        r = float(np.linalg.norm(V[ids] - c, axis=1).mean())
        # 注视方向 = 球心 → 眼睑开口（*_eye_region 287 个顶点的均值）的方向
        # （直接取 −y 会差 26°，正好等于虹膜半径，渲染出来只看见白眼球）
        rg = np.asarray(masks[nm.replace("_eyeball", "_eye_region")]).astype(int)
        gaze = V[rg].mean(0) - c
        gaze = gaze / np.linalg.norm(gaze)
        tris = np.where(sel_ids[vf].all(1))[0]
        tex = 0
        for ti in tris:
            tri = vf[ti]
            uv = vt[fuv[ti, :, 1]]
            px = uv[:, 0] * W
            py = (1.0 - uv[:, 1]) * H
            x0 = int(np.floor(px.min())) - 1
            x1 = int(np.ceil(px.max())) + 1
            y0 = int(np.floor(py.min())) - 1
            y1 = int(np.ceil(py.max())) + 1
            x0 = max(x0, 0); y0 = max(y0, 0); x1 = min(x1, W - 1); y1 = min(y1, H - 1)
            if x1 < x0 or y1 < y0:
                continue
            xs = np.arange(x0, x1 + 1) + 0.5
            ys = np.arange(y0, y1 + 1) + 0.5
            gx, gy = np.meshgrid(xs, ys)
            ax, ay = float(px[0]), float(py[0])
            bx, by = float(px[1]), float(py[1])
            cx2, cy2 = float(px[2]), float(py[2])
            # 标准重心坐标（以顶点 a 为原点）
            v0 = np.array([cx2 - ax, cy2 - ay])
            v1_ = np.array([bx - ax, by - ay])
            gx2, gy2 = gx - ax, gy - ay
            d00 = v1_ @ v1_; d01 = v1_ @ v0; d11 = v0 @ v0
            d20 = gx2 * v1_[0] + gy2 * v1_[1]
            d21 = gx2 * v0[0] + gy2 * v0[1]
            dd = d00 * d11 - d01 * d01
            if abs(dd) < 1e-14:
                continue
            vv = (d11 * d20 - d01 * d21) / dd
            ww = (d00 * d21 - d01 * d20) / dd
            uu = 1.0 - vv - ww
            inside = (uu >= -1e-4) & (vv >= -1e-4) & (ww >= -1e-4)
            if not inside.any():
                continue
            P = V[tri[0]][None, None, :] * uu[..., None] + V[tri[1]][None, None, :] * vv[..., None] + V[tri[2]][None, None, :] * ww[..., None]
            d = (P - c) / r
            cosang = d @ gaze
            # 方位角：在垂直于 gaze 的平面里取基
            ex = np.array([1.0, 0, 0]); ex = ex - gaze * (ex @ gaze); ex /= np.linalg.norm(ex)
            ey = np.cross(gaze, ex)
            ang = np.arctan2(d @ ey, d @ ex)
            col = iris_color(cosang.reshape(-1), ang.reshape(-1), side).reshape(gx.shape + (3,))
            m = inside
            out[y0:y1 + 1, x0:x1 + 1, :3][m] = col[m]
            out[y0:y1 + 1, x0:x1 + 1, 3][m] = 255.0
            tex += int(inside.sum())
        stats[nm] = {"tris": int(len(tris)), "texels": tex, "center": [float(x) for x in c], "radius_m": r,
                     "gaze": [float(x) for x in gaze]}
        print(nm, "tris", len(tris), "texels", tex, "center", c.round(4), "r", round(r, 5))
    Image.fromarray(np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8), "RGBA").save(IMG)
    OUTMETA.write_text(json.dumps({"file": "flame-albedo-1024.png", "method": "procedural iris per eyeball sphere",
                                    "iris_edge_deg": 26.5, "pupil_edge_deg": 9.0, **stats}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    print("wrote", IMG, OUTMETA)


if __name__ == "__main__":
    main()
