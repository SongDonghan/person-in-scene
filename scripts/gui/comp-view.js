// 合成预览渲染器（阶段2 遮挡）：three.js 单 pass + 照片背景 + 点云深度遮挡。
// 布局：底图 = 该帧原照片（和 composite 内参同源，所以人物落点不会漂）；
//       场景点云默认只写深度（colorWrite=false）当作「看不见的挡板」，把人物切出前后关系；
//       勾上「点云」才把点云染色显示出来看结构。
// 早先那套自研 GL（深度 pass + 混合 pass + 人物 RT + 全屏合成）在本页始终出不了像素，已整体废弃。
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const CLEAR = 0x0b0b16;
const NEAR = 0.05;
const FAR = 300;

const SPLAT_VS = [
  "attribute float aRadius;",
  "attribute vec3 aColor;",
  "attribute float aOpacity;",
  "uniform float uFocal;",
  "uniform float uScale;",
  "uniform float uBias;",
  "varying vec3 vColor;",
  "varying float vAlpha;",
  "void main() {",
  "  vec4 mv = modelViewMatrix * vec4(position, 1.0);",
  "  float d = max(0.05, -mv.z);",
  "  vec4 mvB = vec4(mv.xyz - vec3(0.0, 0.0, uBias), 1.0);",
  "  gl_Position = projectionMatrix * mvB;",
  "  gl_PointSize = clamp(uScale * aRadius * uFocal / d, 1.0, 64.0);",
  "  vColor = aColor;",
  "  vAlpha = aOpacity;",
  "}"
].join("\n");

const SPLAT_FS = [
  "precision highp float;",
  "varying vec3 vColor;",
  "varying float vAlpha;",
  "void main() {",
  "  vec2 p = gl_PointCoord * 2.0 - 1.0;",
  "  float r2 = dot(p, p);",
  "  if (r2 > 1.0) { discard; }",
  // 这一步只是「不透明圆点」，真正的 3DGS 画质在 /splat（splat-view.js 的 EWA 光栅器）：
  // 这里要的是能写深度、能跟几何与人物互相遮挡，画质排在其次。
  // 之前试过 exp(-4.5 r²) + alpha 混合，没有排序就是一层灰雾，比圆点还难看，已退回。
  "  float a = vAlpha * (1.0 - 0.55 * r2);",
  "  gl_FragColor = vec4(vColor * 1.15, a);",
  "}"
].join("\n");

/* ---------------------------------------------------------------------------
   各向异性 3DGS 光栅器（ROADMAP-LOCAL §11 R1）
   同一份 32 字节/高斯的记录（位置 f32×3 · 尺度 f32×3 · 四元数 int8×4 · RGB u8×3 ·
   不透明度 u8），之前在这里被压成「平均半径圆点」。这段把 /splat 的 EWA 投影原样
   搬进 three.js：数据走 4 张浮点纹理，每帧只重传排序表；material.transparent=true
   落在 three 的透明队列里（几何 z-prepass 与人物之后），depthTest 开、depthWrite 关。
   --------------------------------------------------------------------------- */
const GS_W = 2048;
const GS_BINS = 768;

const GS_VS = [
  "precision highp float;",
  "precision highp int;",
  "uniform vec2 uScreen;",
  "uniform vec2 uFocal;",
  "uniform int uW;",
  "uniform int uFlat;",
  "uniform highp sampler2D uPos;",
  "uniform highp sampler2D uScl;",
  "uniform highp sampler2D uRot;",
  "uniform highp sampler2D uCol;",
  "uniform highp sampler2D uOrder;",
  "out vec4 vColor;",
  "out vec2 vCorner;",
  "void main() {",
  "  int oid = gl_InstanceID;",
  "  int idx = int(texelFetch(uOrder, ivec2(oid % uW, oid / uW), 0).r + 0.5);",
  "  ivec2 tc = ivec2(idx % uW, idx / uW);",
  "  vec4 P = texelFetch(uPos, tc, 0);",
  "  vec3 S = texelFetch(uScl, tc, 0).xyz;",
  "  vec4 Q = texelFetch(uRot, tc, 0);",
  "  vec4 C = texelFetch(uCol, tc, 0);",
  "  vec4 mv = viewMatrix * vec4(P.xyz, 1.0);",
  "  float z = -mv.z;",
  "  if (z < 0.05) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); vColor = vec4(0.0); vCorner = vec2(0.0); return; }",
  "  float w = Q.x, x = Q.y, y = Q.z, zz = Q.w;",
  "  if (uFlat == 2) { w = Q.w; x = Q.x; y = Q.y; zz = Q.z; }",
  // mat3 的参数是「列」，四元数转矩阵要按列写（与 /splat 相同的写法）
  "  mat3 R = mat3(",
  "    1.0 - 2.0 * (y * y + zz * zz), 2.0 * (x * y + w * zz), 2.0 * (x * zz - w * y),",
  "    2.0 * (x * y - w * zz), 1.0 - 2.0 * (x * x + zz * zz), 2.0 * (y * zz + w * x),",
  "    2.0 * (x * zz + w * y), 2.0 * (y * zz - w * x), 1.0 - 2.0 * (x * x + y * y));",
  "  mat3 M = R * mat3(max(S.x, 1e-6), 0.0, 0.0, 0.0, max(S.y, 1e-6), 0.0, 0.0, 0.0, max(S.z, 1e-6));",
  "  mat3 sig = M * transpose(M);",
  "  float invZ = 1.0 / z;",
  "  mat3 J = mat3(uFocal.x * invZ, 0.0, 0.0,",
  "                0.0, uFocal.y * invZ, 0.0,",
  "                -uFocal.x * mv.x * invZ * invZ, -uFocal.y * mv.y * invZ * invZ, 0.0);",
  "  mat3 W = mat3(viewMatrix);",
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
  // 屏幕半径被 rmax 截断时按面积比补回透明度（否则一颗「墙」会变成一块实心灰片）
  "  float areaRaw = max(r1r * r2r, 1e-3);",
  "  float areaCut = r1 * r2;",
  "  float keep = clamp(areaCut / areaRaw, 0.0, 1.0);",
  "  vec2 c;",
  "  if (gl_VertexID == 0) c = vec2(-1.0, -1.0);",
  "  else if (gl_VertexID == 1) c = vec2(1.0, -1.0);",
  "  else if (gl_VertexID == 2) c = vec2(-1.0, 1.0);",
  "  else if (gl_VertexID == 3) c = vec2(-1.0, 1.0);",
  "  else if (gl_VertexID == 4) c = vec2(1.0, -1.0);",
  "  else c = vec2(1.0, 1.0);",
  "  vec4 clip = projectionMatrix * mv;",
  "  vec2 ndc = clip.xy / clip.w;",
  "  vec2 px = ndc * 0.5 * uScreen + c.x * r1 * v1 + c.y * r2 * v2;",
  "  gl_Position = vec4(px / (0.5 * uScreen) * clip.w, clip.z, clip.w);",
  "  vColor = vec4(C.rgb, P.a * mix(1.0, keep, 0.92));",
  "  vCorner = c;",
  "}"
].join("\n");

const GS_FS = [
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

export function createCompViewer(canvas) {
  const renderer = new THREE.WebGLRenderer({ canvas: canvas, antialias: false, alpha: false });
  renderer.setPixelRatio(1);
  renderer.setClearColor(CLEAR, 1);
  renderer.autoClear = true;

  const scene = new THREE.Scene();

  // 底图：正交相机 + 铺满的 2×2 面片，深度不参与
  const bgScene = new THREE.Scene();
  const bgCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const bgMat = new THREE.MeshBasicMaterial({ depthTest: false, depthWrite: false, toneMapped: false });
  const bgMesh = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), bgMat);
  bgMesh.frustumCulled = false;
  bgScene.add(bgMesh);
  let bgVisible = false;

  const camera = new THREE.PerspectiveCamera(50, 1, NEAR, FAR);
  camera.matrixAutoUpdate = false;
  camera.matrixWorldAutoUpdate = false;

  // anny 的 GLB 是 PBR 材质，没灯会黑成剪影；但 three 的「物理正确」灯下
  // 2.4 + 1.5 会把皮肤压成一片死白，人看着像石膏。1.2 / 0.9 更接近照片里
  // 室内漫射光下的亮度。
  scene.add(new THREE.HemisphereLight(0xffffff, 0x30303c, 1.2));
  const key = new THREE.DirectionalLight(0xffffff, 0.9);
  key.position.set(1.0, 1.6, 2.2);
  scene.add(key);

  let count = 0;
  let splat = null;
  let splatMat = null;
  let splatScale = 1.0;
  let gs = null;               // 各向异性 3DGS 通道（ROADMAP-LOCAL §11 R1）
  let gsOn = !/[?&]gs=points/.test(String(window.location.search || ""));
  let person = null;
  let personBase = null;      // 站位原点（单位）
  let depthM = 0;            // 人物前后偏移（米，正=远离相机）
  let latM = 0;              // 人物左右偏移（米，正=画面右侧）
  let mpu = 1;               // 1 单位 = mpu 米
  let mixer = null;
  let action = null;
  let clips = [];
  let duration = 0;
  let current = 0;
  let playing = true;
  let time = 0;
  let lockCam = true;
  let occlusion = true;
  let showPts = false;
  let showPerson = true;
  let fps = 0;
  let raf = 0;
  let prev = 0;
  let dirty = true;
  let viewMode = "frame";      // frame 机位 / roam 漫游 / points 点云
  let userPts = false;         // 「点云」勾选框，只在机位视图生效
  const roam = { pos: new THREE.Vector3(), q: new THREE.Quaternion(), speed: 1.6 };
  const keys = Object.create(null);

  let intr = { w: 1600, h: 1000, fx: 1200, fy: 1200, cx: 800, cy: 500 };
  let baseCam = null;
  let metrics = { w: 1, h: 1, fx: 1, fy: 1, cx: 0, cy: 0 };

  const up = new THREE.Vector3(0, 1, 0);
  const orbit = { target: new THREE.Vector3(0, 0, 0), dist: 4, yaw: 0, pitch: 0.15 };
  const probe = new THREE.Object3D();

  function basis() {
    const a = Math.abs(up.z) < 0.9 ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(0, 1, 0);
    const b0 = new THREE.Vector3().crossVectors(up, a).normalize();
    const b1 = new THREE.Vector3().crossVectors(up, b0).normalize();
    return [b0, b1];
  }

  /* 画布按内参比例贴边放置，照片与人物才不会被拉歪 */
  function syncSize() {
    const host = canvas.parentElement || canvas;
    const bw = Math.max(1, Math.round(host.clientWidth || 1));
    const bh = Math.max(1, Math.round(host.clientHeight || 1));
    const ar = Math.max(0.2, (intr.w || 16) / (intr.h || 10));
    let w = bw;
    let h = Math.round(bw / ar);
    if (h > bh) {
      h = bh;
      w = Math.round(bh * ar);
    }
    w = Math.max(1, w);
    h = Math.max(1, h);
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    canvas.style.display = "block";
    canvas.style.margin = "0 auto";
    const s = renderer.getSize(new THREE.Vector2());
    if (s.x !== w || s.y !== h) {
      renderer.setSize(w, h, false);
      return true;
    }
    return false;
  }

  function applyIntrinsic() {
    const s = renderer.getSize(new THREE.Vector2());
    const w = Math.max(1, s.x);
    const h = Math.max(1, s.y);
    const kx = w / Math.max(1, intr.w);
    const ky = h / Math.max(1, intr.h);
    const fx = Math.max(1, intr.fx * kx);
    const fy = Math.max(1, intr.fy * ky);
    const cx = intr.cx * kx;
    const cy = intr.cy * ky;
    const m = new THREE.Matrix4().set(
      2 * fx / w, 0, 1 - 2 * cx / w, 0,
      0, 2 * fy / h, 2 * cy / h - 1, 0,
      0, 0, -(FAR + NEAR) / (FAR - NEAR), -2 * FAR * NEAR / (FAR - NEAR),
      0, 0, -1, 0
    );
    camera.projectionMatrix.copy(m);
    camera.projectionMatrixInverse.copy(m).invert();
    camera.fov = 2 * Math.atan(h / (2 * fy)) * 180 / Math.PI;
    camera.aspect = w / h;
    metrics = { w: w, h: h, fx: fx, fy: fy, cx: cx, cy: cy };
  }

  /* ---------- 漫游相机：自由飞行，不受 composite 内参约束 ---------- */
  // 朝向直接存四元数：机位的世界 up 是数据集估出来的斜的（不是 (0,1,0)），
  // 用 yaw/pitch 再拼回去会出现左右翻面，这里只做「绕世界 up 转 + 绕相机 right 转」。
  const ONE = new THREE.Vector3(1, 1, 1);
  const AXIS_X = new THREE.Vector3(1, 0, 0);
  const AXIS_Z = new THREE.Vector3(0, 0, -1);

  function roamForward() {
    return AXIS_Z.clone().applyQuaternion(roam.q);
  }

  function roamRight() {
    return AXIS_X.clone().applyQuaternion(roam.q).normalize();
  }

  function roamToCamera() {
    camera.matrixWorld.compose(roam.pos, roam.q, ONE);
  }

  // 从 composite 机位接管：切到漫游的第一帧不跳
  function seedRoamFromCamera() {
    const m = baseCam ? new THREE.Matrix4().fromArray(baseCam) : camera.matrixWorld;
    roam.pos.setFromMatrixPosition(m);
    roam.q.setFromRotationMatrix(m);
  }

  // 拖拽转视角：水平绕世界 up、垂直绕当前相机的 right
  function turnRoam(dyaw, dpitch) {
    const qy = new THREE.Quaternion().setFromAxisAngle(up, dyaw);
    roam.q.premultiply(qy);
    const qp = new THREE.Quaternion().setFromAxisAngle(roamRight(), dpitch);
    roam.q.premultiply(qp);
    roam.q.normalize();
  }

  function stepRoam(dt) {
    let mx = 0;
    let mz = 0;
    let my = 0;
    if (keys.w || keys.arrowup) { mz += 1; }
    if (keys.s || keys.arrowdown) { mz -= 1; }
    if (keys.d || keys.arrowright) { mx += 1; }
    if (keys.a || keys.arrowleft) { mx -= 1; }
    if (keys.e) { my += 1; }
    if (keys.q) { my -= 1; }
    if (!mx && !mz && !my) { return; }
    const fwd = roamForward();
    const ground = new THREE.Vector3().copy(fwd).addScaledVector(up, -fwd.dot(up));
    if (ground.lengthSq() < 1e-9) { ground.copy(AXIS_X).addScaledVector(up, -AXIS_X.dot(up)); }
    ground.normalize();
    const right = new THREE.Vector3().crossVectors(ground, up).normalize();
    const dir = new THREE.Vector3()
      .addScaledVector(ground, mz)
      .addScaledVector(right, mx)
      .addScaledVector(up, my);
    if (dir.lengthSq() < 1e-9) { return; }
    dir.normalize();
    const boost = (keys.shift ? 4 : 1) / Math.max(mpu, 1e-6);
    roam.pos.addScaledVector(dir, roam.speed * boost * dt);
    dirty = true;
  }

  function syncCamera() {
    if (viewMode !== "frame") {
      roamToCamera();
    } else if (lockCam && baseCam) {
      camera.matrixWorld.fromArray(baseCam);
    } else {
      const b = basis();
      const cp = Math.cos(orbit.pitch);
      const eye = new THREE.Vector3().copy(orbit.target)
        .addScaledVector(b[0], cp * Math.cos(orbit.yaw) * orbit.dist)
        .addScaledVector(b[1], cp * Math.sin(orbit.yaw) * orbit.dist)
        .addScaledVector(up, Math.sin(orbit.pitch) * orbit.dist);
      probe.position.copy(eye);
      probe.up.copy(up);
      probe.lookAt(orbit.target);
      probe.updateMatrix();
      camera.matrixWorld.copy(probe.matrix);
    }
    camera.matrixWorldInverse.copy(camera.matrixWorld).invert();
  }

  function eyeOf() {
    const e = camera.matrixWorld.elements;
    return [e[12], e[13], e[14]].map(function (v) { return Math.round(v * 1000) / 1000; });
  }

  /* ---------- 底图 ---------- */
  function setBackground(url) {
    if (!url) {
      bgVisible = false;
      return Promise.resolve(false);
    }
    return new Promise(function (resolve) {
      new THREE.TextureLoader().load(url, function (tex) {
        tex.colorSpace = THREE.SRGBColorSpace;
        tex.minFilter = THREE.LinearFilter;
        tex.magFilter = THREE.LinearFilter;
        tex.generateMipmaps = false;
        bgMat.map = tex;
        bgMat.needsUpdate = true;
        bgVisible = true;
        dirty = true;
        resolve(true);
      }, undefined, function () {
        bgVisible = false;
        resolve(false);
      });
    });
  }

  /* ---------- 各向异性 3DGS（与 /splat 同一套 EWA 数学） ---------- */
  function gsTexture(arr, w, h, fmt, type) {
    const t = new THREE.DataTexture(arr, w, h, fmt, type);
    t.minFilter = THREE.NearestFilter;
    t.magFilter = THREE.NearestFilter;
    t.generateMipmaps = false;
    t.wrapS = THREE.ClampToEdgeWrapping;
    t.wrapT = THREE.ClampToEdgeWrapping;
    t.needsUpdate = true;
    return t;
  }

  function buildGs(buf) {
    if (gs) {
      scene.remove(gs.mesh);
      gs.mesh.geometry.dispose();
      gs.mat.dispose();
      Object.keys(gs.tex).forEach(function (k) { gs.tex[k].dispose(); });
      gs = null;
    }
    const n = Math.floor(buf.byteLength / 32);
    if (!n) { throw new Error("高斯 buffer 为空"); }
    const w = GS_W;
    const h = Math.max(1, Math.ceil(n / w));
    const padded = w * h;
    const POS = new Float32Array(padded * 4);
    const SCL = new Float32Array(padded * 4);
    const ROT = new Float32Array(padded * 4);
    const COL = new Uint8Array(padded * 4);
    const f32 = new Float32Array(buf);
    const u8 = new Uint8Array(buf);
    for (let i = 0, j = 0, b = 0; i < n; i++, j += 8, b += 32) {
      POS[i * 4] = f32[j];
      POS[i * 4 + 1] = f32[j + 1];
      POS[i * 4 + 2] = f32[j + 2];
      POS[i * 4 + 3] = u8[b + 31] / 255;
      SCL[i * 4] = f32[j + 3];
      SCL[i * 4 + 1] = f32[j + 4];
      SCL[i * 4 + 2] = f32[j + 5];
      ROT[i * 4] = (u8[b + 24] << 24 >> 24) / 127;
      ROT[i * 4 + 1] = (u8[b + 25] << 24 >> 24) / 127;
      ROT[i * 4 + 2] = (u8[b + 26] << 24 >> 24) / 127;
      ROT[i * 4 + 3] = (u8[b + 27] << 24 >> 24) / 127;
      COL[i * 4] = u8[b + 28];
      COL[i * 4 + 1] = u8[b + 29];
      COL[i * 4 + 2] = u8[b + 30];
      COL[i * 4 + 3] = 255;
    }
    const order = new Float32Array(padded);
    const tex = {
      pos: gsTexture(POS, w, h, THREE.RGBAFormat, THREE.FloatType),
      scl: gsTexture(SCL, w, h, THREE.RGBAFormat, THREE.FloatType),
      rot: gsTexture(ROT, w, h, THREE.RGBAFormat, THREE.FloatType),
      col: gsTexture(COL, w, h, THREE.RGBAFormat, THREE.UnsignedByteType),
      order: gsTexture(order, w, h, THREE.RedFormat, THREE.FloatType)
    };
    const mat = new THREE.ShaderMaterial({
      glslVersion: THREE.GLSL3,
      uniforms: {
        uScreen: { value: new THREE.Vector2(metrics.w, metrics.h) },
        uFocal: { value: new THREE.Vector2(metrics.fx, metrics.fy) },
        uW: { value: w },
        uFlat: { value: /[?&]rs=1/.test(String(window.location.search || "")) ? 2 : 0 },
        uPos: { value: tex.pos }, uScl: { value: tex.scl },
        uRot: { value: tex.rot }, uCol: { value: tex.col }, uOrder: { value: tex.order }
      },
      vertexShader: GS_VS,
      fragmentShader: GS_FS,
      transparent: true,
      depthTest: true,
      depthWrite: false,
      blending: THREE.NormalBlending
    });
    const geo = new THREE.InstancedBufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(18), 3));
    geo.instanceCount = n;
    const mesh = new THREE.Mesh(geo, mat);
    mesh.frustumCulled = false;
    mesh.renderOrder = -5;
    scene.add(mesh);
    gs = { mesh: mesh, mat: mat, tex: tex, count: n, w: w, h: h, POS: POS,
           depth: new Float32Array(n), bucket: new Uint16Array(n), hist: new Int32Array(GS_BINS),
           order: order, lastView: null, sortMs: 0, sorts: 0 };
    return n;
  }

  // 计数排序：离相机多远 → 768 桶，远处先进桶、先画（alpha 混合必须远→近）
  function sortGs() {
    const g = gs;
    if (!g) { return; }
    const t0 = performance.now();
    const n = g.count;
    const P = g.POS;
    const e = camera.matrixWorld.elements;
    const fx = -e[8], fy = -e[9], fz = -e[10], ex = e[12], ey = e[13], ez = e[14];
    const dep = g.depth, bucket = g.bucket, hist = g.hist;
    let minD = Infinity, maxD = -Infinity;
    for (let i = 0, b = 0; i < n; i++, b += 4) {
      const d = (P[b] - ex) * fx + (P[b + 1] - ey) * fy + (P[b + 2] - ez) * fz;
      dep[i] = d;
      if (d < minD) { minD = d; }
      if (d > maxD) { maxD = d; }
    }
    const sc = (GS_BINS - 1) / ((maxD - minD) || 1e-6);
    hist.fill(0);
    for (let i = 0; i < n; i++) {
      let k = ((maxD - dep[i]) * sc) | 0;
      if (k < 0) { k = 0; } else if (k >= GS_BINS) { k = GS_BINS - 1; }
      bucket[i] = k;
      hist[k]++;
    }
    let acc = 0;
    for (let i = 0; i < GS_BINS; i++) { const c = hist[i]; hist[i] = acc; acc += c; }
    const ord = g.order;
    for (let i = 0; i < n; i++) { const slot = hist[bucket[i]]++; ord[slot] = i; }
    g.tex.order.needsUpdate = true;
    g.sortMs = performance.now() - t0;
    g.sorts++;
  }

  /* ---------- 点云（默认只写深度） ---------- */
  function loadSplat(url, m) {
    return fetch(url, { cache: "no-store" })
      .then(function (r) { return r.arrayBuffer(); })
      .then(function (buf) {
        if (gsOn) {
          if (m) {
            if (m.up && m.up.length === 3) {
              up.set(m.up[0], m.up[1], m.up[2]);
              if (up.lengthSq() > 1e-9) { up.normalize(); }
            }
            mpu = Math.max(Number(m.meters_per_unit) || 1, 1e-6);
          }
          if (splat) { splat.visible = false; }
          buildGs(buf);
          count = gs.count;
          applyView();
          dirty = true;
          return count;
        }
        const n = Math.floor(buf.byteLength / 32);
        const dv = new DataView(buf);
        const pos = new Float32Array(n * 3);
        const rad = new Float32Array(n);
        const col = new Float32Array(n * 3);
        const opa = new Float32Array(n);
        for (let i = 0; i < n; i++) {
          const o = i * 32;
          pos[i * 3] = dv.getFloat32(o, true);
          pos[i * 3 + 1] = dv.getFloat32(o + 4, true);
          pos[i * 3 + 2] = dv.getFloat32(o + 8, true);
          const s0 = dv.getFloat32(o + 12, true);
          const s1 = dv.getFloat32(o + 16, true);
          const s2 = dv.getFloat32(o + 20, true);
          rad[i] = Math.max(0.002, 1.9 * (s0 + s1 + s2) / 3);
          col[i * 3] = dv.getUint8(o + 28) / 255;
          col[i * 3 + 1] = dv.getUint8(o + 29) / 255;
          col[i * 3 + 2] = dv.getUint8(o + 30) / 255;
          opa[i] = dv.getUint8(o + 31) / 255;
        }
        if (m && m.up && m.up.length === 3) {
          up.set(m.up[0], m.up[1], m.up[2]);
          if (up.lengthSq() > 1e-9) { up.normalize(); }
        }
        if (splat) {
          scene.remove(splat);
          splat.geometry.dispose();
        }
        if (!splatMat) {
          splatMat = new THREE.ShaderMaterial({
            uniforms: { uFocal: { value: 1000 }, uScale: { value: splatScale }, uBias: { value: 0.0 } },
            vertexShader: SPLAT_VS,
            fragmentShader: SPLAT_FS,
            transparent: true,
            depthTest: true,
            depthWrite: false,
            colorWrite: showPts
          });
        }
        // 深度偏置：把点云整体往远推 4 cm，免得脚下地板点把人脚切掉，
        // 又保留真正的「前面有东西」遮挡。
        if (splatMat && m) {
          mpu = Math.max(Number(m.meters_per_unit) || 1, 1e-6);
          splatMat.uniforms.uBias.value = 0.04 / mpu;
        }
        const g = new THREE.BufferGeometry();
        g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
        g.setAttribute("aRadius", new THREE.BufferAttribute(rad, 1));
        g.setAttribute("aColor", new THREE.BufferAttribute(col, 3));
        g.setAttribute("aOpacity", new THREE.BufferAttribute(opa, 1));
        g.computeBoundingSphere();
        splat = new THREE.Points(g, splatMat);
        splat.frustumCulled = false;
        scene.add(splat);
        count = n;
        applyView();
        dirty = true;
        return count;
      });
  }

  // 人物沿视线前后挪：把站位推到沙发/钢琴后面，遮挡才看得出来
  function applyPlacement() {
    if (!person || !personBase) { return; }
    const k = 1 / Math.max(mpu, 1e-6);
    // 站位偏移固定按 composite 机位算：漫游转头时人物不能跟着飘
    const camM = baseCam ? new THREE.Matrix4().fromArray(baseCam) : camera.matrixWorld;
    const fwd = new THREE.Vector3().setFromMatrixColumn(camM, 2).multiplyScalar(-1);
    const right = new THREE.Vector3().setFromMatrixColumn(camM, 0);
    person.position.copy(personBase)
      .addScaledVector(fwd, depthM * k)
      .addScaledVector(right, latM * k);
    dirty = true;
  }

  function setDepth(meters) {
    depthM = Number(meters) || 0;
    applyPlacement();
  }

  function setLateral(meters) {
    latM = Number(meters) || 0;
    applyPlacement();
  }

  function setSplatScale(v) {
    splatScale = Math.max(0.2, Math.min(4, Number(v) || 1));
    if (splatMat) { splatMat.uniforms.uScale.value = splatScale; }
  }

  /* ---------- DP2 深度挡板：一张贴着机位的深度网格 ---------- */
  let depthMesh = null;
  let depthMeta = null;
  let depthOn = true;          // 有深度资源就默认开
  let depthCount = 0;
  const DEPTH_COLS_MAX = 640;

  // 一帧 DP2 深度（float32 行主序、场景单位、相机 z）→ 网格顶点。
  // 顶点直接放在相机空间（x 右、y 上、z 朝后），每帧把 matrixWorld 贴成相机的，
  // 于是它恒等于「以 composite 机位看出去的那张深度图」，人物在同一个深度缓冲里被切。
  function buildDepthMesh(depth, meta) {
    const W = Math.max(2, meta.width | 0);
    const H = Math.max(2, meta.height | 0);
    if (!depth || depth.length < W * H) { throw new Error("深度数据与 meta 尺寸不符"); }
    const cols = Math.min(DEPTH_COLS_MAX, Math.max(160, Math.round(W / 2.5)));
    const rows = Math.max(2, Math.round(cols * H / W));
    const fx = Number(meta.fx) || 1;
    const fy = Number(meta.fy) || fx;
    const cx = Number(meta.cx);
    const cy = Number(meta.cy);
    const pos = new Float32Array(cols * rows * 3);
    for (let r = 0; r < rows; r++) {
      const v = (r / (rows - 1)) * (H - 1);
      const iv = Math.min(H - 1, Math.max(0, Math.round(v)));
      for (let c = 0; c < cols; c++) {
        const u = (c / (cols - 1)) * (W - 1);
        const iu = Math.min(W - 1, Math.max(0, Math.round(u)));
        let d = depth[iv * W + iu];
        // 深度缺口的像素推到最远：宁可漏出一点点，也不要凭空挡住人
        if (!(d > 0) || !isFinite(d)) { d = FAR * 0.95; }
        const k = (r * cols + c) * 3;
        pos[k] = (u - cx) / fx * d;
        pos[k + 1] = -(v - cy) / fy * d;
        pos[k + 2] = -d;
      }
    }
    const idx = new Uint32Array((cols - 1) * (rows - 1) * 6);
    let o = 0;
    for (let r = 0; r < rows - 1; r++) {
      for (let c = 0; c < cols - 1; c++) {
        const a = r * cols + c;
        const b = a + 1;
        const d0 = a + cols;
        const d1 = d0 + 1;
        idx[o++] = a; idx[o++] = d0; idx[o++] = b;
        idx[o++] = b; idx[o++] = d0; idx[o++] = d1;
      }
    }
    if (depthMesh) {
      scene.remove(depthMesh);
      depthMesh.geometry.dispose();
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setIndex(new THREE.BufferAttribute(idx, 1));
    geo.computeBoundingSphere();
    const mat = new THREE.MeshBasicMaterial({
      colorWrite: false, depthTest: true, depthWrite: true, side: THREE.DoubleSide
    });
    depthMesh = new THREE.Mesh(geo, mat);
    depthMesh.matrixAutoUpdate = false;
    depthMesh.matrixWorldAutoUpdate = false;
    depthMesh.frustumCulled = false;
    depthMesh.renderOrder = -6;
    depthMesh.visible = false;
    scene.add(depthMesh);
    depthMeta = meta;
    depthCount = cols * rows;
    dirty = true;
    return { cols: cols, rows: rows, verts: depthCount };
  }

  function loadDepth(url, meta) {
    return fetch(url, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) { throw new Error("深度资源 " + r.status); }
        return r.arrayBuffer();
      })
      .then(function (buf) { return buildDepthMesh(new Float32Array(buf), meta || {}); });
  }

  // 深度挡板什么时候算数：机位视图、锁定机位、遮挡开、有资源
  function depthActive() {
    return !!(depthMesh && depthOn && occlusion && viewMode === "frame" && lockCam);
  }

  function setDepthOn(v) { depthOn = !!v; dirty = true; }

  /* ---------- 几何代理（阶段 1 的 mesh）：多视一致的深度挡板 ----------
     和 DP2 深度挡板的分工：DP2 只在一个机位（composite 相机）成立，几何代理是
     世界空间里的三角网，漫游到任何机位都成立。两者都写深度、都不出颜色，
     谁离相机更近谁赢，所以可以同时开着：DP2 补几何代理在采集盲区的洞。 */
  let geomMesh = null;
  let geomTris = 0;
  let geomOn = true;
  let geomShade = false;       // 想看「墙在哪」时把几何代理上色显示（调试用）

  function loadGeom(url) {
    return fetch(url, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) { throw new Error("几何资源 " + r.status); }
        return r.arrayBuffer();
      })
      .then(function (buf) {
        const dv = new DataView(buf);
        if (buf.byteLength < 44) { throw new Error("mesh.bin 太短"); }
        const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
        if (magic !== "NSM1") { throw new Error("mesh.bin 魔数不是 NSM1：" + magic); }
        const nv = dv.getUint32(8, true);
        const nf = dv.getUint32(12, true);
        const flags = dv.getUint32(16, true);
        let off = 44;                       // 4 魔数 + 4×u32 头 + 6×f32 包围盒
        const pos = new Float32Array(buf, off, nv * 3);
        off += nv * 12;
        let nrm = null;
        if (flags & 1) { nrm = new Float32Array(buf, off, nv * 3); off += nv * 12; }
        let col = null;
        if (flags & 2) { col = new Uint8Array(buf, off, nv * 3); off += nv * 3; }
        // 顶点色段长度不保证 4 字节对齐，索引先拷一份再建 Uint32 视图
        const idx = new Uint32Array(buf.slice(off, off + nf * 12));
        const g = new THREE.BufferGeometry();
        g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
        if (nrm) {
          g.setAttribute("normal", new THREE.BufferAttribute(nrm, 3));
        } else {
          g.computeVertexNormals();
        }
        if (col) {
          // Uint8 顶点色交给 three 做归一化，省一份 float32 拷贝
          g.setAttribute("color", new THREE.BufferAttribute(col, 3, true));
        }
        g.setIndex(new THREE.BufferAttribute(idx, 1));
        g.computeBoundingSphere();
        // 不用 Lambert：几何代理的颜色本身就是照片采样出来的，再打一遍光只会
        // 把它压成橄榄绿（场景里的半球光地面色是深蓝灰）。Basic 直接把顶点色画出来，
        // 亮度接近照片，作为「墙在哪」的判断依据更可信。
        const mat = new THREE.MeshBasicMaterial({
          vertexColors: !!col,
          color: col ? 0xffffff : 0x9aa0aa,
          side: THREE.DoubleSide
        });
        if (geomMesh) {
          scene.remove(geomMesh);
          geomMesh.geometry.dispose();
          geomMesh.material.dispose();
        }
        geomMesh = new THREE.Mesh(g, mat);
        geomMesh.frustumCulled = false;
        geomMesh.renderOrder = -7;          // 在 DP2 深度挡板（−6）之前
        geomMesh.visible = geomOn;
        scene.add(geomMesh);
        geomTris = nf;
        dirty = true;
        return { vertices: nv, triangles: nf, normals: !!nrm, colors: !!col };
      });
  }

  function setGeomOn(v) { geomOn = !!v; dirty = true; }
  function setGeomShade(v) { geomShade = !!v; dirty = true; }

  /* ---------- 人物 ---------- */
  function loadPerson(url, opts) {
    const placement = (opts && opts.rotation) || [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
    const origin = (opts && opts.origin) || [0, 0, 0];
    const unitsPerMeter = (opts && opts.units_per_meter) || 1;
    const footY = opts ? opts.foot_y : null;
    return new Promise(function (resolve, reject) {
      new GLTFLoader().load(url, function (gltf) {
        const root = gltf.scene;
        root.traverse(function (o) {
          if (o.isMesh || o.isSkinnedMesh) {
            o.frustumCulled = false;
            if (o.material) {
              o.material.side = THREE.DoubleSide;
              if (o.material.map) { o.material.map.colorSpace = THREE.SRGBColorSpace; }
            }
          }
        });
        const box = new THREE.Box3().setFromObject(root);
        const lift = isFinite(footY) && footY !== null ? -footY : -box.min.y;
        const grp = new THREE.Group();
        const m4 = new THREE.Matrix4().set(
          placement[0][0], placement[0][1], placement[0][2], 0,
          placement[1][0], placement[1][1], placement[1][2], 0,
          placement[2][0], placement[2][1], placement[2][2], 0,
          0, 0, 0, 1
        );
        if (m4.determinant() < 0) {
          const e = m4.elements;
          e[0] = -e[0]; e[1] = -e[1]; e[2] = -e[2];
        }
        grp.quaternion.setFromRotationMatrix(m4);
        grp.position.fromArray(origin);
        personBase = new THREE.Vector3().fromArray(origin);
        grp.scale.setScalar(unitsPerMeter);
        root.position.y = lift;
        grp.add(root);
        if (person) { scene.remove(person); }
        scene.add(grp);
        person = grp;
        person.visible = showPerson;
        applyPlacement();
        applyView();
        clips = gltf.animations || [];
        duration = clips.length ? clips[0].duration : 0;
        current = 0;
        if (clips.length) {
          mixer = new THREE.AnimationMixer(root);
          action = mixer.clipAction(clips[0]);
          action.play();
          playing = true;
          time = 0;
        } else {
          mixer = null;
          action = null;
        }
        dirty = true;
        resolve({ clips: clips.map(function (c) { return c.name; }), duration: duration, lift: lift });
      }, undefined, function (err) { reject(err); });
    });
  }

  /* ---------- 对外 ---------- */
  function setCamera(c2w, cam) {
    baseCam = c2w;
    intr = {
      w: cam.width || 1600, h: cam.height || 1000,
      fx: cam.fl_x || 1200, fy: cam.fl_y || 1200,
      cx: cam.cx != null ? cam.cx : (cam.width || 1600) / 2,
      cy: cam.cy != null ? cam.cy : (cam.height || 1000) / 2
    };
    orbit.target.set(c2w[12], c2w[13], c2w[14]);
    orbit.dist = Math.max(0.5, cam.distance || 4);
    orbit.yaw = 0;
    orbit.pitch = 0.15;
    lockCam = true;
    syncSize();
    applyIntrinsic();
    dirty = true;
  }

  function setLock(v) { lockCam = !!v; dirty = true; }
  function setOcclusion(v) { occlusion = !!v; dirty = true; }
  function setPoints(v) {
    userPts = !!v;
    applyView();
  }

  /* ---------- 三种视图：机位 / 漫游 / 点云 ---------- */
  function applyView() {
    const frame = viewMode === "frame";
    if (frame) { lockCam = true; }
    // 机位视图里点云默认只当深度挡板；漫游与点云要真看见它
    showPts = frame ? userPts : true;
    if (splatMat) {
      splatMat.colorWrite = showPts;
      // 点云视图要看清结构：点画大一点；漫游略放大，机位视图保持 1.0 好跟照片对齐
      splatMat.uniforms.uScale.value = viewMode === "points"
        ? splatScale * 1.6
        : splatScale * (frame ? 1 : 1.3);
    }
    if (person) { person.visible = showPerson && viewMode !== "points"; }
    dirty = true;
  }

  function setView(name) {
    const next = name === "roam" || name === "points" ? name : "frame";
    if (next !== "frame" && viewMode === "frame") { seedRoamFromCamera(); }
    viewMode = next;
    lockCam = next === "frame";
    applyView();
    return viewMode;
  }
  function setShowPerson(v) { showPerson = !!v; if (person) { person.visible = showPerson; } }
  function resetView() {
    if (viewMode === "frame") {
      lockCam = true;
      orbit.yaw = 0;
      orbit.pitch = 0.15;
    } else {
      // 漫游里按 F：回到 composite 机位那个位置（仍留在漫游视图）
      seedRoamFromCamera();
    }
    dirty = true;
  }
  function play(i) {
    if (!mixer || !clips.length) { return; }
    const idx = Math.max(0, Math.min(clips.length - 1, i || 0));
    mixer.stopAllAction();
    action = mixer.clipAction(clips[idx]);
    action.reset().play();
    current = idx;
    playing = true;
    time = 0;
    duration = clips[idx].duration;
  }
  function setPlaying(v) { playing = !!v; }
  function setTime(t) {
    time = Math.max(0, Number(t) || 0);
    if (mixer) { mixer.setTime(time); }
  }

  function bindInput() {
    let drag = null;
    canvas.addEventListener("pointerdown", function (e) {
      if (lockCam) { return; }
      drag = { x: e.clientX, y: e.clientY };
      try { canvas.setPointerCapture(e.pointerId); } catch (err) {}
    });
    canvas.addEventListener("pointermove", function (e) {
      if (!drag) { return; }
      const dx = (e.clientX - drag.x) / 260;
      const dy = (e.clientY - drag.y) / 260;
      drag = { x: e.clientX, y: e.clientY };
      if (viewMode === "frame") {
        orbit.yaw -= dx;
        orbit.pitch = Math.max(-1.45, Math.min(1.45, orbit.pitch + dy));
      } else {
        // 拖动时「抓着场景转」：往右拖视角左转、往下拖视角上抬
        turnRoam(dx * 1.1, -dy * 1.1);
      }
    });
    canvas.addEventListener("pointerup", function (e) {
      drag = null;
      try { canvas.releasePointerCapture(e.pointerId); } catch (err) {}
    });
    canvas.addEventListener("wheel", function (e) {
      e.preventDefault();
      if (viewMode !== "frame") {
        // 漫游里滚轮调的是步速（m/s），不是距离
        roam.speed = Math.max(0.2, Math.min(20, roam.speed * (e.deltaY > 0 ? 0.9 : 1.1)));
        return;
      }
      orbit.dist = Math.max(0.4, Math.min(80, orbit.dist * (e.deltaY > 0 ? 1.1 : 0.9)));
      lockCam = false;
    }, { passive: false });
    canvas.addEventListener("dblclick", function () { lockCam = true; });

    window.addEventListener("keydown", function (e) {
      const tag = e.target && e.target.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") { return; }
      const k = String(e.key || "").toLowerCase();
      if (k === "shift") { keys.shift = true; return; }
      if (viewMode === "frame") { return; }
      if (k === "f") { resetView(); e.preventDefault(); return; }
      if ("wasdqe".indexOf(k) >= 0 || k.indexOf("arrow") === 0) {
        keys[k] = true;
        e.preventDefault();
      }
    });
    window.addEventListener("keyup", function (e) {
      const k = String(e.key || "").toLowerCase();
      if (k === "shift") { keys.shift = false; return; }
      keys[k] = false;
    });
    window.addEventListener("blur", function () {
      Object.keys(keys).forEach(function (k) { keys[k] = false; });
    });
  }

  function drawFrame() {
    renderer.autoClear = true;
    if (bgVisible) {
      renderer.render(bgScene, bgCam);
      renderer.autoClear = false;
    }
    const depthNow = depthActive();
    if (geomMesh) {
      // 几何代理默认只写深度（看不见的墙）；勾「几何上色」才把它的颜色画出来
      geomMesh.visible = geomOn && viewMode !== "points";
      geomMesh.material.colorWrite = geomShade;
      geomMesh.material.depthWrite = occlusion;
    }
    if (depthMesh) {
      depthMesh.visible = depthNow;
      if (depthNow) { depthMesh.matrixWorld.copy(camera.matrixWorld); }
    }
    if (splat && splatMat) {
      // 有 DP2 深度时点云不再兼职挡板（它只在「点云」勾选时露脸）
      splat.visible = !(depthNow && !showPts);
      // 遮挡开：点云写深度当挡板；遮挡关：点云不写深度，人物最后画上去自然盖住
      // 漫游里勾了「几何色」就让位：几何代理已经是连续的墙，点云再叠上去只是黑团
      splatMat.colorWrite = showPts && !(viewMode === "roam" && geomShade);
      splatMat.depthWrite = occlusion && !depthNow;
      splat.renderOrder = occlusion ? -5 : -8;
    }
    if (gs) {
      // 3DGS 走透明队列：visible/colorWrite 语义与旧点云一致；深度测试由几何与人物已写入的深度决定
      gs.mesh.visible = !(depthNow && !showPts);
      gs.mat.colorWrite = showPts && !(viewMode === "roam" && geomShade);
      if (gs.mesh.visible && gs.mat.colorWrite) {
        const e = camera.matrixWorld.elements;
        let moved = !gs.lastView;
        if (!moved) {
          for (let i = 0; i < 16; i++) { if (e[i] !== gs.lastView[i]) { moved = true; break; } }
        }
        if (moved) { gs.lastView = Array.from(e); sortGs(); }
        gs.mat.uniforms.uScreen.value.set(metrics.w, metrics.h);
        gs.mat.uniforms.uFocal.value.set(metrics.fx, metrics.fy);
      }
    }
    if (person) { person.visible = showPerson && viewMode !== "points"; }
    renderer.render(scene, camera);
    renderer.autoClear = true;
  }

  function render(ts) {
    raf = 0;
    const now = (ts || performance.now()) / 1000;
    const dt = prev ? Math.min(0.1, now - prev) : 0.016;
    prev = now;
    fps = fps ? fps * 0.9 + (1 / Math.max(dt, 1e-4)) * 0.1 : 1 / Math.max(dt, 1e-4);
    if (syncSize() || dirty) {
      applyIntrinsic();
      dirty = false;
    }
    if (playing && mixer) {
      mixer.update(dt);
      time = action ? action.time : time + dt;
    }
    if (viewMode !== "frame") { stepRoam(dt); }
    syncCamera();
    if (splatMat) { splatMat.uniforms.uFocal.value = metrics.fy; }
    drawFrame();
    const gl = renderer.getContext();
    window.__compDiag = {
      mode: "three",
      count: count, w: metrics.w, h: metrics.h, fps: Math.round(fps),
      person: !!person, lock: lockCam, occ: occlusion, pts: showPts, bg: bgVisible,
      play: playing, eye: eyeOf(), clips: clips.length, clip: current,
      t: Math.round(time * 100) / 100,
      tris: renderer.info.render.triangles, calls: renderer.info.render.calls,
      scale: splatScale, err: gl.getError(), depth: depthActive() ? 1 : 0, dverts: depthCount,
      geom: geomTris, geomOn: geomOn, geomShade: geomShade,
      gs: gs ? gs.count : 0, gsOn: gsOn, gsSortMs: gs ? Math.round(gs.sortMs * 10) / 10 : 0,
      gsSorts: gs ? gs.sorts : 0,
      view: viewMode, speed: Math.round(roam.speed * 100) / 100,
      pos: [roam.pos.x, roam.pos.y, roam.pos.z].map(function (v) { return Math.round(v * 100) / 100; })
    };
    raf = window.requestAnimationFrame(render);
  }

  function start() {
    if (raf) { return; }
    syncSize();
    applyIntrinsic();
    raf = window.requestAnimationFrame(render);
  }

  bindInput();
  syncSize();
  applyIntrinsic();

  return {
    // 调试用：ego_js / 控制台可以直接摸到 scene、相机和点云对象
    scene: scene,
    camera: camera,
    renderer: renderer,
    splatObj: function () { return splat; },
    matObj: function () { return splatMat; },
    loadSplat: loadSplat,
    loadPerson: loadPerson,
    setDepth: setDepth,
    setLateral: setLateral,
    personInfo: function () {
      const out = [];
      if (person) {
        person.traverse(function (o) {
          if (o.material) {
            const mats = Array.isArray(o.material) ? o.material : [o.material];
            mats.forEach(function (m, i) {
              out.push({
                mesh: o.name + (mats.length > 1 ? "#" + i : ""),
                type: m.type,
                map: !!m.map,
                img: m.map && m.map.image ? (m.map.image.width + "x" + m.map.image.height) : null,
                color: m.color ? m.color.getHexString() : null,
                vcol: !!(o.geometry && o.geometry.attributes && o.geometry.attributes.color)
              });
            });
          }
        });
      }
      return out;
    },
    setBackground: setBackground,
    loadDepth: loadDepth,
    setDepthOn: setDepthOn,
    loadGeom: loadGeom,
    setGeomOn: setGeomOn,
    setGeomShade: setGeomShade,
    geomInfo: function () { return geomMesh ? { triangles: geomTris, shade: geomShade } : null; },
    gsInfo: function () {
      return gs ? { count: gs.count, w: gs.w, h: gs.h, sortMs: gs.sortMs, sorts: gs.sorts }
                : { on: gsOn, count: 0 };
    },
    depthInfo: function () {
      return depthMeta ? { cols: depthCount, w: depthMeta.width, h: depthMeta.height, scale: depthMeta.scale } : null;
    },
    setCamera: setCamera,
    setLock: setLock,
    setOcclusion: setOcclusion,
    setPoints: setPoints,
    setView: setView,
    getView: function () { return viewMode; },
    setShowPerson: setShowPerson,
    setSplatScale: setSplatScale,
    resetView: resetView,
    play: play,
    setPlaying: setPlaying,
    setTime: setTime,
    start: start,
    state: function () {
      return { count: count, person: !!person, clips: clips.length, playing: playing, t: time };
    }
  };
}

window.createCompViewer = createCompViewer;
