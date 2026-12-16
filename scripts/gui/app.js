(function () {
  "use strict";

  var state = { run: null, runKey: null, preview: null, selStep: null, follow: true, logSig: "", curShot: null };
  var $ = function (id) { return document.getElementById(id); };

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  var REDUCE = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  var ANIM = {};
  var CH = { prev: null, sig: "" };

  /* 折线过渡：缓出三次，只动 transform 与画布内容，420ms 收尾 */
  function anim(key, draw) {
    var rec = ANIM[key];
    if (rec && rec.raf) cancelAnimationFrame(rec.raf);
    if (REDUCE) { draw(1); return; }
    var t0 = performance.now(), dur = 420;
    function step(now) {
      var p = Math.min(1, (now - t0) / dur);
      draw(1 - Math.pow(1 - p, 3));
      ANIM[key] = { raf: p < 1 ? requestAnimationFrame(step) : 0 };
    }
    ANIM[key] = { raf: requestAnimationFrame(step) };
  }

  /* 水平中点贝塞尔：拐点不尖，读数仍落在真实数据点上 */
  function curveTo(ctx, pts, cont) {
    if (!pts.length) return;
    if (cont) ctx.lineTo(pts[0].x, pts[0].y);
    else ctx.moveTo(pts[0].x, pts[0].y);
    for (var i = 0; i < pts.length - 1; i++) {
      var a = pts[i], b = pts[i + 1], mx = (a.x + b.x) / 2;
      ctx.bezierCurveTo(mx, a.y, mx, b.y, b.x, b.y);
    }
  }

  function roundRect(ctx, x, y, w, h, r) {
    if (h <= 0) return;
    r = Math.min(r, w / 2, h);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h);
    ctx.lineTo(x, y + h);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  function toast(msg) {
    var t = $("toast");
    if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
    t.textContent = msg;
    t.setAttribute("role", "status");
    t.setAttribute("aria-live", "polite");
    t.classList.remove("show");
    void t.offsetWidth;
    t.classList.add("show");
    clearTimeout(t._h);
    t._h = setTimeout(function () { t.classList.remove("show"); }, 2800);
  }

  function api(path, opts) {
    return fetch(path, opts || {}).then(function (r) {
      if (!r.ok) throw new Error(r.status + " " + r.statusText);
      return r.json();
    });
  }

  function fmtTime(s) {
    if (s === null || s === undefined || isNaN(s)) return "--:--";
    s = Math.max(0, Math.round(s));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return h ? h + ":" + p(m) + ":" + p(sec) : p(m) + ":" + p(sec);
  }

  var STATE_TEXT = {
    running: "训练中", starting: "启动中", finished: "已完成",
    failed: "失败", stopped: "已停止", idle: "空闲"
  };

  /* ------------------------------------------------------------ progress */

  var lastBusy = false;

  /* 常驻运行条（分区外）只在「训练进行中」且「当前不在运行页」时出现：
     运行页顶部那张 hero 卡已经把进度、PSNR、步数、用时全写了一遍，训练结束（100%、已完成）
     之后再常驻一条一模一样的，就只是噪声。 */
  function syncStrip() {
    var el = $("runStrip");
    if (!el) { return; }
    var onRun = !window.Panes || window.Panes.current() === "run";
    el.hidden = !(lastBusy && !onRun);
  }

  document.addEventListener("pane:show", syncStrip);

  function updateRun(run, gpu) {
    state.run = run || null;

    if (gpu) {
      $("gpuName").textContent = gpu.name || "GPU";
      var used = gpu.mem_used || 0, total = gpu.mem_total || 1;
      $("gpuText").textContent = used + " / " + total + " MiB";
      $("gpuBar").style.setProperty("--fill", Math.min(1, used / total).toFixed(3));
      if ($("gpuMini")) $("gpuMini").textContent = used + " / " + total;
    }

    var st = run && run.state || "idle";
    $("state").dataset.state = st;
    $("stateText").textContent = STATE_TEXT[st] || st;

    var pct = run ? Math.max(0, Math.min(100, run.percent || 0)) : 0;
    $("pct").textContent = pct.toFixed(1);
    $("railFill").style.transform = "scaleX(" + (pct / 100).toFixed(4) + ")";

    $("expName").textContent = run && run.experiment || "—";
    $("expName").title = run && run.experiment || "";
    $("stepText").textContent = run
      ? String(run.step || 0) + " / " + String(run.total || 0)
      : "— / —";

    $("elapsed").textContent = run ? fmtTime(run.elapsed_s) : "--:--";
    $("eta").textContent = run && (st === "running" || st === "starting") ? fmtTime(run.eta_s) : "--:--";
    $("psnr").textContent = run && run.psnr !== null && run.psnr !== undefined
      ? Number(run.psnr).toFixed(2)
      : "—";
    $("psnr").title = run && run.model ? run.model : "";

    var busy = st === "running" || st === "starting";
    $("btnStop").disabled = !busy;
    $("btnStart").disabled = busy;

    // 常驻运行条（分区外）：切到评测/漫游也看得到进度与 PSNR
    lastBusy = busy;
    if ($("rsName")) {
      $("rsName").textContent = run ? (run.experiment || "—") : "空闲";
      $("rsFill").style.transform = "scaleX(" + (pct / 100).toFixed(4) + ")";
      $("rsPct").textContent = pct.toFixed(1) + "%";
      $("rsPsnr").textContent = "PSNR " + (run && run.psnr !== null && run.psnr !== undefined ? Number(run.psnr).toFixed(2) : "—");
      $("rsStep").textContent = $("stepText").textContent;
      $("rsEta").textContent = busy && run && run.eta_s !== null && run.eta_s !== undefined
        ? "剩 " + fmtTime(run.eta_s)
        : "";
    }

    syncStrip();

    if ($("sideExp")) $("sideExp").textContent = (run && run.experiment) || "暂无实验";
    if ($("runCount")) $("runCount").textContent = run ? (run.step || 0) + " 步" : "—";
    if ($("alertText")) {
      $("alertText").textContent = busy
        ? "训练进行中，实时预览按预览步长刷新"
        : (run && st === "finished"
          ? "训练已完成，可以切到评测看跨视角与几何"
          : (run && st === "failed" ? "上次训练失败，日志末尾有原因" : "空闲：选好数据集和模型，点开始训练"));
    }

    drawChart((run && run.psnr_history) || []);
  }

  function drawTicks(entries, total) {
    var box = $("ticks");
    var want = entries.filter(function (e) { return total ? e.step / total <= 1 : true; });
    var sig = want.length + ":" + (want.length ? want[want.length - 1].step : 0);
    if (box._sig === sig) return;
    box._sig = sig;
    box.innerHTML = "";
    want.forEach(function (e) {
      var s = document.createElement("span");
      s.style.left = (total ? (e.step / total) * 100 : 0).toFixed(3) + "%";
      s.className = e.step === state.selStep ? "on" : "";
      box.appendChild(s);
    });
  }

  /* --------------------------------------------------------------- chart */

  function drawChart(hist) {
    var c = $("chart");
    if (!c) return;
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth || 640;
    var h = c.clientHeight || 168;
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    var ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    var ink = cssVar("--ink") || "#F3F4FA";
    var ink3 = cssVar("--ink-3") || "#7983A3";
    var rule = cssVar("--rule") || "rgba(255,255,255,.10)";
    var accent = cssVar("--accent") || "#8CA0FF";
    var wash = cssVar("--accent-wash") || "rgba(140,160,255,.22)";
    var mono = '11.5px "Cascadia Mono", Consolas, ui-monospace, monospace';

    var pad = { l: 38, r: 10, t: 16, b: 22 };
    var innerW = w - pad.l - pad.r;
    var innerH = h - pad.t - pad.b;

    var pts = hist.filter(function (q) { return typeof q.psnr === "number"; });
    var vals = pts.map(function (q) { return q.psnr; });
    if (!vals.length) {
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = ink3;
      ctx.font = '12px "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.fillText("第一个检查点之后出现 PSNR 曲线", w / 2, h / 2);
      ctx.textAlign = "left";
      CH.prev = null; CH.sig = "";
      return;
    }

    var sig = vals.map(function (v) { return v.toFixed(3); }).join(",");
    var from = CH.prev && CH.prev.length === vals.length ? CH.prev : null;
    CH.prev = vals.slice();

    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    if (from) {
      lo = Math.min(lo, Math.min.apply(null, from));
      hi = Math.max(hi, Math.max.apply(null, from));
    }
    if (hi - lo < 1) { hi += 0.5; lo -= 0.5; }
    var padV = (hi - lo) * 0.18;
    lo -= padV; hi += padV;

    function X(i) { return pad.l + innerW * (vals.length > 1 ? i / (vals.length - 1) : 0.5); }
    function Y(v) { return pad.t + innerH * (1 - (v - lo) / (hi - lo)); }

    function draw(p) {
      ctx.clearRect(0, 0, w, h);

      ctx.strokeStyle = rule;
      ctx.fillStyle = ink3;
      ctx.font = mono;
      ctx.textAlign = "right";
      for (var g = 0; g <= 3; g++) {
        var gy = pad.t + innerH * g / 3;
        ctx.beginPath(); ctx.moveTo(pad.l, gy + 0.5); ctx.lineTo(w - pad.r, gy + 0.5); ctx.stroke();
        var gv = hi - (hi - lo) * g / 3;
        ctx.fillText(gv.toFixed(1), pad.l - 10, gy + 3.6);
      }
      ctx.textAlign = "left";

      var shown = vals.map(function (v, i) { return from ? from[i] + (v - from[i]) * p : v; });
      var list = shown.map(function (v, i) { return { x: X(i), y: Y(v) }; });

      var reveal = !from;
      if (reveal) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(pad.l - 2, 0, innerW * p + 2, h);
        ctx.clip();
      }

      ctx.beginPath();
      ctx.moveTo(list[0].x, h - pad.b);
      ctx.lineTo(list[0].x, list[0].y);
      curveTo(ctx, list, true);
      ctx.lineTo(list[list.length - 1].x, h - pad.b);
      ctx.closePath();
      ctx.fillStyle = wash;
      ctx.fill();

      ctx.beginPath();
      curveTo(ctx, list);
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.8;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.stroke();

      if (reveal) ctx.restore();

      var li = vals.length - 1;
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(list[li].x, list[li].y, p > 0.9 ? 3.2 : 3.2 * p, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = ink;
      ctx.font = '12px "Cascadia Mono", Consolas, ui-monospace, monospace';
      ctx.textAlign = "right";
      ctx.fillText(vals[li].toFixed(2) + " dB", w - pad.r, Math.max(12, list[li].y - 10));

      ctx.fillStyle = ink3;
      ctx.font = mono;
      ctx.textAlign = "left";
      ctx.fillText(String(pts[0].step), pad.l, h - 5);
      ctx.textAlign = "right";
      ctx.fillText(String(pts[li].step), w - pad.r, h - 5);
      ctx.textAlign = "left";
    }

    if (sig === CH.sig) draw(1);
    else { CH.sig = sig; anim("chart", draw); }
  }

  /* ------------------------------------------------------------- preview */

  function shotUrl(pv, entry, idx) {
    return pv.base + "&f=" + encodeURIComponent(entry.files[idx || 0]) + "&t=" + Math.round(entry.ts);
  }

  function setImage(url) {
    if (!url || url === state.curShot) return;
    var a = $("imgA"), b = $("imgB");
    var showEl = a.classList.contains("on") ? b : a;
    var hideEl = showEl === a ? b : a;
    showEl.onload = function () {
      showEl.classList.add("on");
      hideEl.classList.remove("on");
      var blank = $("stageEmpty");
      if (blank) blank.classList.add("off");
    };
    showEl.src = url;
    state.curShot = url;
  }

  function markCur(step) {
    var strip = $("strip");
    Array.prototype.forEach.call(strip.children, function (c) {
      c.classList.toggle("cur", String(c.dataset.step) === String(step));
    });
  }

  function renderSheet(pv) {
    var strip = $("strip");
    var entries = (pv && pv.entries) || [];
    if (!entries.length) { strip.innerHTML = ""; strip._sig = null; return; }
    var sig = entries.length + ":" + entries[entries.length - 1].step;
    if (strip._sig === sig) return;
    strip._sig = sig;
    strip.innerHTML = "";
    entries.forEach(function (e) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "thumb" + (e.step === state.selStep ? " cur" : "");
      b.dataset.step = e.step;
      b.setAttribute("role", "listitem");
      var im = document.createElement("img");
      im.loading = "lazy";
      im.alt = "第 " + e.step + " 步的渲染";
      im.src = shotUrl(pv, e, 0);
      var s = document.createElement("span");
      s.textContent = e.step;
      b.appendChild(im);
      b.appendChild(s);
      b.onclick = function () {
        var entries = (state.preview && state.preview.entries) || [];
        var newest = entries.length ? entries[entries.length - 1].step : null;
        // 点最新一帧 = 重新跟随；点历史帧才停在那一帧
        state.follow = (newest === null || e.step === newest);
        state.selStep = e.step;
        setImage(shotUrl(pv, e, 0));
        markCur(e.step);
        drawTicks(entries, (state.run && state.run.total) || 0);
      };
      strip.appendChild(b);
    });
    strip.scrollLeft = strip.scrollWidth;
  }

  function updatePreview(pv) {
    state.preview = pv || null;
    var entries = (pv && pv.entries) || [];
    if (!entries.length) {
      renderSheet(pv);
      $("imgA").classList.remove("on");
      $("imgB").classList.remove("on");
      state.curShot = null;
      $("stageEmpty").classList.remove("off");
      return;
    }
    var last = entries[entries.length - 1];
    renderSheet(pv);
    drawTicks(entries, (state.run && state.run.total) || 0);
    // follow=true 时始终跟最新一帧；只有用户点过缩略图才停下（否则训练到第二个 ckpt 起大图就不再刷新）
    if (state.follow || state.selStep === null || state.selStep === last.step) {
      state.selStep = last.step;
      setImage(shotUrl(pv, last, 0));
      markCur(last.step);
    }
  }

  /* ----------------------------------------------------------------- log */

  function updateLog(data) {
    if (!data) return;
    $("logRun").textContent = data.run || "";
    var sig = data.size + ":" + data.mtime;
    if (sig === state.logSig) return;
    state.logSig = sig;
    var el = $("log");
    var near = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
    el.textContent = data.text || "";
    if ($("fFollow").checked && near) el.scrollTop = el.scrollHeight;
  }

  /* ---------------------------------------------------------------- eval */

  var EV = { data: null, live: null, tab: "cross", idx: 0, loaded: false, pcMode: "pred", liveView: "view", liveIdx: null, pcLive: null, cloudSig: "" };

  /* 真值点云只有合成球场景一份（data/eval_grid_120）。后端 /api/eval 的 gt.match
     说明当前 run 的数据集是不是同一场景；不是就只能看预测。 */
  function gtOk() {
    var g = EV.data && EV.data.gt;
    return !g || g.match !== false;
  }

  /* 实拍数据集没有合成球那套 120 视角评测：/api/eval 的 own 是本次 run
     自己渲染的检查点（左真值、右预测）。有它就别再显示合成球的旧结果。 */
  function ownMode() {
    var o = EV.data && EV.data.own;
    return !!(o && o.views && o.views.length && !gtOk());
  }

  function ownNote(kind) {
    var o = EV.data && EV.data.own;
    if (!o) return "";
    if (kind === "spectral") {
      return "频谱分解评测只对合成场景（data/eval_grid_120）生成；这个 run 只有整体 PSNR，没有分频数据。";
    }
    return "120 视角那套评测只对合成场景（data/eval_grid_120）生成；这里显示这次 run 自己的 " +
      o.views.length + " 个检查点（" + shortData(o.data) + "），左边真值、右边预测。";
  }

  function shortData(v) {
    return String(v || "").replace(/\\/g, "/").replace(/^.*?data\//i, "data/");
  }

  function pcNote() {
    var spec = EV.data && EV.data.runcloud;
    if (!spec) return "这次训练还没有导出点云（至少要跑完一个检查点）。";
    return "这个 run 没有真值点云：真值点云靠解析深度反投影生成，只有合成场景（data/eval_grid_120）才有。" +
      "当前是 " + shortData(spec.run) + "，所以只看预测高斯。";
  }

  function gtNote() {
    if (gtOk()) return "";
    var g = EV.data.gt;
    var run = shortData((state.run && state.run.data) || g.run_data || "");
    return "真值点云只有合成球场景一份（" + (g.dataset || "data/eval_grid_120") +
      "），当前 run 是 " + run + "，不是同一个场景，所以只显示预测。";
  }

  var EV_IMG = { cross: "grid120_30k", geometry: "geometry_30k" };

  function num(v, d) {
    if (v === null || v === undefined || (typeof v === "number" && !isFinite(v))) return "—";
    return Number(v).toFixed(d === undefined ? 2 : d);
  }

  function evalSet() {
    var d = EV.data;
    if (!d) return null;
    return EV.tab === "cross" ? d.cross : (EV.tab === "geometry" ? d.geometry : null);
  }

  /* 实时评测：每个 checkpoint 算一次，四行小倍图按 step 逐跳刷新 */
  function drawLive(ctx, w, h, P) {
    P = P === undefined ? 1 : P;
    if (P < 1) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, w * P, h);
      ctx.clip();
    }
    var pts = (EV.live && EV.live.points) || [];
    var ink3 = cssVar("--ink-3") || "#9a9387";
    var rule = cssVar("--rule") || "#ddd7ca";
    var accent = cssVar("--accent") || "#b8401f";
    var mono = '11.5px "Cascadia Mono", Consolas, ui-monospace, monospace';
    /* 实拍数据集没有深度真值，abs_rel / pc_acc 会是 null：整行不画，别留空坐标轴 */
    var defs = [
      ["PSNR", "psnr", "dB", 1],
      ["低频 PSNR", "bl_psnr", "dB", 1],
      ["深度 abs_rel", "abs_rel", "", 3],
      ["点云精度", "pc_acc", "m", 2]
    ].filter(function (def) {
      return pts.some(function (p) { return typeof p[def[1]] === "number" && isFinite(p[def[1]]); });
    });
    var left = 104, right = 78, top = 18, bottom = 24;
    var iw = w - left - right;
    var rh = (h - top - bottom) / defs.length;
    if (!pts.length) {
      var m = (state.run && state.run.model) || "";
      var say = (m === "mininerf") ? "mininerf 没有实时评测" : "等第一个检查点";
      ctx.fillStyle = cssVar("--ink-2") || "#6b655a";
      ctx.font = '14px "Segoe UI Variable Text", "Segoe UI", system-ui, "Microsoft YaHei", sans-serif';
      ctx.textAlign = "center";
      ctx.fillText(say, w / 2, h / 2);
      ctx.textAlign = "left";
      return;
    }
    defs.forEach(function (def, ri) {
      var key = def[1];
      var vals = pts.map(function (p) { return p[key]; });
      var y0 = top + ri * rh;
      var baseline = y0 + rh - 12;
      ctx.strokeStyle = rule; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(left, baseline); ctx.lineTo(left + iw, baseline); ctx.stroke();
      ctx.fillStyle = cssVar("--ink-2") || "#6b655a";
      ctx.font = '12px "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif';
      ctx.fillText(def[0], 0, y0 + rh / 2 + 4);
      var good = vals.filter(function (v) { return typeof v === "number" && isFinite(v); });
      if (!good.length) return;
      var lo = Math.min.apply(null, good), hi = Math.max.apply(null, good);
      if (hi - lo < 1e-9) { hi = lo + 1; lo -= 1; }
      var ph = rh - 30;
      var lx = left, ly = 0, lp = [];
      vals.forEach(function (v, i) {
        var px = left + iw * (i / Math.max(vals.length - 1, 1));
        var py = y0 + 10 + ph * (1 - ((typeof v === "number" ? v : lo) - lo) / (hi - lo));
        lp.push({ x: px, y: py });
        lx = px; ly = py;
      });
      ctx.beginPath();
      curveTo(ctx, lp);
      ctx.strokeStyle = accent; ctx.lineWidth = 1.7; ctx.lineCap = "round"; ctx.stroke();
      ctx.fillStyle = accent;
      ctx.beginPath(); ctx.arc(lx, ly, 3, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = cssVar("--ink") || "#1b1a17";
      ctx.font = '13px "Cascadia Mono", Consolas, ui-monospace, monospace';
      var last = vals[vals.length - 1];
      ctx.fillText(num(last, def[3]) + (def[2] ? " " + def[2] : ""), left + iw + 10, y0 + rh / 2 + 4);
    });
    ctx.fillStyle = ink3; ctx.font = mono;
    ctx.fillText(String(pts[0].step), left, h - 6);
    var t1 = String(pts[pts.length - 1].step);
    ctx.fillText(t1, left + iw - ctx.measureText(t1).width, h - 6);
  }


  /* 三条技术路线的 PSNR 对照：柱子按协议排列，协议说明放右侧列表 */
  function drawCompare(ctx, w, h, d, P) {
    var rows = (d && d.compare && d.compare.rows) || [];
    P = P === undefined ? 1 : P;
    var ink3 = cssVar("--ink-3") || "#9a9387";
    var rule = cssVar("--rule") || "#ddd7ca";
    var accent = cssVar("--accent") || "#b8401f";
    var mono = '11.5px "Cascadia Mono", Consolas, ui-monospace, monospace';
    var sans = '12px "Segoe UI Variable Text", "Segoe UI", system-ui, "Microsoft YaHei", sans-serif';
    ctx.font = mono;
    var left = 46, right = 14, top = 24, bottom = 58;
    var iw = w - left - right, ih = h - top - bottom;
    if (!rows.length) {
      ctx.fillStyle = ink3;
      ctx.fillText("暂无对比结果", left, top + 20);
      return;
    }
    var vals = rows.map(function (r) { return typeof r.psnr === "number" ? r.psnr : 0; });
    var hi = Math.max.apply(null, vals) * 1.15 || 1;
    ctx.textAlign = "right";
    for (var g = 0; g <= 4; g++) {
      var gy = top + ih * g / 4;
      ctx.strokeStyle = rule;
      ctx.beginPath(); ctx.moveTo(left, gy + 0.5); ctx.lineTo(w - right, gy + 0.5); ctx.stroke();
      ctx.fillStyle = ink3;
      ctx.fillText((hi - hi * g / 4).toFixed(0), left - 10, gy + 3.6);
    }
    ctx.textAlign = "center";
    var bw = iw / rows.length;
    rows.forEach(function (r, i) {
      var v = typeof r.psnr === "number" ? r.psnr : 0;
      var bh = ih * v / hi;
      var x0 = left + bw * i + bw * 0.18;
      ctx.fillStyle = r.tech === "brush" ? accent : (cssVar("--ink-2") || "#6b655a");
      roundRect(ctx, x0, top + ih - bh * P, bw * 0.6, bh * P, 6);
      ctx.fill();
      ctx.fillStyle = cssVar("--ink") || "#1b1a17";
      ctx.fillText(v.toFixed(1), left + bw * (i + 0.5), top + ih - bh - 7);
      ctx.font = sans;
      var shortName = r.tech === "mininerf" ? "mininerf" : (r.tech === "brush" ? "Brush" : "splatfacto");
      ctx.fillStyle = cssVar("--ink-2") || "#6b655a";
      ctx.fillText(shortName, left + bw * (i + 0.5), h - 34);
      ctx.fillStyle = ink3;
      ctx.fillText(r.protocol || "", left + bw * (i + 0.5), h - 18);
      ctx.font = mono;
    });
    ctx.textAlign = "left";
  }

  function drawEvalChart() {
    var c = $("evalChart");
    if (!c || c.hidden) return;
    var sig = [EV.tab, EV.idx, EV.live ? ((EV.live.points || []).length) : 0, c.clientWidth, c.clientHeight].join("|");
    if (sig !== EV._animSig) {
      EV._animSig = sig;
      anim("eval", drawEvalChartBody);
    } else {
      drawEvalChartBody(1);
    }
  }

  function drawEvalChartBody(P) {
    P = P === undefined ? 1 : P;
    var c = $("evalChart");
    if (!c) return;
    if (c.hidden) return;
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth || 640;
    // 图区高度跟着卡片长（评测页只剩一张卡，卡片吃满分区的剩余高度），不再写死 300
    var h = c.clientHeight || 300;
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    var ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (EV.tab === "compare") { drawCompare(ctx, w, h, EV.data, P); return; }

    var ink3 = cssVar("--ink-3") || "#9a9387";
    var rule = cssVar("--rule") || "#ddd7ca";
    var accent = cssVar("--accent") || "#b8401f";
    var wash = cssVar("--accent-wash") || "rgba(184,64,31,.1)";
    var mono = '11.5px "Cascadia Mono", Consolas, ui-monospace, monospace';
    var d = EV.data;
    if (!d) return;

    var pad = { l: 46, r: 14, t: 18, b: 34 };
    var iw = w - pad.l - pad.r;
    var ih = h - pad.t - pad.b;

    function frame(lo, hi, xlabels, yfmt) {
      ctx.strokeStyle = rule;
      ctx.lineWidth = 1;
      ctx.fillStyle = ink3;
      ctx.font = mono;
      ctx.textAlign = "right";
      for (var g = 0; g <= 4; g++) {
        var gy = pad.t + ih * g / 4;
        ctx.beginPath(); ctx.moveTo(pad.l, gy + 0.5); ctx.lineTo(w - pad.r, gy + 0.5); ctx.stroke();
        ctx.fillText(yfmt(hi - (hi - lo) * g / 4), pad.l - 10, gy + 3.6);
      }
      ctx.textAlign = xlabels.length === 1 ? "center" : "left";
      xlabels.forEach(function (x) {
        ctx.fillText(x[1], pad.l + iw * x[0], h - 12);
      });
    }

    function series(vals, marks, cur, xticks) {
      var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
      if (hi - lo < 1e-6) { hi += 0.5; lo -= 0.5; }
      var padv = (hi - lo) * 0.16;
      lo -= padv; hi += padv;
      var n = vals.length;
      function X(i) { return pad.l + iw * (n > 1 ? i / (n - 1) : 0.5); }
      function Y(v) { return pad.t + ih * (1 - (v - lo) / (hi - lo)); }

      var list = [];
      for (var k = 0; k < n; k++) list.push({ x: X(k), y: Y(vals[k]) });

      var reveal = P < 1;
      if (reveal) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(pad.l - 2, 0, iw * P + 2, h);
        ctx.clip();
      }

      ctx.beginPath();
      ctx.moveTo(list[0].x, h - pad.b);
      ctx.lineTo(list[0].x, list[0].y);
      curveTo(ctx, list, true);
      ctx.lineTo(list[n - 1].x, h - pad.b);
      ctx.closePath();
      ctx.fillStyle = wash;
      ctx.fill();

      ctx.beginPath();
      curveTo(ctx, list);
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.7;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.stroke();

      ctx.fillStyle = accent;
      (marks || []).forEach(function (i) { ctx.beginPath(); ctx.arc(X(i), Y(vals[i]), 2.2, 0, Math.PI * 2); ctx.fill(); });

      if (reveal) ctx.restore();

      if (cur !== null && cur !== undefined) {
        ctx.strokeStyle = ink3;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(X(cur) + 0.5, pad.t); ctx.lineTo(X(cur) + 0.5, h - pad.b); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = accent;
        ctx.beginPath(); ctx.arc(X(cur), Y(vals[cur]), 3.4, 0, Math.PI * 2); ctx.fill();
      }
      frame(lo, hi, xticks || [[0.02, "0°"], [0.26, "90°"], [0.51, "180°"], [0.76, "270°"], [0.97, "357°"]], function (v) { return v.toFixed(1); });
      return { X: X, Y: Y };
    }

    if (EV.tab === "cross" && ownMode()) {
      var ov = EV.data.own.views;
      var ovs = [];
      ov.forEach(function (v) { if (typeof v.psnr === "number") ovs.push(v.psnr); });
      if (!ovs.length) return;
      // 只有一个检查点时首尾标签会重复（1499 / 1499），改成单个居中的“1499 步”
      var xl = ovs.length > 1
        ? [[0, String(ov[0].step)], [0.98, String(ov[ov.length - 1].step)]]
        : [[0.5, String(ov[0].step) + " 步"]];
      series(ovs, [], Math.min(EV.idx, ovs.length - 1), xl);
      return;
    }

    if (EV.tab === "spectral" && d.spectral) {
      var s = d.spectral;
      var keys = Object.keys(s.summary || {}).filter(function (k) { return k.indexOf("psnr_f_") === 0; });
      keys.sort(function (a, b) { return parseFloat(b.slice(7)) - parseFloat(a.slice(7)); });
      var freqs = keys.map(function (k) { return parseFloat(k.slice(7)); });
      var vals = keys.map(function (k) { return (s.summary[k] || {}).mean || 0; });
      var hi2 = Math.max.apply(null, vals) * 1.12 || 1;
      var bw = iw / Math.max(1, vals.length);
      ctx.font = mono;
      for (var i = 0; i < vals.length; i++) {
        var bh = ih * (vals[i] / hi2) * P;
        ctx.fillStyle = accent;
        roundRect(ctx, pad.l + bw * i + bw * 0.18, pad.t + ih - bh, bw * 0.64, bh, 6);
        ctx.fill();
        ctx.fillStyle = cssVar("--ink") || "#1b1a17";
        ctx.textAlign = "center";
        ctx.fillText(vals[i].toFixed(1), pad.l + bw * i + bw * 0.5, pad.t + ih - bh - 6);
        ctx.fillStyle = ink3;
        ctx.fillText(String(freqs[i]), pad.l + bw * i + bw * 0.5, h - 12);
        ctx.textAlign = "left";
      }
      frame(0, hi2, [], function (v) { return v.toFixed(0); });
      return;
    }

    if (EV.tab === "pointcloud" && d.pointcloud) {
      var runs = d.pointcloud.runs || [];
      if (!runs.length) return;
      var lo3 = 0, hi3 = 3;
      var bw2 = iw / runs.length;
      ctx.font = mono;
      for (var j = 0; j < runs.length; j++) {
        var acc = (runs[j].accuracy || {}).mean || 0;
        var com = (runs[j].completeness || {}).mean || 0;
        var x0 = pad.l + bw2 * j;
        var h1 = ih * (acc / hi3) * P, h2 = ih * (com / hi3) * P;
        ctx.fillStyle = accent;
        roundRect(ctx, x0 + bw2 * 0.16, pad.t + ih - h1, bw2 * 0.26, h1, 5);
        ctx.fill();
        ctx.fillStyle = (cssVar("--ink-2") || "#6b655a");
        roundRect(ctx, x0 + bw2 * 0.5, pad.t + ih - h2, bw2 * 0.26, h2, 5);
        ctx.fill();
        ctx.fillStyle = cssVar("--ink") || "#1b1a17";
        ctx.textAlign = "center";
        ctx.fillText(acc.toFixed(2), x0 + bw2 * 0.29, pad.t + ih - h1 - 6);
        ctx.fillText(com.toFixed(2), x0 + bw2 * 0.63, pad.t + ih - h2 - 6);
        ctx.fillStyle = ink3;
        ctx.fillText("阈值 " + runs[j].opacity_threshold, x0 + bw2 * 0.5, h - 12);
        ctx.textAlign = "left";
      }
      ctx.fillStyle = accent; ctx.fillRect(pad.l, pad.t - 4, 8, 4);
      ctx.fillStyle = ink3; ctx.fillText("精度", pad.l + 12, pad.t);
      ctx.fillStyle = cssVar("--ink-2") || "#6b655a"; ctx.fillRect(pad.l + 48, pad.t - 4, 8, 4);
      ctx.fillStyle = ink3; ctx.fillText("完整度", pad.l + 60, pad.t);
      frame(0, hi3, [], function (v) { return v.toFixed(1); });
      return;
    }

    var set = evalSet();
    if (!set || !set.views || !set.views.length) return;
    var key = EV.tab === "cross" ? "psnr" : "abs_rel";
    var vs = set.views.map(function (v) { return v[key]; });
    var marks = [];
    set.views.forEach(function (v, k) { if (v.seen) marks.push(k); });
    series(vs, marks, Math.min(EV.idx, vs.length - 1));
  }

  function evalFig(dt, dd) {
    var div = document.createElement("div");
    div.className = "figtile";
    var t = document.createElement("dt"); t.textContent = dt;
    var v = document.createElement("dd"); v.textContent = dd;
    div.appendChild(v); div.appendChild(t);
    return div;
  }

  function renderEvalSide() {
    var d = EV.data;
    var figs = $("evalFigs");
    var list = $("evalList");
    var img = $("evalImg");
    var nav = $("evalNav");
    var shotEl = $("evalShot");
    var body = $("evalBody");
    figs.innerHTML = "";
    list.innerHTML = "";
    figs.classList.remove("stacked");
    $("evalNote").hidden = true;
    function bare(on) {
      shotEl.hidden = on;
      body.classList.toggle("bare", on);
    }
    function rows(items) {
      items.forEach(function (it) {
        var li = document.createElement("li");
        var who = document.createElement("div");
        who.className = "who";
        var name = document.createElement("span");
        name.className = "name";
        name.textContent = it[0];
        who.appendChild(name);
        if (it[1]) {
          var meta = document.createElement("span");
          meta.className = "meta";
          meta.textContent = it[1];
          who.appendChild(meta);
        }
        li.appendChild(who);
        var b = document.createElement("b");
        b.textContent = it[2];
        li.appendChild(b);
        if (it[3]) {
          var sub = document.createElement("span");
          sub.className = "sub";
          sub.textContent = it[3];
          li.appendChild(sub);
        }
        list.appendChild(li);
      });
    }

    if (!d) {
      $("evalMeta").textContent = "暂无结果";
      img.classList.remove("on");
      bare(true);
      nav.hidden = true;
      return;
    }
    if (EV.tab === "compare") {
      var crows = (d.compare && d.compare.rows) || [];
      bare(true);
      nav.hidden = true;
      $("evalEmpty").hidden = true;
      img.classList.remove("on");
      $("evalMeta").textContent = crows.length + " 种评测协议";
      $("evalNote").hidden = false;
      $("evalNote").textContent = "各行的评测协议不同，PSNR 不可直接横向比较。";
      rows(crows.map(function (r) {
        return [r.label || r.tech, r.protocol + (r.detail ? "，" + r.detail : ""),
          num(r.psnr, 2) + " dB", r.ssim ? "SSIM " + num(r.ssim, 3) : ""];
      }));
      return;
    }
    if (EV.tab === "cross" && ownMode()) {
      var ov = d.own.views;
      bare(false);
      shotEl.classList.toggle("wide", true);
      nav.hidden = false;
      EV.idx = Math.max(0, Math.min(EV.idx, ov.length - 1));
      var oi = ov[EV.idx];
      img.onload = function () { img.classList.add("on"); };
      img.src = oi.view;
      $("evalRange").max = String(ov.length - 1);
      $("evalRange").value = String(EV.idx);
      $("evalMeta").textContent = "本次 run · " + ov.length + " 个检查点";
      figs.appendChild(evalFig("PSNR", num(oi.psnr, 2)));
      figs.appendChild(evalFig("低频 PSNR", num(oi.bl_psnr, 2)));
      figs.appendChild(evalFig("步数", String(oi.step)));
      $("evalNote").hidden = false;
      $("evalNote").textContent = ownNote();
      return;
    }

    if (EV.tab === "geometry" && ownMode()) {
      bare(true);
      nav.hidden = true;
      img.classList.remove("on");
      $("evalMeta").textContent = "没有深度真值";
      $("evalNote").hidden = false;
      $("evalNote").textContent = "几何评测要 GT 深度，实拍数据集没有，所以这一项给不出数。";
      return;
    }

    if (EV.tab === "cross" || EV.tab === "geometry") {
      var set = EV.tab === "cross" ? d.cross : d.geometry;
      var names = (d.images && d.images[EV.tab === "cross" ? "grid" : "geometry"]) || [];
      if (!set || !set.views || !set.views.length || !names.length) {
        $("evalMeta").textContent = "暂无结果";
        img.classList.remove("on");
        bare(true);
        nav.hidden = true;
        return;
      }
      bare(false);
      shotEl.classList.toggle("wide", EV.tab === "cross");
      nav.hidden = false;
      EV.idx = Math.max(0, Math.min(EV.idx, names.length - 1));
      var v = set.views[EV.idx];
      img.onload = function () { img.classList.add("on"); };
      img.src = "/results/renders/" + EV_IMG[EV.tab] + "/" + names[EV.idx];
      $("evalRange").max = String(names.length - 1);
      $("evalRange").value = String(EV.idx);
      if (EV.tab === "cross") {
        $("evalMeta").textContent = names.length + " 个视角";
        figs.appendChild(evalFig("PSNR", num(v.psnr, 2)));
        figs.appendChild(evalFig("SSIM", num(v.ssim, 3)));
        figs.appendChild(evalFig("方位", num(v.az, 1) + "°"));
      } else {
        $("evalMeta").textContent = names.length + " 个视角";
        figs.appendChild(evalFig("绝对相对误差", num(v.abs_rel, 3)));
        figs.appendChild(evalFig("δ<1.25", num(v.delta1, 3)));
        figs.appendChild(evalFig("法线误差", num(v.normal, 1) + "°"));
      }
      return;
    }

    nav.hidden = true;
    /* 频谱与点云都要一块大画布配一列读数：保持双列（画布吃满剩余高度），
       单列会让读数列表掉到卡片外面去 */
    if (EV.tab === "pointcloud" || EV.tab === "spectral") {
      shotEl.hidden = true;
      body.classList.remove("bare");
    } else {
      bare(true);
    }

    if (EV.tab === "spectral" && d.spectral && !ownMode()) {
      var sum = d.spectral.summary || {};
      var seen = d.spectral.seen || {};
      var unseen = d.spectral.unseen || {};
      $("evalMeta").textContent = (sum.n || 0) + " 个视角";
      figs.appendChild(evalFig("BL-PSNR", num((sum.bl_psnr || {}).mean, 2)));
      figs.appendChild(evalFig("f_eff20", num((sum.f_eff20 || {}).mean, 3)));
      figs.appendChild(evalFig("全频 PSNR", num((sum.full_psnr || {}).mean, 2)));
      var keys = Object.keys(sum).filter(function (k) { return k.indexOf("psnr_f_") === 0; });
      keys.sort(function (a, b) { return parseFloat(b.slice(7)) - parseFloat(a.slice(7)); });
      keys.forEach(function (k, ki) {
        var band = sum["psnr_band_" + ki] || {};
        rows([["低通 " + parseFloat(k.slice(7)),
          "训练 " + num(seen[k] && seen[k].mean, 1) + "，中间 " + num(unseen[k] && unseen[k].mean, 1),
          num(sum[k].mean, 1) + " dB"]]);
      });
      return;
    }

    if (EV.tab === "pointcloud" && d.pointcloud) {
      var okgt = (EV.tab === "pointcloud" && window.PC && PC.hasGt) ? !!PC.hasGt() : gtOk();
      if (EV.pcLive) {
        var lv = EV.pcLive;
        $("evalMeta").textContent = "第 " + lv.step + " 步";
        if (okgt) {
          figs.appendChild(evalFig("平均精度", num(lv.acc, 2)));
          figs.appendChild(evalFig("中位精度", num(lv.med, 2)));
        }
        figs.appendChild(evalFig("检查点", lv.step + " 步"));
        rows([["第 " + lv.step + " 步",
          "高斯 " + num(lv.pred, 0) + " 点" + (okgt ? "，真值 " + num(lv.gt, 0) + " 点" : "（没有真值可比）"),
          okgt ? num(lv.acc, 2) + " / " + num(lv.med, 2) : "只预测", okgt ? "平均 / 中位" : ""]]);
        if (!okgt) {
          $("evalNote").hidden = false;
          $("evalNote").textContent = pcNote();
        }
        return;
      }
      var runs = d.pointcloud.runs || [];
      var pcCounts = window.PC && PC.counts ? PC.counts() : { pred: 0, gt: 0 };
      $("evalMeta").textContent = okgt
        ? "真值 " + (pcCounts.gt || d.pointcloud.gt_points || 0) + " 点，高斯 " + (pcCounts.pred || 0) + " 点"
        : "高斯 " + (pcCounts.pred || 0) + " 点，没有真值";
      if (!okgt) {
        $("evalNote").hidden = false;
        $("evalNote").textContent = pcNote();
      }
      runs.forEach(function (r) {
        rows([["阈值 " + r.opacity_threshold, "中位精度 / 中位完整度",
          num((r.accuracy || {}).median, 2) + " / " + num((r.completeness || {}).median, 2),
          "P95 " + num((r.accuracy || {}).p95, 2) + " / " + num((r.completeness || {}).p95, 2) + "，Chamfer " + num(r.chamfer, 2)]]);
      });
      return;
    }

    if (ownMode()) {
      $("evalMeta").textContent = "没有这项评测";
      $("evalNote").hidden = false;
      $("evalNote").textContent = ownNote("spectral");
      return;
    }

    $("evalMeta").textContent = "暂无结果";
  }

  function renderEval(animate) {
    var el = $("eval");
    var from = (animate && el) ? el.getBoundingClientRect().height : 0;
    var pcon = EV.tab === "pointcloud" && window.PC && PC.has();
    var okgt = (EV.tab === "pointcloud" && window.PC && PC.hasGt) ? !!PC.hasGt() : gtOk();
    if (!okgt && EV.pcMode !== "pred") EV.pcMode = "pred";   // 没真值就只能看预测
    $("evalChart").hidden = !!pcon;
    $("evalChart").parentNode.hidden = false;
    $("pcCtl").hidden = !pcon;
    /* 画布本体只在点云页签出现：两个查看器各管各的 canvas，谁都不许抢 */
    if (window.PC) PC.show(!!pcon);
    drawEvalChart();
    renderEvalSide();
    Array.prototype.forEach.call($("evalTabs").children, function (b) {
      var on = b.dataset.tab === EV.tab;
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.classList.toggle("is-on", on);
    });
    if (window.PC && pcon) PC.setMode(EV.pcMode);
    Array.prototype.forEach.call($("pcCtl").children, function (b) {
      var off = !okgt && b.dataset.pc !== "pred";
      b.disabled = off;
      b.setAttribute("aria-disabled", off ? "true" : "false");
      var on = !off && b.dataset.pc === EV.pcMode;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    if (animate && el && !REDUCE && el.animate) {
      el.animate(
        [{ opacity: .35, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
        { duration: 240, easing: "cubic-bezier(.22,.61,.36,1)" }
      );
    }
  }

  function loadEval() {
    api("/api/eval").then(function (d) {
      EV.data = d || null;
      EV.loaded = true;
      var spec = d && d.runcloud;
      var sig = spec ? ("run:" + spec.run + ":" + spec.step + ":" + (spec.gt ? 1 : 0)) : "static";
      if (window.PC && sig !== EV.cloudSig) {
        EV.cloudSig = sig;
        var job = spec ? PC.loadFrom(spec) : PC.load(gtOk());
        job.then(function (meta) {
          EV.idx = 0;
          renderEval();
        });
      }
      renderEval();
    }).catch(function () {
      EV.loaded = true;
      renderEval();
    });
  }

  Array.prototype.forEach.call($("evalTabs").children, function (b) {
    b.onclick = function () {
      EV.tab = b.dataset.tab;
      EV.pcLive = null;
      EV.idx = 0;
      renderEval(true);
    };
  });

  function stepEval(delta) {
    EV.idx = Math.max(0, EV.idx + delta);
    renderEval();
  }
  $("evalPrev").onclick = function () { stepEval(-1); };
  $("evalNext").onclick = function () { stepEval(1); };
  $("evalRange").oninput = function () {
    EV.idx = Number(this.value) || 0;
    renderEval();
  };


  /* ---- 实时：与评测平级的一整块，每个 checkpoint 一张跨视角图 + 一张几何图 */
  var LIVE = { idx: null, view: "view", _sig: null, _n: -1 };
  var LPC_STATE = { step: null, mode: "both", busy: false };
  /* Brush 没有 live.jsonl，训练期间能拿到的只有 export_*.ply 转出来的高斯云；
     所以「实时」区块对 brush 走另一条数据源 /api/splat_steps。 */
  var SPL = { steps: [], idx: null, follow: true, _sig: null, _loaded: null, run: "", autoRun: "", ff: "" };
  var SVIEW = window.createSplatViewer ? window.createSplatViewer("roamSplatCanvas") : null;

  /* 漫游页签默认是 display:none，画布在里面初始化时只有 0×0：不切回来就别跑 rAF，
     切回来这一下要按新尺寸重算并重新起帧循环（否则回来是一片黑，得手动改窗口大小才醒）。 */
  function roamOn() {
    return !window.Panes || window.Panes.current() === "roam";
  }
  if (window.Panes) {
    window.Panes.onShow("roam", function () {
      renderRoam();
    });
  }
  /* 高斯漫游控件（漫游页签里的 3DGS 舞台） */
  var SPLAT_CTL = $("roamSplatCtl");
  function syncSplatCtl() {
    if (!SVIEW || !SPLAT_CTL) return;
    var m = SVIEW.mode();
    Array.prototype.forEach.call(SPLAT_CTL.children, function (b) {
      if (!b.dataset || !b.dataset.sm) return;
      var on = b.dataset.sm === m;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  if (SPLAT_CTL) {
    Array.prototype.forEach.call(SPLAT_CTL.children, function (b) {
      if (!b.dataset || !b.dataset.sm) return;
      b.onclick = function () {
        if (!SVIEW) return;
        SVIEW.setMode(b.dataset.sm);
        syncSplatCtl();
      };
    });
  }

  function livePoints() { return (EV.live && EV.live.points) || []; }

  function liveStep() {
    var pts = livePoints();
    LIVE.idx = Math.max(0, Math.min(LIVE.idx === null ? pts.length - 1 : LIVE.idx, pts.length - 1));
    return LIVE.idx;
  }

  function drawLiveChart() {
    var c = $("liveChart");
    if (!c) return;
    var sig = [livePoints().length, c.clientWidth, c.clientHeight].join("|");
    if (sig !== LIVE._sig) {
      LIVE._sig = sig;
      anim("live", drawLiveBody);
    } else {
      drawLiveBody(1);
    }
  }

  function drawLiveBody(P) {
    var c = $("liveChart");
    if (!c) return;
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth || 640;
    var h = c.clientHeight || 220;
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    var ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    drawLive(ctx, w, h, P === undefined ? 1 : P);
  }

  function renderLive() {
    var pts = livePoints();
    var body = $("liveBody");
    var meta = $("liveMeta");
    var shot = $("liveShot");
    var img = $("liveImg");
    var nav = $("liveNav");
    var figs = $("liveFigs");
    var list = $("liveList");
    figs.innerHTML = "";
    list.innerHTML = "";
    if ($("liveNote")) $("liveNote").hidden = true;
    if (LIVE.view === "splat") LIVE.view = "view";
    if (!pts.length) {
      body.classList.add("bare");
      shot.hidden = true;
      $("liveCtl").hidden = true;
      nav.hidden = true;
      var m = (state.run && state.run.model) || "";
      meta.textContent = (m === "mininerf") ? "mininerf 没有实时评测" : "";
      drawLiveChart();
      return;
    }
    body.classList.remove("bare");
    shot.hidden = false;
    $("liveCtl").hidden = false;
    $("liveImg").hidden = false;
    $("liveImg").classList.remove("off");
    nav.hidden = false;
    var i = liveStep();
    var p = pts[i];
    var hasGeo = !!p.geo;
    var wantCloud = LIVE.view === "cloud";
    var mode = wantCloud ? "cloud" : (LIVE.view === "geo" && hasGeo ? "geo" : "view");
    var pcCanvas = $("livePcCanvas");
    shot.classList.toggle("wide", mode === "view");
    $("liveRange").max = String(pts.length - 1);
    $("liveRange").value = String(i);
    $("livePcCtl").hidden = !wantCloud;
    if (wantCloud) {
      var okgt = !!(p.cloud && p.cloud.gt) && gtOk();   // 旧 run 的 live/gt.bin 可能是合成球残留
      if (!okgt && LPC_STATE.mode !== "pred") LPC_STATE.mode = "pred";
      Array.prototype.forEach.call($("livePcCtl").children, function (b) {
        var off = !okgt && b.dataset.lp !== "pred";
        b.disabled = off;
        b.setAttribute("aria-disabled", off ? "true" : "false");
        var on = !off && b.dataset.lp === LPC_STATE.mode;
        b.classList.toggle("is-on", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      var ln = $("liveNote");
      if (ln) {
        ln.hidden = okgt;
        if (!okgt) ln.textContent = gtNote();
      }
      img.classList.remove("on");
      var empty = $("liveCloudEmpty");
      if (p.cloud) {
        empty.hidden = true;
        pcCanvas.hidden = false;
        loadLiveCloud(p);
      } else {
        pcCanvas.hidden = true;
        empty.hidden = false;
        empty.textContent = "这一步没有点云";
      }
    } else {
      if (window.LPC) LPC.show(false);
      pcCanvas.hidden = true;
      $("liveCloudEmpty").hidden = true;
      if (p.view) {
        img.onload = function () { img.classList.add("on"); };
        img.src = "/preview?run=" + encodeURIComponent(EV.live.run || "") +
          "&f=" + encodeURIComponent(mode === "geo" ? p.geo : p.view) + "&v=" + p.step + mode;
      } else {
        img.classList.remove("on");
      }
    }
    meta.textContent = "共 " + pts.length + " 个检查点";
    figs.appendChild(evalFig("PSNR", num(p.psnr, 2) + " dB"));
    if (p.bl_psnr !== null && p.bl_psnr !== undefined) {
      figs.appendChild(evalFig("低频 PSNR", num(p.bl_psnr, 2) + " dB"));
    }
    if (p.abs_rel !== null && p.abs_rel !== undefined) {
      figs.appendChild(evalFig("深度 abs_rel", num(p.abs_rel, 3)));
    }
    pts.slice(-4).reverse().forEach(function (q) {
      var li = document.createElement("li");
      var who = document.createElement("div");
      who.className = "who";
      var nm = document.createElement("span");
      nm.className = "name";
      nm.textContent = "第 " + q.step + " 步";
      var mt = document.createElement("span");
      mt.className = "meta";
      var metaBits = [];
      if (q.bl_psnr !== null && q.bl_psnr !== undefined) metaBits.push("低频 " + num(q.bl_psnr, 2));
      if (q.abs_rel !== null && q.abs_rel !== undefined) metaBits.push("深度 " + num(q.abs_rel, 3));
      mt.textContent = metaBits.join("，");
      who.appendChild(nm); who.appendChild(mt);
      var b = document.createElement("b");
      b.textContent = num(q.psnr, 2) + " dB";
      var sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = (q.pc_acc === null || q.pc_acc === undefined)
        ? "点云未与真值比对"
        : "点云 " + num(q.pc_acc, 2) + " m";
      if (q.source === "brush-eval") sub.hidden = true;
      li.appendChild(who); li.appendChild(b); li.appendChild(sub);
      list.appendChild(li);
    });
    Array.prototype.forEach.call($("liveCtl").children, function (b) {
      b.classList.toggle("is-on", b.dataset.lv === LIVE.view);
      b.setAttribute("aria-pressed", b.dataset.lv === LIVE.view ? "true" : "false");
    });
    drawLiveChart();
  }

  /* 漫游页签：只放可漫游的 3DGS（按导出步数切版本，数据源 /api/splat_steps 或 /api/ff_steps）。
     指标、PSNR 曲线、留出图那些都在「评测」页签里，不混在这。 */
  function renderRoam() {
    var steps = SPL.steps;
    var canvas = $("roamSplatCanvas");
    var empty = $("roamEmpty");
    var nav = $("roamNav");
    var meta = $("roamMeta");
    if (!canvas) return;
    if (!steps.length) {
      canvas.hidden = true;
      $("roamSplatCtl").hidden = true;
      $("splatHint").hidden = true;
      nav.hidden = true;
      empty.hidden = false;
      var run = state.run || {};
      var total = Number(run.total) || 0;
      var step = Number(run.step) || 0;
      var every = 0;
      var cm = run.cmd || [];
      for (var k = 0; k < cm.length - 1; k++) { if (cm[k] === "--export-every") every = Number(cm[k + 1]) || 0; }
      empty.textContent = run.model === "brush"
        ? ("还没有导出可漫游的高斯 —— " + (every ? "每 " + every + " 步导出一次，现在 " : "当前 ") + step + (total ? " / " + total : "") + " 步")
        : "这个 run 还没有可漫游的 3DGS";
      meta.textContent = "等第一次导出";
      return;
    }
    nav.hidden = false;
    $("roamSplatCtl").hidden = !SVIEW;
    $("splatHint").hidden = !SVIEW;
    if (SVIEW) syncSplatCtl();
    if (SPL.idx === null || SPL.idx > steps.length - 1) SPL.idx = steps.length - 1;
    var i = Math.max(0, SPL.idx);
    var p = steps[i];
    $("roamRange").max = String(steps.length - 1);
    $("roamRange").value = String(i);
    $("roamStepText").textContent = "第 " + p.step + " 步 · " + num(p.count, 0) + " 高斯";
    meta.textContent = "共 " + steps.length + " 次导出";
    if (SVIEW) {
      canvas.hidden = false;
      empty.hidden = true;
      if (SPL._loaded !== p.step) {
        SPL._loaded = p.step;
        var url = SPL.ff
          ? "/api/ff.bin?set=" + encodeURIComponent(SPL.ff) + "&v=" + p.bytes
          : "/preview?run=" + encodeURIComponent(SPL.run) + "&f=" +
            encodeURIComponent(p.file) + "&v=" + p.bytes;
        SVIEW.load(url, p).then(function () { if (roamOn()) SVIEW.show(true); }).catch(function () {});
      } else if (roamOn()) {
        SVIEW.show(true);
      }
    } else {
      canvas.hidden = true;
      empty.hidden = false;
      empty.textContent = "这个浏览器拿不到 WebGL 上下文";
    }
  }
  $("roamPrev").onclick = function () {
    SPL.follow = false;
    SPL.idx = Math.max(0, (SPL.idx === null ? SPL.steps.length - 1 : SPL.idx) - 1);
    renderRoam();
  };
  $("roamNext").onclick = function () {
    SPL.follow = false;
    SPL.idx = Math.min(SPL.steps.length - 1, (SPL.idx === null ? SPL.steps.length - 1 : SPL.idx) + 1);
    renderRoam();
  };
  $("roamRange").oninput = function () {
    SPL.follow = false;
    SPL.idx = Number(this.value) || 0;
    renderRoam();
  };
  $("livePrev").onclick = function () {
    LIVE.idx = Math.max(0, liveStep() - 1);
    renderLive();
  };
  $("liveNext").onclick = function () {
    LIVE.idx = Math.min(livePoints().length - 1, liveStep() + 1);
    renderLive();
  };
  $("liveRange").oninput = function () {
    LIVE.idx = Number(this.value) || 0;
    renderLive();
  };
  Array.prototype.forEach.call($("liveCtl").children, function (b) {
    b.onclick = function () {
      var mode = b.dataset.lv;
      LIVE.view = mode;
      if (mode === "cloud" && !LPC_STATE.mode) LPC_STATE.mode = "both";
      renderLive();
    };
  });

  /* 「实时」区块里的点云：就地画在 livePcCanvas 上，不跳到评测页签。
     每个 checkpoint 各有一份 40k 点的 .bin，只有步数变化时才重新下载。 */
  function loadLiveCloud(p) {
    if (!window.LPC || !p.cloud) return;
    if (LPC_STATE.step === p.step) { LPC.show(true); return; }
    var c = p.cloud;
    var base = "/preview?run=" + encodeURIComponent(EV.live.run || "") + "&f=";
    LPC_STATE.step = p.step;
    LPC_STATE.busy = true;
    LPC.loadFrom({
      center: c.center, radius: c.radius, maxErr: c.maxErr,
      pred: { url: base + encodeURIComponent(c.pred.file) + "&v=" + c.pred.bytes, bytes: c.pred.bytes },
      gt: (c.gt && gtOk()) ? { url: base + encodeURIComponent(c.gt.file), bytes: c.gt.bytes } : null,
      trim: 0, scale: 1.8
    }).then(function (m) {
      LPC_STATE.busy = false;
      if (!m) { LPC_STATE.step = null; return; }
      LPC.setMode(LPC_STATE.mode);
      LPC.show(true);
    });
  }

  Array.prototype.forEach.call($("livePcCtl").children, function (b) {
    b.onclick = function () {
      LPC_STATE.mode = b.dataset.lp;
      if (window.LPC) LPC.setMode(LPC_STATE.mode);
      Array.prototype.forEach.call($("livePcCtl").children, function (o) {
        o.classList.toggle("is-on", o === b);
        o.setAttribute("aria-pressed", o === b ? "true" : "false");
      });
    };
  });
  Array.prototype.forEach.call($("pcCtl").children, function (b) {
    b.onclick = function () {
      EV.pcMode = b.dataset.pc;
      if (window.PC) PC.setMode(EV.pcMode);
      Array.prototype.forEach.call($("pcCtl").children, function (o) {
        o.classList.toggle("is-on", o === b);
        o.setAttribute("aria-pressed", o === b ? "true" : "false");
      });
    };
  });

  setInterval(function () { if (!EV.loaded) return; loadEval(); }, 20000);

  /* ---------------------------------------------------------------- poll */

  // 每个数据集支持哪些技术，由后端 dataset_caps() 给出；这里只负责置灰与提示。
  var CAPS = {};
  var MODEL_NOTE = {
    brush: "Brush 需要 COLMAP 初始化点云",
    mininerf: "mininerf 只认 transforms.json"
  };

  function applyModelRules() {
    var model = $("fModel").value;
    var sel = $("fData");
    var note = $("fNote");
    // Brush 专属参数（高斯上限 / 增长停止步 / 评估留出间隔 / 最大分辨率）整行藏在 .brushOnly 里。
    Array.prototype.forEach.call(document.querySelectorAll(".brushOnly"), function (el) {
      el.hidden = model !== "brush";
    });
    var usable = [];
    Array.prototype.forEach.call(sel.options, function (o) {
      var cap = CAPS[o.value];
      var ok = !cap || model === "nerfacto" || model === "splatfacto" ? true : !!cap[model];
      o.disabled = !ok;
      o.textContent = o.value + (ok ? "" : "（" + model + " 不可用）");
      if (ok) usable.push(o.value);
    });
    if (usable.length && sel.value && usable.indexOf(sel.value) < 0) {
      sel.value = usable[usable.length - 1];
      $("fExp").value = model + "-" + sel.value.split("/").pop();
    }
    var blocked = usable.length < sel.options.length;
    if (MODEL_NOTE[model] && blocked) {
      note.hidden = false;
      note.textContent = MODEL_NOTE[model] + "，灰色数据集已禁用。";
    } else {
      note.hidden = true;
    }
  }

  function fillDatasets(list, caps) {
    var sel = $("fData");
    if (!list || !list.length) return;
    CAPS = caps || {};
    if (!sel._done) {
      sel._done = true;
      list.forEach(function (d) {
        var o = document.createElement("option");
        o.value = d; o.textContent = d;
        sel.appendChild(o);
      });
      sel.value = list[list.length - 1];
      if (!$("fExp").value || $("fExp").value.indexOf("-") < 0) {
        $("fExp").value = "splatfacto-" + sel.value.split("/").pop();
      }
      $("fModel").onchange = function () {
        applyModelRules();
        $("fExp").value = $("fModel").value + "-" + $("fData").value.split("/").pop();
      };
      sel.onchange = function () { $("fModel").dispatchEvent(new Event("change")); };
    }
    applyModelRules();
  }

  function showJob(j) {
    if (!j || !j.name) { $("jobBox").hidden = true; return; }
    $("jobBox").hidden = false;
    $("jobName").textContent = j.name;
    $("jobState").textContent = j.running ? "运行中" : (j.ok ? "完成" : "结束");
    var tail = (j.tail || []).join("\n");
    $("jobLog").textContent = tail;
    $("jobLog").hidden = !tail;
  }

  function pollState() {
    api("/api/state").then(function (s) {
      fillDatasets(s.datasets || [], s.dataset_caps || {});
      if ($("dsCount")) $("dsCount").textContent = String((s.datasets || []).length);
      // 换 run（而不是换实验名）就要重新跟随：同名实验重跑、或从旧 run 切到新 run 时，
      // 上一次点过缩略图留下的 follow=false 会一直把大图钉在旧帧上。
      var key = s.run ? (s.run.run_dir || s.run.experiment || null) : null;
      if (key && key !== state.runKey) {
        state.runKey = key;
        state.exp = s.run.experiment;
        state.selStep = null;
        state.follow = true;
        state.curShot = null;
        $("strip")._sig = null;
        $("ticks")._sig = null;
      }
      updateRun(s.run, s.gpu);
      if (s.job) showJob(s.job); else $("jobBox").hidden = true;
    }).catch(function () {});
  }

  function pollPreview() { api("/api/preview").then(updatePreview).catch(function () {}); }
  function pollLog() { api("/api/log").then(updateLog).catch(function () {}); }
  function pollLive() {
    api("/api/eval_live").then(function (d) {
      var before = EV.live && EV.live.points ? EV.live.points.length : 0;
      EV.live = d;
      var after = (d && d.points) ? d.points.length : 0;
      if (after > before) {
        if (LIVE.idx !== null || before > 0) LIVE.idx = after - 1;
        renderLive();
      } else if (LIVE._n !== after) {
        renderLive();
      }
      LIVE._n = after;
    }).catch(function () {});
  }
  /* Brush 的高斯云版本列表：run 目录的 preview/splat 下每个 step 目录就是一次导出。 */
  function pollSplat() {
    // 前馈（单图生成）不是 run，没有 /api/splat_steps；它走 /api/ff_steps，一个 set 只有一版
    var name = "";
    if (state.run && state.run.run_dir) name = String(state.run.run_dir).split(/[\\/]/).pop();
    if (SPL.ff) {
      // 换了一条训练 run（或根本没有 run）就不再显示前馈那套，免得漫游页一直停在旧物体上
      if (name !== SPL._ffRun) { SPL.ff = ""; } else { pollFF(); return; }
    }
    if (!name) return;
    api("/api/splat_steps?run=" + encodeURIComponent(name)).then(function (d) {
      if (!d || d.error) return;
      var steps = d.steps || [];
      var sig = name + "|" + steps.length + "|" + (steps.length ? steps[steps.length - 1].step : 0);
      if (sig === SPL._sig) return;
      SPL._sig = sig;
      SPL.run = name;
      SPL.steps = steps;
      if (SPL.follow) SPL.idx = null;
      else if (SPL.idx !== null) SPL.idx = Math.min(SPL.idx, Math.max(0, steps.length - 1));
      renderRoam();
    }).catch(function () {});
  }

  /* 前馈产物：/api/ff_steps?set= 只有一版（step 固定 1），直接摆进漫游页。 */
  function pollFF() {
    var set = SPL.ff;
    api("/api/ff_steps?set=" + encodeURIComponent(set)).then(function (d) {
      if (!d || d.error || !SPL.ff || SPL.ff !== set) return;
      var steps = d.steps || [];
      SPL.run = set;
      SPL.steps = steps;
      if (SPL.follow) SPL.idx = null;
      renderRoam();
    }).catch(function () {});
  }

  /* 从「新建 → 单图」跳到漫游页：set 是 outputs/_ff 下的目录名。 */
  function openFFInRoam(set) {
    if (!set) { return; }
    if (window.Panes) { window.Panes.show("roam"); }
    SPL.ff = set;
    SPL._ffRun = (state.run && state.run.run_dir) ? String(state.run.run_dir).split(/[\\/]/).pop() : "";
    SPL.run = set;
    SPL.steps = [];
    SPL.idx = null;
    SPL._loaded = null;
    SPL._sig = null;
    pollFF();
  }
  window.openFFInRoam = openFFInRoam;

  /* ------------------------------------------------------------- actions */

  function post(path, body) {
    return api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    });
  }

  $("btnStart").onclick = function () {
    var body = {
      dataset: $("fData").value,
      model: $("fModel").value,
      iters: Number($("fIters").value) || 30000,
      res_scale: Number($("fRes").value) || 1.0,
      exp: $("fExp").value,
      all_frames: $("fAll").checked,
      live: $("fLive").checked,
      preview_every: Number($("fPrev").value) || 500,
      max_splats: $("fModel").value === "brush" ? (Number($("fMax").value) || 0) : 0,
      growth_stop_iter: $("fModel").value === "brush" ? (Number($("fGrowth").value) || 0) : 0,
      eval_split_every: $("fModel").value === "brush" ? (Number($("fSplit").value) || 8) : 0,
      max_resolution: $("fModel").value === "brush"
        ? Math.round((Number($("fMaxRes").value) || 640) * (Number($("fRes").value) || 1)) : 0
    };
    post("/api/start", body).then(function (r) {
      if (r.error) return toast(r.error);
      toast("已开始训练：" + (body.exp || body.model));
      $("btnStart").disabled = true;
      state.selStep = null;
      state.follow = true;
      state.curShot = null;
      $("strip")._sig = null;
      $("ticks")._sig = null;
      $("stageEmpty").classList.remove("off");
      pollState();
    }).catch(function (e) { toast("启动失败：" + e.message); });
  };

  $("btnStop").onclick = function () {
    var b = $("btnStop");
    if (!b._armed) {
      b._armed = true;
      b.textContent = "确认停止";
      clearTimeout(b._t);
      b._t = setTimeout(function () { b._armed = false; b.textContent = "停止"; }, 2600);
      return;
    }
    b._armed = false;
    b.textContent = "停止";
    clearTimeout(b._t);
    post("/api/stop").then(function () { toast("已发送停止指令"); }).catch(function (e) { toast(e.message); });
  };

  $("btnVideo").onclick = function () {
    post("/api/render_video", { seconds: 10 }).then(function (r) {
      toast(r.error || "开始渲染视频");
    }).catch(function (e) { toast(e.message); });
  };

  /* viewer：浏览器必须由前端自己打开。服务端 webbrowser.open 会命中用户那个
     「以提升权限运行」的 Edge 实例，弹「现有实例正在以提升的权限运行」的对话框。 */
  function viewerOpen(url) {
    if (!window.open(url, "_blank")) toast("浏览器拦了新标签页，允许弹窗后重试");
  }
  $("btnViewer").onclick = function () {
    var b = $("btnViewer");
    if (b._busy) return;
    b._busy = true;
    var w = window.open("", "_blank");   // 必须在点击手势里就开，延时后会被弹窗拦截
    if (w) {
      try {
        w.document.write('<title>viewer 启动中</title><body style="margin:0;min-height:100vh;background:#0b0b16;color:#c9cbf5;font:14px/1.7 system-ui,-apple-system,Segoe UI,sans-serif;display:grid;place-items:center"><p>正在启动 viewer，首次加载约 20–30 秒…</p></body>');
      } catch (e) {}
    }
    post("/api/viewer").then(function (r) {
      if (r.error) {
        b._busy = false;
        if (w) w.close();
        toast(r.error);
        return;
      }
      if (r.ready) {
        b._busy = false;
        if (w) w.location = r.url; else viewerOpen(r.url);
        toast(r.run ? "已打开 viewer：" + r.run : "已打开 viewer");
        return;
      }
      toast("viewer 启动中");
      var n = 0;
      var t = setInterval(function () {
        n++;
        fetch("/api/viewer_status").then(function (x) { return x.json(); }).then(function (s) {
          if (s.error) {
            clearInterval(t); b._busy = false;
            if (w) w.close();
            toast(s.error);
          } else if (s.ready) {
            clearInterval(t); b._busy = false;
            if (w) w.location = s.url; else viewerOpen(s.url);
            toast("viewer 已就绪：" + (s.run || "本次 run") + (s.port ? "（端口 " + s.port + "）" : ""));
          } else if (n > 90) {
            clearInterval(t); b._busy = false;
            if (w) w.close();
            toast("viewer 90 秒没起来，看运行目录的 viewer.log");
          }
        }).catch(function () {});
      }, 1000);
    }).catch(function (e) {
      b._busy = false;
      if (w) w.close();
      toast(e.message);
    });
  };

  /* 预览工具条：适应方式 + 全屏 */
  var stageEl = document.querySelector(".stage");
  $("btnFit").onclick = function () {
    var fit = stageEl.classList.toggle("fit");
    $("btnFit").textContent = fit ? "填充" : "适应";
  };
  $("btnFull").onclick = function () {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (stageEl.requestFullscreen) stageEl.requestFullscreen().catch(function () { toast("浏览器拒绝了全屏"); });
  };

  setInterval(pollState, 1000);
  setInterval(pollPreview, 2500);
  setInterval(pollLog, 1500);
  setInterval(pollLive, 3000);
setInterval(pollSplat, 5000);
  window.addEventListener("resize", function () {
    drawChart((state.run && state.run.psnr_history) || []);
    drawEvalChart();
    drawLiveChart();
  });

  pollState(); pollPreview(); pollLog(); pollSplat(); loadEval(); renderLive(); renderRoam();
  /* 松手回弹：按下由 CSS :active 收到 .94，松开后给一次 --bounce 动画，
     让按钮弹过 1 再落定。连点同一个按钮时先摘类再强制重排，动画才会重播 */
  var BOUNCE_SEL = ".btn, .dock > a, .dock > .tab";
  function bounce(el) {
    if (!el || REDUCE || el.disabled) return;
    el.classList.remove("is-bounce");
    void el.offsetWidth;
    el.classList.add("is-bounce");
  }
  document.addEventListener("pointerup", function (e) {
    var el = e.target && e.target.closest ? e.target.closest(BOUNCE_SEL) : null;
    if (el) bounce(el);
  }, true);
  document.addEventListener("keyup", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    var el = e.target && e.target.closest ? e.target.closest(BOUNCE_SEL) : null;
    if (el) bounce(el);
  }, true);
  document.addEventListener("animationend", function (e) {
    if (e.animationName === "btnBounce") e.target.classList.remove("is-bounce");
  });

  window.__selSync = function () {
    Array.prototype.forEach.call(document.querySelectorAll("select"), function (s) {
      if (s._sel) s.dispatchEvent(new Event("change"));
    });
  };

})();
