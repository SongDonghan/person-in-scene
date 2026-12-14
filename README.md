# person-in-scene · 虚拟摄影棚

> 手机拍一个场景、手机拍一个人，然后把这个人放进这个场景里做动作 —— 光从哪来、影子落在哪里，都要像真的。
> 浏览器里直接看，能切机位、能换场景、能一键出片。
>
> **2026-12-12 起目标升级为「能漫游」**：走进场景、任意机位不穿帮是验收线，出片是副产品（判据见 ROADMAP §2.3）。

**名字**：`person-in-scene`（仓库与产品同名，中文显示名「虚拟摄影棚」）。
**一句话**：给一个场景和一个人，输出「这个人已经在这个场景里」的画面。
**不是什么**：不是任意换人 / 体型试衣 —— 古装按**真人穿着扫描**重建，**同一个人可以换多套衣服**（服装包热插拔），**同体型的另一个人也能穿同款**（蒙皮权重迁移，不做体型适配）；不支持任意体型试衣；也不是给场景换灯光的逆向渲染，不是把场景重建成实体网格再打光（见 ROADMAP §4 阶段 4b）。

原生 Windows 11、免 WSL，一张 8 GB 显卡（RTX 5060 Laptop）跑完全流程。仓库同时带**命令行流水线**和一个零依赖的**本地网页工作台**。

```
powershell -ExecutionPolicy Bypass -File scripts\start-gui.ps1     # 然后开 http://127.0.0.1:8501
```

![场景工作台](docs/images/gui-workbench-2026-12-03.png)

## 在做的事

场景和人物**分开采集、分开重建**，最后在同一块画布上合成。场景再拆成**几何**与**外观**两门资产，各有唯一权威（ROADMAP §1）：

| 层 | 内容 | 状态 |
|---|---|---|
| 资产 · 几何 | 多视一致深度 → TSDF → mesh：**遮挡、落地、碰撞、阴影的唯一来源** | 🚧 阶段 1，方案见 [docs/ROADMAP.md](docs/ROADMAP.md) §1 |
| 资产 · 外观 | 手机拍一圈 → COLMAP 位姿 → 3DGS（splatfacto）→ 任意机位的颜色，只着色不写深度 | ✅ 能拍、能训、能看（待重训成分区 LoD） |
| 资产 · 人物 | 手机拍一圈 → Anny 104 骨体型 + 手机绕头扫描的真人头 + 可动眼球 + 扫描手部 → GLB | ✅ 一条命令出全套（手部与眼球在阶段 4a） |
| 资产 · 服装与头发 | 真人穿好古装 → 多机位绕拍 → 分件（内衬/外袍/腰带/披帛）→ 绑 104 骨；外袍 XPBD、披帛 1D、内衬只蒙皮；发髻 + 发际 + 垂发 guide 曲线；配饰走 `sockets.json` 刚体挂点；服装打成可热插拔的 `outfits/*.json`（含同体型他人的权重迁移） | 🚧 阶段 4b，方案见 [docs/ROADMAP.md](docs/ROADMAP.md) §4 |
| 资产 · 动作 | 指令（走/停/转/打招呼）→ 运动匹配基线 → 神经残差策略；产物是权重，**不依赖预录 GLB** | 🚧 阶段 4c，方案见 [docs/ROADMAP.md](docs/ROADMAP.md) §4 |
| 双人同场 | **上限 2 人**，各自解算；**主角全解算、配角预烘焙顶点动画降级**，角色间只做胶囊互碰 | 🚧 阶段 4d，预算策略见 [docs/ROADMAP.md](docs/ROADMAP.md) §2.4 |
| 合成 | 几何 mesh 先写深度 → 3DGS 只着色 → 人物同一缓冲；机位 / 漫游 / 点云三视图已在 /lab/comp 跑通 | ◐ 阶段 2.5 / 2.6 已落地，还没被几何代理接管（ROADMAP §2.5 / §2.6） |
| 光照 | 人是我们自己的网格，**只给人打光去匹配场景**；主光与环境色从采集探针读 | 🚧 0 行代码（ROADMAP §2.2） |
| 预览 | /studio：默认漫游（WASD + 拖动）+ 选场景 + 选人物 + 拖时间轴 + 切机位 + 导出 mp4 | 🚧 设计在 [docs/ROADMAP.md](docs/ROADMAP.md) §5 |

为什么不是「把场景重建成实体网格再打光」：目标是**人去匹配场景**，场景不需要换灯。
（几何代理确实是个 mesh，但它只为「写深度 / 落地 / 碰撞」存在，不做路径追踪 —— 见 ROADMAP §8.1。）
人是有法线、有骨骼、材质简单的网格，光照可以直接算在人身上；场景只要提供「光从哪来」的估计和遮挡关系。
这条判断砍掉了整条「场景材质分解 / 逆向渲染 / 提面再路径追踪」的重投入路线，理由写在 ROADMAP §2.4 与 §8。

## 快速开始

### 0) 环境

Windows 11 + NVIDIA 显卡（本项目在 RTX 5060 Laptop 8 GB / sm_120 上开发），Python 3.10，
依赖全部装在仓库内的 .venv 里，不动系统环境。

```
git clone https://github.com/SongDonghan/person-in-scene.git
cd person-in-scene

# 一次性：Python 3.10 + torch cu128 + nerfstudio（走 uv）
powershell -ExecutionPolicy Bypass -File scripts\setup-env.ps1

# 自检：应当 8/8 通过（GPU / MSVC / nvcc / torch / tcnn / ns-train / COLMAP / ffmpeg）
cmd /c "scripts\run-env-python.bat scripts\check-env8.py"
```

编译类扩展（nerfacc / gsplat / tiny-cuda-nn）需要 VS2022 MSVC + CUDA 12.8，步骤与踩坑见
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) §3。**编译没搞定也能用**：保底路线 mininerf 只需要 torch。

### 1) 打开工作台

```
powershell -ExecutionPolicy Bypass -File scripts\start-gui.ps1
```

浏览器打开 **http://127.0.0.1:8501**，四个入口：

| 路由 | 是什么 |
|---|---|
| / | 开始页：人物 / 场景 / 采集 三个入口，底部是数据集、GPU、服务状态 |
| /ws | 场景工作台：新建（选数据集 / 模型 / 迭代）、运行、漫游、评测 |
| /char | 人物工作台：动作、骨架、重定向、评测、新建（选数据集一键出整套 GLB） |
| /cap | 采集页：新建 / 运行 / 素材三个页签，人物 8 步、场景 6 步，每步一个真脚本 |
| /splat | 高斯查看器：run= 看训练产出的 scene，head= 看只有网格的头部 |

服务是单文件 scripts/ns-gui.py（Python 标准库），前端在 scripts/gui/。端口被占用时加 --port 8502。
改前端之前先读 [docs/GUI.md](docs/GUI.md)（令牌、布局、交互层与自检清单）。

### 2) 建一个数字人

输入是 **data/ns/名字/**：images/ + transforms.json（手机围着人拍 30–120 张，scripts/process-photos.ps1 会生成位姿）。然后一条命令：

```
.venv\Scripts\python.exe scripts\person-build.py --name zhangsan
.venv\Scripts\python.exe scripts\person-build.py --name zhangsan --clips walk,idle_fight
```

七步流水线：抠像 → 17 个 COCO 关节 → 多视角三角化 → 体型拟合（Anny phenotype）→ 骨架与蒙皮 →
头部照片/扫描头贴附 → Blender 导出 GLB。**每步先看产物、在就跳过**，中途挂掉重跑只补缺的。

产物落在 data/anny/名字/：动作.glb（标准体型）、动作_fit.glb（按本人骨段长）、动作_fit_tex.glb（叠上真人头）。

古装（阶段 4b，未开工）：现在是裸模，衣服只有肤色贴图、**没有几何**。做法是真人穿好古装再绕拍一遍 → 重建衣服外表面 → 分件绑回 104 骨；体型仍用裸装那次拟合，不拿古装帧去拟合（否则解出来是衣服的形状）。

手部（阶段 4a，未开工）：现在的手是 Anny 通用手，指节与指甲是近景破绽，做法是 0.3–0.5 m 近距扫两只手 → 腕部 Poisson 缝合进身体 → 指骨只蒙皮不解算。
配饰与换装（阶段 4b）：冠/簪/玉佩/耳坠/腰佩都是刚体，绑骨骼 socket（`sockets.json`，与头发发根共用一套）；服装是独立资产包，换装 = 卸旧包 + 装新包 + 重建碰撞体，不重建人物；同体型他人穿同款走蒙皮权重迁移。
动作（阶段 4c，方向已定）：不再只播预录 GLB，改成「指令 → 运动匹配 → 神经残差」，先做无训练基线。详见 [docs/ROADMAP.md](docs/ROADMAP.md) §4。

### 3) 重建一个场景

```
# 照片 → 位姿（COLMAP）
powershell -ExecutionPolicy Bypass -File scripts\process-photos.ps1 -Images <照片目录> -Out data\room

# 训练（splatfacto，30 张 640x480 约 17 分钟）
.venv\Scripts\python.exe scripts\ns-run.py --model splatfacto --data data\room --iters 30000 --all-frames

# 沿训练轨迹出片（每帧都落在训练视角上，最干净）
.venv\Scripts\python.exe scripts\ns-video.py --load-config outputs\<run>\config.yml --mode path --out renders\room.mp4
```

不想拍照片、也不想装编译环境，先用合成场景验证管线：

```
.venv\Scripts\python.exe scripts\make-synthetic-scene.py --out data\synthetic --frames 24
$env:PYTHONPATH = "src"    # mininerf 在 src/ 下
.venv\Scripts\python.exe -m mininerf.train --data data\synthetic --out outputs\demo --iters 20000 --bf16
.venv\Scripts\python.exe -m mininerf.render --ckpt outputs\demo\checkpoint.pt --data data\synthetic --out renders\demo_orbit.mp4
```

### 4) 合成（走到「单机位 + 三视图」这一站）

现在能看的部分做在 `/lab/comp` 的「查看」页：一排胶囊切**机位 / 漫游 / 点云**，共用同一个 viewer（切视图不丢动作与站位）。机位视图锁 composite 内参、照片当底图；漫游是自由相机（拖动 + W/A/S/D + Q/E + F 回位）。

合成要做的事一句话讲完：读一个 **composite.json**（场景几何 + 外观分区 + 人物 + 尺度 + 地平面 + 机位 + 光照参数），几何 mesh 先写深度、3DGS 只着色、人物走同一缓冲，出片。
2026-12-15 起，「新建」页是**合成向导**：选一个重建好的**场景**（`data/ns`）和**人物**（`data/anny`）→（可选机位参数）→ 开始合成 → 「运行」页给五步进度与参数值 → 跑完自动进「查看」页。入口见 [docs/GUI.md](docs/GUI.md) §47。
采集标准、六步管线、三档光照、漫游六条判据都在 [docs/ROADMAP.md](docs/ROADMAP.md) §2 与 §3.1。

### 5) 公开数据集（可选）

20 个场景已转成 nerfstudio 格式（Blender 8 / Mip-NeRF 360 8 / nerfstudio 3 / Tanks and Temples 1），控制台下拉框直接选。数据不入库，重下两条命令：

```
.venv\Scripts\python.exe scripts\fetch-hf.py --repo nvs-bench/mipnerf360 --dest data\ext\mipnerf360
.venv\Scripts\python.exe scripts\colmap-to-ns.py --src data\ext\mipnerf360\bonsai ^
    --model data\ext\mipnerf360\bonsai\sparse\0 --out data\ns\360_bonsai
```

## 实测数字

同一张 8 GB 卡，全部可复现（脚本与协议见文档）：

### 场景

| 项目 | 协议 | 耗时 | 质量 |
|---|---|---|---|
| splatfacto 30k | 训练视角 30 个 | 17.3 min | PSNR **28.70** / SSIM 0.917 / LPIPS 0.082 |
| splatfacto 30k | 跨视角网格 120 个 | 同一模型 | PSNR 17.36 / SSIM 0.409 |
| splatfacto 30k | 中间未观测视角 90 个 | 同一模型 | PSNR 13.62 / SSIM 0.241 |
| Brush 30k | 留出 4/30 视角 | 13 min | PSNR 15.13 / SSIM 0.323 |
| 几何（合成真值） | 120 视角 | — | 深度 abs_rel **0.5005**；点云精度中位 1.719 m / 完整度中位 0.106 m |
| mininerf 20k | 训练光线滑动平均 | 42 min | PSNR 约 19–20 |

### 人物

| 项目 | 协议 | 数值 |
|---|---|---|
| 剪影 | 120 帧逐帧轮廓 IoU | 干净帧 **0.8110**、全帧 0.7810、最好 0.8679 / 最差 0.6964 |
| 人脸 | ArcFace 余弦（同一人判据 0.363） | **0.4906** |
| 体型 | 相对 RMS | 5.2% |
| 扫描头 | 30,303 顶点 / 60,590 面 | head-fit scale 0.0655、ICP 中位 9.8 mm |

**先说协议再说数字**：28.70 是全参与训练的视角，15.13 是留出视角，两者不是一把尺子。
评测页把这一条写在每行明细里。

![评测区：总览三格 + 逐帧剪影 IoU + 围度](docs/images/gui-eval-2026-12-02.png)

## 设计取舍

- **人不用 3DGS 抽壳**：高斯是渲染表示，抽不出关节与拓扑。实测把 splat 直接绑骨，手臂从 1,394 涨到 47,294 个高斯仍然断层。所以走参数化人体（Anny 104 骨 + 自带蒙皮）。
- **场景用 splatfacto，nerfacto 已弃用**：同一数据集 7k 迭代，splatfacto 2.5 分钟到 PSNR 21.46，nerfacto 34 分钟只有 17.39。
- **重打光只作用在人身上**：人是网格，有法线、有骨骼、材质单一，光照能直接算；场景只负责提供「主光方向 + 上下半球色温 + 遮挡」。
  因此**不做**场景材质分解、不做实体化提面、不做路径追踪 —— 那是在解一个我们不问的问题（见 ROADMAP §8）。
- **遮挡靠共享深度缓冲，不靠离线抠图**：浏览器里人物和场景写同一份深度，遮挡天然正确；离线按深度贴回去必穿帮（深度 abs_rel 0.50 摆在那）。
- **深度只能有一个权威来源**：几何 mesh 写 z-prepass，3DGS 只着色（depthTest 开、depthWrite 关），人物走同一缓冲。让 3DGS 写深度会在半透明边缘留毛刺；让每帧 DP2 现算深度，走进角落就没有权威（ROADMAP §2.4 第 1 条）。
- **古装走真人穿着扫描，不找商用模型改造**：版型、褶皱、刺绣细节都是「本人这套衣服」的一部分，换版型等于换造型；扫描还能顺带取到材质观测。解算按件分工：外袍 XPBD（2–4 万顶点、8 子步约 3–6 ms）、披帛 1D 曲线（<0.3 ms）、内衬只蒙皮不解算 —— 2–4 万顶点布料叠上 3DGS 着色，60 fps 没有余量再解算第三层。碰撞体用身体胶囊 + 地面 + **几何代理 SDF**（拖地裙摆靠它才不穿地）。
- **换装靠资产包，不靠重建**：同一个人的骨架、体型、挂点、动作都不变，变的只是 `outfits/<名>.json` 里的分件 mesh、布料参数、材质与**自己的碰撞体声明**（外袍宽度不同，碰撞体必须随包走）。换装 = 卸旧包 + 装新包 + 重建 SDF 近区，换 3 套 ≤ 2 s。**同体型他人穿同款**另走一次蒙皮权重迁移（按 Anny 骨骼比例重映射），不做体型适配 —— 超出同体型不保证。
- **多人靠分级，不靠加算力**：布料耗时随顶点线性涨，2 人全解算就是 6–12 ms，直接吃光 16.6 ms。所以镜头里的主角全解算，配角回放预烘焙顶点动画（≈0.2 ms）+ 风噪；切主角时把当前姿态写成配角的烘焙起点，避免布料瞬间归零。
- **动作不依赖预录 GLB**：先把运动匹配做成可用基线（检索，无训练，约 1 ms/帧），再在它上面叠神经残差策略修脚滑与上半身交互；失败就只发基线，仍然满足「不给 GLB 也能走停转」。
- **尺度必须显式定死**：Anny 是米制，3DGS 是 COLMAP 任意尺度。用相机高度反推，写进 composite.json。
- **零依赖优先**：工作台用标准库 http.server，保底路线用纯 PyTorch。演示当天编译链坏了也能出片。

## 目录

| 路径 | 内容 |
|---|---|
| scripts/ | 环境、CUDA 扩展编译、合成数据、COLMAP 预处理、训练启动器、人物流水线、采集与评测 |
| scripts/gui/ | 工作台前端（index.html / char.html / cap.html / splat.html / style.css / app.js …） |
| src/mininerf/ | 自研纯 PyTorch NeRF（dataset / model / train / render） |
| data/ | 数据集、人物产物（不入库） |
| docs/ | 全部开发文档，见下 |
| tools/ | 本地二进制：COLMAP、Brush、CUDA 12.8、VS2022（不入库） |
| results/ | 评测结果与代表视角图 |

## 文档

| 文档 | 读它做什么 |
|---|---|
| [docs/ROADMAP.md](docs/ROADMAP.md) | **唯一的路线图**：四层资产架构、采集标准、漫游验收判据（十八条）、合成管线、光照三档、服装与头发 / 手部 / 配饰 / 换装 / 多人 / 动作控制器、排期、明确不做 |
| [docs/ROADMAP-LOCAL.md](docs/ROADMAP-LOCAL.md) | **本机方案**：只有一台 8 GB 笔记本时能推进到哪一步、哪些判据必须等采集、什么时候该借资源 |
| [docs/RESOURCE-PROPOSAL.md](docs/RESOURCE-PROPOSAL.md) | **算力与基础设施申请技术方案**：逐阶段步骤与技术成熟度、原理、资源需求推导、评估标准、8 周并行排期、风险 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 原理、本机实测配置、Windows 安装实录、数据规范、命令手册、**14 条 Windows 坑** |
| [docs/GUI.md](docs/GUI.md) | 工作台 UI 规范：令牌、布局、交互层、控件与文案规则、自检清单 |
| [docs/TECH-MAP.md](docs/TECH-MAP.md) | **技术 → 功能对照**：每项技术做成了什么功能、用哪个脚本、当前是在用还是已被证否 |
| [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md) | **自研与开源的边界**：模块归属、第三方组件与许可、数据来源、贡献表述 |
| [docs/RESEARCH.md](docs/RESEARCH.md) | 技术选型与排除理由、统一评测协议、实验 E1–E7 |
| [docs/INNOVATION.md](docs/INNOVATION.md) | 两个创新点的定义、协议、判据与实测回填 |
| [docs/PRESENTATION.md](docs/PRESENTATION.md) | 展示层方案：实时漫游、训练生长时间轴、频域对照 |
| [docs/LAB.md](docs/LAB.md) | 探索台：四条目标轴、可证伪问题、实验矩阵 |

## 已知限制

1. **8 GB 显存是硬边界**：nerfacto 4096 rays 就吃掉 2.17 GB，整图评测跑不完；训练前先关浏览器（桌面程序空闲能占 6.6 GB）。
2. **tiny-cuda-nn 以 --no-networks 构建**：哈希编码可用，CUTLASS 融合 MLP 不可用。scripts/ns-run.py 会给 nerfacto 系列自动补 pipeline.model.implementation torch。
3. **3DGS 的 eval PSNR 会低得吓人**：本机 30k 模型训练视角 30.97、留出视角只有 13.33，原因是中间视角插不准。判断好坏看训练视角渲染 + 环绕视频，或直接用 --mode path 出片。
4. **脸已换成扫描头，但头是薄壳**：手机没拍后脑下半截，45°/侧视能看穿；头发是扫描糊块、没有发丝，也没有表情骨。**2026-12-14 已拍板换 FLAME 参数化头（4a 首项，+2 天，总排期 39 天），未开工**；发丝重建论文的引入顺位见 [ROADMAP §4](docs/ROADMAP.md)。
5. **剪影 0.8110**：这一项从「必须补齐到 0.85」降级成参考值 —— 合成预览看的是「像不像」，不是轮廓测量；真要拿它做数字分身测量，再回来投两天。
6. **合成只走通到「单机位 + 三视图」**：/lab/comp 的机位 / 漫游 / 点云已经能看（阶段 2.5 / 2.6），但几何代理、分区 3DGS、光照与 /studio 都还没开工，见 ROADMAP §1 与 §7。
7. **古装还没有几何**：现在是裸模 + 肤色贴图，没有衣服网格、没有袖口布料、没有披帛。阶段 4b 用真人穿着扫描补，布料解算分工与判据见 ROADMAP §4 / §2.3；在此之前任何「穿古装」的画面都只是换贴图。
8. **手、配饰、换装、多人、动作控制器都未开工**：手是 Anny 通用手（4a 补扫描）；配饰只有 socket 机制、没有资产；服装还不能换；求解按单角色设计；动作全部来自 Mixamo GLB（4c 换控制器）。这五项都已写进 ROADMAP §4 与 §7，按 4a → 4b → 4c → 4d 顺序推进。
9. **Depth Pro 2 的身份变了**：当 nerfstudio 训练先验不达标（整场拟尺度后 abs_rel 0.2485（S）/ 0.2763（B），判据 0.15 不通过），但锚定 COLMAP 尺度后当几何深度输入是 **0.0447**。现在它离线喂几何重建，不再做运行时深度（ROADMAP §2.6）；评测页「深度先验」页签可直接看数。

10. **角色资产包会到 150–300 MB**：发丝卡片 + 服装分件 + 眼球贴图，已确认可接受；靠 Draco mesh 压缩 + KTX2 贴图 + 分区流式加载，首进压在 3 s 内。

## 许可

本项目基于 [MIT License](LICENSE) 开源。第三方模型与二进制（Brush、COLMAP、Anny、TripoSR 等）各自遵循其原始许可，归属与边界见 [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md)。

其中 **Depth Pro 2 的模型权重**采用 Apple Machine Learning Research Model License，**仅限非商业科研用途**；
本项目为纯科研项目，不使用它做产品化路径。
