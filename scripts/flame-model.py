#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FLAME 2020 参数化头模型：读取 + 线性混合蒙皮（LBS）前向 + 68 特征点。

不用 pytorch3d：FLAME 只有 5,023 个顶点、5 个关节（neck/head、jaw、左右眼球），
自己写 LBS 就够（ROADMAP-LOCAL §11.5 第 1 条：「若 pytorch3d 编不过，就自己写 LBS 前向」）。
模型权重不入仓（`models/` 在 .gitignore 里），本模块只读不入库。

关节定义（从 gatedirs 反推并验证）：
    0 neck   （根，全局旋转挂在这里）
    1 head   （3345 个顶点主权重；眼、眉、鼻、脸皮）
    2 jaw    （下颌 + 牙）
    3 eyeL   （左眼球，546 个顶点）
    4 eyeR   （右眼球，546 个顶点）

用法：
    .venv/Scripts/python.exe scripts/flame-model.py --probe
"""
import argparse
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = ROOT / "models" / "flame" / "generic_model.pkl"
DEFAULT_LMK = ROOT / "models" / "flame" / "landmark_embedding.npy"
DEFAULT_MASKS = ROOT / "models" / "flame" / "FLAME_masks.pkl"

# iBUG 68 中几个可对应 MediaPipe FaceMesh 478 的语义点（MediaPipe 索引 -> 68 索引）
MP_TO_68 = {
    1: 30,     # 鼻尖
    152: 8,    # 下巴
    33: 36,    # 右眼外角
    263: 45,   # 左眼外角
    133: 39,   # 右眼内角
    362: 42,   # 左眼内角
    168: 27,   # 鼻梁上端
    61: 48,    # 右嘴角
    291: 54,   # 左嘴角
    0: 51,     # 上唇峰
    17: 57,    # 下唇底
}


class _ChumpyStub:
    """FLAME 的 pkl 里是 chumpy 的滑块数组；只取它的 ndarray（.x），不需要 chumpy 本身。"""

    def __setstate__(self, st):
        self.__dict__.update(st if isinstance(st, dict) else {"_state": st})


class _Unpickler(pickle.Unpickler):
    def find_class(self, mod, name):
        if mod.startswith("chumpy"):
            return _ChumpyStub
        return super().find_class(mod, name)


def _arr(v):
    """chumpy 数组 / ndarray 统一成 float64 ndarray。"""
    if isinstance(v, np.ndarray):
        return v
    return np.asarray(v.__dict__["x"] if hasattr(v, "__dict__") and "x" in v.__dict__ else v, dtype=np.float64)


def load_flame(path=DEFAULT_MODEL):
    """返回一个 dict（numpy float64 数组）：v_template / shapedirs / posedirs /
    J_regressor / weights / f / kintree_table / J。"""
    with open(path, "rb") as f:
        d = _Unpickler(f, encoding="latin1").load()
    out = {}
    out["v_template"] = np.asarray(d["v_template"], np.float64)
    sd = d["shapedirs"]
    out["shapedirs"] = np.asarray(sd.__dict__["x"] if hasattr(sd, "__dict__") and "x" in sd.__dict__ else sd, np.float64)
    out["posedirs"] = np.asarray(d["posedirs"], np.float64)
    jr = d["J_regressor"]
    out["J_regressor"] = np.asarray(jr.toarray() if hasattr(jr, "toarray") else jr, np.float64)
    out["weights"] = np.asarray(d["weights"], np.float64)
    out["f"] = np.asarray(d["f"], np.int64)
    kt = np.asarray(d["kintree_table"], np.int64)
    out["parents"] = np.where(kt[0] == 4294967295, -1, kt[0]).astype(np.int64)
    out["J"] = np.asarray(d["J"], np.float64)
    out["bs_type"] = str(d.get("bs_type", "lrotmin"))
    out["n_shape"] = 300
    out["n_expr"] = out["shapedirs"].shape[2] - 300
    return out


def load_landmark_embedding(path=DEFAULT_LMK):
    """FLAME 的 68 点 landmark embedding：返回 (faces_idx (68,), bary (68,3))。"""
    it = np.load(path, allow_pickle=True).item()
    fi = np.asarray(it["full_lmk_faces_idx"]).reshape(-1)
    bc = np.asarray(it["full_lmk_bary_coords"]).reshape(-1, 3)
    return fi, bc


def load_masks(path=DEFAULT_MASKS):
    with open(path, "rb") as f:
        d = pickle.load(f, encoding="latin1")
    return {k: np.asarray(v) for k, v in d.items()}


def landmarks68(verts, faces, fi, bc):
    """按 landmark embedding 从顶点算 68 个特征点（verts 可以是 torch 张量）。"""
    tri = faces[fi]                       # (68,3)
    return (verts[tri] * bc[:, :, None]).sum(1)


def rodrigues(r):
    """轴角 (..., 3) -> 旋转矩阵 (..., 3, 3)，numpy 或 torch。"""
    try:
        import torch
        if isinstance(r, torch.Tensor):
            th = torch.linalg.norm(r, dim=-1, keepdim=True).clamp_min(1e-12)
            k = r / th
            K = torch.zeros(r.shape[:-1] + (3, 3), dtype=r.dtype, device=r.device)
            K[..., 0, 1] = -k[..., 2]; K[..., 0, 2] = k[..., 1]
            K[..., 1, 0] = k[..., 2]; K[..., 1, 2] = -k[..., 0]
            K[..., 2, 0] = -k[..., 1]; K[..., 2, 1] = k[..., 0]
            I = torch.eye(3, dtype=r.dtype, device=r.device)
            th = th[..., None]
            return I + torch.sin(th) * K + (1 - torch.cos(th)) * (K @ K)
    except ImportError:
        pass
    r = np.asarray(r, np.float64)
    th = np.linalg.norm(r, axis=-1, keepdims=True)
    k = r / np.maximum(th, 1e-12)
    K = np.zeros(r.shape[:-1] + (3, 3))
    K[..., 0, 1] = -k[..., 2]; K[..., 0, 2] = k[..., 1]
    K[..., 1, 0] = k[..., 2]; K[..., 1, 2] = -k[..., 0]
    K[..., 2, 0] = -k[..., 1]; K[..., 2, 1] = k[..., 0]
    return np.eye(3) + np.sin(th)[..., None] * K + (1 - np.cos(th))[..., None] * (K @ K)


def blend_shapes(beta, shapedirs, n_shape=300, n_expr=100):
    """beta 前 n_shape 个是身份、后面 n_expr 个是表情。"""
    if isinstance(beta, np.ndarray):
        b = beta
    else:
        import torch
        b = beta
    sh = shapedirs[:, :, :n_shape]
    ex = shapedirs[:, :, n_shape:n_shape + n_expr]
    try:
        import torch
        if isinstance(beta, torch.Tensor):
            return shape_offsets(b, sh, ex)
    except Exception:
        pass
    return None


def forward(model, shape=None, expr=None, pose=None, posedirs=True, dtype=None):
    """FLAME 前向。pose: (5,3) 轴角 = [neck/global, head, jaw, eyeL, eyeR]。
    返回 (5023,3)。weights 归一化后做 LBS。"""
    import torch
    if dtype is None:
        if isinstance(shape, torch.Tensor):
            dtype = shape.dtype
        elif isinstance(pose, torch.Tensor):
            dtype = pose.dtype
        else:
            dtype = torch.float64
    elif dtype is np.float64 or dtype is np.float32:
        dtype = torch.float64
    dev = torch.device("cpu")
    if isinstance(shape, torch.Tensor):
        dev = shape.device
    elif isinstance(pose, torch.Tensor):
        dev = pose.device
    t = lambda a: torch.as_tensor(a, dtype=dtype, device=dev)
    vt = t(model["v_template"]); sdir = t(model["shapedirs"]); w = t(model["weights"])
    jur = t(model["J_regressor"]); faces = torch.as_tensor(model["f"]).long()
    if shape is None:
        shape = torch.zeros(300, dtype=dtype, device=dev)
    if expr is None:
        expr = torch.zeros(model["n_expr"], dtype=dtype, device=dev)
    shape = torch.as_tensor(shape, dtype=dtype); expr = torch.as_tensor(expr, dtype=dtype)
    n_sh = int(shape.numel())
    v = vt + (sdir[:, :, :n_sh] @ shape) + (sdir[:, :, 300:300 + model["n_expr"]] @ expr)
    if pose is None:
        pose = torch.zeros((5, 3), dtype=dtype, device=dev)
    pose = torch.as_tensor(pose, dtype=dtype)
    if posedirs and float(pose[1:].abs().max()) > 0:
        Rm = rodrigues(pose[1:])              # (4,3,3)
        pf = (Rm - torch.eye(3, dtype=dtype, device=dev)).reshape(-1)  # 36
        v = v + (t(model["posedirs"]) @ pf)
    J = jur @ v                              # (5,3)
    R = rodrigues(pose)                       # (5,3,3)
    G = []
    for i in range(5):
        p = int(model["parents"][i])
        Ti = torch.eye(4, dtype=dtype, device=dev)
        Ti[:3, :3] = R[i]
        Ti[:3, 3] = J[i] - R[i] @ J[i]
        G.append(Ti if p < 0 else G[p] @ Ti)
    G = torch.stack(G)                         # (5,4,4)
    vh = torch.cat([v, torch.ones_like(v[:, :1])], dim=1)   # (N,4)
    tv = torch.einsum("jab,nb->nja", G, vh)[..., :3]        # (N,5,3)
    return (w[:, :, None] * tv).sum(1)


def save_flame_npz(path, model):
    """把 pkl 转成 npz，免得每次反序列化 chumpy stub。"""
    np.savez(path, **{k: model[k] for k in ("v_template", "shapedirs", "posedirs", "J_regressor", "weights", "f", "parents", "J")})


def _probe():
    m = load_flame()
    print("v_template", m["v_template"].shape, "shapedirs", m["shapedirs"].shape, "posedirs", m["posedirs"].shape,
          "weights", m["weights"].shape, "f", m["f"].shape, "parents", m["parents"], "J", m["J"].round(4).tolist())
    print("argmax weight counts", np.bincount(m["weights"].argmax(1), minlength=5))
    fi, bc = load_landmark_embedding()
    l68 = landmarks68(m["v_template"], m["f"], fi, bc)
    for i in (27, 30, 36, 45, 39, 42, 51, 57, 8, 0, 16):
        print("lm68", i, np.round(l68[i], 4))
    print("eye outer dist", np.linalg.norm(l68[36] - l68[45]), "eye inner", np.linalg.norm(l68[39] - l68[42]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()
    if args.probe:
        _probe()
