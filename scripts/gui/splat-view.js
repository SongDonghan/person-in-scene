/* Brush 3DGS 查看器（WebGL2 高斯泼溅，可漫游）
 *
 * 数据：32 字节/点 —— xyz f32(12) | scale f32×3(12) | quat int8×4(4, w,x,y,z) | rgb u8×3 | opacity u8
 * 渲染：每个高斯按 scale+四元数算 3D 协方差，投到屏幕成 2D 椭圆，实例化四边形 + 片段阶段
 *       exp(-4.5 r²) 权重、远到近排序 alpha 混合。这就是 Brush / splatfacto 那种画质，
 *       而不是「每颗点一个圆点」——后者在浏览器里看着就是一团糊的雾。
 * 操作：默认「漫游」——拖动看四周、W/A/S/D 平移、Q/E 升降、Shift 加速、滚轮调速、F 复位；
 *       按钮切「轨道」——拖动绕场景转、滚轮推拉。
 */
(function () {
  "use strict";

  var TEXW = 2048;      // 属性纹理宽度（每行这么多个高斯）
  var BINS = 768;       // 深度分桶数（计数排序）
  var FOV = Math.PI / 4;
  var FOVY = FOV;        // 有 meta.fl_y/h 时换成拍摄那台相机的真实纵向视场

  function createSplatViewer(canvasId) {
    var canvas = document.getElementById(canvasId);
    var G = null;            // GL 资源
    var COUNT = 0, META = null, visible = false;
    var mode = "fly";        // fly | orbit
    var fly = { pos: [0, 0, 0], yaw: 0, pitch: 0, speed: 1 };
    var orbit = { yaw: 0.9, pitch: 0.35, zoom: 1.6 };
    var UP = [0, 0, 1];
    var dirty = true, raf = 0, lastT = 0;
    var keys = {};
    var hud = { hint: null, speed: null, mode: null };

    function vecSub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
    function vecAdd(a, b) { return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]; }
    function vecMul(a, s) { return [a[0] * s, a[1] * s, a[2] * s]; }
    function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
    function cross(a, b) {
      return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    }
    function norm(a) {
      var l = Math.hypot(a[0], a[1], a[2]) || 1;
      return [a[0] / l, a[1] / l, a[2] / l];
    }
    function planeBasis(up) {
      var helper = Math.abs(up[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
      var e1 = norm(cross(helper, up));
      var e2 = norm(cross(up, e1));
      return [e1, e2];
    }
    function forwardOf(yaw, pitch) {
      var b = planeBasis(UP), c = Math.cos(pitch);
      return norm(vecAdd(vecAdd(vecMul(b[0], c * Math.cos(yaw)), vecMul(b[1], c * Math.sin(yaw))),
                          vecMul(UP, Math.sin(pitch))));
    }

    function perspective(fovy, aspect, near, far) {
      var f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
      return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1,
                               0, 0, 2 * far * near * nf, 0]);
    }
    function lookAt(eye, target, up) {
      var z = norm(vecSub(eye, target));
      var x = norm(cross(up, z));
      var y = cross(z, x);
      return new Float32Array([
        x[0], y[0], z[0], 0,
        x[1], y[1], z[1], 0,
        x[2], y[2], z[2], 0,
        -dot(x, eye), -dot(y, eye), -dot(z, eye), 1
      ]);
    }

    function compile(gl, type, src) {
      var s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    }

    var VS = [
      "#version 300 es",
      "precision highp float;",
      "precision highp int;",
      "uniform mat4 uView;",
      "uniform mat4 uProj;",
      "uniform vec2 uScreen;",
      "uniform float uFocal;",
      "uniform int uW;",
      "uniform int uFlat;",
      "uniform highp sampler2D uPos;",
      "uniform highp sampler2D uScl;",
      "uniform highp sampler2D uRot;",
      "uniform highp sampler2D uCol;",
      "uniform highp isampler2D uOrder;",
      "out vec4 vColor;",
      "out vec2 vCorner;",
      "void main() {",
      "  int oid = gl_InstanceID;",
      "  int idx = texelFetch(uOrder, ivec2(oid % uW, oid / uW), 0).r;",
      "  ivec2 tc = ivec2(idx % uW, idx / uW);",
      "  vec4 P = texelFetch(uPos, tc, 0);",
      "  vec3 S = texelFetch(uScl, tc, 0).xyz;",
      "  vec4 Q = texelFetch(uRot, tc, 0);",
      "  vec4 C = texelFetch(uCol, tc, 0);",
      "  vec4 mv = uView * vec4(P.xyz, 1.0);",
      "  float z = -mv.z;",
      "  if (z < 0.05) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); vColor = vec4(0.0); vCorner = vec2(0.0); return; }",
      // uFlat==2 是「四元数排布试错」开关（?rs=1）：Brush 的 PLY 到底存 (w,x,y,z) 还是
      // (x,y,z,w) 没有文档，两边一换，椭圆就从「竖着拉成面条」变成正确的法向扁片。
      "  float w = Q.x, x = Q.y, y = Q.z, zz = Q.w;",
      "  if (uFlat == 2) { w = Q.w; x = Q.x; y = Q.y; zz = Q.z; }",
      // mat3 的参数是「列」，四元数转矩阵要按列写，否则拿到的是 R 的转置（椭圆朝向全乱）
      "  mat3 R = mat3(",
      "    1.0 - 2.0 * (y * y + zz * zz), 2.0 * (x * y + w * zz), 2.0 * (x * zz - w * y),",
      "    2.0 * (x * y - w * zz), 1.0 - 2.0 * (x * x + zz * zz), 2.0 * (y * zz + w * x),",
      "    2.0 * (x * zz + w * y), 2.0 * (y * zz - w * x), 1.0 - 2.0 * (x * x + y * y));",
      "  mat3 M = R * mat3(max(S.x, 1e-6), 0.0, 0.0, 0.0, max(S.y, 1e-6), 0.0, 0.0, 0.0, max(S.z, 1e-6));",
      "  mat3 sig = M * transpose(M);",
      "  float invZ = 1.0 / z;",
      // 雅可比也按列写：col0=(f/z,0,0) col1=(0,f/z,0) col2=(-f*x/z²,-f*y/z²,0)
      "  mat3 J = mat3(uFocal * invZ, 0.0, 0.0,",
      "                0.0, uFocal * invZ, 0.0,",
      "                -uFocal * mv.x * invZ * invZ, -uFocal * mv.y * invZ * invZ, 0.0);",
      "  mat3 W = mat3(uView);",
      "  mat3 T = J * W * sig * transpose(W) * transpose(J);",
      "  float a = T[0][0] + 0.3;",
      "  float b = T[1][0];",
      "  float d = T[1][1] + 0.3;",
      "  float mid = 0.5 * (a + d);",
      "  float diff = 0.5 * (a - d);",
      "  float disc = sqrt(max(diff * diff + b * b, 0.0));",
      "  float l1 = mid + disc, l2 = mid - disc;",
      "  vec2 v1 = (abs(b) > 1e-7) ? normalize(vec2(l1 - d, b)) : ((a >= d) ? vec2(1.0, 0.0) : vec2(0.0, 1.0));",
      "  vec2 v2 = vec2(-v1.y, v1.x);",
      "  float rmax = 0.16 * min(uScreen.x, uScreen.y);",
      "  float r1r = 3.0 * sqrt(max(l1, 0.0));",
      "  float r2r = 3.0 * sqrt(max(l2, 0.0));",
      "  float r1 = clamp(r1r, 0.6, rmax);",
      "  float r2 = clamp(r2r, 0.6, rmax);",
      // 屏幕半径被 rmax 截断时按「面积比」补回透明度：不补的话，一颗半径 3000 px 的
      // 「墙」高斯会被画成一块 138 px 的实心灰片，整面墙看着像抹了一层烟。
      "  float areaRaw = max(r1r * r2r, 1e-3);",
      "  float areaCut = r1 * r2;",
      "  float keep = clamp(areaCut / areaRaw, 0.0, 1.0);",
      "  if (uFlat == 1) { v1 = vec2(1.0, 0.0); v2 = vec2(0.0, 1.0); r1 = 3.0; r2 = 3.0; }",
      "  vec2 c;",
      "  if (gl_VertexID == 0) c = vec2(-1.0, -1.0);",
      "  else if (gl_VertexID == 1) c = vec2(1.0, -1.0);",
      "  else if (gl_VertexID == 2) c = vec2(-1.0, 1.0);",
      "  else if (gl_VertexID == 3) c = vec2(-1.0, 1.0);",
      "  else if (gl_VertexID == 4) c = vec2(1.0, -1.0);",
      "  else c = vec2(1.0, 1.0);",
      "  vec4 clip = uProj * mv;",
      "  vec2 ndc = clip.xy / clip.w;",
      "  vec2 px = ndc * 0.5 * uScreen + c.x * r1 * v1 + c.y * r2 * v2;",
      "  gl_Position = vec4(px / (0.5 * uScreen) * clip.w, clip.z, clip.w);",
      "  vColor = vec4(C.rgb, P.a * mix(1.0, keep, 0.92));",
      "  vCorner = c;",
      "}"
    ].join("\n");

    var FS = [
      "#version 300 es",
      "precision highp float;",
      "in vec4 vColor;",
      "in vec2 vCorner;",
      "out vec4 outColor;",
      "void main() {",
      "  float r2 = dot(vCorner, vCorner);",
      "  float alpha = vColor.a * exp(-4.5 * r2);",
      "  if (alpha < 0.010) discard;",
      "  outColor = vec4(vColor.rgb, alpha);",
      "}"
    ].join("\n");

    function initGL() {
      var gl = canvas.getContext("webgl2", { antialias: false, alpha: false, preserveDrawingBuffer: false });
      if (!gl) return null;
      var vs = compile(gl, gl.VERTEX_SHADER, VS);
      var fs = compile(gl, gl.FRAGMENT_SHADER, FS);
      var prog = gl.createProgram();
      gl.attachShader(prog, vs);
      gl.attachShader(prog, fs);
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
      var uni = {};
      ["uView", "uProj", "uScreen", "uFocal", "uW", "uPos", "uScl", "uRot", "uCol", "uOrder", "uFlat"]
        .forEach(function (n) { uni[n] = gl.getUniformLocation(prog, n); });
      var tex = {};
      ["pos", "scl", "rot", "col", "order"].forEach(function (n) { tex[n] = gl.createTexture(); });
      return { gl: gl, prog: prog, uni: uni, tex: tex };
    }

    function uploadRGBA32F(tex, arr, w, h) {
      var gl = G.gl;
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, w, h, 0, gl.RGBA, gl.FLOAT, arr);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    }

    // 每帧只需要重传排序结果（4 字节/高斯）
    function uploadOrder(arr, w, h) {
      var gl = G.gl;
      gl.bindTexture(gl.TEXTURE_2D, G.tex.order);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.R32I, w, h, 0, gl.RED_INTEGER, gl.INT, arr);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    }

    var POS = null, SCL = null, ROT = null, COL = null;
    var depth = null, order = null, orderI = null, hist = null, bucket = null;
    var TEXH = 0;

    function parse(buf) {
      var n = Math.floor(buf.byteLength / 32);
      var f32 = new Float32Array(buf);
      // WebGL2 的 texImage2D 要求像素数组大小 >= 宽*高*通道，不足会直接 INVALID_OPERATION，
      // 纹理留空 → 所有高斯缩成一个点、屏幕全黑。所以数组按纹理尺寸补齐。
      var padded = TEXW * Math.max(1, Math.ceil(n / TEXW));
      POS = new Float32Array(padded * 4);
      SCL = new Float32Array(padded * 4);
      ROT = new Float32Array(padded * 4);
      COL = new Uint8Array(padded * 4);
      var u8 = new Uint8Array(buf);
      for (var i = 0, j = 0, b = 0; i < n; i++, j += 8, b += 32) {
        POS[i * 4] = f32[j];
        POS[i * 4 + 1] = f32[j + 1];
        POS[i * 4 + 2] = f32[j + 2];
        POS[i * 4 + 3] = u8[b + 31] / 255;
        SCL[i * 4] = f32[j + 3];
        SCL[i * 4 + 1] = f32[j + 4];
        SCL[i * 4 + 2] = f32[j + 5];
        SCL[i * 4 + 3] = 0;
        ROT[i * 4] = (u8[b + 24] << 24 >> 24) / 127;
        ROT[i * 4 + 1] = (u8[b + 25] << 24 >> 24) / 127;
        ROT[i * 4 + 2] = (u8[b + 26] << 24 >> 24) / 127;
        ROT[i * 4 + 3] = (u8[b + 27] << 24 >> 24) / 127;
        COL[i * 4] = u8[b + 28];
        COL[i * 4 + 1] = u8[b + 29];
        COL[i * 4 + 2] = u8[b + 30];
        COL[i * 4 + 3] = 255;
      }
      COUNT = n;
      TEXH = Math.max(1, Math.ceil(n / TEXW));
      depth = new Float32Array(n);
      order = new Float32Array(n);
      orderI = new Int32Array(padded);
      hist = new Int32Array(BINS);
      bucket = new Uint16Array(n);
      if (COUNT > 0) {
        uploadRGBA32F(G.tex.pos, POS, TEXW, TEXH);
        uploadRGBA32F(G.tex.scl, SCL, TEXW, TEXH);
        uploadRGBA32F(G.tex.rot, ROT, TEXW, TEXH);
        var gl = G.gl;
        gl.bindTexture(gl.TEXTURE_2D, G.tex.col);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, TEXW, TEXH, 0, gl.RGBA, gl.UNSIGNED_BYTE, COL);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      }
    }

    // 计数排序：按「离相机多远」分桶，远 → 近（alpha 混合必须这个顺序）
    function sortSplats(eye, fwd) {
      var n = COUNT;
      if (!n) return;
      var minD = Infinity, maxD = -Infinity, i;
      var fx = fwd[0], fy = fwd[1], fz = fwd[2], ex = eye[0], ey = eye[1], ez = eye[2];
      for (i = 0; i < n; i++) {
        var b = i * 4;
        var d = (POS[b] - ex) * fx + (POS[b + 1] - ey) * fy + (POS[b + 2] - ez) * fz;
        depth[i] = d;
        if (d < minD) minD = d;
        if (d > maxD) maxD = d;
      }
      var span = maxD - minD || 1e-6, scale = (BINS - 1) / span;
      hist.fill(0);
      for (i = 0; i < n; i++) {
        // depth 是沿视线的距离（越大越远）；远处的先进桶、先画，近处的后画盖上去
        var k = ((maxD - depth[i]) * scale) | 0;
        if (k < 0) k = 0; else if (k >= BINS) k = BINS - 1;
        bucket[i] = k;
        hist[k]++;
      }
      var acc = 0;
      for (i = 0; i < BINS; i++) { var c = hist[i]; hist[i] = acc; acc += c; }
      for (i = 0; i < n; i++) {
        var slot = hist[bucket[i]]++;
        orderI[slot] = i;
        order[slot] = i;
      }
      uploadOrder(orderI, TEXW, TEXH);
    }

    function camera() {
      var c = META.center || [0, 0, 0];
      var r = (META.radius || 1);
      if (mode === "orbit") {
        var b = planeBasis(UP);
        if (!(orbit.zoom > 0) || !isFinite(orbit.zoom)) { orbit.zoom = 1.6; }
        var cp = Math.cos(orbit.pitch), sp = Math.sin(orbit.pitch);
        var d = r * orbit.zoom;
        var eye = vecAdd(vecAdd(c, vecMul(b[0], d * cp * Math.cos(orbit.yaw))),
                         vecAdd(vecMul(b[1], d * cp * Math.sin(orbit.yaw)), vecMul(UP, d * sp)));
        return { eye: eye, target: c, fwd: norm(vecSub(c, eye)) };
      }
      var fwd = forwardOf(fly.yaw, fly.pitch);
      return { eye: fly.pos.slice(), target: vecAdd(fly.pos, fwd), fwd: fwd };
    }

    function draw() {
      if (!G || !COUNT || !visible) return;
      var flat = String(location.search).indexOf("ps=1") >= 0;
      var swap = String(location.search).indexOf("rs=1") >= 0;
      var gl = G.gl;
      var w = canvas.clientWidth || 1, h = canvas.clientHeight || 1;
      var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      var pw = Math.round(w * dpr), ph = Math.round(h * dpr);
      if (canvas.width !== pw || canvas.height !== ph) { canvas.width = pw; canvas.height = ph; }
      var cam = camera();
      sortSplats(cam.eye, cam.fwd);
      var near = Math.max((META.radius || 1) * 0.005, 0.01);
      var far = near + (META.radius || 10) * 60;
      var proj = perspective(FOVY, pw / ph, near, far);
      var view = lookAt(cam.eye, cam.target, UP);
      gl.viewport(0, 0, pw, ph);
      gl.clearColor(0.043, 0.043, 0.086, 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.disable(gl.DEPTH_TEST);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.useProgram(G.prog);
      gl.uniformMatrix4fv(G.uni.uView, false, view);
      gl.uniformMatrix4fv(G.uni.uProj, false, proj);
      gl.uniform2f(G.uni.uScreen, pw, ph);
      gl.uniform1f(G.uni.uFocal, 0.5 * ph / Math.tan(FOVY / 2));
      gl.uniform1i(G.uni.uW, TEXW);
      gl.uniform1i(G.uni.uFlat, flat ? 1 : (swap ? 2 : 0));
      var binds = [[G.tex.pos, G.uni.uPos, 0], [G.tex.scl, G.uni.uScl, 1],
                   [G.tex.rot, G.uni.uRot, 2], [G.tex.col, G.uni.uCol, 3],
                   [G.tex.order, G.uni.uOrder, 4]];
      for (var i = 0; i < binds.length; i++) {
        gl.activeTexture(gl.TEXTURE0 + binds[i][2]);
        gl.bindTexture(gl.TEXTURE_2D, binds[i][0]);
        gl.uniform1i(binds[i][1], binds[i][2]);
      }
      gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, COUNT);
      if (window.__splatDebug) {
        var px = new Uint8Array(pw * ph * 4);
        gl.readPixels(0, 0, pw, ph, gl.RGBA, gl.UNSIGNED_BYTE, px);
        var lit = 0, mx = 0;
        for (var q = 0; q < px.length; q += 4) {
          var v = px[q] + px[q + 1] + px[q + 2];
          if (v > mx) mx = v;
          if (v > 24) lit++;
        }
        window.__splatDiag = { count: COUNT, w: pw, h: ph, err: gl.getError(), lit: lit, max: mx,
                               eye: cam.eye, center: (META || {}).center, radius: (META || {}).radius };
      }
    }

    function frame(t) {
      raf = 0;
      if (!visible) return;
      var dt = lastT ? Math.min(0.05, (t - lastT) / 1000) : 0;
      lastT = t;
      var moved = step(dt);
      if (moved || dirty) { dirty = false; draw(); }
      raf = requestAnimationFrame(frame);
    }

    // 键盘/滚轮驱动的位姿更新；返回这一帧相机有没有动
    function step(dt) {
      if (mode !== "fly" || !dt) return false;
      var f = forwardOf(fly.yaw, fly.pitch);
      var b = planeBasis(UP);
      var right = norm(cross(f, UP));
      var v = fly.speed * dt;
      var mv = [0, 0, 0];
      if (keys.KeyW || keys.ArrowUp) mv = vecAdd(mv, vecMul(f, v));
      if (keys.KeyS || keys.ArrowDown) mv = vecAdd(mv, vecMul(f, -v));
      if (keys.KeyA || keys.ArrowLeft) mv = vecAdd(mv, vecMul(right, -v));
      if (keys.KeyD || keys.ArrowRight) mv = vecAdd(mv, vecMul(right, v));
      if (keys.KeyE || keys.Space) mv = vecAdd(mv, vecMul(UP, v));
      if (keys.KeyQ) mv = vecAdd(mv, vecMul(UP, -v));
      if (keys.ShiftLeft || keys.ShiftRight) mv = vecMul(mv, 3);
      if (mv[0] || mv[1] || mv[2]) {
        fly.pos = vecAdd(fly.pos, mv);
        var r = (META.radius || 1);
        var far = vecSub(fly.pos, META.center || [0, 0, 0]);
        if (Math.hypot(far[0], far[1], far[2]) > r * 12) {
          fly.pos = vecAdd(META.center || [0, 0, 0], vecMul(norm(far), r * 12));
        }
        broadcast();
        return true;
      }
      return false;
    }

    function broadcast() {
      var detail = { mode: mode, speed: fly.speed, count: COUNT };
      try {
        canvas.dispatchEvent(new CustomEvent("splatstate", { bubbles: true, detail: detail }));
      } catch (e) {}
      if (hud.speed) hud.speed.textContent = fmtSpeed(fly.speed);
      if (hud.mode) hud.mode.textContent = mode === "fly" ? "漫游" : "轨道";
    }

    function fmtSpeed(v) {
      return v >= 1 ? v.toFixed(1) + " m/s" : (v * 100).toFixed(0) + " cm/s";
    }

    function bindInput() {
      var dragging = false, lx = 0, ly = 0;
      canvas.addEventListener("pointerdown", function (e) {
        dragging = true; lx = e.clientX; ly = e.clientY;
        canvas.classList.add("drag");
        if (canvas.setPointerCapture) canvas.setPointerCapture(e.pointerId);
        if (canvas.focus) canvas.focus();
      });
      canvas.addEventListener("pointermove", function (e) {
        if (!dragging) return;
        var dx = e.clientX - lx, dy = e.clientY - ly;
        lx = e.clientX; ly = e.clientY;
        if (mode === "fly") {
          fly.yaw -= dx * 0.006;
          fly.pitch = Math.max(-1.45, Math.min(1.45, fly.pitch - dy * 0.005));
        } else {
          orbit.yaw -= dx * 0.008;
          orbit.pitch = Math.max(-1.2, Math.min(1.2, orbit.pitch + dy * 0.006));
        }
        dirty = true;
        broadcast();
      });
      function up(e) {
        dragging = false; canvas.classList.remove("drag");
        if (canvas.releasePointerCapture && e && e.pointerId !== undefined) {
          try { canvas.releasePointerCapture(e.pointerId); } catch (err) {}
        }
      }
      canvas.addEventListener("pointerup", up);
      canvas.addEventListener("pointercancel", up);
      canvas.addEventListener("wheel", function (e) {
        e.preventDefault();
        var k = e.deltaY > 0 ? 1.1 : 0.9;
        if (mode === "fly") {
          fly.speed = Math.max(0.02, Math.min(200, fly.speed * k));
        } else {
          orbit.zoom = Math.max(0.25, Math.min(3.2, orbit.zoom * k));
          dirty = true;
        }
        broadcast();
      }, { passive: false });
      canvas.addEventListener("dblclick", reset);
      canvas.addEventListener("contextmenu", function (e) { e.preventDefault(); });
      window.addEventListener("keydown", function (e) {
        if (!visible) return;
        var tgt = e.target;
        if (tgt && (tgt.tagName === "INPUT" || tgt.tagName === "TEXTAREA" || tgt.isContentEditable)) return;
        keys[e.code] = true;
        if (e.code === "KeyF") reset();
        if (e.code.indexOf("Arrow") === 0 || e.code === "Space") e.preventDefault();
      });
      window.addEventListener("keyup", function (e) { keys[e.code] = false; });
      window.addEventListener("blur", function () { keys = {}; });
      window.addEventListener("resize", function () { dirty = true; });
    }

    function reset() {
      if (!META) return;
      var c = META.center || [0, 0, 0], r = META.radius || 1;
      var b = planeBasis(UP);
      var v0 = (META.views && META.views.length) ? META.views[0] : null;
      if (v0 && v0.length >= 12) {  // 3x4 行主序也认（前 3 行就够定机位）
        // 有真实训练相机就用它当初始机位：少图训练的高斯会拉出很长的薄片补洞，
        // 从相机自己的位置看是干净的，从随便挑的方位进去会满屏拖影。
        fly.pos = [v0[3], v0[7], v0[11]];
        var fw = norm([-v0[2], -v0[6], -v0[10]]);
        fly.pitch = Math.asin(Math.max(-1, Math.min(1, dot(fw, UP))));
        fly.yaw = Math.atan2(dot(fw, b[1]), dot(fw, b[0]));
      } else {
        fly.pos = vecAdd(vecAdd(c, vecMul(b[0], r * 1.35)), vecMul(UP, r * 0.18));
        // 初始朝向必须盯着场景中心：只给个固定 yaw 的话，一进去可能正对着云外的空处
        var dir = norm(vecSub(c, fly.pos));
        fly.pitch = Math.asin(Math.max(-1, Math.min(1, dot(dir, UP))));
        fly.yaw = Math.atan2(dot(dir, b[1]), dot(dir, b[0]));
      }
      fly.speed = Math.max(0.05, r * 0.6);
      orbit.yaw = 0.9; orbit.pitch = 0.35;
      // norm() 返回的是向量，不是长度：之前拿它除半径得到 NaN，轨道模式 eye 全是 NaN，画面直接空白
      orbit.zoom = Math.max(0.8, Math.hypot(fly.pos[0] - c[0], fly.pos[1] - c[1], fly.pos[2] - c[2]) / Math.max(r, 1e-6));
      dirty = true;
      broadcast();
      if (!raf) raf = requestAnimationFrame(frame);
    }

    function load(url, meta) {
      META = meta || {};
      // 数据集带了真实内参就照着它画：fov 用 2*atan(h/2/fl_y)，和训练时那台相机一致，
      // 这样同一机位的泼溅渲染与原照片能像素级对上，才谈得上「投影是对的」。
      FOVY = (META.fl_y && META.h) ? 2 * Math.atan(0.5 * META.h / META.fl_y) : FOV;
      window.__splatMeta = META;
      window.__splatFov = FOVY;
      if (String(location.search).indexOf("debug=1") >= 0) window.__splatDebug = true;
      if (!G) {
        G = initGL();
        if (!G) return Promise.reject(new Error("这个浏览器拿不到 WebGL2 上下文"));
        bindInput();
      }
      hud.hint = document.getElementById("splatHint");
      hud.speed = document.getElementById("splatSpeed");
      hud.mode = document.getElementById("splatMode");
      var m = META || {};
      if (m.up && m.up.length === 3) UP = norm([m.up[0], m.up[1], m.up[2]]);
      return fetch(url, { cache: "no-store" })
        .then(function (r) {
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.arrayBuffer();
        })
        .then(function (buf) {
          parse(buf);
          if (!COUNT) throw new Error("点云是空的");
          reset();
          visible = true;
          if (canvas) canvas.hidden = false;
          dirty = true;
          if (!raf) raf = requestAnimationFrame(frame);
          return COUNT;
        });
    }

    return {
      load: load,
      reset: reset,
      has: function () { return !!META; },
      meta: function () { return META; },
      count: function () { return COUNT; },
      show: function (on) {
        visible = !!on;
        if (canvas) canvas.hidden = !on;
        if (on) { dirty = true; if (!raf) raf = requestAnimationFrame(frame); }
        else if (raf) { cancelAnimationFrame(raf); raf = 0; }
      },
      setMode: function (m) {
        mode = m === "orbit" ? "orbit" : "fly";
        dirty = true;
        broadcast();
        if (!raf && visible) raf = requestAnimationFrame(frame);
      },
      mode: function () { return mode; },
      setSpeed: function (v) { fly.speed = Math.max(0.02, Math.min(200, +v || 1)); broadcast(); },
      speed: function () { return fly.speed; }
    };
  }

  window.createSplatViewer = createSplatViewer;
})();
