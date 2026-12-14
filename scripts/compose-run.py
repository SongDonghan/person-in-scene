#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合成场景一键流水线：读场景 → 读人物 → 单帧硬对位 → 打包高斯 → 接 Brush 外观 → DP2 深度挡板。

六步都是现成脚本，这里只负责按顺序跑、透传参数，并把每一步的进度与参数值写进
<out>/progress.json（GUI「合成场景 · 运行」页轮询它）。子进程输出统一落在
<out>/compose.log。

用法：
  python scripts/compose-run.py --scene data/ns/360_room \
      --person data/anny/person1/walk_flame_fit_tex.glb \
      --out results/align-runs/360_room-20261215-010000 \
      --camera-height 1.6 --fill 0.55 --width 896
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
DP2_PY = ROOT / ".venv-dp2" / "Scripts" / "python.exe"

# key, 中文标签, 进度权重（六步合计 1.0）
STEPS = [
    ("scene-meta", "读场景元数据", 0.05),
    ("person-meta", "读人物元数据", 0.05),
    ("studio-align", "单帧硬对位", 0.30),
    ("comp-pack", "打包场景点云", 0.10),
    ("brush-comp", "接 Brush 外观（3DGS）", 0.20),
    ("dp2-depth", "DP2 深度挡板", 0.30),
]


def pct(steps):
    p = 0.0
    for s, w in zip(steps, [x[2] for x in STEPS]):
        state = s.get("state")
        if state == "done":
            p += w
        elif state == "running":
            p += w * 0.5
    return round(min(1.0, p) * 100.0, 1)


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def fmt_int(n):
    try:
        return "{:,}".format(int(n))
    except Exception:
        return "—"


def find_brush_run(ds: Path):
    """给一个 data/ns 数据集找它最新一次「已完成、有导出」的 Brush run。

    找不到就返回 None（合成仍可跑，comp 页会退回点云高斯兜底）。
    """
    runs = ROOT / "outputs" / "_runs"
    if not runs.is_dir():
        return None
    try:
        want = str(ds.resolve().relative_to(ROOT)).replace("\\", "/").lower()
    except Exception:
        want = str(ds).replace("\\", "/").lower()
    best = None
    for d in runs.iterdir():
        if not d.is_dir():
            continue
        sp = d / "status.json"
        if not sp.exists():
            continue
        try:
            st = json.loads(sp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if str(st.get("model") or "").lower() != "brush" and not d.name.endswith("_brush"):
            continue
        if str(st.get("data") or "").replace("\\", "/").lower() != want:
            continue
        if str(st.get("state") or "").lower() not in ("finished", "done", "complete", "completed"):
            continue
        if not list(d.glob("export_*.ply")):
            continue
        if best is None or d.name > best.name:
            best = d
    return best


def values_from_comp(comp: dict) -> list:
    """把 composite.json 里反推出来的实际参数摊成 GUI 看得懂的 k/v 行。"""
    ca = comp.get("camera") or {}
    pl = comp.get("placement") or {}
    sc = comp.get("scale") or {}
    gl = comp.get("ground") or {}
    pe = comp.get("person") or {}
    rd = comp.get("render") or {}
    scn = comp.get("scene") or {}
    rs = ca.get("render_size") or [0, 0]
    out = []

    def add(k, v):
        out.append({"k": k, "v": v})

    add("相机高度", "%.2f m" % float(ca.get("height_m") or 0))
    add("占画比（目标）", "%.2f" % float(pl.get("fill_target") or 0))
    add("朝向", "%.1f°" % float(pl.get("yaw_deg") or 0))
    add("人-相机距离", "%.2f m" % float(pl.get("distance_m") or 0))
    add("机位帧", "%s（%s）" % (ca.get("frame_index"), Path(str(ca.get("image") or "")).name or "—"))
    add("米 / 单位", "%.4f" % float(sc.get("meters_per_unit") or 0))
    add("人物身高", "%.2f m" % float(pe.get("height_m") or 0))
    add("地面拟合 RMS", "%.2f cm" % (float(gl.get("rms_m") or 0) * 100.0))
    add("场景点云", "%s 点" % fmt_int(scn.get("point_count")))
    add("采样点", fmt_int(rd.get("samples")))
    add("可见 / 遮挡点", "%s / %s" % (fmt_int(rd.get("visible_points")), fmt_int(rd.get("occluded_points"))))
    add("输出图", "%s × %s" % (rs[0], rs[1]))
    return out


def main():
    ap = argparse.ArgumentParser(description="合成场景：场景 → 人物 → 硬对位 → 点云 → 深度挡板")
    ap.add_argument("--scene", required=True, help="data/ns/<name> 或绝对路径")
    ap.add_argument("--person", required=True, help="人物 glb（*_flame.glb 或 *_fit_tex.glb）")
    ap.add_argument("--out", required=True, help="输出目录（results/align-runs/<set>）")
    ap.add_argument("--camera-height", type=float, default=1.6)
    ap.add_argument("--fill", type=float, default=0.55)
    ap.add_argument("--distance", type=float, default=0.0)
    ap.add_argument("--yaw", type=float, default=None)
    ap.add_argument("--frame", type=int, default=-1)
    ap.add_argument("--width", type=int, default=896)
    ap.add_argument("--samples", type=int, default=260000)
    ap.add_argument("--no-depth", action="store_true", help="跳过 DP2 深度挡板（只用点云遮挡）")
    ap.add_argument("--no-brush", action="store_true", help="不接 Brush 3DGS 外观（保留点云高斯兜底）")
    ap.add_argument("--brush-run", default=None, help="指定 Brush run 目录；默认自动找该数据集最新已完成的那个")
    args = ap.parse_args()

    ds = Path(args.scene)
    if not ds.is_absolute():
        ds = ROOT / ds
    person = Path(args.person)
    if not person.is_absolute():
        person = ROOT / person
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    log = open(out / "compose.log", "ab", buffering=0)

    brush_run = None
    if args.brush_run:
        brush_run = Path(args.brush_run)
        if not brush_run.is_absolute():
            brush_run = ROOT / brush_run
    elif not args.no_brush:
        brush_run = find_brush_run(ds)

    def say(s):
        log.write((s + "\n").encode("utf-8"))

    t0 = time.time()
    steps = [{"key": k, "label": lab, "state": "pending", "ms": 0, "note": ""} for k, lab, _ in STEPS]
    params = {
        "scene": ds.name,
        "scene_path": str(ds),
        "person": str(person.relative_to(ROOT)) if str(person).startswith(str(ROOT)) else str(person),
        "camera_height": args.camera_height,
        "fill": args.fill,
        "distance": args.distance if args.distance > 0 else None,
        "yaw": args.yaw,
        "frame": args.frame if args.frame >= 0 else None,
        "width": args.width,
        "samples": args.samples,
        "depth": not args.no_depth,
        "brush_run": str(brush_run.relative_to(ROOT)).replace("\\", "/") if (brush_run and str(brush_run.resolve()).startswith(str(ROOT))) else (str(brush_run) if brush_run else None),
    }
    prog = {
        "set": out.name,
        "state": "running",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": 0.0,
        "progress": 0.0,
        "steps": steps,
        "params": params,
        "values": [],
        "error": None,
    }

    def flush(state=None):
        if state:
            prog["state"] = state
        prog["elapsed_s"] = round(time.time() - t0, 1)
        prog["progress"] = pct(steps)
        tmp = out / "progress.json.tmp"
        tmp.write_text(json.dumps(prog, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(out / "progress.json")

    scene_json = out / "scene.json"
    person_json = out / "person.json"
    comp_dir = out / "comp"
    comp_json = out / "composite.json"

    cmds = {
        "scene-meta": [PY, "scripts/scene-meta.py", "--data", str(ds), "--out", str(scene_json),
                       "--camera-height", "%.3f" % args.camera_height],
        "person-meta": [PY, "scripts/person-meta.py", "--glb", str(person), "--out", str(person_json)],
        "studio-align": [PY, "scripts/studio-align.py", "--scene", str(scene_json), "--person", str(person_json),
                         "--out", str(out), "--width", str(args.width), "--fill", "%.3f" % args.fill,
                         "--samples", str(args.samples)],
        "comp-pack": [PY, "scripts/comp-pack.py", "--composite", str(comp_json), "--out", str(comp_dir)],
        "brush-comp": [PY, "scripts/brush-to-comp.py", "--run", str(brush_run or ""), "--dir", str(out)],
        "dp2-depth": [str(DP2_PY), "scripts/dp2-depth.py", "--composite", str(comp_json), "--out", str(comp_dir)],
    }
    if args.frame is not None and args.frame >= 0:
        cmds["studio-align"] += ["--frame", str(args.frame)]
    if args.distance and args.distance > 0:
        cmds["studio-align"] += ["--distance", "%.3f" % args.distance]
    if args.yaw is not None:
        cmds["studio-align"] += ["--yaw", "%.3f" % args.yaw]

    say("合成场景  %s" % out.name)
    say("场景  %s" % ds)
    say("人物  %s" % person)
    flush()

    for i, (key, lab, _w) in enumerate(STEPS):
        st = steps[i]
        if key == "brush-comp" and brush_run is None:
            st["state"] = "skipped"
            st["note"] = "没有已完成的 Brush 训练 · 保留点云高斯兜底"
            say("\n== %s ==\n-- %s" % (lab, st["note"]))
            flush()
            continue
        if key == "dp2-depth" and (args.no_depth or not DP2_PY.exists()):
            st["state"] = "skipped"
            st["note"] = "跳过（--no-depth）" if args.no_depth else "没有 .venv-dp2，退回点云遮挡"
            say("\n== %s ==\n-- %s" % (lab, st["note"]))
            flush()
            continue
        st["state"] = "running"
        st_t0 = time.time()
        say("\n== %s ==" % lab)
        say("$ " + " ".join(str(c) for c in cmds[key]))
        flush()
        proc = subprocess.Popen([str(c) for c in cmds[key]], cwd=str(ROOT),
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        rc = proc.wait()
        st["ms"] = int(round((time.time() - st_t0) * 1000))
        if rc != 0:
            st["state"] = "failed"
            st["note"] = "exit %d" % rc
            prog["error"] = "%s 失败（exit %d）" % (lab, rc)
            say("-- %s exit %d" % (lab, rc))
            flush("failed")
            log.close()
            return rc
        st["state"] = "done"
        try:
            if key == "scene-meta":
                sj = read_json(scene_json)
                st["note"] = "%s 帧 · 点云 %s" % (sj["cameras"]["count"], fmt_int(sj["source"]["point_count"]))
            elif key == "person-meta":
                pj = read_json(person_json)
                st["note"] = "身高 %.2f m" % float(pj.get("height_m") or 0)
            elif key == "studio-align":
                comp = read_json(comp_json)
                st["note"] = "帧 %s · 朝向 %.1f° · %.2f m" % (
                    comp["camera"].get("frame_index"), float(comp["placement"].get("yaw_deg") or 0),
                    float(comp["placement"].get("distance_m") or 0))
                prog["values"] = values_from_comp(comp)
            elif key == "comp-pack":
                mm = read_json(comp_dir / "meta.json")
                st["note"] = "%s 点 · %.2f MB" % (fmt_int(mm.get("count")), float(mm.get("bytes") or 0) / 1048576.0)
                prog["values"].append({"k": "点云兜底高斯", "v": "%s 点 · %.2f MB" % (fmt_int(mm.get("count")), float(mm.get("bytes") or 0) / 1048576.0)})
                pm = mm.get("point_m")
                if pm is not None:
                    prog["values"].append({"k": "兜底半径", "v": "%.0f mm" % (float(pm) * 1000.0)})
            elif key == "brush-comp":
                bm = read_json(comp_dir / "brush" / "meta.json")
                st["note"] = "%s 点 · %.1f MB · %s" % (fmt_int(bm.get("count")), float(bm.get("bytes") or 0) / 1048576.0, bm.get("title") or "")
                prog["values"].append({"k": "场景 3DGS", "v": "%s 点 · %.1f MB" % (fmt_int(bm.get("count")), float(bm.get("bytes") or 0) / 1048576.0)})
                if bm.get("point_m") is not None:
                    prog["values"].append({"k": "3DGS 中位半径", "v": "%.1f mm" % (float(bm.get("point_m")) * 1000.0)})
                prog["values"].append({"k": "Brush 导出", "v": str(bm.get("brush_ply") or "")})
            elif key == "dp2-depth":
                dm = read_json(comp_dir / "depth.json")
                st["note"] = "%s · abs_rel %.2f%%" % (dm.get("model") or "DP2", float(dm.get("abs_rel") or 0) * 100.0)
                prog["values"].append({"k": "深度挡板", "v": "%s×%s 格 · abs_rel %.2f%%" % (dm.get("width"), dm.get("height"), float(dm.get("abs_rel") or 0) * 100.0)})
                prog["values"].append({"k": "深度模型", "v": str(dm.get("model") or "DP2")})
        except Exception as exc:  # 读数失败不影响主流程，但要把原因留在 note 里
            st["note"] = (st["note"] + " · " if st["note"] else "") + "读数失败: %s" % exc
        say("-- %s exit 0 · %.1f s" % (lab, st["ms"] / 1000.0))
        flush()

    prog["state"] = "done"
    flush()
    say("")
    say("完成：合成场景 %s · 用时 %.1f s" % (out.name, time.time() - t0))
    log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
