"""F1-③ 把扫描头的颜色重烘到 FLAME 的 UV 空间（1024² 反照率贴图）。

输入：
  models/flame/head_template.obj            → FLAME UV（5118 vt / 9976 三角形，`v/vt` 索引）
  data/anny/flame1/aligned.npz              → 对齐到 Anny 本地空间的 FLAME 顶点（5023）
  data/anny/person1/scan-head.glb           → 扫描头（33153 顶点，COLOR_0，同空间）
输出：
  data/anny/flame1/flame-albedo-1024.png    → UV 反照率（RGBA，未覆盖纹素 alpha=0）
  data/anny/flame1/flame-bake.json          → 覆盖率 / 来源统计

做法：在 UV 空间栅格化每个三角形 → 纹素重心坐标 → 3D 点 → KD-tree 找 scan-head 最近顶点的颜色。
（FLAME 与扫描头同一空间，中位距离 4.7 mm，最近顶点采样足够；不做多视图加权。）
"""
import sys, io, json, argparse
from pathlib import Path

if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def load_uv(path):
    vt = []
    faces = []
    for ln in open(path, encoding="utf-8", errors="replace"):
        if ln.startswith("vt "):
            p = ln.split()
            vt.append([float(p[1]), float(p[2])])
        elif ln.startswith("f "):
            tri = ln.split()[1:4]
            faces.append([(int(t.split("/")[0]) - 1, int(t.split("/")[1]) - 1) for t in tri])
    return np.asarray(vt, np.float64), np.asarray(faces, np.int32)


def rasterize_uv(vt, fuv, W, H):
    """返回 (pix( H*W) 是否覆盖, tri_index(H*W) -1 未覆盖, bary(H,W,3))。行 = v 像素。"""
    tri = np.full((H, W), -1, np.int32)
    bary = np.zeros((H, W, 3), np.float32)
    uv = vt[fuv[:, :, 1]]  # (nf,3,2)  —— fuv 每项是 (顶点号, UV号)
    px = uv[:, :, 0] * W
    py = (1.0 - uv[:, :, 1]) * H   # v 向上
    for i in range(len(fuv)):
        x0, y0, x1, y1, x2, y2 = px[i, 0], py[i, 0], px[i, 1], py[i, 1], px[i, 2], py[i, 2]
        xmin = max(int(np.floor(min(x0, x1, x2))), 0); xmax = min(int(np.ceil(max(x0, x1, x2))), W - 1)
        ymin = max(int(np.floor(min(y0, y1, y2))), 0); ymax = min(int(np.ceil(max(y0, y1, y2))), H - 1)
        if xmax < xmin or ymax < ymin:
            continue
        xs = np.arange(xmin, xmax + 1) + 0.5
        ys = np.arange(ymin, ymax + 1) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        a = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
        b = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
        c = 1 - a - b
        m = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
        if not m.any():
            continue
        sub = tri[ymin:ymax + 1, xmin:xmax + 1]
        sub[m] = i
        bb = bary[ymin:ymax + 1, xmin:xmax + 1]
        bb[m] = np.stack([a[m], b[m], c[m]], 1)
    return tri, bary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "data/anny/flame1/flame-albedo-1024.png"))
    ap.add_argument("--json", default=str(ROOT / "data/anny/flame1/flame-bake.json"))
    args = ap.parse_args()
    from PIL import Image
    from scipy.spatial import cKDTree
    import trimesh

    W = args.res
    vt, fuv = load_uv(str(ROOT / "models/flame/head_template.obj"))
    a = np.load(ROOT / "data/anny/flame1/aligned.npz")
    V = a["verts_anny"].astype(np.float64)
    print("vt", vt.shape, "fuv", fuv.shape, "verts", V.shape)
    # sanity: vertex indices in fuv equal FLAME topology?
    try:
        spec = __import__("importlib.util").util.spec_from_file_location("flame_model", str(ROOT / "scripts/flame-model.py"))
        fm = __import__("importlib.util").util.module_from_spec(spec); spec.loader.exec_module(fm)
        m = fm.load_flame(str(ROOT / "models/flame/generic_model.pkl"))
        F = np.asarray(m["f"])
        print("faces match flame pkl:", np.array_equal(np.sort(fuv[:, :, 0], 1), np.sort(F.astype(np.int32), 1)))
    except Exception as e:
        print("face check skipped:", e)

    tri, bary = rasterize_uv(vt, fuv, W, W)
    cov = tri >= 0
    print("covered texels", int(cov.sum()), "=", round(100.0 * cov.mean(), 1), "%")

    # 3D positions of covered texels
    fidx = tri[cov]
    bb = bary[cov]
    tri_pos = V[fuv[:, :, 0]]            # (nf,3,3)
    P = (tri_pos[fidx] * bb[:, :, None]).sum(1)   # (n,3)

    sc = trimesh.load(str(ROOT / "data/anny/person1/scan-head.glb"), force="mesh")
    sv = np.asarray(sc.vertices).astype(np.float64)
    sv = np.stack([sv[:, 0], -sv[:, 2], sv[:, 1]], 1)          # glTF Y-up → Anny Z-up
    cols = np.asarray(sc.visual.vertex_colors)[:, :3].astype(np.float32)  # 0..255
    # 哨兵灰 (180,180,180)：306 个扫描盲区顶点没有颜色，不能当采样源（否则贴图上出现灰白斑）
    sentinel = (np.abs(cols - 180.0).max(1) < 3.0)
    valid = np.nonzero(~sentinel)[0]
    print("scan verts %d, sentinel gray %d, valid %d" % (len(sv), int(sentinel.sum()), len(valid)))
    tree = cKDTree(sv[valid])
    K = args.k
    d, idx = tree.query(P, k=K)
    if K == 1:
        col = cols[valid][idx]
        d = d.reshape(-1)
    else:
        col = np.median(cols[valid][idx], axis=1).astype(np.float32)
        d = d[:, 0]
    print("sample dist mm: mean %.2f p50 %.2f p90 %.2f p99 %.2f" % (d.mean() * 1000, np.median(d) * 1000, np.percentile(d, 90) * 1000, np.percentile(d, 99) * 1000))

    rgba = np.zeros((W, W, 4), np.uint8)
    # texture rows: row 0 = v≈1 (top)
    ys, xs = np.nonzero(cov)
    rgba[ys, xs, :3] = np.clip(col, 0, 255).astype(np.uint8)
    rgba[ys, xs, 3] = 255
    Image.fromarray(rgba, "RGBA").save(args.out)
    js = {"res": W, "vt": vt.shape[0], "faces": int(len(fuv)), "covered": int(cov.sum()),
          "coverage_pct": round(100.0 * float(cov.mean()), 2),
          "sample_dist_mm": {"mean": float(d.mean() * 1000), "p50": float(np.median(d) * 1000),
                             "p90": float(np.percentile(d, 90) * 1000), "p99": float(np.percentile(d, 99) * 1000)},
          "scan_verts": int(len(sv)), "sentinel_gray_verts": int(sentinel.sum()), "sample_k": int(K),
          "source": "scan-head.glb COLOR_0 vertex colors (sentinel-gray excluded, k-nearest median)",
          "image": Path(args.out).name}
    Path(args.json).write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", args.out, js["coverage_pct"], "%")


if __name__ == "__main__":
    main()
