"""F1-④⑤ 把 FLAME 头接到 walk_fit_tex.glb 上（新头 = 切掉旧头的 AnnyBody + FLAME 5023v/9976f）。

做的事（一个脚本，可重跑）：
  1. 读 data/anny/person1/walk_fit_tex.glb（JSON + BIN）。
  2. AnnyBody 身体网格：整面删掉 z > CUT 的三角形（旧 Anny 头 + AnnyHair 那块头发），
     保留的顶点/权重原样不动（索引重排）。
  3. 新加一个 primitive = FLAME（UV 展开：一个 vt 顶点一个 glTF 顶点），带
     POSITION / NORMAL / TEXCOORD_0 / JOINTS_0 / WEIGHTS_0 / indices。
     · 顶点来自 data/anny/flame1/aligned.npz 的 verts_anny（Anny Z-up → glTF (x, z, −y)）
     · UV 来自 models/flame/head_template.obj 的 vt（glTF V = 1 − vt_v）
     · 蒙皮：最近 AnnyBody 顶点（同一 Anny 本地空间）的 4 个权重直接抄过来
     · 眼球顶点（FLAME_masks left_eyeball / right_eyeball，各 546）改成 eye.L / eye.R 骨 权重 1
     · 贴图 data/anny/flame1/flame-albedo-1024.png（嵌入 bufferView）
  4. 去掉旧扫描头节点 geometry_0（node 105）、去掉 AnnyHair 退化 prim。
  5. 输出 data/anny/person1/walk_flame_fit_tex.glb + data/anny/flame1/head-build.json

关键数字：CUT 取 0.655（切片对比过：0.640 时 AnnyBody 仍比 FLAME 宽 4 cm；
0.660 时 FLAME 已经包住 AnnyBody 的颈圈；0.655 是两者的折中，正面 FLAME 低到 0.593、背面到 0.672）。
"""
import sys, io, json, struct, argparse
from pathlib import Path

if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import numpy as np

ROOT = Path(__file__).resolve().parent.parent

CT = {5120: ("i1", 1), 5121: ("u1", 1), 5122: ("i2", 2), 5123: ("u2", 2), 5125: ("u4", 4), 5126: ("f4", 4)}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    b = Path(path).read_bytes()
    magic, ver, total = struct.unpack_from("<4sII", b, 0)
    assert magic == b"glTF" and ver == 2, (magic, ver)
    off = 12
    js = None
    bin_ = b""
    while off < len(b):
        ln, typ = struct.unpack_from("<I4s", b, off)
        off += 8
        chunk = b[off:off + ln]
        off += ln
        if typ == b"JSON":
            js = json.loads(chunk.decode("utf-8"))
        elif typ == b"BIN\x00":
            bin_ = chunk
    return js, bytearray(bin_)


def write_glb(path, js, bin_):
    while len(bin_) % 4:
        bin_.append(0)
    js["buffers"][0]["byteLength"] = len(bin_)
    js["buffers"][0].pop("uri", None)
    jb = json.dumps(js, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4:
        jb += b" "
    out = bytearray()
    out += struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb) + 8 + len(bin_))
    out += struct.pack("<I4s", len(jb), b"JSON") + jb
    out += struct.pack("<I4s", len(bin_), b"BIN\x00") + bytes(bin_)
    Path(path).write_bytes(out)


def acc(js, bin_, i):
    a = js["accessors"][i]
    bv = js["bufferViews"][a["bufferView"]]
    dt, sz = CT[a["componentType"]]
    n = NC[a["type"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    arr = np.frombuffer(bytes(bin_), dtype="<" + dt, count=a["count"] * n, offset=off).reshape(a["count"], n)
    return arr.copy()


def add_acc(js, bin_, arr, ctype, atype, target=None, minmax=False):
    """把 arr 追加到 BIN，登记 bufferView + accessor，返回 accessor 号。"""
    while len(bin_) % 4:
        bin_.append(0)
    off = len(bin_)
    raw = np.ascontiguousarray(arr).tobytes()
    bin_ += raw
    bv = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
    if target:
        bv["target"] = target
    js["bufferViews"].append(bv)
    a = {"bufferView": len(js["bufferViews"]) - 1, "componentType": ctype, "count": int(len(arr)), "type": atype}
    if minmax:
        a["min"] = [float(x) for x in np.asarray(arr).min(0)]
        a["max"] = [float(x) for x in np.asarray(arr).max(0)]
    js["accessors"].append(a)
    return len(js["accessors"]) - 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "data/anny/person1/walk_fit_tex.glb"))
    ap.add_argument("--out", default=str(ROOT / "data/anny/person1/walk_flame_fit_tex.glb"))
    ap.add_argument("--json", default=str(ROOT / "data/anny/flame1/head-build.json"))
    ap.add_argument("--cut", type=float, default=0.655)
    ap.add_argument("--shrink", type=float, default=0.0,
                    help=">0：不切，改把旧 Anny 头在 --cut 以上按此因子收缩进 FLAME 里（消接缝洞）")
    ap.add_argument("--shrink-span", type=float, default=0.03)
    ap.add_argument("--skirt-z", type=float, default=0.0,
                    help=">0：FLAME 脖子边界环向下拉裙边到该 z（如 0.612）盖缝")
    ap.add_argument("--albedo", default=str(ROOT / "data/anny/flame1/flame-albedo-1024.png"))
    args = ap.parse_args()

    js, bin_ = read_glb(args.src)
    bt = len(bin_)
    m0 = js["meshes"][0]
    pb = m0["primitives"][0]
    pos = acc(js, bin_, pb["attributes"]["POSITION"]).astype(np.float64)
    jts = acc(js, bin_, pb["attributes"]["JOINTS_0"]).astype(np.int32)
    wts = acc(js, bin_, pb["attributes"]["WEIGHTS_0"]).astype(np.float64)
    idx = acc(js, bin_, pb["indices"]).astype(np.int64).reshape(-1)
    print("AnnyBody body: verts", pos.shape[0], "tris", idx.size // 3, "j range", jts.min(), jts.max())

    # --- Anny 本地 Z-up： (x, −z, y) ---
    az = pos[:, 1]                      # z_anny = y_gltf
    tri = idx.reshape(-1, 3)
    zt = az[tri]
    if args.shrink > 0:
        # 不删面：把 z>cut 的旧头（含脸部）按因子 shrink 向 (x=0, y_anny=-0.02) 收缩，
        # 收进 FLAME 体内；FLAME 在 z≈0.66–0.68 的截面比 Anny 的脸小 → 0.655 切面会留黑洞。
        m = az > args.cut
        t = np.clip((az[m] - args.cut) / max(1e-6, args.shrink_span), 0.0, 1.0)
        se = 1.0 - (1.0 - args.shrink) * t
        pos = pos.copy()
        pos[m, 0] *= se
        pos[m, 1] = args.cut + (pos[m, 1] - args.cut) * se
        pos[m, 2] = 0.02 + (pos[m, 2] - 0.02) * se      # gltf z = −y_anny，中心 y_anny=−0.02 → 0.02
        keep = np.ones(len(tri), bool)
        removed = 0
        print("shrink %.2f above %.3f: moved %d verts, no cut" % (args.shrink, args.cut, int(m.sum())))
    else:
        keep = zt.max(1) < args.cut
        removed = int((~keep).sum())
        print("cut %.3f: removed %d (%.1f%%)" % (args.cut, removed, 100.0 * removed / len(tri)))
    new_tri = tri[keep]

    # 重编号保留的顶点（去掉完全没用的）
    used = np.unique(new_tri)
    remap = -np.ones(len(pos), np.int64)
    remap[used] = np.arange(len(used))
    new_tri = remap[new_tri]
    pos_b = pos[used].astype(np.float32)
    nor = acc(js, bin_, pb["attributes"]["NORMAL"]).astype(np.float32)[used]
    uv0 = acc(js, bin_, pb["attributes"]["TEXCOORD_0"]).astype(np.float32)[used]
    jts_b = jts[used].astype(np.uint8)
    wts_b = wts[used].astype(np.float32)
    print("kept verts", len(used))

    # 写回：替换 AnnyBody 的 accessor（新增，旧的不动，简单）
    posA = add_acc(js, bin_, pos_b, 5126, "VEC3", 34962, True)
    norA = add_acc(js, bin_, nor, 5126, "VEC3", 34962)
    uvA = add_acc(js, bin_, uv0, 5126, "VEC2", 34962)
    jA = add_acc(js, bin_, jts_b, 5121, "VEC4", 34962)
    wA = add_acc(js, bin_, wts_b, 5126, "VEC4", 34962)
    iA = add_acc(js, bin_, new_tri.astype(np.uint16 if len(used) < 65536 else np.uint32).reshape(-1), 5123 if len(used) < 65536 else 5125, "SCALAR", 34963)
    pb2 = {"attributes": {"POSITION": posA, "NORMAL": norA, "TEXCOORD_0": uvA, "JOINTS_0": jA, "WEIGHTS_0": wA},
           "indices": iA, "material": pb.get("material", 0)}
    if pb.get("mode") is not None:
        pb2["mode"] = pb["mode"]

    # --- FLAME ---
    import importlib.util as u
    spec = u.spec_from_file_location("flame_bake", str(ROOT / "scripts/flame-bake.py"))
    fb = u.module_from_spec(spec); spec.loader.exec_module(fb)
    vt, fuv = fb.load_uv(str(ROOT / "models/flame/head_template.obj"))
    a = np.load(ROOT / "data/anny/flame1/aligned.npz")
    V = a["verts_anny"].astype(np.float64)                      # (5023,3) Z-up
    fv = fuv[:, :, 0].astype(np.int64)                           # (9976,3) 顶点号
    fuvid = fuv[:, :, 1].astype(np.int64)
    print("FLAME vt", vt.shape, "f", fv.shape)

    # vt 号 → 顶点号（每个 vt 只被一个顶点用？不行就按 (v,vt) 对拆）
    pair = np.stack([fv.reshape(-1), fuvid.reshape(-1)], 1)
    uniq, inv = np.unique(pair, axis=0, return_inverse=True)
    nf = len(fuv)
    faces_uv = inv.reshape(nf, 3).astype(np.int64)
    nv_uv = len(uniq)
    vsrc = uniq[:, 0]                                            # 新顶点 → FLAME 顶点号
    uvsrc = uniq[:, 1]
    print("uv-vertices", nv_uv, "faces", nf, "vt used", len(np.unique(uvsrc)))

    Pz = V[vsrc]                                                 # (n,3) Z-up
    Pg = np.stack([Pz[:, 0], Pz[:, 2], -Pz[:, 1]], 1).astype(np.float32)   # glTF Y-up
    # 法线：用 FLAME 原拓扑算顶点法线（trimesh）
    import trimesh
    tm = trimesh.Trimesh(vertices=V, faces=fv, process=False)
    vn = np.asarray(tm.vertex_normals).astype(np.float32)
    Nn = np.stack([vn[vsrc, 0], vn[vsrc, 2], -vn[vsrc, 1]], 1).astype(np.float32)
    uv_g = np.stack([vt[uvsrc, 0], 1.0 - vt[uvsrc, 1]], 1).astype(np.float32)

    # --- 蒙皮权重：最近 AnnyBody 顶点 ---
    from scipy.spatial import cKDTree
    anny_zup = np.stack([pos[:, 0], -pos[:, 2], pos[:, 1]], 1)   # 原始（切前）AnnyBody
    tree = cKDTree(anny_zup)
    d, nn = tree.query(Pz)
    print("FLAME→AnnyBody nn dist mm: p50 %.2f p90 %.2f max %.2f" % (np.median(d) * 1000, np.percentile(d, 90) * 1000, d.max() * 1000))
    J = jts[nn].astype(np.uint8).copy()
    Wt = wts[nn].astype(np.float32).copy()
    # 眼球覆盖
    import pickle
    masks = pickle.load(open(ROOT / "models/flame/FLAME_masks.pkl", "rb"), encoding="latin1")
    sk = js["skins"][0]
    jn = [js["nodes"][j].get("name") for j in sk["joints"]]
    jeL, jeR = jn.index("eye.L"), jn.index("eye.R")
    for nm, ji in (("left_eyeball", jeL), ("right_eyeball", jeR)):
        ids = set(np.asarray(masks[nm]).astype(int).tolist())
        sel = np.array([i for i in range(nv_uv) if int(vsrc[i]) in ids], dtype=np.int64)
        J[sel] = 0; Wt[sel] = 0
        J[sel, 0] = ji; Wt[sel, 0] = 1.0
        print("eyeball", nm, "verts", len(sel), "joint", ji, jn[ji])
    # 归一
    s = Wt.sum(1, keepdims=True)
    Wt = (Wt / s).astype(np.float32)
    print("weights sum ok: min %.4f max %.4f; joints max %d" % (Wt.sum(1).min(), Wt.sum(1).max(), J.max()))

    # --- 颈圈裙边：把 FLAME 脖子边界环（30 边）竖直向下拉到 z=skirt_z，盖住与 AnnyBody 切面之间的缝 ---
    faces2 = faces_uv
    if args.skirt_z > 0:
        e = np.vstack([faces_uv[:, [0, 1]], faces_uv[:, [1, 2]], faces_uv[:, [2, 0]]])
        eu, ec = np.unique(np.sort(e, 1), axis=0, return_counts=True)
        bd = eu[ec == 1]
        zz = Pz[:, 2]
        ne = bd[(zz[bd[:, 0]] < 0.70) & (zz[bd[:, 1]] < 0.70)]
        nk = np.unique(ne)
        new_index = {int(i): nv_uv + k for k, i in enumerate(nk)}
        Pg_new = Pg[nk].copy(); Pg_new[:, 1] = args.skirt_z          # glTF y = z_anny
        Nn_new = np.tile(np.array([0, -1, 0], np.float32), (len(nk), 1))
        uv_new = uv_g[nk].copy()
        J_new = J[nk].copy(); Wt_new = Wt[nk].copy()
        tris = []
        for a, b in ne:
            ka, kb = new_index[int(a)], new_index[int(b)]
            tris.append((int(a), int(b), kb)); tris.append((int(a), kb, ka))
        faces2 = np.vstack([faces_uv, np.array(tris, np.int64)])
        Pg = np.vstack([Pg, Pg_new]); Nn = np.vstack([Nn, Nn_new]); uv_g = np.vstack([uv_g, uv_new])
        J = np.vstack([J, J_new]); Wt = np.vstack([Wt, Wt_new])
        print("skirt: neck boundary edges %d verts %d → %d tris, floor z=%.3f" % (len(ne), len(nk), len(tris), args.skirt_z))

    pF = add_acc(js, bin_, Pg, 5126, "VEC3", 34962, True)
    nF = add_acc(js, bin_, Nn, 5126, "VEC3", 34962)
    uF = add_acc(js, bin_, uv_g, 5126, "VEC2", 34962)
    jF = add_acc(js, bin_, J, 5121, "VEC4", 34962)
    wF = add_acc(js, bin_, Wt, 5126, "VEC4", 34962)
    iF = add_acc(js, bin_, faces2.astype(np.uint16).reshape(-1), 5123, "SCALAR", 34963)

    # --- 贴图 + 材质 ---
    png = Path(args.albedo).read_bytes()
    while len(bin_) % 4:
        bin_.append(0)
    off = len(bin_); bin_ += png
    js["bufferViews"].append({"buffer": 0, "byteOffset": off, "byteLength": len(png)})
    bvi = len(js["bufferViews"]) - 1
    js["images"].append({"bufferView": bvi, "mimeType": "image/png", "name": "flame-albedo-1024"})
    img_i = len(js["images"]) - 1
    js["textures"].append({"sampler": 0, "source": img_i})
    tex_i = len(js["textures"]) - 1
    js["materials"].append({"doubleSided": True, "name": "FlameSkin",
                            "pbrMetallicRoughness": {"baseColorTexture": {"index": tex_i},
                                                     "metallicFactor": 0, "roughnessFactor": 0.85}})
    mat_i = len(js["materials"]) - 1
    primF = {"attributes": {"POSITION": pF, "NORMAL": nF, "TEXCOORD_0": uF, "JOINTS_0": jF, "WEIGHTS_0": wF},
             "indices": iF, "material": mat_i}
    js["meshes"][0]["primitives"] = [pb2, primF]

    # 去掉旧扫描头节点 geometry_0（node 105，从 root 106 的 children 移除）
    for n in js["nodes"]:
        if isinstance(n.get("children"), list) and 105 in n["children"]:
            n["children"] = [c for c in n["children"] if c != 105]
    js["nodes"][105].pop("mesh", None); js["nodes"][105].pop("skin", None)

    write_glb(args.out, js, bin_)
    print("wrote", args.out, Path(args.out).stat().st_size, "bytes  (src %d → %d)" % (bt, len(bin_)))

    dat = {"src": str(Path(args.src).name), "out": str(Path(args.out).name), "cut_z_anny": args.cut,
           "shrink": args.shrink, "shrink_span": args.shrink_span,
           "annybody": {"verts_src": int(len(pos)), "tris_src": int(len(tri)), "tris_kept": int(len(new_tri)),
                        "tris_removed": removed, "verts_kept": int(len(used))},
           "flame": {"verts": int(nv_uv), "faces": int(nf), "vt": int(len(vt)),
                     "eyeball_L": int((J[:, 0] == jeL).sum()), "eyeball_R": int((J[:, 0] == jeR).sum()),
                     "eye_L_joint": int(jeL), "eye_R_joint": int(jeR),
                     "nn_dist_mm": {"p50": float(np.median(d) * 1000), "p90": float(np.percentile(d, 90) * 1000),
                                    "max": float(d.max() * 1000)}},
           "out_bytes": Path(args.out).stat().st_size,
           "albedo": Path(args.albedo).name}
    Path(args.json).write_text(json.dumps(dat, ensure_ascii=False, indent=1), encoding="utf-8")
    print("json", args.json)


if __name__ == "__main__":
    main()
