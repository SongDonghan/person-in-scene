// 合成预览页（阶段2 遮挡）：把 comp-view.js 的渲染器接到三页签上。
// 三个页签：新建（选对位结果 + 动作）→ 运行（打包/读数/日志）→ 查看（实时合成画面）。
import { createCompViewer } from "/comp-view.js?v=33";

var $ = function (id) { return document.getElementById(id); };
function txt(el, s) { if (el) { el.textContent = s; } }
function show(el, v) { if (el) { el.hidden = !v; } }

var viewer = null;
var payload = null;
var view = "frame";          // frame 机位 / roam 漫游 / points 点云
var photoUrl = null;         // composite 的原图，只在机位视图里当底图
var duration = 0;
var playing = true;
var dragging = false;
var statTimer = 0;

function setState(s) { txt($("stateText"), s); }

function say(msg) {
  var el = $("cvMsg");
  if (!el) { return; }
  el.textContent = msg || "";
  el.hidden = !msg;
}

function logline(s) {
  var pre = $("cvLog");
  if (!pre) { return; }
  pre.hidden = false;
  pre.textContent = (pre.textContent ? pre.textContent + "\n" : "") + s;
  pre.scrollTop = pre.scrollHeight;
}

function loadOptions() {
  return fetch("/api/comp/options", { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (o) {
      var runs = (o.runs || []).filter(function (m) { return m.composite; });
      var selR = $("cvRun");
      selR.textContent = "";
      if (!runs.length) {
        var op = document.createElement("option");
        op.textContent = "还没有对位结果";
        op.value = "";
        selR.appendChild(op);
        say("先去「静态对位」跑一次，再回来合成。");
        return null;
      }
      runs.forEach(function (m) {
        var op = document.createElement("option");
        op.value = m.name;
        var lab = m.label || m.name || "";
        // 新结果 label 已经是「数据集 · HH:MM」，老结果只是数据集名，别拼成「360_room · 360_room」
        op.textContent = m.dataset && lab.indexOf(m.dataset) < 0 ? lab + " · " + m.dataset : lab;
        selR.appendChild(op);
      });
      // 默认选 360_room 那次对位：garden 的地平面估计不稳，当展示图会误导
      for (var r = 0; r < selR.options.length; r++) {
        if (/room/i.test(selR.options[r].textContent)) { selR.selectedIndex = r; break; }
      }
      var selA = $("cvAction");
      selA.textContent = "";
      (o.actions || []).forEach(function (a) {
        var op = document.createElement("option");
        op.value = a.path;
        // data/anny 下有多个人物目录，文件名一模一样，必须带目录名才分得清
        op.textContent = a.person ? a.name + " · " + a.person : a.name;
        selA.appendChild(op);
      });
      // 默认挑一个带动作的完整人体：排在最前的是头部/未绑动作的 GLB，选中会「人不动」
      var want = 0;
      for (var i = 0; i < selA.options.length; i++) {
        if (/person1[\\/].*walk/i.test(selA.options[i].value)) { want = i; break; }
      }
      if (!want) {
        for (var k = 0; k < selA.options.length; k++) {
          if (/walk/i.test(selA.options[k].value)) { want = k; break; }
        }
      }
      for (var j = 0; j < selA.options.length && !want; j++) {
        if (/(dance|idle)/i.test(selA.options[j].value)) { want = j; break; }
      }
      selA.selectedIndex = want;
      $("cvGo").disabled = false;
      return o;
    })
    .catch(function () { say("接口没起来？"); return null; });
}

var VIEW_NAME = { frame: "机位", roam: "漫游", points: "点云" };

function setViewMode(name) {
  var mode = name === "roam" || name === "points" ? name : "frame";
  view = mode;
  Array.prototype.forEach.call(document.querySelectorAll("#cvModes [data-view]"), function (b) {
    var on = b.dataset.view === mode;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  // 照片底图只在 composite 机位成立，漫游/点云必须关掉
  if (viewer) {
    viewer.setView(mode);
    viewer.setBackground(mode === "frame" ? photoUrl : null);
  }
  // 「点云」只在机位视图里是「底板上叠点云」，漫游/点云视图它一直是亮的
  var pts = $("cvPts");
  if (pts) { pts.disabled = mode !== "frame"; }
  // 锁定机位只在机位视图成立：镜头已经交给漫游控制，勾选状态要跟着走
  var lk = $("cvLock");
  if (lk) {
    lk.checked = mode === "frame";
    lk.disabled = mode !== "frame";
  }
  return mode;
}

function ensureViewer() {
  if (viewer) { return viewer; }
  viewer = createCompViewer($("cvCanvas"));
  window.__compView = viewer;
  return viewer;
}

function fmt(n, d) {
  if (n === null || n === undefined || isNaN(n)) { return "—"; }
  return Number(n).toFixed(d === undefined ? 2 : d);
}

function loadScene(explicitSet, explicitAction) {
  var set = explicitSet || $("cvRun").value;
  var act = explicitAction || $("cvAction").value;
  if (!set) { return; }
  $("cvGo").disabled = true;
  $("cvGo").textContent = "载入中…";
  say("打包点云、载入人物，第一次要几秒。");
  setState("运行中");
  txt($("cvRunState"), "载入中");
  txt($("cvRunSet"), set);
  show($("cvRunEmpty"), false);
  $("cvLog").textContent = "";
  $("cvLog").hidden = false;

  fetch("/api/comp/scene?set=" + encodeURIComponent(set) + "&action=" + encodeURIComponent(act), { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (p) {
      if (p.error) { throw new Error(p.error); }
      payload = p;
      (p.log || []).forEach(logline);
      logline("高斯 " + p.scene.count + " 点 · " + fmt(p.scene.bytes / 1048576, 2) + " MB · " + fmt(p.scene.point_m * 1000, 0) + " mm");
      txt($("cvRunScene"), (p.set || "") + " · frame " + (p.camera.frame_index != null ? p.camera.frame_index : "—"));
      txt($("cvRunPerson"), (p.person.name || "") + " · " + fmt(p.person.height_m, 2) + " m");
      txt($("cvRunCount"), p.scene.count);
      txt($("cvViewMeta"), (p.set || "") + " · " + p.camera.render_size.join("×"));
      return loadRuntime(p);
    })
    .then(function (info) {
      txt($("cvRunState"), "就绪");
      setState("就绪");
      show($("cvEmpty"), false);
      say("");
      if (window.Panes) { window.Panes.show("view"); }
      var sel = $("cvClip");
      sel.textContent = "";
      (info.clips || []).forEach(function (name, i) {
        var op = document.createElement("option");
        op.value = String(i);
        op.textContent = name || ("clip " + i);
        sel.appendChild(op);
      });
      sel.disabled = !(info.clips || []).length;
      duration = info.duration || 0;
      playing = true;
      txt($("cvPlay"), "暂停");
      $("cvPlay").disabled = !(info.clips || []).length;
      $("cvReset").disabled = false;
      $("cvTime").disabled = !(info.clips || []).length;
      if (duration) { $("cvTime").max = "1000"; }
    })
    .catch(function (err) {
      txt($("cvRunState"), "失败");
      setState("就绪");
      say("载入失败：" + (err && err.message ? err.message : err));
      logline("!! " + (err && err.message ? err.message : err));
    })
    .then(function () {
      $("cvGo").disabled = false;
      $("cvGo").textContent = "载入合成";
    });
}

function loadRuntime(p) {
  var v = ensureViewer();
  // composite 里 c2w 是 4×4 嵌套数组，渲染器要摊平的 16 个数
  var c2w = p.camera.c2w;
  if (Array.isArray(c2w) && Array.isArray(c2w[0])) {
    // composite 里 c2w 是行主序 4×4（平移在最后一列），three 要列主序的 16 个数
    var flat = [];
    for (var ci = 0; ci < 4; ci++) {
      for (var ri = 0; ri < 4; ri++) { flat.push(c2w[ri][ci]); }
    }
    c2w = flat;
  }
  window.__compDbg = { set: p.set, c2w: c2w.slice(0, 16) };
  v.setCamera(c2w, {
    width: p.camera.width, height: p.camera.height,
    fl_x: p.camera.fl_x, fl_y: p.camera.fl_y,
    cx: p.camera.cx, cy: p.camera.cy,
    distance: p.camera.distance
  });
  v.setLock($("cvLock").checked);
  v.setOcclusion($("cvOcc").checked);
  if ($("cvPts")) { v.setPoints($("cvPts").checked); }
  if ($("cvDist")) { v.setDepth(parseFloat($("cvDist").value) || 0); }
  if ($("cvLat")) { v.setLateral(parseFloat($("cvLat").value) || 0); }
  var depthReady = null;
  if (p.depth && p.depth.url) {
    if ($("cvDepth")) { v.setDepthOn($("cvDepth").checked); }
    depthReady = v.loadDepth(p.depth.url, p.depth.meta).then(function (info) {
      var m = p.depth.meta || {};
      logline("深度挡板 " + info.cols + "×" + info.rows + " 格 · 锚定 scale " + fmt(m.scale, 2)
        + " · abs_rel " + fmt((m.abs_rel || 0) * 100, 1) + "%");
    }).catch(function (err) {
      logline("!! 深度挡板：" + (err && err.message ? err.message : err));
    });
  } else {
    logline("没有 DP2 深度，遮挡退回稀疏点云挡板");
  }
  // 几何代理（阶段 1 的 TSDF mesh）：多视一致，漫游到别的机位也成立
  if ($("cvGeom")) { v.setGeomOn($("cvGeom").checked); }
  if ($("cvGeomShade")) { v.setGeomShade($("cvGeomShade").checked); }
  var geomReady = null;
  if (p.geom && p.geom.url) {
    geomReady = v.loadGeom(p.geom.url).then(function (info) {
      logline("几何代理 " + info.triangles + " 三角形 · " + info.vertices + " 顶点"
        + (info.colors ? " · 带顶点色" : "") + (info.normals ? " · 带法线" : ""));
    }).catch(function (err) {
      logline("!! 几何代理：" + (err && err.message ? err.message : err));
    });
  } else {
    logline("没有几何代理，遮挡只剩 DP2 单帧深度与点云");
  }
  photoUrl = p.photo || null;
  v.setView(view);
  v.setBackground(view === "frame" ? photoUrl : null).then(function (ok) {
    logline(ok ? "底图已加载" : (view === "frame" ? "没有底图，只画点云" : "漫游/点云视图：底图已关"));
  });
  v.start();
  return Promise.all([
    v.loadSplat(p.scene.url, p.scene.meta),
    v.loadPerson(p.person.url, p.person),
    depthReady,
    geomReady
  ]);
}

// ---- 合成场景向导：选场景 + 选人物 → 五步进度 + 参数值 → 合成 ----
var composeTimer = 0;
var composeSet = null;
var composePerson = "";
var composeLastLog = "";

function sayCompose(msg) {
  var el = $("cmpMsg");
  if (!el) { return; }
  el.textContent = msg || "";
  el.hidden = !msg;
}

function loadComposeOptions() {
  return fetch("/api/compose/options", { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (o) {
      var ss = $("cmpScene");
      if (ss) {
        ss.textContent = "";
        (o.scenes || []).forEach(function (s) {
          var op = document.createElement("option");
          op.value = s.name;
          op.textContent = s.name + " · " + s.frames + " 帧" + (s.recon === "brush" ? " · Brush " + s.brush_step : " · 未训练");
          ss.appendChild(op);
        });
        for (var i = 0; i < ss.options.length; i++) {
          if (/^360_room$/.test(ss.options[i].value)) { ss.selectedIndex = i; break; }
        }
      }
      var ps = $("cmpPerson");
      if (ps) {
        ps.textContent = "";
        (o.persons || []).forEach(function (a) {
          var op = document.createElement("option");
          op.value = a.path;
          op.textContent = a.person ? a.name + " · " + a.person : a.name;
          ps.appendChild(op);
        });
        var want = -1;
        for (var j = 0; j < ps.options.length; j++) {
          if (/person1[\\/].*walk_flame_fit_tex\.glb$/.test(ps.options[j].value)) { want = j; break; }
        }
        if (want < 0) {
          for (var k = 0; k < ps.options.length; k++) { if (/walk_flame/.test(ps.options[k].value)) { want = k; break; } }
        }
        if (want < 0) {
          for (var m = 0; m < ps.options.length; m++) { if (/flame/i.test(ps.options[m].value)) { want = m; break; } }
        }
        if (want < 0) { want = 0; }
        ps.selectedIndex = want;
      }
      if ($("cmpGo")) { $("cmpGo").disabled = !(ss && ss.value && ps && ps.value); }
      return o;
    })
    .catch(function () { return null; });
}

function renderCompose(st) {
  if (!st) { return; }
  var p = Math.max(0, Math.min(100, Number(st.progress) || 0));
  var fill = $("cmpProgFill");
  if (fill) { fill.style.transform = "scaleX(" + (p / 100).toFixed(3) + ")"; }
  txt($("cmpProgPct"), Math.round(p) + "%");
  var steps = st.steps || [];
  var cur = "";
  for (var i = 0; i < steps.length; i++) { if (steps[i].state === "running") { cur = steps[i].label; } }
  var head = "";
  if (st.state === "done") { head = "完成 · 用时 " + fmt(st.elapsed_s, 1) + " s"; }
  else if (st.state === "failed") { head = "失败 · 用时 " + fmt(st.elapsed_s, 1) + " s"; }
  else if (st.state === "running") { head = (cur || "排队中") + " · 用时 " + fmt(st.elapsed_s, 1) + " s"; }
  else { head = "等待进度…"; }
  txt($("cmpProgText"), head);
  var ol = $("cmpSteps");
  if (ol) {
    ol.textContent = "";
    steps.forEach(function (s, idx) {
      var li = document.createElement("li");
      li.className = "cmpStep";
      li.dataset.state = s.state || "";
      var ic = document.createElement("i");
      ic.textContent = s.state === "done" ? "✓" : s.state === "failed" ? "✗" : s.state === "running" ? "…" : "—";
      var b = document.createElement("b");
      b.textContent = (idx + 1) + ". " + (s.label || s.key);
      var em = document.createElement("em");
      var ms = s.ms != null ? (s.ms / 1000).toFixed(1) + " s" : "";
      em.textContent = [s.note || "", ms].filter(Boolean).join(" · ");
      li.appendChild(ic); li.appendChild(b); li.appendChild(em);
      ol.appendChild(li);
    });
  }
  var dl = $("cmpValues");
  if (dl) {
    var vals = st.values || [];
    dl.textContent = "";
    dl.hidden = !vals.length;
    vals.forEach(function (v) {
      var d = document.createElement("div");
      d.className = "figtile";
      var dt = document.createElement("dt");
      dt.textContent = v.k;
      var dd = document.createElement("dd");
      dd.textContent = v.v == null ? "—" : String(v.v);
      d.appendChild(dt); d.appendChild(dd);
      dl.appendChild(d);
    });
  }
  if (st.log != null && st.log !== composeLastLog) {
    composeLastLog = st.log;
    $("cvLog").hidden = false;
    $("cvLog").textContent = st.log;
    $("cvLog").scrollTop = $("cvLog").scrollHeight;
  }
  show($("cvRunEmpty"), false);
  txt($("cvRunSet"), st.set || "");
  if (st.params) {
    if (st.params.scene) { txt($("cvRunScene"), st.params.scene); }
    if (st.params.person) { txt($("cvRunPerson"), String(st.params.person).split(/[\\/]/).pop()); }
  }
  if (st.state === "failed") { txt($("cvRunState"), "失败"); }
  else if (st.state === "done") { txt($("cvRunState"), "完成"); }
  else { txt($("cvRunState"), "运行中"); }
}

function pollCompose() {
  if (!composeSet) { return; }
  var set = composeSet;
  fetch("/api/compose/status?set=" + encodeURIComponent(set), { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (st) {
      if (set !== composeSet) { return; }
      if (st.error && !st.steps) { throw new Error(st.error); }
      renderCompose(st);
      if (st.state === "done") {
        composeTimer = 0;
        $("cmpGo").disabled = false;
        $("cmpGo").textContent = "开始合成";
        loadOptions();
        loadScene(set, composePerson);
      } else if (st.state === "failed") {
        composeTimer = 0;
        $("cmpGo").disabled = false;
        $("cmpGo").textContent = "开始合成";
        sayCompose("合成失败：" + (st.error || "未知错误"));
      } else {
        composeTimer = window.setTimeout(pollCompose, 700);
      }
    })
    .catch(function (err) {
      sayCompose("进度读取失败：" + (err && err.message ? err.message : err));
      composeTimer = window.setTimeout(pollCompose, 2000);
    });
}

function startCompose() {
  var ss = $("cmpScene");
  var ps = $("cmpPerson");
  if (!ss || !ps || !ss.value || !ps.value) { return; }
  var body = {
    scene: ss.value, person: ps.value,
    camera_height: $("cmpCamH").value, fill: $("cmpFill").value,
    yaw: $("cmpYaw").value, frame: $("cmpFrame").value, distance: $("cmpDist").value,
    width: $("cmpWidth").value, samples: $("cmpSamples").value
  };
  sayCompose("");
  $("cmpGo").disabled = true;
  $("cmpGo").textContent = "合成中…";
  fetch("/api/compose/run", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  }).then(function (r) { return r.json(); }).then(function (res) {
    if (res.error) { throw new Error(res.error); }
    composeSet = res.set;
    composePerson = ps.value;
    composeLastLog = "";
    $("cvLog").textContent = "";
    $("cvLog").hidden = false;
    $("cmpProg").hidden = false;
    renderCompose({ state: "running", progress: 0, steps: [], values: [], log: "" });
    if (window.Panes) { window.Panes.show("run"); }
    composeTimer = window.setTimeout(pollCompose, 400);
  }).catch(function (err) {
    $("cmpGo").disabled = false;
    $("cmpGo").textContent = "开始合成";
    sayCompose("没合成起来：" + (err && err.message ? err.message : err));
  });
}

function tickStat() {
  var d = window.__compDiag;
  if (d) {
    var line = d.count + " 高斯 · " + (VIEW_NAME[d.view] || "机位") + " · " + d.w + "×" + d.h + " · " + d.fps + " fps · 动作 " + fmt(d.t, 2) + " s";
    if (d.view && d.view !== "frame") { line += " · 步速 " + fmt(d.speed, 1) + " m/s"; }
    txt($("cvStat"), line + (d.err ? " · glErr " + d.err : ""));
    if (!dragging && duration && d.play) {
      $("cvTime").value = String(Math.round((d.t / duration) * 1000));
    }
    if (d.play !== playing) {
      playing = d.play;
      txt($("cvPlay"), playing ? "暂停" : "播放");
    }
  }
  statTimer = window.setTimeout(tickStat, 400);
}

function wire() {
  $("cvGo").addEventListener("click", loadScene);
  if ($("cmpGo")) { $("cmpGo").addEventListener("click", startCompose); }
  var modes = $("cvModes");
  if (modes) {
    modes.addEventListener("click", function (e) {
      var b = e.target.closest ? e.target.closest("[data-view]") : null;
      if (b) { setViewMode(b.dataset.view); }
    });
  }
  $("cvLock").addEventListener("change", function () {
    if (viewer) { viewer.setLock(this.checked); }
  });
  $("cvOcc").addEventListener("change", function () {
    if (viewer) { viewer.setOcclusion(this.checked); }
  });
  if ($("cvPts")) {
    $("cvPts").addEventListener("change", function () {
      if (viewer) { viewer.setPoints(this.checked); }
    });
  }
  if ($("cvDepth")) {
    $("cvDepth").addEventListener("change", function () {
      if (viewer) { viewer.setDepthOn(this.checked); }
    });
  }
  if ($("cvGeom")) {
    $("cvGeom").addEventListener("change", function () {
      if (viewer) { viewer.setGeomOn(this.checked); }
    });
  }
  if ($("cvGeomShade")) {
    $("cvGeomShade").addEventListener("change", function () {
      if (viewer) { viewer.setGeomShade(this.checked); }
    });
  }
  $("cvPlay").addEventListener("click", function () {
    if (!viewer) { return; }
    playing = !playing;
    viewer.setPlaying(playing);
    txt($("cvPlay"), playing ? "暂停" : "播放");
  });
  $("cvReset").addEventListener("click", function () {
    if (!viewer) { return; }
    setViewMode("frame");
    viewer.resetView();
    $("cvLock").checked = true;
    if ($("cvDist")) { $("cvDist").value = "0"; txt($("cvDistV"), "0.0 m"); viewer.setDepth(0); }
    if ($("cvLat")) { $("cvLat").value = "0"; txt($("cvLatV"), "0.0 m"); viewer.setLateral(0); }
  });
  if ($("cvDist")) {
    $("cvDist").addEventListener("input", function () {
      var d = parseFloat(this.value) || 0;
      txt($("cvDistV"), d.toFixed(1) + " m");
      if (viewer) { viewer.setDepth(d); }
    });
  }
  if ($("cvLat")) {
    $("cvLat").addEventListener("input", function () {
      var d = parseFloat(this.value) || 0;
      txt($("cvLatV"), d.toFixed(1) + " m");
      if (viewer) { viewer.setLateral(d); }
    });
  }
  $("cvClip").addEventListener("change", function () {
    if (!viewer) { return; }
    viewer.play(parseInt(this.value, 10) || 0);
    playing = true;
    txt($("cvPlay"), "暂停");
  });
  var t = $("cvTime");
  t.addEventListener("pointerdown", function () { dragging = true; });
  t.addEventListener("pointerup", function () { dragging = false; });
  t.addEventListener("input", function () {
    if (!viewer || !duration) { return; }
    var v = (parseInt(t.value, 10) || 0) / 1000 * duration;
    viewer.setPlaying(false);
    viewer.setTime(v);
    playing = false;
    txt($("cvPlay"), "播放");
  });
  document.addEventListener("pane:show", function (e) {
    if (!e.detail) { return; }
    if (e.detail.pane === "view" && viewer) { viewer.start(); }
  });
}

function paintGpu() {
  fetch("/api/state", { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (s) {
      var g = s.gpu || {};
      if (g.name) { txt($("gpuName"), g.name); }
      if (g.used != null && g.total != null) {
        txt($("gpuText"), g.used + " / " + g.total + " MiB");
        var bar = $("gpuBar");
        if (bar) { bar.style.width = Math.max(2, Math.min(100, (g.used / g.total) * 100)) + "%"; }
      }
    })
    .catch(function () {});
}

wire();
paintGpu();
tickStat();
loadComposeOptions();
loadOptions().then(function () {
  // ?set=align-360_room 要能直接打开到载入好的画面：文档、验收记录里贴的都是这种链接，
  // 之前只有下拉框、链接打开是空态，看起来像坏了。
  var want = new URLSearchParams(location.search).get("set");
  if (!want) { return; }
  var sel = $("cvRun");
  for (var i = 0; i < sel.options.length; i++) {
    if (sel.options[i].value === want) { sel.selectedIndex = i; loadScene(); return; }
  }
});
