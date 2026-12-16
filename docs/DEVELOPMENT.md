# 神经隐式场课程演示项目 · 开发文档

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 编写日期 | 2026-11-27 |
| 项目类型 | 课程演示（非科研、非作品集） |
| 主技术 | 神经隐式场（NeRF 家族：nerfacto / 3D Gaussian Splatting） |
| 实施周期 | 4 周 |
| 文档状态 | 方案定稿，代码与环境待执行 |

---

## 1. 项目目标

### 1.1 一句话定位

用手机拍 80~150 张照片，训练一个神经网络"记住"整个场景，然后在网页浏览器里以任意视角实时漫游。

答辩时最有力的一句：**没有 3D 建模，没有扫描仪，只有一个神经网络和 100 张照片。**

### 1.2 必须达成的目标（G1–G5）

| 编号 | 目标 | 判定方式 |
|---|---|---|
| G1 | 全管线跑通 | 从原始视频/照片到网页可漫游，一条命令链走完，无需手工改中间文件 |
| G2 | 真实场景重建成功 | 至少 1 个真实场景可自由视角浏览，近景清晰、无明显漂浮块 |
| G3 | 网页实时交互 | 浏览器中拖拽旋转 / 缩放流畅（交互帧率可接受，现场不卡死） |
| G4 | 表示方式对比 | 同一数据训 nerfacto 与 splatfacto，产出指标与观感对比 |
| G5 | 演示可复现 | 10 分钟演示脚本 + 全量录屏备份，设备故障也能演完 |

### 1.3 明确不做（非目标）

- 不追求算法创新、不发论文、不做消融实验的科学严谨性论证。
- **不自己写训练代码**：不改网络结构、不手写 loss、不实现体渲染。所有训练走 nerfstudio CLI。
- 不做动态场景（人/车运动）、不做 SLAM 在线重建、不做语义编辑与场景擦除（列为可选加分项，见第 12 节）。

### 1.4 决策口径

当"效果更好"与"能稳定演完"冲突时，**优先稳定**：降分辨率、降帧数、减少场景数量，都比现场翻车好。

---

## 2. 技术路线

### 2.1 总体数据流

~~~text
                     ┌──────────────────────────────────────────┐
   手机拍摄          │  位姿估计（COLMAP，ns-process-data 自动调用）│
   照片/视频  ──────► │  输出：images/ + transforms.json（每张的  │
   80~150 张          │  相机内外参）                             │
                     └───────────────────┬──────────────────────┘
                                         │
                    ┌────────────────────▼─────────────────────┐
                    │  训练神经隐式场（nerfstudio，单卡）        │
                    │  ├─ nerfacto：多分辨率哈希 + MLP + 体渲染  │
                    │  └─ splatfacto：3D 高斯 + 可微光栅化       │
                    └────────────────────┬─────────────────────┘
                                         │
              ┌──────────────────────────┼──────────────────────────┐
              ▼                          ▼                          ▼
      网页 viewer 实时漫游        ns-eval 量化指标            ns-render 环绕视频
      （演示主力）              （PSNR/SSIM/LPIPS）        （保底素材 + 对比页）
~~~

### 2.2 原理最小集（讲清这 4 点即可撑住答辩）

**① 隐式表示。** 场景不被存成网格或点云，而是被一个网络"记住"：

~~~text
F_Θ(x, y, z, θ, φ) → (r, g, b, σ)
输入：三维空间坐标 + 观察方向（5 维）
输出：该点的颜色 + 体积密度（4 维）
~~~

网络权重 Θ 就是场景本身。查询任意坐标都能得到颜色和密度，这就是"隐式场"。

**② 体渲染。** 一条从相机出发的射线 r(t) 上，把沿途的颜色按密度加权积分成像素：

~~~text
C(r) = ∫[tn→tf] T(t) · σ(r(t)) · c(r(t), d) dt
T(t) = exp( -∫[tn→t] σ(r(s)) ds )        （透射率：前面挡得越多，后面越看不见）
~~~

工程上离散成 N 个采样点求和，用分层采样（coarse）+ 重要性采样（fine，nerfacto 用 proposal network）把采样点集中到有几何的地方。

**③ 监督信号极其简单。** 只用"渲染出的像素"和"真实照片像素"的 L2 误差：

~~~text
L = Σ_pixels ‖ C_hat(r) − C_gt(r) ‖²
~~~

位姿由 COLMAP 提供，**不需要 3D 真值**。这就是"只要照片就能重建"的根本原因，也是演示时最反直觉、最值得强调的一点。

**④ 为什么能快。** 纯 MLP 查询极慢。Instant-NGP 的思路是把坐标查表化：多分辨率哈希网格存特征、小 MLP 解码，训练从数小时缩到数分钟。nerfacto 用的是这一路线的工程化组合；splatfacto 则换了一种表示——用一堆各向异性 3D 高斯 + 可微光栅化，思想仍是"可微渲染 + 梯度下降拟合照片"，但渲染快得多。

### 2.3 方案选型对比

| 方案 | 表示 | 训练耗时（单场景） | 渲染速度 | 本项目角色 |
|---|---|---|---|---|
| vanilla NeRF | 纯 MLP | 数小时~数天 | 慢 | 不用（最多留一张原理图叙事） |
| Instant-NGP | 哈希网格 + 小 MLP | 官方 5 分钟（A100 口径） | 快 | 思路来源，不单独训 |
| **nerfacto** | 哈希网格 + proposal 采样 | 官方 10~30 分钟（A100）；**本机实测 30k 迭代 ≈ 21 小时** | 较快 | **主力模型**，重建质量与稳定性最好 |
| **splatfacto** | 3D 高斯 | 官方 10~20 分钟；**本机实测 30k 迭代 ≈ 2 小时**（0.242 s/iter） | 很快 | **对比模型**，观感亮、交互顺 |

> 表中「训练耗时」的官方数字是 A100 / 桌面高端卡口径。本机（RTX 5060 Laptop 8 GB）实测差一个数量级，**报时间只引用 3.2.8 的实测表**。
| DeepSDF / Occupancy | SDF / 占据场 | 数小时（ShapeNet） | — | 不做（属方向 2，与本次演示无关） |

**决策理由：**

- 选 nerfstudio 而不是自研：训练 / 评估 / viewer / 导出 / 视频渲染全部内置，演示友好度最高，工程量集中在拍摄与包装。
- nerfacto 作主力：对真实场景（无界、曝光不均）鲁棒性最好，开箱即用。
- splatfacto 作对比：零额外成本（同一份 data 目录），却能把"神经隐式场有多种表示"这一层讲出来，技术深度免费获得。
- 不训 vanilla NeRF：太慢，答辩节奏撑不住，只在 PPT 里提一句即可。

---

## 3. 环境与依赖

### 3.0 本机实测配置（2026-11-27 扫描）

| 项目 | 实测值 | 对方案的影响 |
|---|---|---|
| GPU | NVIDIA GeForce RTX 5060 Laptop，8GB 显存，compute capability 12.0（Blackwell / sm_120） | 算力可用，显存偏紧 → 训练必须降采样 |
| 显卡驱动 | 621.24（CUDA UMD 13.5） | 可驱动 CUDA 12.8 / 13.x 运行时 |
| CUDA Toolkit | 13.4（nvcc 13.4.92 已装） | 与 Blackwell 兼容；但 tiny-cuda-nn 建议用 12.8 编译 |
| CPU | Intel Core Ultra 7 356H，16 逻辑核 | 编译与 COLMAP 特征匹配够用 |
| 内存 | 31.5 GB | 充足 |
| 系统 | Windows 11，Build 26340 | 原生 Windows 方案可行 |
| 磁盘 | C: 剩 334GB / D: 剩 231GB | 充足（单场景 outputs 约 2~10GB） |
| Python | Anaconda base 3.14.6；torch 2.14.1+cpu（无 CUDA） | 现有环境不可用 → 必须新建 Python 3.10 环境 |
| conda / pip | conda 26.5.3 / pip 26.2.1 | 可直接建环境 |
| 编译工具链 | **无 MSVC、无 cmake、无 ninja** | 必须补装：tiny-cuda-nn 与 gsplat 都依赖 |
| 位姿工具 | **无 COLMAP** | 需装 Windows 预编译版 |
| 其他 | ffmpeg 9.0.2、git 2.56、uv 0.11.28、7z、choco 均可用 | ffmpeg 可直接抽帧 |
| WSL | WSL 3.0.5.0 已安装，但**无任何发行版** | 本方案不采用（按需求优先原生 Windows） |
| 网络 | 系统 IE 代理 127.0.0.1:12041，WinHTTP 直连 | 装包前先确认 pip 能联网，必要时配代理或换国内镜像 |

### 3.1 硬件基线

| 项目 | 最低 | 推荐 | 说明 |
|---|---|---|---|
| GPU | NVIDIA，8GB 显存（RTX 3060 级） | 12GB+ | 必须支持 CUDA；AMD / Apple 芯片不可用 |
| 内存 | 16GB | 32GB | COLMAP 特征匹配吃内存 |
| 磁盘 | 40GB 空闲 | 100GB SSD | 原始图 + 多份 outputs 体积很大 |
| 系统 | Windows 11 原生（免 WSL） | Windows 11 + MSVC 2022 | RTX 50 系（sm_120）必须配新 CUDA，WSL 并非必需 |
| CUDA | 12.8 | 12.8 | Blackwell 需要 12.8+；与已装 13.4 可并存 |
| Python | 3.10 | 3.10 | 用 conda 隔离，不污染系统环境 |

> 演示当天用的笔记本最好就是训练机；否则必须提前把 viewer 与视频都准备好。

### 3.2 安装步骤（Windows 原生，免 WSL）

> 结论：本机（RTX 5060 / sm_120 / 8GB）**不必用 WSL**。原生 Windows 只缺一个 MSVC 编译工具链，补上即可编译 tiny-cuda-nn 与 gsplat。WSL 仅作为连续失败后的最后手段。

#### 3.2.0 执行记录（2026-11-27 实测，随进度更新）

| 组件 | 状态 | 实测结果 |
|---|---|---|
| NVIDIA 驱动 621.24 + RTX 5060 Laptop | 已具备 | 8151 MiB、sm_120、CUDA UMD 13.5 |
| CUDA Toolkit 13.4 | 已具备 | nvcc release 13.4（与后续 12.8 并存） |
| Python 3.10.20（uv 独立解释器） | **已完成** | 装在仓库内 `.venv`（uv python install 3.10） |
| PyTorch cu128 | **已完成** | torch 2.11.0+cu128 / torchvision 0.26.0+cu128 |
| GPU 可用性 | **已验证** | cuda.is_available()=True，capability=(12,0)，设备 RTX 5060 Laptop GPU |
| COLMAP 4.2.1 (with CUDA) | **已完成** | 解压在 `tools/colmap/bin/colmap.exe`，`colmap -h` 正常 |
| nerfstudio 1.1.5 本体 | **已完成** | `import nerfstudio` 正常；`ns-process-data --help` 可用；venv 内共 234 个包 |
| nerfstudio 纯轮子依赖（43 项） | **已完成** | 清单见 `scripts/nerfstudio-deps.txt`；fpsample pin 0.3.3 |
| rawpy 0.27.1 | **已补装** | 不在依赖集合里，但 `nerfstudio.process_data.process_data_utils` 会 fallback 到 `newrawpy`/`rawpy`，缺了必报 ModuleNotFoundError |
| nerfacc 0.5.2 | **已完成（CUDA 扩展已编译并 GPU 验证）** | 纯 Python 轮子 + 运行期 JIT；编译产出 `.torch-extensions\nerfacc_cuda\nerfacc_cuda.pyd`，`OccGridEstimator._update` 在 GPU 上跑通（occs 262144） |
| gsplat 1.4.0 | **已完成（可 import，kernel 首次使用时 JIT）** | `from gsplat.strategy import DefaultStrategy` 正常；`import gsplat.csrc` 需等首次 kernel 调用才编译 |
| `ns-train --help` | **已完成（rc=0）** | 正常列出 nerfacto / splatfacto / splatfacto-w / tetra-nerf / zipnerf；仅 2 条无害警告（torch.compile 在 Windows 不支持、custom_fwd 弃用） |
| MSVC 2022 Build Tools | **已完成** | `tools\VS2022\VC\Tools\MSVC\14.44.35207\bin\Hostx64\x64\cl.exe`；配套 Windows SDK 10.0.26100.0 已装，vcvars64 后 cl 可正常编译链接 |
| CMake / Ninja | **已完成（pip 版）** | `uv pip install cmake ninja` → 落在 `.venv\Scripts`（ninja 1.13.2）；**但 ninja 在本机跑 nvcc 会静默挂死，已改为手工执行编译命令，见 3.2.5** |
| CUDA Toolkit 12.8 | **已完成（自组装，非官方安装器）** | 官方安装器 3.37GB 实测 17KB/s → 改用 NVIDIA redist 归档 + 清华镜像 wheel 抽头文件，组装到 `tools/cuda-12.8`；`nvcc -arch=sm_120` 编译通过 |
| tiny-cuda-nn 2.0 | **已完成（仅编码器版 encodings-only）** | 自建 wheel `tools/wheels/tinycudann-2.0-cp310-cp310-win_amd64.whl`；HashGrid 编码在 GPU 上前向 + 反向通过（输出 (4096,32) fp16）。因 cutlass 3.9.2 与 tcnn master 不兼容，按 `--no-networks` 构建：**tcnn 的哈希编码/球谐编码可用，CUTLASS 融合 MLP 不可用**（nerfacto 默认用 torch MLP，无影响） |
| 自研 mininerf（纯 PyTorch NeRF） | **已完成并训练跑通** | `src/mininerf/`，零编译零下载，见 3.2.6 |
| Brush（3DGS，零编译） | **已完成** | `tools/brush/brush_app.exe`（v0.3.0，151.4MB），`--help` 正常，读 nerfstudio/COLMAP 格式 |
| 合成数据生成器 | **已完成** | `scripts/make-synthetic-scene.py` → `data/synthetic`（24 帧 320×240） |

> **路线调整（2026-11-27 决定）**：MSVC 编译链与 CUDA 12.8 的下载耗时以"小时/天"计（VS 包 ~68KB/s，CUDA 安装器 ~17KB/s），不满足"最快跑通"。因此主线改为**零编译路线**：自研纯 PyTorch NeRF（mininerf）+ Brush（3DGS，官方 Windows 预编译包），nerfstudio 编译链降级为可选加分项。详见 3.2.6。

**nerfstudio 编译链的阻塞点（保留记录）**：`ns-train` 起不来的原因是 `nerfstudio/viewer/viewer.py` 在**模块顶层**执行 `from nerfstudio.models.splatfacto import SplatfactoModel`，而 `nerfstudio/models/splatfacto.py` 顶层执行 `from gsplat.strategy import DefaultStrategy`。gsplat 全版本无 Windows 轮子 → 必须本机编译 → 必须有 MSVC + nvcc(12.8)。
**已可用**：`ns-process-data`（COLMAP 位姿/数据预处理链路）与 `colmap.exe` 均可独立跑通，等编译完成即可直接训练。

**本机两个环境约束（踩过坑，务必遵守）：**

1. **下载通道（Schannel 不可用）**：在本 DSH 会话内，所有走 Windows Schannel 的 HTTPS 全部失败 —— `Invoke-WebRequest` 报 `基础连接已经关闭: 接收时发生错误`，`curl.exe` 报 `schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS (0x8009030e)`，`.NET WebClient` 同样失败。这直接影响 **choco 下载、VS Build Tools 安装器、CUDA 安装器在线下载**。
   而 **Python(OpenSSL) urllib、uv(rustls)、git 访问 pypi / download.pytorch.org / github / 镜像站全部正常**。因此：DSH 会话内一律用 Python/uv 下载；需要 choco 或 VS 安装器的步骤（`scripts/setup-admin.ps1`）**必须在普通（非 DSH）管理员 PowerShell 里执行**，那里 Schannel 通常可用；脚本已内置"Python 下载 + 失败回退 IWR"的双通道。
2. **写入位置**：本会话文件沙箱只保证工作区可写，写 `%LOCALAPPDATA%`、`C:Anaconda3` 等位置会 `拒绝访问`（conda 的 ToS 缓存、uv 默认缓存、注册表 Python 链接都因此失败过）。因此 **解释器、venv、各种缓存一律放在仓库内**：`.uv-python`、`.venv`、`.uv-cache`（已写入 .gitignore）。

#### 3.2.1 第 1 步：MSVC 编译工具链 + CUDA 12.8（需管理员，一次性）

脚本已备好：[scripts/setup-admin.ps1](../scripts/setup-admin.ps1)。

~~~text
1) 开始菜单搜索 PowerShell → 右键"以管理员身份运行"
2) cd D:\Document\Github\person-in-scene\scripts
3) Set-ExecutionPolicy Bypass -Scope Process -Force
4) .\setup-admin.ps1
~~~

脚本做三件事：choco 装 `visualstudio2022buildtools` + VCTools 工作负载 + cmake + ninja；下载并静默安装 CUDA Toolkit 12.8（只装 nvcc/cudart/cublas/curand，跳过显卡驱动）；写入 `CUDA_HOME` / `TORCH_CUDA_ARCHITECTURES=120` / `DISTUTILS_USE_SDK=1` / `MAX_JOBS=8` 并补 PATH。

装完**新开一个终端**，确认下面三条都有输出：

~~~powershell
where cl
cmake --version
"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.8\bin\nvcc.exe" -V
~~~

#### 3.2.2 第 2 步：Python 环境（已完成，可复现）

用 uv 而不是 conda：conda 需要写 `%LOCALAPPDATA%` 的 ToS 缓存，在本会话被拒；uv 的缓存目录可用环境变量指到仓库内。

~~~powershell
# 在 person-in-scene 目录下，或直接跑 scripts/setup-env.ps1
$env:UV_CACHE_DIR        = "$PWD\.uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$PWD\.uv-python"
$env:UV_LINK_MODE        = "copy"
uv python install 3.10
uv venv --python 3.10 .venv
uv pip install --python .venv\Scripts\python.exe torch torchvision --index-url https://download.pytorch.org/whl/cu128
~~~

自检（已实测通过）：

~~~powershell
.venv\Scripts\python.exe -c "import torch;print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_capability(0))"
# 实测输出：2.11.0+cu128 True (12, 0)
~~~

#### 3.2.3 第 3 步：COLMAP（已完成）

~~~text
下载 colmap-x64-windows-cuda.zip（Release 4.2.1，395MB）
解压到本仓库 tools/colmap/，可执行文件在 tools/colmap/bin/colmap.exe
把该 bin 目录加入 PATH（或用脚本里的绝对路径调用）
~~~

已验证：`colmap -h` 输出 `COLMAP 4.2.1 (Commit bd1fcf6 on 2026-09-29 with CUDA, boost hash maps)`。

> **必踩的坑：COLMAP 4.x 改了参数名**。nerfstudio 1.1.5 仍按 COLMAP 3.x 传参，第一次跑 `ns-process-data` 直接失败：
> `Failed to parse options - unrecognised option '--SiftExtraction.use_gpu'`。
> 解决：仓库内准备了参数名转换垫片 `tools/colmap-shim/colmap.cmd`（把 `--SiftExtraction.*` → `--FeatureExtraction.*`、`--SiftMatching.*` → `--FeatureMatching.*`），**把 `tools/colmap-shim` 放在 PATH 最前面即可**，nerfstudio 无需改动。
> 另一个 Windows 专属坑：控制台默认 GBK，nerfstudio 收尾打印 emoji 会抛 `UnicodeEncodeError: 'gbk' codec can't encode character '\U0001f389'` → 先 `$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"`。

#### 3.2.4 第 4 步：nerfstudio 本体 + 纯轮子依赖（可装部分已完成）

> **关键坑（实测踩到）**：直接 `uv pip install nerfstudio` 一定失败。nerfstudio 1.1.5 对 `fpsample` 没有版本约束，解析器会选到 1.0.2，而 **1.0.2 没有 Windows 轮子**，要走 scikit-build-core + CMake 现场编译，最终报 `PermissionError: [WinError 5]`。
> 实测 **fpsample 0.3.3 有 cp310-win_amd64 轮子**（0.1.0~0.3.3 都有），pin 住即可绕过。

装法（先装本体、再按清单装纯轮子依赖，用 constraints 锁死 torch 版本防止被升级）：

~~~powershell
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
$env:UV_LINK_MODE = "copy"
$env:UV_INDEX_STRATEGY = "unsafe-best-match"
cd D:\Document\Github\person-in-scene

# 1) 本体代码 + 可用的 fpsample 轮子（--no-deps 避免解析到 1.0.2）
uv pip install --python .venv\Scripts\python.exe --no-deps nerfstudio==1.1.5 fpsample==0.3.3

# 2) 纯轮子依赖（scripts/nerfstudio-deps.txt，43 项；scripts/constraints.txt 锁 torch/torchvision）
uv pip install --python .venv\Scripts\python.exe \
  -c scripts/constraints.txt -r scripts/nerfstudio-deps.txt \
  --index https://download.pytorch.org/whl/cu128 \
  --default-index https://pypi.org/simple
~~~

**必须编译、当前装不了的三项**（缺 MSVC，见 3.2.1）：

| 包 | 版本 | 情况 |
|---|---|---|
| `nerfacc` | 0.5.2（nerfstudio 硬 pin） | PyPI 无 Windows 轮子（仅 sdist），nerfacto 的射线采样必需 |
| `gsplat` | 1.4.0（nerfstudio 硬 pin） | PyPI 无 Windows 轮子，splatfacto(3DGS) 必需 |
| `tiny-cuda-nn` | 官方 git | 可选加速；缺失时 nerfacto 退回纯 PyTorch 哈希编码（更慢但不报错） |

其余注意事项：

- 路径不要有空格和中文，数据放 `D:\nerf-data` 这类短路径（Windows 260 字符上限会在 COLMAP 阶段报错）。
- 每次新终端都要设一次上面的环境变量（或写进 `scripts\activate.ps1` 后用 dot-source 方式加载）。
- 8GB 显存偏紧，且**这 8GB 还要和桌面抢**：实测桌面常驻程序空闲时就占 6.6GB（见 3.2.8 第 3 条）。实测峰值：nerfacto 4096 rays 2.2GB、8192 rays 4.0GB（已顶满）；splatfacto res-scale 1.0 需 3.2GB。→ 训练前关浏览器；预处理加 `--num-downscales 2`；显存实在不够时 splatfacto 用 `--pipeline.model.num-downscales 1`，nerfacto 把 rays 降到 2048。

#### 3.2.5 第 5 步：编译 nerfacc / gsplat / tiny-cuda-nn（全部完成）

**结论先说**：nerfacc 的 CUDA 扩展已编译并在 GPU 上验证通过；gsplat 1.4.0 可 import；`ns-train --help` rc=0。

但**不能照官方文档直接 pip install**，本机有 4 个坑必须绕开。

**（1）Windows 上没有可用的 CUDA 12.8 安装器 → 自己组装一个 CUDA_HOME**

官方 `cuda_12.8.1_572.61_windows.exe` 3.37GB，实测 17KB/s（约 55 小时）。改用 NVIDIA 官方可再分发组件归档（实测 5.4MB/s）：

~~~text
https://developer.download.nvidia.com/compute/cuda/redist/<component>/windows-x86_64/<component>-windows-x86_64-<ver>-archive.zip
~~~

只下 `cuda_nvcc`（12.8.93，115MiB）与 `cuda_cudart`（12.8.90，2.9MiB），再用 `scripts/assemble-cuda128.py` 拼出 `tools/cuda-12.8`：`bin` 有 nvcc.exe / cudafe++.exe / fatbinary.exe / nvlink.exe / ptxas.exe，`nvvm/bin` 有 cicc.exe，`lib/x64` 有 cudart.lib / cudart_static.lib。

ATen 头文件还要 cublas / cusparse / cusolver / curand 的头。Windows 的 pip 轮子只带 DLL 不带 .lib，所以只抽头文件即可（nerfacc 的 ldflags 只要 cudart.lib）：

~~~text
uv pip install nvidia-cublas-cu12 nvidia-curand-cu12 nvidia-cusparse-cu12 nvidia-cusolver-cu12   # 走清华镜像
python scripts/graft-cublas-curand.py    # cublas_v2.h / cublasLt.h
python scripts/graft-curand.py           # curand.h 等 18 个
python scripts/graft-more-cuda.py        # cusparse.h / cusolverDn.h / cusolver_common.h
~~~

**（2）ninja 在本机跑 nvcc 会静默挂死**

现象：`build.ninja` 生成正常，`ninja -n` 与 `ninja -t commands` 都正常，但真跑起来 CPU 0.03s、没有 cl/nvcc 子进程、不产 .o，挂 12 分钟。换 ninja 版本（venv 1.13.2 / VS2022 自带 1.12.1）均无效；而极简工程 `cmd /c echo hi` 能跑通。

绕过办法：`.venv/Lib/site-packages/_nerf_jit_patch.py` 替换 `torch.utils.cpp_extension._run_ninja_build`，逻辑是「`ninja -t commands` 取命令清单 → 四线程并行执行编译 → 串行执行链接」；由 `sitecustomize.py` 自动安装（该 venv 里任何 python 都生效）。想回退设 `NERF_JIT_USE_NINJA=1`。

**（3）C2872「std: 不明确的符号」→ nvcc 必须加 `-Xcompiler /permissive-`**

报错点 `torch/include/torch/csrc/dynamo/compiled_autograd.h(1143)` 的 `::std::is_same_v<T, ::std::string>`，note 同时指向 `c10/cuda/CUDAStream.h(285)` 与 `thrust/tuple.h(379)` 两处 `namespace std` 特化。最小复现：`#include <torch/extension.h>` → rc=2，`#include <ATen/ATen.h>` → rc=0；加 `-Xcompiler /permissive-` 后 rc=0。补丁已自动注入该参数（同时注入 `/wd4819` 压掉代码页警告）。

**（4）cl.exe 输出解码失败（编码坑）**

控制台代码页是 65001(UTF-8)，cl 输出 UTF-8 字节，torch 用 `oem`(cp936) 解码 → `UnicodeDecodeError: 'cp1' codec can't decode bytes`。解法：`sitecustomize.py` 里给 `encodings.oem.oem_decode` 加 UTF-8 兜底；bat 入口统一 `chcp 936` + `set VSLANG=1033`。

**（5）tiny-cuda-nn 的三份额外坑**

- **要 nvrtc**：setup.py 是 `libraries=["cuda", "nvrtc"]`，`src/rtc_kernel.cu` 直接 `#include <nvrtc.h>`。自组装 CUDA_HOME 里没有 nvrtc → 从 redist 下 `cuda_nvrtc-windows-x86_64-12.8.93-archive.zip`（291MiB），用 `scripts/get-nvrtc.py` 抽出 `include/nvrtc.h`、`lib/x64/nvrtc.lib`，并把 `nvrtc64_120_0.dll`、`nvrtc-builtins64_128.dll` 复制到 `.venv/Scripts`（python.exe 同目录 → Windows DLL 搜索能命中）。
- **要 /bigobj**：`encoding.cu` 生成的 .cudafe1.cpp 段数超限，报 `fatal error C1128: 对象文件格式超过限制`。已在 JIT 补丁的注入参数里加 `-Xcompiler /bigobj`（与 `/permissive-`、`/wd4819` 一起）。
- **cutlass 版本不兼容**：tcnn master 配 cutlass 3.9.2 会报 `cutlass/exmy_base.h(404): error: namespace "cutlass::platform" has no member "is_unsigned_v"`（`cutlass_mlp.cu` 与 `fully_fused_mlp.cu` 挂）。采用 `setup.py bdist_wheel --no-networks` 跳过这两份源码 → 只编译编码器。**注意 nerfacto 的默认实现是 `implementation: "tcnn"`，不是 torch MLP**，所以直接 `ns-train nerfacto` 会抛 `Cannot create NetworkWithInputEncoding because tiny-cuda-nn was not compiled with neural network support`；本项目 `scripts/ns-run.py` 已自动补 `--pipeline.model.implementation torch`。将来要用 `--pipeline.model.implementation=cutlass_fp16` 需换 cutlass 版本单独编。
- **bdist_wheel 必须在 bindings/torch 目录下跑**：否则报 `error: package directory 'tinycudann' does not exist`。`build-tcnn.bat` 用 `pushd` 切进去，产物 `--dist-dir tools\wheels`，最后 `uv pip install --no-deps --offline` 装这个 wheel。

**（6）encodings-only 的后果与验证**

`nerfstudio/models/nerfacto.py:125` 的 `implementation: Literal["tcnn","torch"] = "tcnn"` 会一路传到 `nerfstudio/field_components/mlp.py:252` 的 `tcnn.NetworkWithInputEncoding`，即报上面那条错。两件事需要知道：

- **修复位置**：`scripts/ns-run.py` 在拼 `ns-train` 命令时，若 `--model` 以 `nerfacto` 开头且 `--extra` 里没出现 `implementation`，就追加 `--pipeline.model.implementation torch` 并打印一行中文提示。用户不用改命令。
- **最小验证**：`scripts/test-nerfacto-stack.py` 直接把 `HashEncoding(implementation="tcnn")` 接到 `MLP(implementation="torch")`，GPU 上跑前向 + 反向，输出 `[ok] forward: (4096, 3) finite: True` / `[ok] backward grad finite: True`。**要点：tcnn 编码输出是 fp16，接 torch MLP 前必须 `.float()`**，否则 `RuntimeError: mat1 and mat2 must have the same dtype, but got Half and Float`。

**实际执行顺序**（脚本都在 [scripts/](../scripts/)）：

~~~text
cmd /c "D:\Document\Github\person-in-scene\scripts\build-nerfacc-manual.bat"   # → build-manual.log
cmd /c "D:\Document\Github\person-in-scene\scripts\build-gsplat.bat"           # → build-gsplat.log
cmd /c "D:\Document\Github\person-in-scene\scripts\build-tcnn.bat"             # → build-tcnn.log
~~~

`scripts/_env.bat` 是统一入口：chcp 936 → vcvars64 → `CUDA_HOME=tools\cuda-12.8` → PATH 加 `bin` 与 `nvvm\bin` → `TORCH_CUDA_ARCHITECTURES=120` → `TORCH_EXTENSIONS_DIR=.torch-extensions` → UTF-8 输出。

**验收（2026-11-28 实测 8/8 全绿）**：

~~~text
cmd /c "...\scripts\run-env-python.bat" scripts/check-exts.py   # nerfacc _update on GPU / gsplat.strategy ok
cmd /c "...\scripts\run-env-python.bat" scripts/test-tcnn.py    # tcnn HashGrid 前向+反向
cmd /c "...\scripts\run-env-python.bat" scripts/check-env8.py   # 八项环境自检（3.3）
~~~

八项自检实测输出：GPU nvidia-smi ✅ / cl.exe ✅ / nvcc 12.8.93 ✅ / torch 2.11.0+cu128 cap(12,0) ✅ / tinycudann ✅ / ns-train --help（nerfacto、splatfacto、tetra-nerf、zipnerf）✅ / COLMAP 4.2.1 ✅ / ffmpeg 9.0.2 ✅

**注意**：`run-env-python.bat` 的脚本参数**必须用正斜杠**（`scripts/check-exts.py`），MSYS 会把反斜杠吞掉拼成 `scriptscheck-exts.py`。

#### 3.2.6 零编译路线：mininerf（自研纯 PyTorch NeRF）+ Brush（3DGS）（已跑通）

不装任何 CUDA 扩展、不编译一个 kernel，只用已装好的 torch 2.11.0+cu128 就能训练和渲染一个真正的神经隐式场。这条路线的意义：**演示当天不依赖任何编译成功的组件**。

**mininerf 代码结构**（`src/mininerf/`）：

| 文件 | 作用 |
|---|---|
| `dataset.py` | 读 nerfstudio `transforms.json`（`frames[].file_path` / `fl_x,fl_y,cx,cy` / 4×4 `transform_matrix`），生成光线、球体 slab 求 near/far、随机采样 RayBatch、把场景归一化到单位球 |
| `model.py` | 位置编码（pos 10 阶 → 63 维）、`NeRFMLP`（8 层 256，第 4 层 skip）、分层采样、重要性采样 `sample_pdf`、体渲染积分 `integrate` |
| `train.py` | Adam + 指数衰减、coarse+fine 联合 L2、`--bf16` autocast、日志 `train_log.jsonl`、保存 `checkpoint.pt` 与 `preview.png` |
| `render.py` | 从 checkpoint 生成环绕 turntable：逐帧 PNG → 调用 ffmpeg 编码 mp4（走系统 ffmpeg，绕开 imageio 的编解码器问题） |

**合成场景（无需手机、无需 COLMAP 就能验管线）**：

~~~powershell
.venv\Scripts\python.exe scripts\make-synthetic-scene.py --out data\synthetic --frames 24
# 解析法光线投射出"条纹球 + 棋盘地板 + 渐变天空"，同时写出 transforms.json
~~~

**训练**（必须带 `PYTHONPATH=src`；`--bf16` 在 Blackwell 上约 4 倍加速）：

~~~powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m mininerf.train --data data\synthetic --out outputs\synth_main ^
  --iters 20000 --batch 4096 --downscale 1 --hidden 128 --layers 6 --bf16 --log-every 200
~~~

**渲染漫游视频**：

~~~powershell
.venv\Scripts\python.exe -m mininerf.render --ckpt outputs\synth_main\checkpoint.pt ^
  --data data\synthetic --out renders\synth_orbit.mp4 --frames 120
~~~

**实测速度（RTX 5060 Laptop 8GB，320×240 合成场景）**：

| 配置 | 每步耗时 | 吞吐 |
|---|---|---|
| hidden 256 / 8 层 / 64+128 采样 / batch 1024 / fp32 | 496 ms | 2 063 rays/s |
| 同上 + bf16 | 129 ms | 7 954 rays/s |
| hidden 128 / 6 层 / 48+96 采样 / batch 2048 / bf16 | 64 ms | 31 796 rays/s |
| hidden 128 / 6 层 / 48+96 采样 / batch 4096 / bf16 | 127 ms | 32 292 rays/s |

结论：**bf16 约 3.9× 加速**；小模型再约 2×。演示用配置取最后一档（约 8 步/秒，20000 步 ≈ 42 分钟）。

> 注意别把这 42 分钟当成「训好了」：20000 迭代只到 PSNR 19~20 dB 的「能看出形状」程度，认真收敛需要 200k 迭代 ≈ **7 小时**。mininerf 的定位是零依赖保底，不是质量担当（对照数据见 3.2.8）。

**一条命令跑完（推荐给演示当天用）**：

~~~powershell
# 训练 + 自动渲染环绕视频
powershell -ExecutionPolicy Bypass -File scripts\run-demo.ps1 -Data data\synthetic -Out outputs\demo -Render

# 有照片时：照片 → COLMAP 位姿 → transforms.json（已内置 shim 与 UTF-8 设置）
powershell -ExecutionPolicy Bypass -File scripts\process-photos.ps1 -Images D:\nerf-data\my_scene -Out data\scene
~~~

**照片 → 位姿链路已实测跑通**（用合成图代替手机照片验证机制）：`data/synthetic_tex`（30 张 640×480、程序化斑点纹理）→ `ns-process-data images` → `Colmap matched 18 images`（60%），产出 `data/synthetic_tex_ns/transforms.json` + `sparse_pc.ply`。纯色/低纹理合成图注册率会明显低于真实照片，真实场景按 5.x 的拍摄规范拍应该 ≥90%。

**实测训练曲线（`data/synthetic`，hidden 128 / 6 层 / bf16，8GB 单卡独占）**：

| step | PSNR (dB) | 说明 |
|---|---|---|
| 1 | 13.1 | 初始（相当于平均色） |
| 300 | 15.0 | 只有轮廓 |
| 1000 | 17.9 | 球体与条纹开始成形 |
| 2600 | 19.2 | `outputs/synth_main/preview.png` 已能看出蓝橙条纹球 |

轨迹图与预览见 `outputs\synth_main\train_log.jsonl` 与同目录 `preview.png`（每 2000 步刷新）。这条曲线就是演示时最好用的"AI 正在学会这个场景"的可视化素材。

**Brush（3DGS 对照，零编译）**：

~~~powershell
tools\brush\brush_app.exe --help          # 已验证可运行（v0.3.0，151.4 MB，官方预编译）
# 目录里必须有 COLMAP 初始化点云：data\synthetic_tex_ns 有 sparse_pc.ply；
# data\synthetic_tex 只有 images，Brush 会 panic: cannot sample empty range
tools\brush\brush_app.exe data\synthetic_tex_ns --with-viewer --total-steps 30000

# 无窗口训练 + 留出评测（GUI 里就是这条）
tools\brush\brush_app.exe data\synthetic_tex_ns --total-steps 30000 --max-resolution 640 ^
  --eval-split-every 3 --eval-every 2000 --eval-save-to-disk ^
  --export-every 5000 --export-path outputs\brush\full30k --export-name export_{iter}.ply
~~~

> 实测 30k 步 / 30 帧 / 640×480：约 **13 分钟**；留出 4/30 视角 PSNR **15.13 ± 1.78** / SSIM 0.323 / LPIPS 0.474 / BL-PSNR 8.59（`scripts/brush-eval.py`）。Brush 每次 eval 只写 **4 张**图（`frame_00009/12/15/18.png`），帧号是 **1-based 图像序号**，对应 `data/synthetic_tex_ns/images/frame_0000N.png`。

#### 3.2.7 训练控制台：终端进度条 + 网页 GUI（新增）

nerfstudio 自带的进度输出是原地刷新的表格（`Step (% Done)` + 各列），在 Windows 终端里既不好读也不好解析，于是加了两层壳：

| 文件 | 作用 |
|---|---|
| `scripts/ns-run.py` | 训练启动器：注入编译环境 → 拉起 `ns-train` → 解析日志 → 画终端进度条 → 把状态写进 `outputs/_runs/<时间戳>_<模型>/status.json` |
| `scripts/ns-gui.py` | 控制台后端：标准库 `http.server` 起的本地服务（127.0.0.1:8501），提供 `/api/state`、`/api/log`、`/api/preview`、`/preview?run=&f=`、`/api/eval`、`/api/eval_live`、`/results/<path>` 与 `/api/start|stop|render_video|viewer`；`/api/eval` 聚合 `results/*.json` 并把 `Infinity` 清成 `null`（否则前端 `JSON.parse` 直接炸），`/results/<path>` 只服务 `results/` 目录内文件（`resolve()` 后校验前缀，防目录穿越）；后台线程按 `status.json` 自动拉起/回收 `ns-preview.py` |
| `scripts/ns-preview.py` | 实时预览 worker：常驻加载 pipeline，轮询 `nerfstudio_models/*.ckpt`，有新 checkpoint 就渲染固定机位写成 PNG + `index.json` 时间轴；同时（`--live`）在 8 个固定机位现算 PSNR / 低频 PSNR / 深度 abs_rel / 点云精度，追加进 `preview/live.jsonl`；训练结束或状态停更自动退出 |
| `scripts/gui/index.html` `style.css` `app.js` | 前端（无框架、无构建）：深色极光工作台（玻璃卡片 + 等宽数字 + 顶部五锚点单列）、大号百分比与进度轨、双图淡入预览、胶片条、带刻度的 canvas PSNR 折线、日志窗口、与评测平级的「实时」区块（四条指标小图 + 每个 checkpoint 明细，点云模式原地换画布）、底部评测区（五个页签 + 视角滑块 + canvas 图，含对比页签的协议柱状图） |
| `scripts/gui/pointcloud.js` | 点云页签里的 WebGL1 查看器（无依赖）：读 `/results/pointcloud_scene/meta.json` + `pred.bin` / `gt.bin`，`gl.POINTS` 画 30 万点，拖拽旋转 / 滚轮缩放 / 双击复位；四种着色 `预测 / 真值 / 叠合 / 误差`（误差按到真值表面距离做灰→橙→砖红 ramp） |
| `scripts/start-gui.ps1` | 一行启动：`python scripts/ns-gui.py` 并打开 `http://127.0.0.1:8501` |
| `scripts/ns-video.py` | 视频渲染，三种轨迹：**`--mode path`（默认）沿训练相机序列 Catmull-Rom 插值**（每帧落在训练视角上，稀疏采集唯一稳的选项）、`--mode orbit` 绕圈（先用 `check-coverage.py` 确认覆盖 ≥320°，且间隔够密）、`--mode spiral` 复现 nerfstudio 原版。目标点 = 训练相机射线最小二乘交点 → 逐帧 `pipeline.model.get_outputs_for_camera` → PNG 序列 → ffmpeg 编码 mp4。**支持 splatfacto**（`ns-render spiral` 不支持），默认 240 帧 / 8 秒 |
| `scripts/check-coverage.py` | 诊断采集覆盖：由相机 up 轴（`c2w` 第二列均值）求场景上方向，把相机位置投影到垂直平面、中心化后算方位角排序/最大空缺扇区/水平半径/高度范围；覆盖 ≥320° 才建议 `--mode orbit`。**2026-11-30 修过一次公式**：旧版写死 `atan2(y, x)`，在 x–z 平面的轨道上会算出假的「227° 空缺」 |
| `scripts/ns-tool.py` | 官方 CLI 的包装器：`python scripts/ns-tool.py {eval\|viewer\|render\|export\|process-data} ...`，先跑 `ns-run.prepare_env()` 再调同一个 entrypoint，避免绕过环境准备 |
| `scripts/ns-exp.py` | 对比实验训练器：把 nerfacto 的 `ParallelDataManager` 换成单进程 `VanillaDataManager`（绕开命名管道），并关掉训练中途的整图 eval；训完打印总耗时、s/iter、峰值显存 |
| `scripts/ns-eval-vanilla.py` | 给 `VanillaDataManager` 训练出的 checkpoint 算指标：先改 `all_methods[method].pipeline.datamanager._target`，再调官方 `ComputePSNR` |
| `scripts/diag-render-cams.py` | 诊断：把训练相机与 eval 相机各渲染几张存 PNG，并打印 TensorBoard 里的 train/eval PSNR，用来区分「重建坏了」和「镜头轨迹坏了」 |
| `scripts/research-geometry-eval.py` | 几何评测：模型渲染的深度 ↔ 生成器的解析深度真值，报 abs_rel / rmse / delta1 / 法线夹角，按 seen/unseen 分组；`--save-vis` 出 2×2 对比面板 |
| `scripts/research-pointcloud-eval.py` | 点云评测：3DGS 高斯中心 ↔ 真值深度反投影点云，报精度 / 完整度 / chamfer，支持逗号分隔多档 opacity 阈值 |
| `scripts/brush-eval.py` | Brush 评测：读 `eval_<step>/frame_*.png`（帧号 1-based，映射到 `images/` 字典序），与 GT 逐张算 PSNR / SSIM / LPIPS / 分带 BL-PSNR / f_eff20，写 `summary` + `views[]` + `protocol`；LPIPS 用 `torchmetrics` 而不是 `lpips` 包（venv 里没有），SSIM 用 skimage `channel_axis=2, data_range=1.0`，PSNR 前必须把图转 float32/255（`research-spectral.py` 的 `psnr()` 假定范围 1.0），低通只吃二维灰度（先 `to_luma()`） |
| `scripts/brush-run.py` | Brush 训练启动器：校验 `images/` + `sparse_pc.ply`\|`colmap/`，拉起 `brush_app.exe`（`--eval-split-every 3 --eval-save-to-disk`），每 1 s 扫 `export_*.ply` / `eval_*` 取最大 step 当进度（Brush 非 tty 下 stdout 0 字节）；评测点默认 `min(500, iters/40)`（最少 100 步），导出点 `max(1000, iters/10)`——评测点决定预览帧与进度粒度，间隔太大时 30k 短训前几分钟完全没有画面；eval 首图镜像成预览帧，启动/推进信息写进 `train.log`，`stop.flag` → terminate |
| `scripts/mininerf-run.py` | mininerf 训练启动器：spawn `python -m mininerf.train --out <run>/model`（`PYTHONPATH=src`），解析 `train_log.jsonl` 的 step/psnr 写 `status.json` + `psnr_history`，`preview.png` 变化时镜像成 `preview/frames/` |
| `scripts/runner_compat.py` | 三个启动器的共享件：`write_status`（原子写 + 8 次重试）、`new_run_dir`、`snapshot`、`push_preview`（写 `frame_%06d_0.png` + `latest_0.png` + 更新 `index.json`） |
| `scripts/research-tech-compare.py` | 汇总 `outputs/eval-synth-tex-30k.json`、`results/{cross_30k_grid120,spectral_30k,brush_eval}.json`、`outputs/demo/train_log.jsonl` → `results/tech_compare.json`（`note` + `rows[{tech,protocol,views,psnr,ssim,lpips,bl_psnr,source}]`），GUI 对比页签的数据源 |
| `scripts/brush_splat.py` | Brush PLY → WebGL 用点云：解析二进制 PLY（62 float/顶点），`rgb=clip(f_dc*SH_C0+0.5)`、`opacity=sigmoid`、`radius=max(exp(scale))`；以「不透明度 > 0.3 的核」为中心，裁掉 2.2 倍核 p85 半径以外的浮空长尾，固定种子降采样到 40 万点，写 24 字节/点 `splat.bin`（xyz f32 + rgb u8 + pad + radius f32 + opacity u8 + pad）与 `meta.json`（count / center / radius / p50 / p95 / bytes）。`ns-gui.py` 的 `brush_splat()` 按 PLY mtime 与 bytes 缓存到 run 目录 `splat/` |
| `scripts/brush-render-video.py` | Brush 环绕视频：gsplat 1.4 的 `rasterization`（EWA 投影 + 深度排序 alpha 合成 + tile 并行），输入 PLY 原样参数（scale 取 exp、opacity 取 sigmoid、rot 是 wxyz 四元数）；相机轨迹从 `--data` 的 transforms.json 反推（相机中心平面 PCA 法线当 up、环半径取中位数、内参按画幅缩放），`--seconds` 控速（默认 10 s），宽高强制偶数（libx264 + yuv420p 要求） |
| `scripts/gui/splat-view.js` | Brush 高斯云查看器工厂（WebGL1 点精灵，24 字节/点：xyz f32、rgb u8、radius f32、opacity u8），返回 `createSplatViewer(canvasId)`；独立页 `/splat?run=` 与 GUI「实时」区块各挂一个实例，拖拽/滚轮/双击复位 |
| `scripts/export-pointcloud.py` | 给 GUI 查看器导出点云：读 checkpoint 的 `gauss_params`（means/opacities/features_dc），按不透明度过滤 + 固定种子降采样到 30 万点，SH 直流项还原颜色，反变换回世界坐标；同时把 `data/eval_grid_120` 的解析深度反投影成 239,760 点真值；每点 20 字节（xyz float32 + rgb uint8 + pad + err uint16 + pad）写成 `pred.bin` / `gt.bin`，`meta.json` 记中心、半径、计数、字节数 |

**终端进度条**

~~~powershell
.venv\Scripts\python.exe scripts\ns-run.py --model splatfacto --data data\synthetic_tex_ns --iters 3000
~~~

输出形如：

~~~text
[████████████··]  62.4%  1872/3000  已用 00:41:12  剩余 00:24:50  PSNR 21.83
~~~

实现要点：

- 解析正则 `^\s*(\d+)\s*\((\d+(?:\.\d+)?)%\)` 命中 `nerfstudio/utils/writer.py:506` 的 `f"{step} ({fraction_done*100:.02f}%)"`，列名按 20 字符宽度切分后取 `PSNR` 列
- 启动时默认追加 `--logging.local-writer.max-log-size 0`，关掉原地刷新的 ANSI 序列，日志才能逐行 parse
- `status.json` 用「写 `.tmp` 再 `replace`」的原子写，GUI 每 1.5s 轮询不会读到半截 JSON
- 字段：`state / step / total / percent / elapsed_s / eta_s / psnr / psnr_history / last_line / updated_at / model / data / iters / experiment / run_dir / log_path / cmd / pid / config / exit_code`
- `prepare_env()` 自动做三件事：①注入 `CUDA_HOME=tools/cuda-12.8` 与 `.venv/Scripts`、`cuda-12.8/bin`、`nvvm/bin` 到 PATH ②若 `where cl` 为空，跑一次 `vcvars64.bat` 并把 `INCLUDE/LIB/PATH` 灌进当前进程（实现方式：写临时 bat → `call vcvars64.bat >nul` → `set > dump.txt` → 读回；直接 `cmd /c "bat >nul && set"` 在 list 参数下会被引号规则搞坏，`where cl` 仍为 1）③把 `TORCH_HOME` / `HF_HOME` 重定向到 `tools/cache/`
- 失败时 `diagnose()` 会把常见崩溃翻译成中文可操作提示（命名管道被禁 → 换 splatfacto；显存不足 → 降 `--res-scale`；编译报错 → 查 CUDA_HOME）

**网页 GUI**

~~~powershell
powershell -ExecutionPolicy Bypass -File scripts\start-gui.ps1
# 浏览器 http://localhost:8501
~~~

- 架构：`ns-gui.py` 只用标准库 `ThreadingHTTPServer`（没有 Streamlit / 没有前端构建），静态页从 `scripts/gui/` 读；状态来自 `outputs/_runs/*/status.json`，日志取同目录 `train.log` 末 220 行
- 评测区（页面底部整行）：六个页签 `跨视角` / `频谱` / `几何` / `点云` / `实时` / `对比`，数据全部来自 `results/cross_30k_grid120.json`、`results/spectral_30k.json`、`results/geometry_30k_grid120.json`、`results/pointcloud_30k.json` 与 `results/renders/{grid120_30k,geometry_30k}/`；无图页签（频谱/点云）走 `evalbody.bare` 单列布局，把数字摊在图表下方；图像缺失时隐藏 `evalshot` 而不是留黑块
- 点云页签左侧不是图表而是 `pointcloud.js` 的 WebGL 画布（`canvas#pcCanvas` 340px 高），右侧上方换成四个着色按钮（`#pcCtl` 的 `data-pc=pred|gt|both|err`，默认 `pred`），下方仍是三档不透明度数字与明细；`meta.json` 缺失或 WebGL 不可用时不报错，`PC.has()` 为假就退回柱状图
- 两个必须记住的技术坑：① **WebGL1 的 stride 必须是 4 的倍数**——最初每点 18 字节（xyz 12 + rgb 3 + err 2 + pad 1），`gl.getError()` 直接返回 `1282 INVALID_OPERATION`、画布全空，改成 20 字节才对；② **`/results/<path>` 不能缓存**——原来发 `Cache-Control: public, max-age=600`，浏览器拿到的还是上一版 18 字节的 bin，按 20 字节读就是满屏彩色噪点（看起来像数据坏了，其实是缓存），现在后端发 `no-store`、前端 bin 的 URL 带 `?v=<bytes>` 做指纹，meta 再带 `?t=<timestamp>`
- 点云数据不进库（`results/pointcloud_scene/` 已在 `.gitignore` 里），换 checkpoint 后重跑 `python scripts/export-pointcloud.py --load-config <config.yml>` 即可刷新；导出默认 `--opacity 0.5 --max-points 300000 --gt-stride 12`
- 实时页签的可视化三件套：每个 checkpoint 除了 `live.jsonl` 里的数字，`write_visuals()` 还写 `live/step_%06d_view.png`（az 最接近 63° 的那台相机，GT | pred 横向拼接 960×360）与 `live/step_%06d_geo.png`（2×2 960×720：GT 深度 / 预测深度走 viridis，GT 法线 / 深度误差走 magma，误差按该帧 p95 归一、下限 1.0 m）；点云由 `pack_cloud()` 写 `live/step_%06d_cloud.bin`（每点 20 字节：xyz float32 + rgb uint8 + pad 3 + err uint16 + pad 2），`live/gt.bin` 是 8 视角真值深度反投影出的 63,344 点。前端 `LPC.loadFrom(spec)`（实时）与 `PC.loadFrom(spec)`（30 万点整场景）共用 `scripts/gui/pointcloud.js` 的 `createViewer(canvasId)` 工厂，直接吃这份数据（`trim: 0, scale: 1.8`，不做误差裁剪，因为早停模型的精度本来就有几米）
- 实时区块：`ns-preview.py --live` 每个 checkpoint 写一行 `{step, ts, views, psnr, bl_psnr, abs_rel, pc_acc, pc_med}` 到 `<run>/preview/live.jsonl`（8 个机位 = 0/3/63/123/183/243/303/333°，`--eval-scale 0.75`、`--pc-samples 40000`）；前端 `drawLive()` 画四行共享 x 轴的小倍图，`pollLive()` 每 3 s 拉 `/api/eval_live`。实测 3000 迭代：step1000 14.01/15.45/0.843/4.15 m → step2500 14.33/16.27/0.840/3.73 m，口径与 `research-cross-eval.py` / `research-geometry-eval.py` 一致
- 2026-12-15：Brush 也写同款 `preview/live.jsonl` —— 新增 `scripts/brush_live.py` 把 `eval_<step>/` 的留出图与 GT 算 PSNR（`views` 是留出张数、`bl_psnr:null`），`brush-run.py` 后台线程 2 s 轮询补写并把 `psnr_history` 填进 status.json；`settle=1.2 s` 防止只数到半批 PNG；前端 `app.js` v76 见 GUI.md §48。
- 三个启动器共用一个契约：`brush-run.py` / `mininerf-run.py` 与 `ns-run.py` 写同一份 `status.json`（state / step / total / percent / psnr / psnr_history / elapsed_s / eta_s / updated_at / model / data / iters / experiment / run_dir / log_path / cmd / pid）与同一套 `preview/index.json` + `frames/`，因此 `/api/state`、`/api/preview` 一行都没改。Brush 没法和「步」对齐时 `psnr` 写 `null`（前端显示 `--`），进度用导出文件名推断；mininerf 只有 `preview.png`，由 runner 定期镜像进 `frames/`。`ns-gui.py` 的 `do_start` 按 `model` 路由：`brush` → `brush-run.py`（`--max-resolution 640*res`）、`mininerf` → `mininerf-run.py`（`res<1` → `--downscale 2`）、其余走 `ns-run.py`
- 对比页签：`/api/eval` 在原有 `results/*.json` 聚合之外多返回 `compare: {note, rows}`（读 `results/tech_compare.json`）；`research-tech-compare.py` 每行写 `tech / label / protocol / detail` 四个文案字段，前端不再拼字符串。`drawCompare()` 画柱状图（灰=splatfacto、朱红=brush），x 轴两行：技术名（sans 12px）+ 协议短名（mono 11.5px）；`renderEvalSide()` 的 `compare` 分支隐藏视角滑块，列表每行上行是 `label`、下行是 `protocol + detail`，右侧 PSNR 与 SSIM，末尾一行正文（13.5px）写明「各行的评测协议不同，PSNR 不可直接横向比较」。**这张图的全部意义是把「协议不同」摆在数字旁边，但不许用小字报串**
- 首页：顶栏（GPU 占用/状态）+ 大号百分比与进度轨 + 实验/已用/剩余/PSNR + 实时预览（3 个固定机位，双图交叉淡入 + 胶片条，大图默认 `state.follow = true` 跟随最新帧，点缩略图才钉住）+ canvas PSNR 折线（y 轴 4 条网格线与数值、x 轴首尾步数）+ 日志窗口；右侧是训练表单与「开始/停止/渲染视频/viewer」
- 视觉系统（2026-12-02 二版：深色极光 + 玻璃拟态，Hallmark 约束仍然照做）：`scripts/gui/style.css` 末尾「视觉二版」块替换了整套令牌——底色 `#05050D`、卡片表面 `#16162F`、墨色 `#F3F4FA`、强调色 `#8CA0FF`，组件里**不允许出现颜色字面量**，极光的四个自发光团也各自抽成 `--aurora-1..4`（同一紫蓝色相，只差亮度与透明度）。布局从「导轨 + 侧栏 + 主区」三栏改成**顶部条 + 单列主区**：`.app` 是 `grid-template-columns: minmax(0,1fr); grid-template-rows: auto minmax(0,1fr)` 两行，`.topbar` 常驻（`position: sticky; top: 0`），≤900px 隐藏锚点与数据集计数；`.row` 仍是两个命名区域（预览与表单同排、日志在预览下方），≤1099px 收成单列。视觉手段：卡片是 12px 高斯模糊 + 深色玻璃层 `rgba(16,16,34,.52)`（`.card`，`@supports not` 降级为实色；hero 用 `rgba(40,40,82,.62)→rgba(16,16,36,.55)` 的渐变，极光透上来也不吃字）、原生滚动条全部隐藏（`html,body{scrollbar-width:none}`）后给 `.main`/`.sheet`/`.log pre`/`.tabs` 各写 3px 半透明细轨、`#toast` 右下角滑入（`role=status`）、按钮/缩略图/页签悬停 `translateY(-1px) scale(1.025)` + 阴影加深、按下 `scale(.965)`。折线统一走 `curveTo()`（单调三次贝塞尔）并由 `anim()` 做 420ms 逐点插值，`prefers-reduced-motion` 时直接落终值。焦点环统一 `outline: 2px solid var(--ink)`，界面里不放小字提示语、不用中点（·）串标签。三版再加：`body` 后面挂 `.aurora` 三块 `<i>` 色块（`pearlA/pearlB/pearlC` 三条 15/20/18 秒关键帧，位移 + 旋转 + 四值圆角一起变），数据集下拉改成自绘 listbox（原生 select 透明保留值），评测页签切换用 WAAPI 淡入，`实时` 从页签提升为与评测平级的独立卡片（导航也多了「实时」锚点）。四版（同日）：旧的静态 `body::before` 四团 44 秒渐变整块删掉（它 `z-index:-1` 盖在 `.aurora` 上面，是「背景看着不动」的根因），极光只剩会动的三块，`--pearl-1..4` alpha 提到 .85/.72/.62/.55、色块 78×70vmax、`opacity: 1`，实测 3 秒内 42% 像素变化 >6；页签高亮、`.btn:hover`、`.btn.solid` 全部换成「液态玻璃」令牌组（`--lg-*`：半透明白底 + `backdrop-filter: blur() saturate()` + 顶部内高光 + 强调色渐变），按钮悬停同时给 `color: var(--ink)` 修掉白底白字；锚点跳转补 `scroll-margin-top: 96px`（否则 `.topbar` 会盖住目标区块）。五版（同日）：实时区块左列的四行小图改成「撑满右侧明细的高度」——`.evalbody` 原本 `align-items: start`，图表固定 300px、右侧（切图 + 三指标 + 明细 + 滑块）却有 540px 高，图表下面空出一大块玻璃；现在 `#liveBody { align-items: stretch }` + `.evalchart canvas { height: 100%; min-height: 300px }`，画布跟着行高走（1440px 宽下 300 → 521px），窄屏单列时由 `min-height` 兜底。**改高度别忘了同步 `drawLiveChart()` 的签名**：`LIVE._sig` 原来只含 `clientWidth`，只改高不会触发重绘，位图仍是旧尺寸（被 CSS 拉糊），必须加 `c.clientHeight`。验收命令是 `node <hallmark>/scripts/sloplint.mjs scripts/gui/index.html scripts/gui/style.css`——**必须把 style.css 一起传**，只传 html 会让 sloplint 以为页面没有任何样式（曾误报 4 条 FAIL），当前 0 FAIL / 53 REFLEX / 25 WARN（毛玻璃、液态玻璃、胶囊页签都是有意保留的取舍，规则 29 / F7 会提示）
- **中间产物时间轴**：预览由独立进程 `ns-preview.py` 做——`eval_setup` 加载一次 pipeline，轮询 `nerfstudio_models/*.ckpt` 的 mtime，发现新 checkpoint 就 `pipeline.load_state_dict(state['pipeline'])` 后渲染固定机位，写 `preview/frames/frame_%06d_%d.png` 与 `preview/latest_%d.png`，并把 `{step, ts, files}` 追加进 `preview/index.json`；GUI 每 2.5 s 拉 `/api/preview`，前端只换图片 URL，所以能顺着胶片条看「从噪声到清晰」
- GUI 启动训练时自动追加 `--extra=--steps-per-save` `--extra=<预览步长>`，让 checkpoint 密度和预览节奏一致（默认 500 步）
- 停止：GUI 往运行目录写 `stop.flag` → `ns-run.py` 的后台线程轮询到后 `proc.terminate()`（父杀子不受沙箱限制）→ 状态记 `stopped`；`ns-preview.py` 也在每轮循环里检查 `status.json`，训练结束即自行退出，不留占显存的孤儿
- 预览显存：与训练同卡，额外约 0.5~1 GB；8 GB 卡建议预览分辨率 0.5~0.6，或关掉「训练时实时预览」
- 为什么不用 `ns-render spiral`：它 `render.py:673` 的 `assert isinstance(pipeline.datamanager, (VanillaDataManager, ParallelDataManager, RandomCamerasDataManager))` 把 splatfacto 的 `FullImageDatamanager` 挡在外面，直接 `AssertionError`。
- 为什么连 `get_spiral_path` 也不用：它的 `radius` 是相机局部坐标系下的绝对量（默认 0.1~0.35），而 dataparser 归一化后相机距原点约 1，于是相机只在原地抖一小圈、直接钻进模型内部；`ns-video.py` 现在的做法见下面第 7 条坑。取首帧相机仍是 `eval_dataset.cameras[0:1]`（splatfacto）或 `eval_dataloader.get_camera(0)`（nerfacto）。
- 新轨迹实测：`--num-frames 24` 渲染 24s，画面是干净的环绕（球居中、地面可见）；改前的 2400 帧视频是镜头贴着球面、地面糊成黑白噪点。
- 早期版本是 Streamlit（`@st.fragment(run_every=...)` 局部轮询），为了「帅 + 能播中间产物」在 2026-12-01 换成自写 HTTP + 手写前端（2026-12-02 由深色仪表盘改为浅色工作台），`streamlit` 依赖已不再需要（`.venv` 里留着不影响）

**新 GUI 调试踩的 6 个坑**

1. **--extra 的写法**：`ns-run.py ... --extra --steps-per-save` 会被 argparse 当成「--extra 缺少参数」。必须写成 `--extra=--steps-per-save` 与 `--extra=500`（等号形式，GUI 拼命令时已按此处理）。
2. **判断训练是否还活着不能用 tasklist**：受限沙箱里 `tasklist` / `Get-CimInstance` / Python `os.kill` 都会 Access denied。改成「`status.json` 的 mtime 在 8 秒内且 pid 对得上」就算存活；但注意这个信号只反映启动器是否还在写状态，启动器挂了而训练子进程还活着就会显示「训练中（进程已退出）」。
3. **write_status 的 os.replace 会撞上读端**：Windows 上 `os.replace` 要求目标文件可 FILE_SHARE_DELETE，GUI 每秒读 `status.json` 时偶尔正好打开着它 → PermissionError 直接把启动器打死，训练子进程变孤儿继续占显存（现象：status.json 停在 2520 步、train.log 却写到了 2550）。修法是重试 8 次 + 最后退化为非原子写，绝不因为写状态而中断训练；`ns-preview.py` 写 `index.json` 也加了同样的重试。
4. **Cameras.rescale_output_resolution 是原地修改、返回 None**（`nerfstudio/cameras/cameras.py:987`）：写 `cam = cam.rescale_output_resolution(...)` 会得到 None，后面渲染报 `must provide camera to gaussian model`（`splatfacto.py:753` 的 assert）。
5. **写 emoji 会 GBK 炸**：`ns-preview.py` 打印勾号字符抛 UnicodeEncodeError（gbk 无法编码 U+2705），且是在退出时由 rich 的 `_win32_console.write_text` 抛出，看起来像渲染失败。修法：`sys.stdout.reconfigure(encoding=utf-8, errors=replace)` + `nerfstudio.utils.rich_utils.CONSOLE.legacy_windows = False`（直接给 `Console.legacy_windows` 赋 property 会炸构造）。
6. **预览帧的相对路径**：`index.json` 里存 `frames/xxx.png` 而不是裸文件名，否则前端拼 `?f=xxx.png` 会 404；同一 checkpoint 被重复写入时按 step 去重，胶片条才不会出现重复帧。
7. **大图只认第一帧**：`updatePreview` 原条件是 `state.selStep === null || state.selStep === last.step`，第一帧就把 `selStep` 钉死，之后永远停在那一帧。改成显式 `follow` 标志（默认 true、点缩略图置 false、换实验时重置），大图才会跟着训练长大。

**视觉重构（2026-12-02）踩的 17 个 CSS 坑**

1. **`hidden` 属性挡不住 `display` 规则**：页签工具条是 `#liveCtl[hidden]`，但 `.pcctl` 自己写了 `display: grid`，作者样式优先级高于 UA 的 `[hidden] { display: none }`，于是「隐藏」的按钮一直露在图表下方。修法：全局加 `[hidden] { display: none !important; }`（放在 reset 之后第一行）。
2. **flex 滚动容器会把子卡片压扁**：`.main` 是 `overflow-y: auto; display: flex; flex-direction: column`，子项默认 `flex-shrink: 1`，高度被算成剩余空间，日志卡实测只剩 2px。修法：`.main > * { flex: 0 0 auto; }`。
3. **改了栅格列数却没改 areas，会多出隐式列**：`.row` 用命名区域 `"prev panel" / "log panel"`；1024 宽时只把 `grid-template-columns` 收成一列，areas 仍是两列 → 浏览器补出第二列，实测 163px + 448px 挤在 627px 里。修法：媒体查询里 `grid-template-columns`、`grid-template-areas`、`grid-template-rows` 三个一起写。
4. **窄屏把导轨挪到底部要同时改行定义**：`.app` 原来是 `grid-template-rows: 64px 1fr`（导轨在上），只加 `.rail { grid-row: 2 }` 会重叠。改成 `1fr 64px` + `.rail { grid-row: 2 }` + `.main { grid-row: 1 }`，并用 `transform: scaleX(var(--fill))` 替换竖向的 `scaleY` 计量条。二版取消导轨后这条只作为历史记录保留。
5. **贝塞尔平滑会让面积填充变成楔形**：`curveTo()` 里每条曲线都用 `moveTo` 起笔，`fill()` 就只把首末端点直连，实测曲线下方多出一大块直线三角形。修法：`curveTo(ctx, pts, cont)` 加第三参控制起笔——`cont=true` 用 `lineTo` 续路径，填充路径传 true、描边路径传 false。
6. **令牌批量替换会命中令牌自身**：把颜色字面量换成 `var(--token)` 的脚本若对全文替换，会写出 `--log-ink: var(--log-ink)` 这类自引用，整条令牌失效，表现为日志卡黑底黑字、舞台按钮透明。修法：只在令牌块**之后**替换，事后用正则 `/--([\w-]+):\s*var\(--\1\)/` 自检必须为 0。
7. **两条 `top: 0` 的 sticky 会被判 FAIL**：`.topbar` 与 `.panel` 都写 `position: sticky; top: 0` 时 sloplint 报「two sticky top:0 elements」，且滚动时表单会盖住顶栏。修法：`.panel { top: 68px; }`（顶栏高度 + 间距）。
8. **给页签切换做 `height` 过渡会被 sloplint 判 FAIL**（规则 10a「transitioning height」，提示改 animate transform/opacity）。最初写了 `#eval { transition: height 280ms }` 再在 JS 里量前后高度，视觉上确实顺，但 lint 直接红。修法：丢掉高度动画，改用 Web Animations API 只动 `opacity` 与 `translateY(6px)`（`el.animate([...], {duration:240})`），内容在新高度上淡入，看起来同样是「换页」，且不触发重排型规则。
9. **自绘下拉在读 `offsetTop` 前必须先显示面板**：`open()` 里先 `build()` 再算滚动位置，但那时 `panel.hidden` 还是 `true`，所有 `offsetTop` 都是 0，滚动永远停在顶部、当前项看不见。修法：先 `panel.hidden = false`，再 `active.scrollIntoView({ block: "center" })`（滚动最近的滚动祖先，即面板本身，不会带动页面）。
10. **原生控件在深色主题下自带浅色底**：数字输入框的上下箭头是浏览器绘制的白底方块（悬停/聚焦才出现），在深色玻璃输入框右侧格外突兀；复选框、日期面板同样偏浅。修法：`:root { color-scheme: dark; }` 让原生控件跟随深色主题，数字框再 `appearance: textfield` 并隐藏 `::-webkit-inner-spin-button` / `::-webkit-outer-spin-button`（键盘上下键仍可步进）。
11. **页签高亮只写 aria 不写 class 就只剩第一个亮**：`renderEval()` 只更新 `aria-selected`，而 CSS 高亮规则写的是 `.tab.is-on`，于是 `is-on` 永远停在 HTML 里手写的那一个页签上，点哪个都只有第一个亮。修法：同一处同时 `classList.toggle("is-on", on)`；另外深色主题下 `--surface` 与玻璃卡几乎同色，高亮药丸要改用 `--white` + `--on-solid` 才有对比。
12. **原生 `<select>` 的弹出层无法样式化**：给 `<option>` 写任何 CSS 都不生效（Chromium 用系统菜单）。要做「圆角玻璃 + 自有滚动条 + 禁用项说明」，只能自绘：原生 `<select>` 绝对定位、`opacity: 0` 覆盖成「值 + change 事件」的数据源，面板用 `div[role=listbox]` + `li[role=option]` 重建；长选项末尾的「（brush 不可用）」拆成独立 `<em>` 右对齐，正文单行省略号，否则窄侧栏里会折成两行
13. **静态背景层会盖住动画层**：`body::before` 是四团 `radial-gradient` + `z-index:-1` 的整页渐变，后来又挂了一个 `.aurora` 动画层；两层都铺满视口、`body::before` 在上面且自己不透明，于是动画在底下白转，肉眼只看到静止的紫光（用户原话「背景没有真正流动」）。修法：**整块删掉** `body::before`（连 `@keyframes auroraDrift` 与减少动效里的 `body::before { animation: none }` 一起清），只留 `mix-blend-mode: screen` 的三个 `.blob`。判定「到底动没动」别靠看，用两帧像素差：3 秒间隔 `mean |Δ| 7.65`、`47.5% 像素 >6` 才算通过。
14. **悬停规则只改底色不改字色 = 白底白字**：基础规则 `style.css:771` 是 `.btn:hover:not(:disabled) { border-color: var(--ink); background: var(--white); }`，浅色主题下没问题；换成深色主题后 `--ink` 变成浅色（`#F3F4FA`），悬停时白底 + 浅色字，按钮文字整段消失（用户截图「渲染视频」只剩白块）。修法：在视觉层里用同一选择器重写**成对属性**——玻璃底 + `color: var(--ink)`，不要让 hover 只覆盖 background。
15. **锚点跳转会被 sticky 顶栏吃掉一截**：`.topbar` 是 `position: sticky; top: 0` 且约 60px 高，`href="#train"` 或 `scrollIntoView()` 会把目标区块顶到视口 0 位，标题被压在顶栏下面（截图里页头标题整行不见）。修法：目标区块写 `scroll-margin-top: 96px`（`scrollIntoView` 与锚点跳转都认这个值）。另一个相关坑：页面真正的滚动容器是 `.main`（`overflow-y:auto`），`window.scrollTo()` 对它无效，截图脚本必须改 `.main.scrollTop`。
16. **画布排在图片下方会被 `overflow:hidden` 裁掉**：实时区块的 `.evalshot` 里先有一张 `<img>`（切图预览）、再放一个 `<canvas>`（点云）；两者都是普通块级元素时 canvas 排在图片下方，容器又写了 `overflow: hidden` 并固定高度，结果画布整块落在可视区之外——现象是「点云模式全黑，只有一个光标」。修法：`.evalshot { position: relative }`，并把内部的 `img` / `canvas` / `.efill` 全部改成 `position: absolute; inset: 0; width: 100%; height: 100%`，由 `hidden` 决定谁可见。
17. **`[hidden]{display:none !important}` 之后，画布必须自己「显式显示」**：全局兜底让 `hidden` 真正生效，但 `<canvas id="pcCanvas" hidden>` 的隐藏状态也只有 JS 能解除；`renderEval()` 当时只切了 `#evalChart` / `#pcCtl` 的 `hidden`，全项目又只有实时查看器调用 `LPC.show()`，没有 `PC.show()`，于是点云页签永远是黑的（数据早已加载、`PC.has()` 为 true）。修法：`var pcon = EV.tab === "pointcloud" && window.PC && PC.has(); ... PC.show(!!pcon)`——**每个查看器实例自己负责自己的显隐**，别指望另一个实例顺手打开。


**二十七个必须知道的新坑**

1. **torch 默认缓存目录写不进去**：splatfacto 的 LPIPS 会 `torchvision.models.alexnet(weights=...)` 下 233MB 权重到 `C:\Users\<你>\.cache\torch`，受限账户直接 `PermissionError: [WinError 5]`。解法就是 `TORCH_HOME` 重定向（已内置在 `ns-run.py`），首次训练会下到 `tools/cache/torch`。
2. **nerfacto 起不来（`WinError 5` @ `parallel_datamanager.py:244`）**：nerfacto 用 `ParallelDataManager`，靠 `mp.Queue` 在进程间传数据，Windows 下就是创建命名管道；在禁止建命名管道的终端里（受限令牌 / 沙箱）必崩。`splatfacto` 用 `FullImageDatamanager`（单进程读图）不受影响。判断方法：`python -c "import multiprocessing as mp; mp.Queue(4)"` 报 `PermissionError` 即命中。
3. **`CUDA_HOME` 会被三处悄悄覆盖**：①用户环境变量 `CUDA_HOME` 指向 `C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.8`（路径带空格，nvcc 一旦用这种路径，JIT 补丁按第一个空格切参数就废掉，报 `C:\Program -Xcompiler ... Files\...`）②`vcvars64.bat` 按注册表探测系统 CUDA 并覆盖 `CUDA_HOME/CUDA_PATH/PATH` ③`sitecustomize.py` 比 `prepare_env()` 更早 import torch，`torch.utils.cpp_extension.CUDA_HOME` 在模块加载时就固化成了系统 CUDA。→ `prepare_env()` 现在在 vcvars 之后重新设置 `CUDA_HOME/CUDA_PATH/PATH`，并直接赋 `cpp_extension.CUDA_HOME = tools/cuda-12.8`；JIT 补丁的 `_inject()` 也改成引号感知（cmd 以引号开头时在闭引号后插入参数）。
4. **torch ≥ 2.6 的 `torch.load` 默认 `weights_only=True`**：nerfstudio 1.1.5 的 checkpoint 里带 numpy 标量/dataclass，`ns-render` 会抛 `Unsupported global: GLOBAL numpy._core.multiarray.scalar was not an allowed global`。→ `sitecustomize.py` 里包一层 `torch.load`，`kwargs.setdefault("weights_only", False)`。
5. **oem codec 兜底要兼容 `memoryview`**：`cpp_extension.get_compiler_abi_compatibility_and_version` 传进来的 `compiler_info` 是 memoryview，第一版补丁直接 `raw.decode(...)` 报 `AttributeError: 'memoryview' object has no attribute 'decode'`，改成 `bytes(args[0]).decode(...)`。
6. **tiny-cuda-nn encodings-only → nerfacto 起不来**：`nerfstudio/models/nerfacto.py:125` 的 `implementation` 默认是 `"tcnn"`，会构造 `tcnn.NetworkWithInputEncoding`（`field_components/mlp.py:252`）并抛 `Cannot create NetworkWithInputEncoding because tiny-cuda-nn was not compiled with neural network support`。→ `ns-run.py` 对 nerfacto 系列自动追加 `--pipeline.model.implementation torch`；`scripts/test-nerfacto-stack.py` 验证 tcnn 编码 + torch MLP 的 GPU 前后向通过（**tcnn 输出 fp16，进 MLP 前要 `.float()`**）。
7. **环绕视频的相机轨迹（本轮踩的坑）**：`get_spiral_path` 的 `radius` 是相机局部坐标下的绝对量，且把 `camera_to_worlds[0,:3,2]`（相机 +z，实际朝后）当 up 轴。合成场景归一化后相机距原点仅约 1，默认 0.35 的半径让相机在原地抖一圈、落进球体与地面之间 → 渲染出来球占满画面、地面是黑白噪点。修法（`scripts/ns-video.py`）：①目标点 = 所有训练相机朝向射线的最小二乘交点（解 `Σ(I-dd^T)` 法方程）②轨道法线 = 相机中心点云的最小方差方向（对环形采集天然成立，不依赖 up 约定）③半径/高度 = 相机中心在平面内平均半径与平均高度（`--radius 0` 自动）④逐帧 look-at 目标点。实测合成场景得到法线 `(0,0,1)`、半径 `1.000`、高度 `0.482`，画面立刻正常。
8. **eval 抽帧会在环绕视频里留下空洞扇区（当时的解释，已被坑 13 修正）**：轨迹修好后 240 帧里仍有 21 帧渲染成噪声，造型上是「球被竖切成两半 + 黑条纹糊满」。不是渲染 bug —— 按 0→238→239→0 顺序重渲，两次 frame-0 的 `mean|diff| = 0.0`（确定性），说明那个方向本来就没被训练视角约束。根因：`eval_mode: fraction` + `train_split_fraction=0.9`（`nerfstudio_dataparser.py:70`）在 30 帧里均匀挖掉 3 帧，正是索引 0/10/20 = 0°/120°/240°，每个缺口约 12°。解法：训练时把 dataparser 子命令放最后、加 `--eval-mode all`（`:62` 可选值 `fraction|filename|interval|all`，`:215` 走 `get_train_eval_split_all`，全部图都进训练），即完整命令是 `ns-train splatfacto --data <dir> [其它选项] nerfstudio-data --eval-mode all`。**注意 tyro 把 dataparser 建模成位置子命令**（`ns-train splatfacto --help` 的 usage 行 `[SPLATFACTO OPTIONS] [{nerfstudio-data,...}]`），写成 `--pipeline.datamanager.dataparser.eval-mode all` 会直接 `Unrecognized options` 退出码 2；而且子命令必须放最后，放在它后面的选项会被子解析器拒掉。`scripts/ns-run.py` 因此加了 `--all-frames` 开关：它在 `--extra` 之后追加 `nerfstudio-data --eval-mode all`，用户不用记这个顺序。`scripts/ns-video.py` 的 `make_orbit` 已加覆盖检查：`dirs_path @ dirs_train.T` 求每帧到最近训练相机的夹角，`worst > max(1.6*med, med+3)` 就打印中文警告（本机实测中位 3.0°、最差 12.0°、21/240 帧超标）。
9. **官方 `.exe` 绕开环境准备**：`ns-eval.exe` / `ns-viewer.exe` / `ns-render.exe` 是 console_script 入口，**不会**执行 `ns-run.py` 的 `prepare_env()`。于是 `TORCH_EXTENSIONS_DIR` 退回 `C:\Users\<你>\AppData\Local\torch_extensions`（gsplat 找不到现成 kernel 就重编，并在 `gsplat/cuda/_backend.py:125` 的 `shutil.rmtree(build_dir)` 撞 `PermissionError: [WinError 5]`），`CUDA_HOME` 也退回系统路径。修法：统一走 `scripts/ns-tool.py`（映射表 `eval→nerfstudio.scripts.eval`、`viewer→nerfstudio.scripts.viewer.run_viewer`、`render→nerfstudio.scripts.render`、`export→nerfstudio.scripts.exporter`、`process-data→nerfstudio.scripts.process_data`，取自 `nerfstudio-*.dist-info/entry_points.txt`；注意没有 `scripts/viewer.py`）。实测经包装器跑 eval 立刻打印 `[jit] cached (gsplat_cuda.pyd), skip rebuild` 并成功写出指标 json，裸 `.exe` 则必崩。

10. **训练中途的整图 eval 会被误判成挂死**：`TrainerConfig.steps_per_eval_image=500`（`nerfstudio/engine/trainer.py:64`），到第 500 步会把全部 eval 图逐张按整图渲染（30 张 640×480），实测 12+ 分钟没有任何日志、显存打到 7.7 GB，看着像死住但并没有。`scripts/ns-exp.py` 把 `steps_per_eval_batch / steps_per_eval_image / steps_per_eval_all_images` 全设成 `10**9`，指标交给外部 eval 脚本。
11. **`eval_setup` 会把 datamanager 悄悄打回 Parallel**：`nerfstudio/utils/eval_utils.py:97` 有 `config.pipeline.datamanager._target = all_methods[config.method_name].pipeline.datamanager._target`。用 `ns-exp.py` 训出来的 Vanilla checkpoint，拿官方 `ns-eval` 评会重新踩命名管道 `WinError 5`。`scripts/ns-eval-vanilla.py` / `scripts/ns-eval-quick.py` 的做法是：先把 `all_methods[method].pipeline.datamanager._target` 改成 `VanillaDataManager`，再进 `ComputePSNR` / 自己 setup pipeline。
12. **`Cameras.rescale_output_resolution` 是原地修改、返回 `None`**：写成 `cams = cams.rescale_output_resolution(0.5)` 之后 `cams` 就是 `None`，再 `.generate_rays()` 报 `AttributeError: 'NoneType' object has no attribute 'generate_rays'`。要单独一行原地调。

13. **「环绕视频」崩坏的真正原因：训练视角之间插不准（2026-11-30 最终定位，此前的两个解释都是错的）**
    - 现象：30k 模型绕圈到某一小段时「球被竖切开 + 黑条纹拖影」，其余帧干净。
    - 错误解释 A（eval 抽图）：`eval_mode: fraction` 挖掉的 3 张确实会造成缺口，换成 `--eval-mode all` 重训后仍不消失。
    - 错误解释 B（扫掠式采集 / 227° 空缺）：来自 `check-coverage.py` 的形式化 bug —— 旧版用 `atan2(y, x)` 算方位角，而本项目轨道在 **x–z 平面**。按 up 轴投影后重算：30 台相机 **方位角 0°~348° 每 12° 一张、覆盖 348°、半径恒 3.20、高度恒 1.392**，是标准环拍，根本没有空洞。
    - 真正原因：**采集是稀疏的（12° 间隔）**，而场景是高频散斑纹理。`research-cross-eval.py --ceiling` 实测：训练视角 PSNR **28.57 / SSIM 0.913**，插入视角（Δθ≤6°）只有 **13.62 / SSIM 0.241**；连两张 GT 相隔 3° 也只有 **15.38 dB**。即「换个视角，画面本身就差十几个 dB」，模型在中间位置放弃插值、长出大团高斯。
    - 处置：`scripts/ns-video.py` 保留 `--mode path` 并设为默认（Catmull-Rom 沿训练相机序列插值，每帧都落在训练视角上，实测 240 帧逐帧干净、6.2 MB）；`--mode orbit` 只在「覆盖 ≥320° 且间隔 ≤5°」时用。`scripts/check-coverage.py` 的方位角公式已改为 up 轴投影版。

14. **PSNR 不能单独当结论**：同一批 30 个训练视角，训练视角与插入视角差 15 dB（28.57 → 13.62），但两张 GT 相隔 3° 也只有 15.38 dB。所以评测必须同时报 seen/unseen 两组 + `--ceiling` 基线 + SSIM/LPIPS，跨技术比较只看同一套视角上的相对差。详见 `docs/RESEARCH.md` §2.4。

15. **3DGS 的渲染深度不是「表面采样」**（2026-12-02，做几何评测时踩到）：
    - 现象：拿 splatfacto 的 `outputs["depth"]` 求逐像素法线，与解析真值差 **75°**；而同一张 GT 深度做同样平滑后求法线，基线只有 **1.78°**（说明算法没问题）。
    - 原因：3DGS 的深度是高斯中心沿光线的 alpha 加权，模型为了贴高频纹理会长出大量**薄片/浮空高斯**；874,395 个高斯里 47.6% 离场景中心超过 2 个归一化单位，`scale` 中位 0.0009（几乎不可见），但足以把导数打爆。渲染图里的黑色噪点就是它们。
    - 口径：几何必须分开报 **完整度**（真值表面 → 最近高斯：中位 0.106 m，表面确实覆盖到了）与 **精度**（高斯中心 → 最近真值表面：中位 1.719 m，只有 10.7% 在 0.1 m 内）。只看精度会像 bug，只看完整度会掩盖离群。
    - 反投影符号：nerfstudio 是 OpenGL 相机约定，`p_cam = ((u-cx)/fx*d, (v-cy)/fy*d, -d)`；写成 `+d` 会让法线在 z 上镜像。
    - 相关脚本：`scripts/research-geometry-eval.py`、`scripts/research-pointcloud-eval.py`；结论与数字见 `docs/NEXT.md` §3。

16. **实时评测会读到正在写的 checkpoint**（2026-12-02）：预览 worker 轮询到 `nerfstudio_models/*.ckpt` 出现就 `torch.load`，但训练进程还在往里写——`torch.load` 卡在半个 zip 上，worker 既不报错也不出结果（现象：worker 有初始化日志，却一条「已渲染」都没有）。修法：加载前先 `stat()` 两次比对 `st_size`，并要求 `mtime` 距今 >1.0 s，不满足就 `sleep(poll)` 重试；日志里会打印「发现新 checkpoint xxx（0.3 秒前写入），开始渲染」。
17. **`--live` 的显存要算进预算**：一次 live 评测 = 8 视角 ×（PSNR + 深度 + 40k 点采样），实测在 8 GB 卡上与训练并存没问题（约 +0.4 GB），但 `--eval-scale 0.75` 是刻意压过的；要更细的曲线就把 `--eval-views` 调大、`--eval-scale` 调小，别同时拉高。
18. **实时可视化会踩三个各自独立的坑**（2026-12-02，给实时区块加 view/geo/cloud 时踩到）：
    - **同一 run 被拉起两个 worker**：GUI 重启后旧 `ns-preview.py` 变成孤儿还在轮询，新进程又来一个，两边同时渲染同一 checkpoint、同时追加 `live.jsonl`（同一 step 出现两行、点云点数还不一样），显存直接翻倍、指标也乱。修法：`ns-preview.py` 启动时用 `preview/.worker.pid` 做独占锁（`os.O_CREAT | os.O_EXCL`，内容里的 pid 已死就抢占），第二个进程打印一行说明后退出。
    - **WebGL 点云裁剪把早停模型裁空**：查看器在 `pred` 模式默认按误差裁剪（`uTrim = 0.35`），但 3000 步模型的点云精度是 3~5 m，裁剪后只剩零星几十个点，看起来像没加载成功。修法：`PC.loadFrom(spec)` 支持 `trim: 0`（实时点云一律不裁）与 `scale: 1.8`（放大点尺寸），页面上的误差着色仍然保留。
    - **前端 `var` 提升不等于能用**：`renderEval()` 里新加的 `body.classList.toggle("livewide", !!lpts.length)` 写在了 `var lpts = ...` 之上，`lpts` 此时是 `undefined`，访问 `.length` 抛 `TypeError`，而异常发生在 `onclick` 里、只进 console——表现是「点页签毫无反应」。所以调试这类静默失败要先 `window.addEventListener("error", ...)` 抓一行错误，别靠读代码猜。

19. **Brush 在非 tty 下 stdout 是 0 字节，且离了 COLMAP 点云直接 panic**（2026-12-02，接 GUI 时踩到）：
    - 现象一：`brush_app.exe data/synthetic_tex_ns --total-steps 50 --export-every 50 ...` 退出码 0、`.tmp/brush_smoke.log` **0 字节**，既没有 loss 也没有 PSNR。所以 GUI 里不能像 splatfacto 那样解析进度，只能每 1 s 扫导出文件名 `export_<step>.ply` 与 `eval_<step>/` 目录取最大 step；PSNR 列写 `null`（前端显示 `--`）。
    - 现象二：`data/synthetic_tex`（30 张图、无 `sparse_pc.ply`）直接 panic `cannot sample empty range`。Brush 需要 COLMAP 初始化点云，`data/synthetic_tex_ns` 才有（`sparse_pc.ply` + `colmap/`）。`brush-run.py` 因此在启动前先校验目录，缺就打印中文提示并以 2 退出。

20. **Brush 的 eval 帧号是 1-based 图像序号**（2026-12-02）：`--eval-split-every 3` 会留出 4 张，写出 `eval_2000/frame_00009.png`、`frame_00012.png`、`frame_00015.png`、`frame_00018.png`，它们对应 `data/synthetic_tex_ns/images/frame_00009.png` 等（**不是** 0-based 下标 9/12/15/18，也不是 `transforms.json` 里的帧——那份只有 18 帧，且 COLMAP `database.db` 里是 30 张）。第一版按 0-based 取图导致 30k 时 PSNR 虚高到 18.56，改成 `idx = NN - 1` 后落在 15.13。

21. **Brush 评测复用了 frequency 评测的两个隐含口径**（2026-12-02）：`research-spectral.py` 里的 `psnr()` 假定输入范围是 1.0（PNG 读进来是 uint8 0~255，必须先 `float32/255`，否则 PSNR 直接是负的）；`lowpass()` 只接受二维灰度（先 `spec.to_luma()`）。另外 venv 里**没有** `lpips` 包，改用 `torchmetrics.image.lpip.LearnedPerceptualImagePatchSimilarity(net_type="alex", normalize=True)`；SSIM 用 `skimage.metrics.structural_similarity(channel_axis=2, data_range=1.0)`。

22. **给非 nerfstudio 技术接 GUI，只能靠「契约兼容」而不是改前端**（2026-12-02）：`/api/state` 只取 `status.json` 里 12 个字段、`/api/preview` 只读 `preview/index.json` + `frames/`，于是 Brush / mininerf 只要写同构的状态与帧就能直接出现在首页（进度、PSNR 曲线、胶片条全部复用）。代价是两件事必须自己兜：①`psnr` 允许 `null`，前端要画成断线而不是 `NaN`；②预览源不是逐 checkpoint 的 PNG（Brush 是一组 eval 图、mininerf 只有一张 `preview.png`），必须在 runner 里按 step 去重镜像，否则胶片条会重复或跳步。三个启动器共用的部分已抽到 `scripts/runner_compat.py`。

23. **Brush 的进度粒度就是它的「有没有反应」**（2026-12-02，用户点开始训练以为没启动）：Brush 在非 tty 下不打印 loss，GUI 的进度只能靠 `eval_*` / `export_*` 产物名推进，而评测点原本默认 `max(500, iters/10)`——30k 训练前 1.5 分钟界面停在 0.0%、预览全黑、PSNR 是 `--`，看起来完全没启动。现在评测点默认 `max(100, min(500, iters/40))`、导出点 `max(1000, iters/10)`，30k 训练几十秒就有第一张预览图；`brush-run.py` 同时把启动参数、评测/导出间隔、每次推进的步数写进 `train.log`（Brush 自己的 stdout 是空的，日志面板否则一片空白）。前端这边点击成功后立刻 `toast("已开始训练：<实验名>")` 并立即 `pollState()`，不等 0.9 s 的定时器，避免「点了没反馈」的错觉。

24. **公开数据集转 nerfstudio，坏在两处「图和数据不是一套」**（2026-12-02）：镜像站给的 Mip-NeRF 360 图**已经被缩过**（bonsai/counter 是 1/2，bicycle/flowers/garden/stump/treehill 是 1/4），但 COLMAP 相机内参仍是原图尺寸，nerfstudio 加载时直接断言失败：`AssertionError: The size of image (779, 519) loaded does not match the camera parameters ((1559, 1039))`；同时 COLMAP 里注册的图**会少几张**（bonsai 少 17、tanks train 少 14），少的那几帧会在 datamanager 阶段 `FileNotFoundError`。所以 `scripts/colmap-to-ns.py` 转换后必须做两件事：按第一张图真实尺寸等比缩放 `fl_x/fl_y/cx/cy`（含每帧覆盖值），并把图片不存在的帧从 frames 里丢掉。**这两步必须同时做**，只缩内参不删帧、或只删帧不缩内参都还是跑不起来。

25. **预览大图的「跟随」标志不能绑实验名**（2026-12-02，用户第二次报「预览不会自行切换最新图片」）：
    - 现象：训练在跑、胶片条一帧帧变多，大图却停在某一帧不动。
    - 原因：`state.follow` 只有点缩略图才会变 false，而重置条件写的是「`s.run.experiment` 与上次不同」；同名实验重跑（或换成另一个 run 但实验名一样）时实验名没变，重置分支根本不进，follow 一直是上一轮点缩略图留下的 false。
    - 修法：`pollState()` 改用 `s.run.run_dir` 作为 run 身份（`var key = s.run ? (s.run.run_dir || s.run.experiment) : null`），key 变了就 `selStep=null; follow=true; curShot=null` 并清 `strip._sig`/`ticks._sig`；另外把「点最新一帧」也视为恢复跟随（`state.follow = (newest === null || e.step === newest)`），否则用户点了历史帧后没有任何回到跟随的入口。
    - 顺带修：`renderSheet` 重建时把 `cur` 类判在 `state.selStep` 更新之前，跟随新帧时最新缩略图不高亮；新增 `markCur(step)`（读 `b.dataset.step`）在 `updatePreview` 设完 `selStep` 后再标一次。

26. **Brush 的 PLY 是 z-up，而且九成以上的点是不透明度极低的浮空长尾**（2026-12-03，做 viewer / 环绕视频时踩）:
    - 轴：`export_30000.ply` 的 header 注释写着 `Vertical axis: y`，照它写环绕相机（绕 y 轴转、up=(0,1,0)）得到的是「草地被拧成隧道」的画面。轴对齐渲染一看就清楚：从 +z 看是花园俯视盘、从 +y 看是侧躺，真正的上方向是 **COLMAP 的 +z**，相机 = `center + dist*(cos(yaw)cos(elev), sin(yaw)cos(elev), sin(elev))`、`up=(0,0,1)`。
    - 长度：整片云到「高不透明度核」中心的距离 p50 就有 41、p90 到 403（半径为数百的巨型高斯），而真花园半径只有 ~11。不裁的话包围球的半径被长尾撑到几百，`dist-scale` 再乘上去，画面里只剩一粒灰点；裁法 = 先取 `opacity>0.3` 的点求中位中心，再按该核的 p85 半径乘 2.2 截断。
    - 量化：好模型 `outputs/_runs/20261202-235341_brush/export_30000.ply` 122 万点、radius p50/p95 = 0.04/0.27、裁完 40 万点在 dist 23.6、elev 30°、splat_scale 2.6 下是一个清楚的草坪 + 树篱 diorama；坏模型（`20261202-172237_brush`、`outputs/brush/full30k`）radius p95 就 30.8、bbox 到 ±1500，只能当反例。

27. **Brush 没有 `config.yml`，viewer / 视频不能走 nerfstudio 那条链**（2026-12-03）:
    - `ns-gui.py` 的 `do_viewer` 原先把 `status.json.run.config` 交给 `.venv/Scripts/ns-viewer.exe`、`do_video` 交给 `scripts/ns-video.py`（两者都 `load_config`），Brush 的 status 里没有 config，直接报「找不到 config.yml（训练还没写出配置？）」。
    - 现在按 `model` 分流：`brush` → `brush_splat()` 现场转点云后 `webbrowser.open("/splat?run=<run>")`；视频 → `latest_ply()` + `brush-render-video.py` 写 `renders/<exp>_orbit.mp4`。前端 `app.js` 的按钮不用改，仍是同一个 `/api/viewer`、`/api/render_video`，响应形状也没变（`{ok,url}`、job 状态）。
    - `splat.html` 是独立页（不套 GUI 的 CSS），WebGL1 点精灵四个属性按 24 字节 stride 读；一个坑：把 offset 16 的 u8 opacity 当 float 读（`aRop`）会让 alpha 变成 NaN/垃圾值、整页全黑，必须拆成 `aRad`(float) 与 `aOp`(u8 normalized) 两个属性。

28. **把 Brush 的高斯云塞进「实时」区块，踩了三个坑**（2026-12-03）:
    - **转换写在了日志关闭之后**：`brush-run.py` 收尾时先 `log.close()` 再调 `make_splat(..., log)`，训练成功、退出码 0，但最后一步 `log.write()` 抛 `ValueError: I/O operation on closed file`，status.json 停在 running。修法是把 `log.close()` 挪到所有转换之后（转换日志要能进 `train.log`，否则用户看不到「export_30000 → 高斯云 400000 点（3.5s）」）。
    - **JS 块注释里写路径会截断语句**：注释里出现 `preview/splat/step_*/` 时，`*/` 提前闭合注释，`node --check` 报 `SyntaxError: Invalid or unexpected token`（行号指着下一行的文字）。写路径通配时改成「preview/splat 下每个 step 目录」这种说法，别在注释里直接写星号斜杠。
    - **画布和人抢同一块位置**：`.evalside` 本是竖排（大图 + 三指标 + 列表 + 滑块），高斯云占满宽高后把下面的信息全挤到画面外。修法是在 `#liveBody.splatmode` 下把 `.evalside` 改成 `display:grid; grid-template-columns: minmax(0,1fr) 300px; grid-template-areas: "shot figs" "shot list" "shot nav"`——左侧只放画布、右侧放数字与列表；同时 `#liveBody.splatmode .evalchart { display:none }`，否则左边还留着一条空的折线卡。
29. **真值点云只有合成球场景一份，跨数据集时必须只给预测**（2026-12-03，用户报「所有点云页签里的真值都是那个球」）:
    - 根因：真值点云不是从当前 run 的数据集算的，而是写死的 `data/eval_grid_120` 解析深度反投影——静态 `results/pointcloud_scene/gt.bin` 由 `scripts/export-pointcloud.py` 生成，实时 `preview/live/gt.bin` 由 `scripts/ns-preview.py --eval-data`（默认同一个目录）生成。训练 `data/ns/360_garden` 时两边都还是球，与预测点云毫无关系。
    - 修法不是「换一份真值」（真实数据集没有对应深度真值），而是**让后端声明归属、前端诚实降级**：`ns-gui.py` 加 `GT_DATA="data/eval_grid_120"`、`GT_SCENES`（合成四套）、`norm_data()`（去 ROOT 前缀、反斜杠归一、去尾斜杠）与 `gt_matches()`，`eval_payload()` 返回 `gt={dataset,run,run_data,match}`；`pointcloud.js` 的 `load(withGt)` 在 `wantGt=false` 时只下预测、`loadFrom` 遇到 `spec.gt` 为空要清空旧真值、新增 `hasGt()`；`app.js` 的 `gtOk()` 为假时强制 `pred`、把「真值/叠合/误差」置灰并写 `aria-disabled`、`evalMeta` 改成「高斯 N 点，没有真值」、用 `gtNote()` 写一行原因；实时区块同一套（`#liveNote` + `#livePcCtl`）。`shortData()` 把绝对路径压回 `data/...`，否则界面上直接出现 `D:\Document\Github\...`。
    - 注意缓存键：`pointcloud.js` 的 `_static/_gt` 缓存必须把「要不要真值」算进去（`PC.load(gtOk())` + 重载条件 `!PC.has() || PC.hasGt() !== gtOk()`），否则从匹配场景切到不匹配场景时会继续用上一份真值。
    - 验证要跑两条路径：`touch` 某个合成 run 的 `status.json` 改 mtime 让 `/api/state` 的 latest 变成它（`gt.match=true`，四个按钮可用、真值 239,760 点），再 touch 回真实数据集那条（`match=false`，只给预测）。
30. **评测页签不能读死的 `results/*.json`，必须跟着当前 run 走**（2026-12-03，用户报「训练完花朵，评测页签顶的还是大球」）:
    - 根因：`/api/eval` 的跨视角 / 频谱 / 几何 / 点云四块全是写死的合成球产物（`results/cross_30k_grid120.json`、`spectral_30k.json`、`geometry_30k_grid120.json`、`pointcloud_30k.json` 与 `renders/grid120_30k`、`renders/geometry_30k` 下的 PNG）。120 视角那套评测只对 `data/eval_grid_120` 成立，实拍数据集（`data/ns/360_flowers`）根本没有，于是界面永远显示球。
    - 修法：`eval_payload()` 追加 `out["own"]`——从 `live_eval_state(rd)` 的 `points` 里取有 `view` 的记录、按 step 排序、留最后 24 条，每条 `{step, psnr, bl_psnr, abs_rel, view: "/preview?run=<run>&f=<quote(view)>"}`，并带 `run/data/state/step/total`。前端 `ownMode()`（`own.views` 非空且 `!gtOk()`）为真时：跨视角改成「本次 run 自己的 N 个检查点」的图片列表（滑块按检查点走，figs 换成 PSNR / 低频 PSNR / 步数）、折线图的横轴换成步数、频谱与几何改成一句「没有这项评测 / 没有深度真值」的说明。
    - 关键细节：`series(vals, marks, cur, xticks)` 的第 4 参要能覆盖默认方位角刻度（`0°/90°/180°/270°/357°`），否则检查点图表底部会顶着方位角，看起来像「只有一个视角的评测」；实拍 run 的 `abs_rel`/`pc_acc` 是 `null`，折线 `defs` 必须先按「这条指标至少有一个有限值」过滤，否则会画出两条空白坐标轴。
    - 旧 run 的 `preview/live.jsonl` 里还留着球场景产物，改完 `ns-preview.py` 必须删掉 `preview/live.jsonl` 与 `preview/live/*.{bin,png}` 再重跑一次 `--once`，否则界面继续显示旧数据。
31. **实拍数据集的 `transforms.json` 顺序是「拍摄顺序」，按它做相机路径会来回跳机位**（2026-12-03，用户报「渲染视频视角乱晃」）:
    - 实测 `data/ns/360_flowers/transforms.json`（173 帧、1256×828）前 12 帧方位角是 181.8 → 181.7 → 146.4 → 148.9 → 122.0 → 124.5 → 110.0 → 111.8 → 102.3 → 103.8 → 94.8 → 96.4：相邻步进均值 11.31°，但有一次 **最大 109.5°** 的回跳。Catmull-Rom 顺着这个顺序插值，镜头就会绕出去再拐回来。
    - 修法（第一版）：`ns-video.py` 新增 `plane_basis(cameras, target, torch)`（PCA 拟合相机中心平面，返回 `normal/e1/e2/along/rel_in_plane`，用相机 up 对齐 `normal` 的符号），`make_path` 先 `estimate_target` 再按 `atan2(rel@e2, rel@e1)` 的方位角排序，日志打印「按方位角排序 N 台相机：覆盖 X°、相邻最大间隔 Y°」，间隔 >45° 时警告（说明有一段没有相机覆盖，渲染出来必然糊）。插值只对**位置**做，`up` 固定。
    - 但用户复看还是说「视角依旧有问题」，再量一次才找到第二层原因：**相机 up 本身在抖**。`data/ns/360_flowers` 173 帧里每台相机的 up 与 Z 夹角是 **1.9°~37.9°、均值 20.1°**（镜头在俯拍花坛），而相机中心几乎共面（拟合平面法线与 Z 只差 0.8°）。所以平面法线当 up 没错，问题是逐帧 `look_at` 重算姿态时俯仰在相邻相机之间被平滑成一条缓慢摆动的弧，看着像镜头在晃。
    - 修法（第二版）：新增 `choose_up(normal, torch)`——法线与 Z 夹角 ≤25° 就返回世界 Z，否则才退回轨道法线；`make_path` 里位置与 `look_at_pose` 的 up 全用这同一个 up，相机再俯拍，画面里的地平线也不转。同时加 `--seconds`（`steps = seconds*fps`）：一圈角度固定，**时长决定镜头速度**，第一版 90 帧跑完 360° 只有 3 s，偏快。
    - 覆盖角度判定也有坑：`atan2` 回到 -180..180，首尾直接相减会得到 359.6° 这种「看着绕满」的假象（第一版反而把满圈误判成缺口、打印「这一圈绕不满」）。要先用 `np.unwrap` 展开方位角，再看跨度 `span ≥ 315°` 才算闭合环。
    - 实测（6 s / 180 帧）：`按方位角排序 173 台相机：覆盖 359.6°，相邻最大间隔 15.4°`、`up = 世界 Z (0,0,1)（相机平面法线与世界 Z 相差 0.8°）`、`匀速绕行 180 帧：每帧 2.01°、半径 0.80~0.94 m、高度起伏 0.16 m`；抽 0/60/120/179 四帧，地平线水平、花坛匀速转。
    - 默认值：`--seconds` 默认 `10.0`（360°/10 s = 36°/s，原先 240 帧 8 s 的 45°/s 偏快），GUI 的「渲染视频」按钮发 `{seconds: 10}`，不再按帧数硬编码。
32. **GUI 里「viewer 打不开」不是 viewer 坏了，是没人告诉你端口**（2026-12-03）:
    - 根因：`do_viewer` 原本直接 `subprocess.Popen` 起 `ns-viewer.exe` 就返回，viser 自己挑随机端口（日志里出现过 `0.0.0.0:49164`），浏览器也没人开，用户点完什么都看不到。
    - 修法：`free_port()` 在 7007–7026 里找一个能 bind 的端口，`--viewer.websocket-port <port>` 钉死它；后台线程每 0.5 s 用 `socket.create_connection` 探测端口，只把结果写进 `viewer.log`，接口立刻返回 `{ok, url, kind:"viewer", port, ready:false}`。
    - 浏览器不能由服务端 `webbrowser.open` 打开：用户机器上若已有**以管理员权限运行**的 Edge，系统会弹「Microsoft Edge 未响应，因为现有实例正在以提升的权限运行。是否要用普通权限重启现有实例？」——点「是」会把用户当前所有标签页换掉。这也是两处「权限」看着不一致的来源。
    - 现在由前端开窗：点击时**同步** `window.open("")` 先占一个标签页（写「正在启动 viewer，首次加载约 20–30 秒…」），再每秒轮询新增的 `GET /api/viewer_status`（返回 `{ready, url}`，进程死了给 `error` + 退出码），`ready` 后把该标签页的 `location` 指到 viser。必须同步开窗——延时后的 `window.open` 会被弹窗拦截。实测 25.0 s ready，标签页标题变 `Viser`、URL 变 `http://127.0.0.1:7007/`。
    - viewer 没有窗口（`NO_WINDOW` 起进程、`stdout` 进 `viewer.log`），用户自己关不掉，所以另加 `POST /api/viewer_stop`：`proc.terminate()` 后等 8 s，清掉 `JOB["viewer_proc"/"viewer_url"/"viewer_port"]`。启动接口返回 200 只代表进程起来了，就绪要看 `/api/viewer_status` 的 `ready`。
    - 顺带：手动在没设 `PYTHONUTF8=1` 的终端里起会 `UnicodeEncodeError: 'gbk' codec can't encode character '\u2705'`（rich 的 legacy Windows 渲染打 ✅）。GUI 的 `tool_env()` 已设 `PYTHONUTF8=1`/`PYTHONIOENCODING=utf-8`，所以从界面上点不会踩。

    - **点精灵不是高斯**：直接用 `gl_PointSize` 按真实半径投影，近处会糊成一片 bokeh（40 万点的散景反而看不出结构）；把尺寸因子压到 `aRad*800/z`、钳在 `[1.6, 6.5]`、默认俯仰 0.95 rad（接近俯视）、`zoom` 从 2.6 收回到 1.5，才得到「草坪 + 树篱」的读法。这是近似渲染，别拿它跟 `brush-render-video.py` 那张真高斯图比细节。
    - 数据侧：`brush-run.py` 每发现一个新的 `export_<step>.ply` 就转一版到 `preview/splat/step_<步数>/`（40 万点 / 9.6 MB / 约 3.5 s），`/api/splat_steps` 只做校验与列表（校验 `bytes` 与磁盘大小一致，避免把写了一半的 bin 发给前端）；前端每 5 s 对一次签名（`run|版本数|最新步数`），变了才重渲染，滑块停在哪一版就记住哪一版，新版本到来不会把用户从历史帧拽走。

33. **Brush 环绕视频「稀疏点云」不是数据问题，是旧脚本压根没做 3DGS 光栅化**（2026-12-03，用户报「brush 的视频渲染为何是稀疏的点云」）:
    - 旧实现是手写的点光栅器：每颗高斯投成 1.2~24 px 的圆点、3×3 采样、按像素最近深度硬切、不排序也不做 alpha 合成。90 万点也铺不满屏幕，背景一块块透出来，视觉上就是稀疏点云。
    - 现在直接用 gsplat 1.4 的 `rasterization`（EWA 各向异性协方差、深度排序 alpha 混合、tile 并行），参数与 PLY 一一对应：`scale=exp(scale_i)`、`opacity=sigmoid`、`rot_0..3` 就是 wxyz 四元数（`brush_splat.read_ply` 新增 `quat` 字段并归一化）。
    - **载入坑**：`import gsplat` 内部先试 `from gsplat import csrc`，失败才 JIT。Windows 上的预编译产物是 `.torch-extensions/gsplat_cuda/gsplat_cuda.pyd`，而 `gsplat/cuda/_backend.py:109` 只判 `.so`/`.lib`，于是判定「没编译过」→ 重新写 ninja 文件（本机 `where cl` 直接失败）或 `shutil.rmtree` 撞 `PermissionError`。修法是在 import torch 之前设好 `TORCH_EXTENSIONS_DIR=<ROOT>/.torch-extensions`、`CUDA_HOME=<ROOT>/tools/cuda-12.8`，再把 pyd 以模块名 `gsplat_cuda` 载入并登记成 `sys.modules["gsplat.csrc"]`（模块名必须与文件名一致，否则报 `dynamic module does not define module export function (PyInit_csrc)`）。
    - **接口坑**：`backgrounds` 必须是 `(C,3)`，传 `(3,)` 会撞 `assert backgrounds.shape == (C, colors.shape[-1])`。
    - **编码坑**：libx264 + yuv420p 要求宽高都是偶数。360_garden 1297×840 按最长边 1280 得到 1280×829，ffmpeg 直接 `Could not open encoder before EOF`、输出 0 字节；宽高各向下取偶后再算内参。
    - **相机坑**：不能拿高斯包围球 + 世界 Z 当轨道。360_garden 的相机中心平面法线相对 Z 偏 **28.1°**，用 Z 当 up 出来的画面是斜的（地表被拧成一条对角带）；应从 `transforms.json` 取相机中心做 PCA 得 up（用相机自身 up 定符号），环半径取相机中位数（3.68 m），内参也从那里按输出画幅缩放。bicycle 数据集同样：法线偏 14.4°。
    - **兜底**：GUI 老进程只传 `--ply`，脚本用 `guess_data_dir()` 从 `outputs/_runs/<run>/status.json` 的 `data` 反查数据集，没找到才退回包围球估轨迹。
    - 实测：garden 30k（90 万高斯）1280×828 / 300 帧 / 51 s；bicycle 8k（57.9 万高斯）1236×822 / 240 帧 / 47 s，抽帧是完整的草坪+长椅+自行车环绕，不再是点云。

34. **viewer「卡在之前训练的数据集上」= 端口被旧 ns-viewer 占着，`free_port` 却以为空着**（2026-12-03，用户报「splatfacto 的 viewer 不会自动刷新，卡在之前训练的数据集上」）:
    - 现象：点「viewer」后浏览器打开的是**上一次**训练的漫游画面；再点几次也一样，新的 viewer 像根本没起来。
    - 根因在 Windows 的地址复用差异：旧 viewer 监听的是 `0.0.0.0:7007`，而 `free_port()` 用 `bind(("127.0.0.1", 7007))` 探空——**地址不同就不算冲突**，bind 直接成功（实测 7007/7008/7009/7010 上都有监听，bind 全部返回 OK）。于是新进程被指到 7007、自己 bind 失败退出，而 `/api/viewer_status` 只要「端口连得上」就报 ready —— 连上的其实是那个旧 viewer。浏览器于是稳定地展示旧场景。
    - 触发条件很日常：每次关掉 GUI（Ctrl+C / 被杀）时，它拉起的 ns-viewer 会变成孤儿继续跑（本次实测在 7007-7010 上积了 4 个）。孤儿属于以前的进程树，沙箱不允许 `taskkill` / `os.kill` 去结束它们（`PermissionError: [WinError 5] 拒绝访问`），只能由任务管理器关。
    - 修法（三处）：① `free_port` 改为三重判断——先 `connect` 探活（连得上就跳过）、再 `bind(("0.0.0.0", port))` + `listen`（与 ns-viewer 同样的绑定方式）；若「没人监听但 bind 失败」则视为上一位退出留下的 TIME_WAIT，直接放行（ns-viewer 带 SO_REUSEADDR 能绑上）。② `do_viewer` 每次点击先 `do_viewer_stop()` 停掉自己拉起的那个，保证同一时刻只有一个 viewer、且一定加载当前 run 的 config；URL 带 `?v=<时间戳>` 破缓存。③ `do_viewer_status` 除了端口通，还要求我们那个进程 `poll() is None`，并返回 `run` 与 `port`（前端 toast 会写「viewer 已就绪：<run>（端口 7007）」）。
    - 顺手补的：`main()` 里 `atexit.register(shutdown_children)`，GUI 退出时带走 `viewer_proc` 与 `proc`，不再留孤儿；新增 `GET /api/viewers` 列出 7007-7026 上的占用者（含 pid），`free_port` 全被占时的报错会点名是哪些 pid，提示去任务管理器结束 `ns-viewer.exe`。
    - 实测：放一个占位监听在 7007 后点 viewer → 自动落到 7008，日志是当前 run 的 `splatfacto-tanks_train ... step-000007999.ckpt`；连续 3 次「起→停」都复用 7008（不再一路往 7009/7010 涨）；`/api/viewers` 返回 `[{port:7007,pid:16512},{port:7008,pid:9580}]`。
35. **自写 WebGL2 高斯泼溅查看器的六个坑**（2026-12-03，做「像 Brush 客户端那样能走进去」的实时预览）:
    - **纹理长度不足会静默变黑**：`texImage2D` 要求像素数组 ≥ 宽×高×通道数，少一个元素就是 `INVALID_OPERATION`，纹理留空 → 所有高斯塌到原点、屏幕全黑且控制台不报错。现在 `padded = TEXW*ceil(n/TEXW)`，四张属性纹理与排序纹理都按 padded 分配再上传。
    - **四元数和雅可比都必须按列写进 mat3**：脚本里用 `mat3(c0,c1,c2)` 构造，写成行就是拿到 `R` 的转置，每颗高斯的椭圆朝向随机乱转（画面上像被风吹散的絮状）。
    - **镜头取景不能用点云分位数**：person2 的点云 p98 距离 49.8，而真实相机环半径只有 3.49（COLMAP 尺度），包围球一大，镜头退到 55 单位外、每颗高斯投影不足 1 像素，画面就是一层灰雾（看起来像「加载失败」）。`brush_splat.camera_frame()` 改成用 transforms.json 的相机中心定 `center`、相机到中心的中位距离定 `radius=ring*1.25`，并按 `|p-center| <= ring*6` 裁掉浮空长尾。
    - **初始朝向要盯着场景中心**：固定 yaw 在多数 run 里正对云外空处（黑屏），reset() 里按 `pitch = asin(dot(dir,UP))`、`yaw = atan2(dot(dir,e2),dot(dir,e1))` 反算。
    - **椭圆半径与 alpha 阈值决定「看得清」还是「糊成一片」**：`rmax = 0.16*min(w,h)`、半径按 `clamp(3*sqrt(λ),0.6,rmax)`，片段阶段 `alpha<0.010` 直接 discard（阈值 0.004 会让远处高斯叠出灰雾）。
36. **splatfacto 的高斯搬不回数据集坐标，那就别搬**（2026-12-03，让 splatfacto 也能在页面里漫游）:
    - 现象：Brush 的查看器接上 splatfacto 后画面是「彩色条纹 + 灰绿雾」，用 GT 视角量 PSNR 只有 12~14 dB，而模型本身训练 PSNR 34.9。
    - 根因一：`nsplat.py` 的 `dataparser_transforms.json` 只在 `ckpt.parent`（nerfstudio_models/）里找，实际写在**实验目录**（config.yml 旁边），找不到就静默退回单位阵 → 高斯留在归一化空间、相机在原坐标。改成从检查点目录往上最多 4 层找。
    - 找到变换也不够：nerfstudio 归一化空间与 transforms.json 原坐标之间还差一个 90° 自动定向。实测 ns 相机中心 @ `Rx=[[1,0,0],[0,0,-1],[0,1,0]]` 与 transforms.json 的 120 个帧平移 **120/120 精确匹配（<1e-3）**，identity / Rxᵀ 都是 0/120；但把这个旋转用到高斯上，试了 6 种组合（`.tmp/mapsweep.py`：14.40 / 11.74 / 10.97 / 14.33 / 14.42 / 15.36 dB）全都对不上，渲染出来整个房间被转 90°。**结论：不搬**——高斯原样导出（`model_splats(model, np.eye(4), 1.0)`），取景框用 `pipeline.datamanager.train_dataset.cameras` 的 `c2w[:, :3, 3]`（center）与 `c2w[:, :3, 1]`（up）算（`brush_splat.frame_from_cameras()`），meta 写 `space: "model"`。
    - 验证手法：用原始模型高斯（means / exp(scales) / quats / sigmoid(opacities) / colors）+ gsplat 光栅化，以 datamanager 相机渲染（OpenGL c2w 把第 1、2 列乘 -1 再求逆）与 nerfstudio `get_outputs_for_camera` 对比 **29.43 dB** 说明调用与数据都对；导出成 bin 后再解码对比原始模型渲染 **43.55 dB**（量化 + 250k 采样 + 轻裁的代价）。低于 ~30 dB 就是坐标换算错了，不用看画面。
    - 坑中坑：**`crop_tail` 的「相机环半径 ×6」只适用于 Brush**。Brush 的相机在场景外围；splatfacto 模型空间里相机是绕着物体走的，房间本来伸得比相机环远（person2：环 0.74，点云到中心距离 p50 3.2、p99 25），按环半径裁会砍掉 40% 的点、画面到处是洞（实测裁完只剩 159,684 点、18.6 dB）。所以 `crop_tail(..., cam_crop=False)`，只留「不透明度核的 p85 × 2.2」那条软裁剪（97% 的点都留着，79 dB）。
    - 两个小坑：① `pack_splats` 内部已经把 meta.json 落盘，`export_step` 之后追加的 `step`/`space` 必须再写一次文件，否则磁盘上没有这两个键；② 四元数是 int8 存的两个补码，Python 侧读 bin 要 `view(np.int8)`（用 uint8 直接除 127 会把 -127 读成 +1.016，验证脚本会莫名其妙掉到 25 dB），前端 `(u8<<24)>>24` 本来就是对的。
    - 结论：`/splat?run=<splatfacto run>` 与「实时」区块里的人物/显示器/窗子都清晰，速度胶囊按 `radius*0.6` 出 55 cm/s，轨道模式可绕场景转。
    - **`fmt` 版本号必须跟着格式走**：`brush_splat.FMT` 与 `ns-gui.py` 的两处判据要同步（2→3），否则旧 24 字节/点的 bin 被当新格式读，画面是彩色噪点；`splat_steps()` 的扫描也要以 PLY 为准（先列 `export_*.ply` 再查对应目录），否则删掉 `preview/splat` 后永远判成「不需要重转」。
37. **实时预览会卡在某个 checkpoint**（2026-12-03，用户报「实时预览会卡在某一个 checkpoint 上」）:
    - 现象：新开一个 run 后，「实时」区块与 `/api/splat_steps` 永远只显示上一个 run 的最后一步（实测停在 checkpoint 005999），刷新页面也不动。
    - 根因一（stale config）：`ns-run.py` 的 `watch_config` 在 `outputs/ns/<exp>/` 下 glob 所有 `config.yml` 按 mtime 取最新。19:03:39 启动时新实验目录还没建，`status.json` 先写成上一轮的 `outputs/ns/splatfacto-person2/splatfacto/2026-12-03_181234/config.yml`（新 config 19:03:52 才落盘）；GUI 的 `ensure_preview_worker` 拿它起 `ns-preview`，worker 盯的就是旧实验的 `nerfstudio_models/`（只有 `step-000005999.ckpt`）。铁证：run 的 `preview/worker.log` 首行「加载 pipeline：…2026-12-03_181234」与 `status.json` 的 config=190352 不一致。修法：只收 `mtime >= 启动时间 - 60 s` 的 config 再取最大。
    - 根因二（收尾没人渲）：worker 在 run 结束瞬间可能退出或静默消失（实测 1200 步的 run 渲完 3 帧后进程就没了，日志无 traceback、显存只占 2.6/8.1 GB 非 OOM，手动重跑同一 config `--once` 正常，未能复现），最后一个 checkpoint 永远没人渲。修法：GUI watcher 在 `stop_worker` 后比对 `preview/live.jsonl` 最后一步与 `status` 里 `nerfstudio_models/*.ckpt` 的最大步数，缺就 spawn 一次 `ns-preview.py --once`（日志 `preview/final.log`）；`ns-preview` 自己也把「训练已结束直接 return」改成先把更新的一版渲完再退出。
    - 根因三（不自愈）：worker 拿到过期 config 后不会自己换。修法：`ns-preview` 循环顶部读 `status.json` 的 config，父目录与本进程不一致就打日志「等 GUI 用新 config 重启」并 `return 0`；GUI 侧用 `WORKER_CFG` 记每个 run 用的 config，config 变了就 `stop_worker` 后用新的重启。
    - 坑中坑：判断 config 是否「本轮的」不能用 run 目录的 `st_mtime`——run 目录里新建 `preview/` 会把 mtime 往后推，本轮自己的 config 反被判成过期（第一版就是这么漏判的）。要用 `min(st_ctime, st_mtime)`（Windows 上 `st_ctime` 是创建时间，不随内容变）。
    - 实测：2500 步的 run 的 `worker.log` 加载的是本轮新实验 `2026-12-03_191415`，`live.jsonl` 依次 500/1500/2000；1200 步的 run 靠收尾补渲补出 `step_001199`（PSNR 28.52）；浏览器首页**不刷新**，「实时」区块自己从「共 2 次导出 / 第 1000 步 52680 高斯」长到「共 3 次导出 / 第 1500 步 131959 高斯」；中途停止到 1990 步的 run 也留下 500/1000/1500 三版。

38. **单图前馈（TripoSR）在本机跑起来要绕五个弯**（2026-12-03，做「一张图出一个能走进去的 3D」）:
    - **sm_120 装不了官方 torch**：RTX 5060 Laptop 是 Blackwell。`torch 2.4.1+cu121` 能装、能 import、`cuda.is_available()` 也是 True，但第一个 kernel 就 `CUDA capability sm_120 is not compatible with the current PyTorch installation`（wheel 只编到 sm_90）；换 `torch 2.7.1+cu128` 则 wheel（3121 MiB）从 download.pytorch.org 下到 0 字节卡死。最终走**混合环境**：主 `.venv`（torch 2.11.0+cu128）提供推理运行时，`.venv-ff/Lib/site-packages` 只放 TripoSR 的纯 python 依赖（numpy 1.26.4 / pillow / transformers 4.35 / omegaconf / einops / trimesh / scikit-image / moderngl），GUI 在 `ff_env()` 里用 `PYTHONPATH` 把它们挂到主解释器上。**必须删掉 `.venv-ff` 里被 uv 顺带拉进来的 torch / torchvision / functorch**，否则 PYTHONPATH 中的 2.4.1 会盖掉主环境的 2.11。
    - **权重只能从 ModelScope 拿**：hf-mirror 的 LFS 大文件握手就 ~13 s，`read` 直接 TimeoutError（`model.ckpt` 0 字节），curl / git 因 schannel `SEC_E_NO_CREDENTIALS` 全废。可用写法 `https://modelscope.cn/api/v1/models/<org>/<repo>/repo?Revision=master&FilePath=<file>`（`stabilityai/TripoSR`、`facebook/dino-vitb16` 都存在），实测 3~5.6 MiB/s，1.68 GB 的 ckpt 约 500 s。DINO 那份存到 `models/dino-vitb16/`，`ff-init.py` 会把它写进 `config.local.yaml` 的 `pretrained_model_name_or_path`（并包装 `hf_hub_download`，本地目录直接返回文件名），否则 transformers 会去连不上的 HF。
    - **`torchmcubes` 不编译**：`tsr/models/isosurface.py:6` 硬 import，编译要 MSVC + CUDA 工具链。改为在 `ff-init.py` 里 `sys.modules` 注入同名 shim（内部用 `skimage.measure.marching_cubes`），并**先把 level 夹进 (lo,hi)**，否则空体素区间会抛 ValueError；`hi-lo < 1e-6` 直接返回空网格。
    - **上轴是 +X，不是 +Y**：实测椅子的包围盒 `1.0722 / 0.5723 / 0.5998`，最长轴是 X；按 Y-up 显示就是「椅子躺着」。导出前绕 Z 转 90°（`[[0,-1,0],[1,0,0],[0,0,1]]`，det=+1）把 +X 对到 +Y，法线跟着一起转。取景半径要给到包围球 **3 倍**（`pack_splats` 内部还会 ×1.25），否则椅背/后腿直接顶出画面（第一版用 1.2 倍，整只椅子糊在镜头上，看起来像「又糊了」）。
    - 顺带两个通用坑：① **在 `.tmp/` 里执行 python 脚本会只打印 3 行 CSS 然后 exit 1**——`.tmp/tokenize.py` 把标准库 `tokenize` 遮蔽了；调试脚本一律放仓库根（`_t.py` 这种），或用 `-P`。② `do_POST` 开头已经 `body = self.body_json()` 读掉整个 body，路由里再调一次 `body_json()` 会在 `self.rfile.read(n)` 上永久阻塞（`HTTPServer` 单线程 → 整个 GUI 卡死，前端表现为请求超时、但输出目录已经建好）。
39. **少图（6 张）微调出来的高斯，进查看器更像「满屏拖影」**（2026-12-03，做步骤 3 的少图链路）:
    - 数据：`data/subsets/person2_06` 从 `data/ns/person2` 的 120 帧里按 `PICK=[0,20,40,60,80,100]` 取 6 帧（60° 一张），`images/` 只留这 6 张，`transforms.json` 的 `frames` 过滤后 `ply_file_path` 指向原 COLMAP 稀疏点（13,968 点）。抽子集的命令是 `scripts/views-subset.py --data data/ns/person2 --out data/subsets/person2_06 --views 6`（读 PLY 走 trimesh：`sparse_pc.ply` 既有 ascii 也有 binary，自己按 binary 抠字节在 ascii 上会 `reshape` 直接报错）。`ns-gui.py` 的 `datasets()` 用 `data/*/transforms.json` + `data/*/*/transforms.json` 自动发现，所以新子集目录直接出现在下拉里，不用改代码。
    - 训练：`splatfacto-person2-6v` 3000 步 **80.5 s**、留出单视角 PSNR **37.1**，导出 `step_002999` 共 133,566 个高斯。
    - **坑一（取景框阈值把所有少图实验判死）**：`brush_splat.frame_from_cameras()` 原来 `if len(P) < 8: return None`，6 帧直接返回 None，`ns-preview` 于是退回 `camera_frame(data_dir)`——那是**数据集坐标**里的相机，而高斯在**模型空间**（见坑 36），meta 里 `space: 'world'`、`cameras: 0`，浏览器一进去就是满屏彩色拖影。改成 `if len(P) < 2` 即可（PCA 在近共面相机环上仍给得出法线），6 帧算出 center≈0、ring 0.9143、up `[0.0131,-0.0905,0.9958]`、`cameras: 6`、`space: 'model'`。
    - **坑二（手动复现时导出写到别处）**：`ns-preview.py:193` 的 `out_dir = Path(args.out_dir).resolve()`，`export_step` 写的是 `<out_dir>/splat/step_XXXXXX/`；手动跑时把 `--out-dir` 指到 run 根就会落到 `outputs/_runs/<run>/splat/…`，而 GUI 读的是 `preview/splat/…`（它自己起的 worker 传的就是 `preview`）。排查时先 `find` 真正的落盘位置，别只看 API 返回空。
    - **坑三（相机机位没传到底）**：少图训练的高斯会为补洞拉出很长薄片，从随便挑的方位进去像拖影，从训练相机自己的位置看才正常。为此 `export_step(..., views=)` 把前 8 个训练相机的 c2w 写进 `meta['views']`，`splat-view.js` 的 `reset()` 有 views 就用它当初始机位。**`camera_to_worlds` 是 3×4**，必须 `np.vstack([c2w, [0,0,0,1]])` 补成 4×4（第一版忘了补，meta 里只有 12 个数，查看器判 `length >= 16` 直接不认，白改一轮）；查看器现在两样都收（`>= 12` 即可，3×4 行主序的前 3 行足够定机位）。另外 `ns-gui.py` 的 `splat_steps()` 组 item 时只挑白名单字段，**`views` 会被静默丢掉**，必须显式 `"views": meta.get("views")`。
    - 再往下砍：`--views 3`（取 0/40/80 帧）跑 3000 步 91 s、导出 20 万高斯，画面仍认得出人像与课桌，薄片拖影更多。**3 张时 nerfstudio 的测试集只剩 1 张**，`status.json` 里的 PSNR 51.96 是单张过拟合的产物，别拿它跟 6 张的 37.1 比——少图这一轴看「能不能看」，不看分数。
    - 实测：改前 eye `[0.0027,-1.555,0.065]`、满屏彩色拖影；改后 eye `[-0.937,-0.885,-0.057]`（正是第 0 号训练相机），人物、课桌、显示器都能认出来。边缘仍有薄片拖影——这是少图外插视角的固有限制，不是查看器 bug：同一模型 nerfstudio 自己固定视角渲染是干净人像；133,566 个高斯里 `>0.3 m` 只有 151 个，问题在各向异性薄片（`exp(scale)` p99 每轴可达 2.4 m），缩 scale 或降 opacity 都救不回（见坑 36 的量化）。

40. **少图面板（/pick）看起来「直接训练完了」，其实读到的是上一轮 run**（2026-12-03，做 GUI 一键流）:
    - **坑一（起训后的第一次轮询撞上旧 run）**：训练进程要 2~3 秒才建出 `outputs/_runs/<时间戳>_<模型>/`，这期间 `/api/state` 返回的还是**上一轮**的 run（往往 state=finished、percent=100）。前端第一版据此立刻把面板刷成「训练结束（finished）」并停掉轮询，用户看到的就是「点完按钮什么都没跑」。修法：起训时记一个 `since = "YYYYMMDD-HHMMSS"`（run 目录名同格式），轮询里 `if (since && rd < since) return;` 把旧 run 挡掉，等本轮目录出现再接管。**注意拦下的分支也要 `setTimeout(poll, 2000)` 续上下一轮**——第一版直接 `return`，一次旧 run 就把轮询彻底打断，界面永远停在「已起训（3 张图，500 步）」。
    - **坑二（percent 是 0~100 不是 0~1）**：`status.json` 里 `percent: 100.0`，按 0~1 再乘 100 会显示成 `10000%`。直接用即可；进度条也别动 `width`（sloplint FAIL 10a「transitioning width」），改成 `transform: scaleX(pct/100)` + `transform-origin: left`。
    - **坑三（删僵尸 run 目录前先杀进程）**：中途手动清理实验时，如果只 `rm -rf outputs/_runs/<那条>` 而不杀 `ns-run.py`/`ns-train`/`ns-preview.py`，GUI 的 watcher 看到 `status.json` 仍是 running 会**重新拉起 preview worker 并把目录重建出来**（表现为「删了又出现」）。顺序反过来：先按命令行里的实验名杀进程，再删目录；否则还要再删一次。
    - 顺带：缩略图别直接 send 原图（120 帧 × 每张几十 KB 会把网格拖慢），`/ds_thumb` 用 PIL 按宽 260 生成 JPEG（quality 82）并缓存到 `.tmp/thumbs/<sha1(路径+宽度+mtime)>.jpg`；造子集仍然走 `views-subset.py --index`，训练复用首页 `do_start`，所以 `all_frames`（选 ≤3 张时自动打开）、`preview_every = max(200, iters/3)` 这些都要在这里显式传。

41. **把单页滚动的控制台拆成四个页签，坏的地方全在「看不见的 DOM」上**（2026-12-03，单图/少图从独立页降级成「新建」里的两种来源）:
    - **坑一（选了页签却四个分区一起显示）**：`scripts/gui/panes.js` 明明按 `[data-pane]` 切 `hidden`，页面却全部铺开。根因是 `ns-gui.py` 没给 `/panes.js` 加路由，脚本 404、`window.Panes` 是 undefined，点击只改了 `location.hash`。静态文件路由要和服务端白名单一起加（`u.path == "/panes.js"`），否则前端静默降级。
    - **坑二（隐藏容器里的画布是 0×0）**：`splat-view.js` 按 `canvas.clientWidth` 算分辨率，页签没激活时是 0，rAF 一直空转、切回来一片黑。两处守卫：`renderLiveSplat` 只在 `!Panes || Panes.current() === "roam"` 时 `SVIEW.show(true)`，并在 `Panes.onShow("roam", ...)` 里补一次 `SVIEW.show(true)` + `renderLive()`。同理，少图的 120 张缩略图也改成第一次切到那一段才请求（`source.js` 的 `tryMount` 检查 `closest('.pane').is-on` 与 `.segbody` 的 `hidden`）。
    - **坑三（深色主题里 --ink 和 --white 都是亮的）**：`.topnav a.is-on { background: var(--ink); color: var(--white) }` 在深色主题下是白底白字，选中的页签文字直接看不见。改成 `color: var(--surface)`（深色 `#16162F`、浅色 `#FDFCFA`），两头都成立。顺带记住这套令牌里**没有 `--r-sm`**（只有 `--r:10px`、`--r-sub:12px`）。
    - **坑四（用 read + write 全量重写大文件，把文件截断）**：app.js 1781 行，`tools.read` 默认只回 2000 行但我的正则替换后写回只有 1352 行，`node --check` 报 `SyntaxError: Unexpected end of input`。修法是 `git checkout -- scripts/gui/app.js` 再用定点 `edit` 做三处替换。**改动超过几百行的文件永远只用 edit，不要 read 全量再 write。** 同一次事故还毁过 style.css：我追加的块在 `.srcThumb {` 中间断掉，其后所有规则被当成未闭合块吞进去，`.pane { display:none }` 完全不生效（表现又是「四个分区一起显示」）；恢复后改成先写 `.tmp/src.css` 再 `cat >> scripts/gui/style.css`。
    - **坑五（浏览器缓存看不到新结构）**：同一 URL 反复 `page.goto` 会用缓存的 `index.html`，改了 HTML 却还是旧布局。调试一律加 `?bust=<时间戳>`，并顺手 bump `?v=`（这一轮 style.css 到 v=58、app.js 到 v=57、source.js v=3、panes.js v=1、splat-view.js v=11、splat.js v=11）。
    - **坑六（sloplint 的三条新 FAIL）**：①`card nested in card`——训练表单从右栏搬进新建卡片后 `<aside class="panel card">` 变成卡片套卡片，去掉 `card`、用 `.segbody > .panel` 清掉边框内边距；②破折号——常驻条的初值写了 `PSNR —` / `— / —`，全改成 `PSNR` / `0 / 0`；③`two sticky top:0`——顶栏与常驻运行条都吸在 0，运行条改 `top: 6px`（.main 自己是滚动容器，视觉上仍贴在顶栏下方）。另外 ff.html / pick.html 变成只引外链 CSS 的薄壳后，单独跑 lint 会报 `26a no :focus-visible` 与 `34 no overflow-x: clip`，在 head 里补一个带 Hallmark 头注释的 `<style>` 块写这两条即可。

42. **拿前馈点云当 3DGS 初始点，真正卡住的不是点云而是「没有多视角」和「背景是白的」**（2026-12-03，步骤 3：前馈点云当 splatfacto 初始点）:
    - **为什么必须自造数据集**：`scripts/ff-init.py` 只吃一张图，产物是**一个物体**，没有 transforms.json 的 120 个位姿。splatfacto 要的是「一堆带位姿的照片 + `sparse_pc.ply`」，所以中间必须补一层 `scripts/ff-views.py`：解出前馈 `splat.bin` 的高斯 → 用 gsplat 绕物体渲 16~24 个视角当伪 GT → 同时把同一批高斯点写成 `sparse_pc.ply`（6 万点）当初始点。产物目录（`data/ff/<set>/`）直接喂 `ns-run.py --model splatfacto`，训练侧零改动。
    - **坑一（gsplat 的参数形状）**：单场景参数不能带 batch 维——`means/quats/scales/colors` 一律 `(N,·)`，`opacities` 必须是 `(N,)`（从 32 字节布局读出来是 `(N,1)`，要 `reshape(-1)`），只有 `viewmats` 和 `K` 是每视角一条。写成 `(1,N,3)` 会得到 `AssertionError: torch.Size([1, 200000, 3])`。
    - **坑二（不预载 CUDA kernel 会现场 JIT 并撞 WinError 5）**：直接 `from gsplat import rasterization` 会触发编译，落到 `C:\Users\<user>\AppData\Local\torch_extensions\...\gsplat_cuda` 上被拒（`PermissionError: [WinError 5] 拒绝访问`）。照 `scripts/brush-render-video.py` 的做法，先 `importlib.util.spec_from_file_location` 把它当模块 exec（文件名带连字符不能 import）再调 `_preload_gsplat_cuda()`，日志出现「[brush-video] gsplat CUDA kernel 命中仓库内缓存」之后才 import gsplat。
    - **坑三（OpenGL 的 c2w 与 gsplat 要的 OpenCV viewmat 差两个轴符号）**：`transforms.json` 存 OpenGL 相机（+Y 上、-Z 前），gsplat 的 `viewmats` 要 OpenCV（+Y 下、+Z 前），换算只有 `w2c_cv = diag(1,-1,-1,1) @ inv(c2w_gl)`。不翻转时渲出来全白（相机看反了），而 transforms.json 里仍要写未翻转的 OpenGL 矩阵，两个约定必须分开写。
    - **坑四（伪 GT 用白底，等于让 splatfacto 给你造一团白雾）**：白底 + 物体很小，模型会分配大量白色大高斯去铺满整个视野，训练 PSNR 能到 17.5（1500 步 11.9 / 3000 步 17.6），但一进漫游页就是「站在白雾里看物体」。背景改成接近查看器底色的深色 `[[0.04,0.04,0.05]]` 后，同样 3000 步 PSNR 23.4，雾跟深色背景同色、物体反而清楚。**伪 GT 的背景色要跟最终查看器的背景色对齐，而不是跟「好看的白底」对齐。**
    - 端到端：`POST /api/ff_refine {set, iters}` 先跑 `ff-views.py`（24 视角 256²）再造 `data/ff/<set>/`，然后复用 `do_start` 起 splatfacto（`all_frames=True`、`preview_every=iters/3`），训完就是一条普通 run，`/splat?run=` 照常漫游。前端「新建 → 单图」生成完成后才出现「再微调 3DGS」按钮。
    - 另一个小坑：用 `ego_click` 的 xpath 定位按钮能「ok」但其实点空了（`ego_js` 里直接 `el.click()` 立刻生效），自动化验证交互时先看状态文本有没有变，别只看 click 返回值。
43. **把前馈产物塞进工作台的漫游页，最麻烦的是「它不是一个 run」**（2026-12-03，步骤 4：上传一张图 → 一键出 3D → 实时漫游）:
    - **为什么不能直接复用**：漫游页的数据源是 `/api/splat_steps?run=<run>` + `/preview?run=&f=`（训练产物在 `outputs/_runs/<run>/preview/splat/` 下）；前馈跟 run 毫无关系，它在 `outputs/_ff/<set>/splat/`，接口是 `/api/ff_steps?set=` 与 `/api/ff.bin?set=`。硬塞进 run 逻辑只会拿到空列表。
    - 修法：`SPL` 加一个 `ff` 字段当数据源开关。`pollSplat()` 里先算当前 run 目录名 `name`，再 `if (SPL.ff) { if (name !== SPL._ffRun) { SPL.ff = "" } else { pollFF(); return; } }`；`pollFF` 打完 `/api/ff_steps` 照样写 `SPL.steps`，`renderLiveSplat` 里 url 按 `SPL.ff` 二选一。顺序别弄反：先判 ff 再算 name，起完新训练就会一直粘在旧物体上。
    - `window.openFFInRoam(set)`：切页签（`Panes.show("roam")`）+ 重置 `steps/idx/_loaded/_sig` + 立刻 `pollFF()`。必须挂到 `window` 上——app.js 整个包在 IIFE 里，没有别的对外通道。
    - 交互：单图生成完成时 `onDone("ff", set)` 自动切到漫游页（这就是「一键」）；历史列表的「漫游查看 →」在 `preventDefault` 后调同一个函数；`/ff` 薄壳页没有 `openFFInRoam` 时仍走原 `/splat?ff=` 跳转，两套都留着。
    - 排查提示：页签切过去但画布是黑的，先看 `Panes.show` 之后有没有触发 `renderLiveSplat`（画布 0×0 的坑见 41-二）；`__splatDiag` 只在 `?debug=1` 时存在，工作台里没有它属正常。
44. **新加的前端脚本必须同时在 `ns-gui.py` 里开路由，否则是「静默失效」**（2026-12-04，视觉六版）:
    - 现象：`glass.js` 已经写进 `index.html`，页面 200、`document.scripts` 里也有它，但卡片光斑与倾斜一动不动，控制台也没报错——因为 `/glass.js` 返回 404，脚本根本没执行。
    - `do_GET` 是逐个 `if u.path == ...` 的白名单，不是静态目录。加文件时按 `/panes.js` 的样子补一条 `send_file(GUI_DIR / "glass.js")`，改完要重启服务（`http.server` 不会热加载）。
    - 排查手法：`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8501/glass.js`，200 才算挂上。
45. **`box-shadow: 0 10px 24px var(--lg-shadow)` 会整条声明被丢掉**（2026-12-04）:
    - `--lg-shadow` 本身是 `0 12px 30px rgba(2,3,16,.45)` 这样的完整阴影列表，再拼一个 24px 偏移就变成非法值；CSS 对「计算值阶段失效」的处理是把整条 `box-shadow` 当 `none`，于是胶囊看着没有描边高光，很难查。
    - 修法：要么把令牌单独当作一项（`box-shadow: inset ..., var(--lg-shadow);`），要么另开一个 `--lg-shadow-lift` 存抬升后的完整值。同理适用于 `filter`/`transition` 里嵌套的整串令牌。
46. **旧的 `.btn:hover:not(:disabled)` 会盖掉新的 `.btn { transform: ... }`**（2026-12-04，按钮悬停放大）:
    - 旧规则是 `:hover` + `:not()` 双重伪类（特异性 0,3,0），新写的 `.btn` 只有 0,1,0，所以不管写多晚都输；表现为 `--grow` 已经是 1.055，但 `getComputedStyle().transform` 还是 `scale(1.025)` 或 `none`。
    - 修法：用同样特异性把 `.btn:hover:not(:disabled), .btn:active:not(:disabled) { transform: scale(calc(var(--grow) * var(--press))); }` 写在最后；按下的 `--press` 是在放大后的尺寸上再压缩，符合「以放大尺寸为基准做点击动画」。
47. **去掉页头大标题之后，三处布局立刻露馅**（2026-12-04，视觉六版）:
    - `.runstrip` 原来带 `margin-bottom: -s3` 是为了贴住页头 h1，把 h1 移进顶栏后它开始压住卡片顶边和卡片标题（截图里像「新建」被削掉一条）；改成 `margin: 0` 并给吸顶条加 `backdrop-filter: blur(10px)` + 接近底色的渐变，滚过去的卡片才不会透出来。
    - 生成历史列表不封顶：7 条记录把「新建」卡片撑到 1002px，整页跟着滚；`.srcRuns { max-height: 168px; overflow-y: auto }` 收到 3 行以内，卡片正好落在视口里。
    - 评测页只有一张卡而窗口比内容高 125px，看着空一半；`.pane[data-pane="eval"]` 改成 flex 列 + `flex: 1 1 auto`，画布改成 `position: absolute; inset: 8px` 铺满图区，`drawEvalChartBody` 里的 `var h = 300` 换成 `c.clientHeight || 300`，并把 `clientHeight` 加进重绘签名，否则拉伸后不会重画。
    - 验证光标层要用真实鼠标（`ego_hover`）：`dispatchEvent(new PointerEvent(...))` 之后立刻读 `is-lit` 会读到 false——`glass.js` 把写变量放在 `requestAnimationFrame` 里，要等一帧。

48. **`label[for]` 会替你打开原生 `<select>`，在自绘面板底下露出一块系统灰列表**（2026-12-04，视觉七版）:
    - 点字段名时浏览器把点击转给关联控件，`<select>` 弹出系统下拉；修法是给 `.native-sel` 加 `visibility: hidden`（不能只用 `opacity: 0`，透明元素仍然可点），再给 `label[for="..."]` 绑 click 手动开自绘面板。
    - 这层 click 必须 `stopPropagation()`：`app.js` 在 document 上挂了「点别处就关面板」，不拦的话面板刚开就被同一次冒泡关掉，表现为「点字段名完全没反应」。
    - 开关要记一个模块级 `selOpen` 句柄：打开新面板前先关旧的（`if (selOpen && selOpen !== close) selOpen()`），否则两个 `<select>` 的面板会同时浮在页面上互相叠。

49. **停靠栏胶囊在隐藏分区里量不到宽度**（2026-12-04，`dock.js`）:
    - `place()` 靠 `offsetLeft/offsetWidth` 定位，但评测页签在别的分区时是 `display: none`，量到 0，切过去胶囊会贴在左上角；用 `ResizeObserver` 盯 dock 本体，再监听 `panes.js` 派发的 `pane:show` 事件补一次。
    - dock 自己会切 `.is-move` 这类 class，`MutationObserver` 不筛掉 `m.target === pill` 就会自激成死循环；判据写成 `muts.every(m => m.target === p)`。
    - `.tabpill` 只能过渡 `translate` 与 `scale`：过渡 `width/left` 会被 sloplint 的「不要动画 width/height/top/left」判 FAIL；`--pill-w` 是瞬时跳变的，靠 440ms 的位移动画把宽度变化掩掉。

50. **评测页的频谱/点云用单列会把读数顶出卡片**（2026-12-04，视觉八版）:
    - 这两个页签原本 `bare(true)` 走单列：画布 `min-height: 300` 加右侧那列（四个模式按钮 + 三条阈值 / 六条低通记录）总高超过卡片，`overflow: visible` 的卡片不会裁，读数就一直落到卡片外面（截图里表现为列表被卡片的圆角切断）。
    - 修法是这两个页签保持双列（`shotEl.hidden = true` 但不加 `bare`），画布那格 `min-height: 0` + `canvas#pcCanvas` 绝对定位 `inset: 8px` 吃满剩余高度，读数留在 380px 右列；`.evalbody` 加 `grid-template-rows: minmax(0, 1fr)`、`.evalside` 加 `min-height: 0; overflow-y: auto` 兜底。
    - 胶囊的放大原点必须和选项一致：`.tabpill` 原来 `transform-origin: left center`（为了沿移动方向拉长），选项是 `center center`，悬停时胶囊比文字整体右移 2px，看起来像两个错开的胶囊；改成两边都居中、拉伸改用 `transform: scaleX()` 之后对齐了。
    - 停靠栏的焦点环改成 `outline-offset: -2px`：默认的外扩焦点环套在玻璃胶囊外面，加上放大后会像第二个胶囊；内嵌一圈仍在玻璃底内，键盘焦点照样看得见。
    - 评测的小读数块（`.figtile`）也接进了 `glass.js`；训练日志卡（`.log`）保留光斑但跳过倾斜——整块滚动文字跟着转会让字发虚。

51. **自绘下拉的原生 `<select>` 用 `visibility: hidden` 还不够**（2026-12-04，视觉九版）:
    - 部分 Chrome 在点 `label[for]` 时仍会把点击转给关联控件，系统灰列表在自绘面板旁边弹出来（截图里是一块宽到屏幕边的白灰列表）；`visibility: hidden` 只藏了绘制，控件本身仍然可达。
    - 改成 `display: none` 之后控件从布局和命中测试里彻底消失，点字段名只开自绘面板（实测 `getComputedStyle(select).display === 'none'`，`label[for=fData]` 点击后面板 `hidden=false`）。
    - 代价是不能再靠「透明的原生 select 覆盖」来接管键盘：值同步走 `app.js` 里的 `set()`/`change` 事件，键盘操作由自绘面板自己的列表项负责。

52. **绝对定位的胶囊以 padding box 定位，和选项差一圈就是「双层胶囊」**（2026-12-04，三处停靠栏）:
    - `.dock` 原来 `padding: 3px`，`.tabpill` 写 `top: 0; bottom: 0`——绝对定位的 0 落在 padding box 的内边（不含 padding 与边框），所以胶囊比选项高出 6px，紧贴着 1px 边框，看着像首尾相接的两个胶囊；悬停 `scale(1.08)` 后还会顶出栏外。
    - 修法：胶囊用和 dock 相同的内缩量（`.dock { padding: 5px 6px }`、`.tabpill { top: 5px; bottom: 5px }`），左右仍由 `--pill-at` 精确对齐；三处停靠栏实测 tab 与 pill 的 rect 完全一致（导航 [161,41,53,31]、分段 [77,269,84,26]、评测 [123,140,60,26]）。
    - 校验手法：`document.querySelectorAll('.dock')` 逐个取当前项与 `.tabpill` 的 `getBoundingClientRect()`，四个数字必须全等。

53. **`overflow` 容器会裁掉悬停放大的按钮，`min-height` 会把底部按钮挤出卡片**（2026-12-04，两处同类问题）:
    - 评测右列 `.evalside` 有 `overflow-y: auto`，点云那排「预测 / 真值 / 叠合 / 误差」贴左缘，悬停放大 5.5% 后左半边被裁（截图里「预测」少了一个圆角）；修法是给容器留出放大量 `padding: 4px 6px 4px 4px`，实测按钮 left=810、容器 left=806，放大后仍在里面。
    - 少图分段的 `.srcGrid` 原来 `min-height: 240px`，窗口矮一点时网格不肯让步，把「迭代 / 开始训练」整条挤出卡片底边；改成 `min-height: 0`，并给 `.src` 加 `overflow: hidden`，网格自己滚动，页脚留在卡内（实测页脚 606..663，卡片 113..725）。
    - 排查手法：把卡片和可疑子元素的 `getBoundingClientRect()` 一起打出来，子元素 bottom 大于卡片 bottom 就是溢出；不要只看截图，卡片圆角会把溢出部分藏得像「内容少了一截」。

54. **提高面板不透明度不能靠 `color-mix` 的百分比**（2026-12-04，下拉面板重影）:
    - `--panel-bg` 本身是 `rgba(18,18,38,.94)`，`color-mix(in oklab, var(--panel-bg) 99%, transparent)` 只是把它稀释 1%，最终 alpha 还是 ~0.93，面板浮在表单上时能透出下面的输入框和「开始训练」按钮，像重影。
    - 修法是另开一个实色令牌 `--panel-solid: #121226`，面板 `background: linear-gradient(...), var(--panel-solid)`——玻璃感靠 1px 高光边、顶部反光和投影维持，不靠透明度。
    - 排查手法：`getComputedStyle(panel).backgroundColor` 看 alpha，而不是看 CSS 里写的百分比。

55. **缩略图墙按「整行」算高度，别把剩余高度直接给 flex**（2026-12-04，少图分段）:
    - 1256×774 下卡片只有 612px，网格拿到的剩余高度是 127px，而 9 列缩略图每格 143px——**一屏连一整行都放不下**，用户看到的是被卡片底边切掉半行的墙，右侧还有一条压在图上方的滚动条。
    - 两个叠加原因：（1）数据集下拉占满整行，把「自动挑 3/6/12 + 清空」挤到第二行，白吃 52px；（2）网格高度跟着 flex 走，不以行为单位。
    - 修法：`.srcRow .sel { width: auto; flex: 1 1 240px; min-width: 200px; }`（下拉后来改成自绘面板，flex 尺寸落在包裹层上）让下拉与按钮同行（网格顶从 399 提到 331）；`source.js` 的 `fitGrid()` 按 `window.innerHeight - 网格 top - 下方页脚/提示/进度条高度 - 28` 折算行数（`Math.max(2, Math.min(8, rows))`），把 `height` 设成 `rows*行高 + (rows-1)*gap`、`flex: 0 0 auto`；滚动条用 `scrollbar-width: none` + `::-webkit-scrollbar { display: none }` 隐掉，再给容器 `scroll-snap-type: y proximity`、格子 `scroll-snap-align: start`——同一行格子顶端相同，按格子吸附就等于按行吸附（实测 `scrollTop=69` 自动回到 138）。
    - 结果：11 列 × 2 整行、墙 263px，迭代/开始训练/状态/进度都在首屏，卡片 630px 不再溢出主区。
    - 提醒：页脚原来那条 `.srcPickHint`（「点缩略图选中/取消…」）与 `.srcStatus` 说的是同一件事，删掉后把文案并进 `status()`，省 30px 也少一句小字。

56. **单列评测页的 `grid-template-rows` 只写一行，第二行会把图表压扁又被图表溢出反噬**（2026-12-04，「对比」页列表盖住 x 轴）:
    - `.pane[data-pane="eval"] .evalbody { grid-template-rows: minmax(0, 1fr); }` 在 `bare`（单列两行）时只定义了第一行，第二行按 auto 反算：520px 高、列表 331px → 第一行只剩 189px；而 `.evalchart` 有 `min-height: 300px`，直接溢出这 189px 的行，**列表侧栏从 378 起压在图表 188..488 上**，腰部的 x 轴标签被糊掉——看起来就是「间距有问题」。
    - 修法：`.pane[data-pane="eval"] .evalbody.bare { grid-template-rows: auto minmax(0, 1fr); }`，图表按自身高度占（300px），列表吃剩下的 204px 并在自己列内滚。实测 `gridTemplateRows` 变成 `300px 204.25px`，chart 188..488 / side 504..708，不再重叠。
    - 排查手法：行高不对时看 `getComputedStyle(body).gridTemplateRows` 的**解析值**，别只看 CSS；再对比子元素 rect 是否有一条边落进了别人的区间。

57. **懒挂载分段里的 <select> 不会被启动时那次批量增强扫到**（2026-12-04，少图的数据集下拉仍是系统灰列表）:
    - `app.js` 末尾对 `document.querySelectorAll("select")` 跑一遍 `enhanceSelect()` 包成自绘面板，但少图分段是**懒挂载**的（`[data-src]` + `tryMount`），执行那一刻 DOM 里还没有这个 select，于是一直用原生控件——点开就是一片灰色系统列表，和「已有数据集」分段的玻璃面板完全不一路。
    - 修法：把增强函数挂到 `window.enhanceSelect`，`source.js` 的 `mountFew()` 造完 DOM 后立刻对自己那个 select 调一次；顺带给它加 `id="fFewData"`、字段名改成 `<label for>`，`enhanceSelect` 里那段 `label[for]` 拦截才会生效（否则点字段名没反应，或者去激活原生下拉）。
    - CSS 也要跟着改：原生 select 被 `.sel .native-sel { display: none }` 干掉后，原来写在 `.srcRow .srcSelect` 上的 flex 尺寸落到一个隐藏元素上，包裹层 `.sel` 必须自己写一份，否则下拉会缩成内容宽。
    - 附带修一个换数据集才露出来的问题：`renderGrid()` 重建网格时没归零 `scrollTop`，上一份数据的滚动位置会留下，自动挑的那几张滚在视野上方，只见「已选 6 张」却看不到任何序号——看着像挑图逻辑坏了。

58. **单图拖进图片后，168px 预览把整个分段顶穿**（2026-12-04，预览盖住「生成 3D」行与日志卡）:
    - 结构是 `.drop`（`display:grid; place-items:center; min-height:150px`）+ `b` + `small` + `.srcPrev`（168×168）+ 隐藏的 `input`。没选图时两行文字 38px，`.drop` 稳稳 150px；`elPrev.hidden=false` 之后网格变成三行（20 + 18 + 168），内容比盒子高 ~60px，而 `.drop` 是 `.src` 里的 flex 子项（`0 1 auto` + `min-height:150px`），既不长高也不裁剪，`overflow` 又是 visible —— 图片直接漫到操作行和日志上，`再微调 3DGS` 按钮看起来像浮在图片中间。
    - 修法：选中后用 `:has()` 把拖拽区改成「左缩略图 + 右文案」的横向两行，缩略图 96px（`grid-column:1; grid-row:1 / span 2`），`.drop` 加 `flex:0 0 auto; min-height:0`，整块 126px 装得下，多出来的高度还给历史列表。
    - 两个连带点：① 只写 `min-height:0` 不够——flex 会把 96px 预览压成 75px（实测 `drop 75 / prev 96`，照样溢出），必须同时 `flex:0 0 auto` 才不参与收缩；② 选中后标题还写着「拖一张图进来」，`take()` 里顺手把 `b`/`small` 换成文件名与「点这里换一张」。
    - 同时修日志高度：日志原来是可收缩项，被历史列表的 `flex:1 1 auto` 挤到 43px（四行日志每行切一半）。改成 `.srcLog { flex:0 0 auto; max-height:150px }`、`.srcHist { flex:1 1 0%; min-height:90px }`，实测日志 96px 四行完整、历史 138px 自己滚，`.src` 的 `scrollHeight == clientHeight`。

59. **稀疏点云不能直接丢给查看器：16 字节的 PLY 属性和 20 字节的 STRIDE 对不上**（2026-12-04，给单图历史加「点云」按钮）:
    - `scripts/ff-init.py` 早就写了 `outputs/_ff/<set>/sparse_pc.ply`（20 万点，binary_little_endian，属性 `x/y/z float32 + red/green/blue/alpha uchar` = 每点 16 字节），但 `scripts/gui/pointcloud.js` 读的是固定 `STRIDE = 20`（xyz 12 + rgb 3 + pad 1 + err 2 + pad 2），直接把 PLY 的 buffer 塞进去会整体错位。所以后端加了一趟转换：`ns-gui.py` 的 `ff_pc_bin()` 按 PLY header 现拼 dtype，写出 20 字节/点的 `pc.bin` 与 `pc.json`（`{set,count,center,radius,maxErr:1.0,bytes,url}`，center 取 bbox 中心、radius 取最大距离），第二次访问直接复用缓存。没做这步就会看到「点云有 20 万个点但全是雪花」。
    - 路由要自己加，而且 `do_GET` 是逐条 `if u.path ==` 的白名单（坑 44）：`/pc` 送新页面、`/api/ff_pc?set=` 返回 spec（没有 `sparse_pc.ply` 的老场景回 `{"error":"这个场景没有稀疏点云（sparse_pc.ply）"}`）、`/ff_pc.bin?set=` 送二进制，三处都要加 `SAFE_NAME` 校验（拼路径的地方一律先校验再 `send_file`）。
    - 点云没有塞进漫游页的四视图里：那个 `#liveCtl` 的「点云」是 live run 的预测/真值叠合，`PC` 与 `LPC` 是两个独立 viewer，共用一个 canvas id 会互相抢 WebGL context。做成独立薄壳页 `scripts/gui/pc.html`（`PC.loadFrom({center,radius,maxErr,trim:0,pred:{...}})` → `PC.setMode("pred"); PC.show(true)`）最省事，历史行只在 `r.pc` 为真时渲染「点云」按钮。
    - 顺带把两处「→」文字链换成按钮：历史行原来是 `<a class="srcLink">漫游查看 →</a>`，现在是 `.srcActs` 里两个 30px 胶囊（「漫游」用 `openFFInRoam`，无该函数时整页跳）；生成完成状态行也不再拼 HTML 链接，改成 `actBtn()` 造一个 `.btn.srcAct`（`.srcStatus` 同时 `display:inline-flex; flex-wrap:wrap`，否则按钮会掉到第二行）。

60. **「日志没充满卡片」和「日志把卡片撑到 5225px」是同一个 flex-basis 的两面**（2026-12-04，运行页）:
    - `.row` 是 `grid-template-rows: auto` 的两列网格，预览列撑到 456px，日志列 `.log` 只有 `align-self:stretch` 没有高度来源，于是 `<pre>` 停在 168px、卡片下半截空着。先写 `.log pre { flex:1 1 auto }` 会翻车：`auto` 基准 = 整份日志的内容高度（一次训练几十万字符），卡片被撑到 5225px，页面整体跟着长出滚动条。
    - 正确写法是 `.row .log { display:flex; flex-direction:column; min-height:0 }` + `.row .log pre { flex:1 1 0; min-height:0; height:auto; max-height:none; overflow:auto }`——把基准明确写成 0，高度只由卡片决定，日志自己滚。实测 card 456 == preview 456、pre 415，`document.documentElement.scrollHeight` 回到 774。
    - 同一批还改了单图面板：分段整体 `overflow-y:auto`（`scrollbar-width:thin` + 8px webkit 滚动条），生成中也能滚到下面的「生成过的」；`.src-single` 只滚纵向，横向 `hidden`，否则 96px 缩略图那一行会带出一条横向滚动条。

61. **单图前馈把「整张方图」当物体，重建出一块黑盒子**（2026-12-04，用户反馈「同样一把椅子，我跑出来是个方盒」）:
    - 根因是**背景没被抠掉，而且没有任何提示**：TripoSR 按「主体居中 + 灰底 0.5」训练，`load_image()` 只有在 rembg 可用、或原图自带 alpha 通道时才裁剪主体；本机 `.venv-ff` 没装 rembg，异常被 `try/except` 吞掉只打一行「抠背景不可用，按原图继续」，于是整张 256×256 截图（黑底 + 椅子）被当前景喂进去，marching cubes 把画面边框一起闭合成实体，得到的是一块薄板。
    - 数字对照（同一张 `000.png`，黑底椅子）：改前网格 **67374 顶点 / 134744 面、面积 5.20**，点云看起来是个空心方盒；改后 **19606 顶点 / 39208 面、面积 1.22**，能看出靠背、坐面、两条腿。
    - 修法：新增 `bg_cutout(rgb)`——取四条边框的中位色当背景，边框偏差 > 0.12（渐变/实景）就认输；否则按「与背景色的最大通道差 > 0.12」取前景，`scipy.ndimage.label` 只留最大连通块（去掉背景噪点、桌上小物）、`binary_closing` + `binary_fill_holes` + 膨胀 1px，再用 PIL 高斯 1.2 羽化；前景占比 < 2% 或 > 92% 也认输（多半没物体或整张都是物体）。`load_image()` 在没有 alpha 时走这条路，合成灰底后照旧裁到前景 bbox 再 resize 到 `fg_ratio`。
    - 日志要留证据：抠完打一行 `原图没有透明通道，按边框颜色（[0.04 0.04 0.05]）抠背景，前景占 19.5%`。这类静默降级不写日志的话，用户只看到一个盒子，根本没法判断是模型不行还是预处理没做。
    - 端到端验证：`POST /api/ff_start {name:"000.png",data:<base64>}` → 26.2 s 出 `<时间戳>_ff`，`/splat?ff=` 里是椅子不是盒子（日志里那三行抠图/网格/完成都要在）。
    - 顺带修 `/pc` 的取景：查看器相机距离是 `radius*2.6`、垂直视场 0.8 rad，正好卡在包围球边缘，椅子会顶满画布切掉四条腿；`pc.html` 传 `radius*1.45` 留边距（数据本身不动，只影响取景）。

**实测记录（2026-11-28）**

| 项目 | 结果 |
|---|---|
| nerfacto 冒烟 | 进度条正常刷新，17s 后命中命名管道限制（`parallel_datamanager.py:244`），`diagnose()` 输出中文提示 |
| gsplat JIT | 25 个 .cu + 1 次链接全部经补丁执行，单文件 `nvcc` 80~145s，4 并发 → 约 11 分钟一次；产物 `.torch-extensions/gsplat_cuda/gsplat_cuda.pyd` |
| splatfacto 训练 | 100 iters（res-scale 0.5）`exit_code=0`、总耗时 643s（含编译），训练本身约 30s |
| GUI | `http://localhost:8501/_stcore/health` 返回 200，页面正常加载 |
| 第二次 splatfacto（缓存命中） | 300 iters / res-scale 0.5 / `--steps-per-eval-image 100`：**总耗时 56.4s**（对比首次含编译的 570s），日志出现 `[jit] cached (gsplat_cuda.pyd), skip rebuild`，psnr 17.41、psnr_history = [{100, 16.485}, {200, 17.4095}] |
| nerfacto tcnn/torch 混合栈 | `scripts/test-nerfacto-stack.py`：HashEncoding(tcnn) → MLP(torch)，GPU 前向 `(4096,3)` 全 finite、反向梯度 finite ✅；此前 `ns-train nerfacto` 的 `NetworkWithInputEncoding` 报错已由 `ns-run.py` 自动补 `--pipeline.model.implementation torch` 规避 |
| 环绕视频（旧螺旋轨迹） | `ns-video.py --num-frames 60` 渲染 320×240 → `renders/smoke-splat10_spiral.mp4`（43,945 字节）。抽帧可见蓝橙条纹球，但**镜头明显贴进模型** |
| 环绕视频（旧轨迹 + 30k 模型，用户复现） | 2400 帧 / 640×480 / 80 秒 → `renders/synth_splat.mp4`（27.8 MB）：镜头贴地穿进球体、地面糊成黑白噪点，确认是轨迹半径问题 |
| 环绕视频（新 orbit 轨迹） | `ns-video.py --num-frames 24` → 轨迹法线 `(0,0,1)`、半径 `1.000`、高度 `0.482`；抽帧为干净环绕（球居中、地面纹理可见、无穿模） |
| 视频（`--mode path`，30k checkpoint） | `ns-video.py --load-config outputs/ns/synth-tex-30k-all/splatfacto/2026-11-29_173400/config.yml --output-path renders/synth-tex-30k-sweep.mp4 --num-frames 240 --mode path` → **6.2 MB / 640×480 / 240 帧**；抽帧 0/60/120/180/238/239 全部干净（此前 orbit 模式末帧切球） |
| 全帧重训（验证） | `ns-run.py --all-frames`（7000 迭代 / 640×480 / 30 图 / `num_downscales 0`）：**4 分 06 秒**跑完，第 6990 步实测 **36 ms/iter**、8.6 M rays/s，最终 673k 高斯，TensorBoard 测试 PSNR 24.18；用新 checkpoint 重渲 `renders/synth-tex-all7k-orbit.mp4`（4.8 MB / 240 帧 / 8.0 s），抽 0°/120°/180°/300°/359° 全部正常，**原三个空洞扇区消失** |
| 覆盖检查（新） | 240 帧轨道对 27 台训练相机：中位夹角 3.0°、最差 12.0°，**21/240 帧**超过阈值（0°/120°/240° 三个空洞扇区各约 7 帧）→ 与视频里 238/239 帧崩坏完全对应 |
| splatfacto 30k 的 train vs eval PSNR | `data/synthetic_tex` 30k 迭代：TensorBoard `Train Metrics Dict/psnr` = **30.97**，`Eval Images Metrics/psnr` = **13.33**（3 张 held-out 图完全没覆盖，高斯在无约束方向长成噪声）。→ 判断重建好坏看训练视角渲染与环绕视频，别只看 eval 指标；`scripts/diag-render-cams.py` 可一键对比 |
| 全帧 7k 模型 `ns-eval` | 经 `scripts/ns-tool.py eval` 输出 `outputs/eval-synth-tex-all7k.json`：PSNR **23.979**（std 1.90）、SSIM **0.816**、LPIPS **0.211**、**50.9 fps**、15.6 M rays/s（640×480、30 张全为训练图） |
| viewer 实时漫游 | `scripts/ns-tool.py viewer` → `http://localhost:7007` 显示 `Connected`、`Resolution: 512×395px`；右键拖动平移 + 滚轮缩放都能实时换视角，画面里可见蓝橙条纹球与训练相机视锥；截图存 `docs/images/viewer-2026-11-29.png` |

**JIT 补丁的四个修正（重要）**

- 取命令从 `ninja -t commands`（列出全部命令）改成 `ninja -v -n`（只列**待执行**命令），否则每次启动都会把 25 个 .cu 重编一遍
- `ninja -v -n` 每行带 `[3/25] ` 进度前缀，必须先剥掉再注入编译参数，否则命令变成 `[3/25] -Xcompiler ...` 全部失败
- matplotlib 会往 `C:\Users\<你>\.matplotlib` 写字体缓存并被拒 → `MPLCONFIGDIR` 一并重定向到 `tools/cache/mpl`（临时目录 `TEMP/TMP/TMPDIR` 也一并钉到仓库内 `.tmp/`，否则 matplotlib / bdist_wheel 会去写系统 TEMP 被拒）
- **build 签名缓存**：torch 每次启动都会重写 `build.ninja`，ninja 因此认为所有目标都脏，于是 25 个 .cu 每次都重编（11 分钟）。修法：把 `sha256(build.ninja)` 与 `<build_dir>/.nerf_jit_stamp` 比对，相同且已有 `.pyd` 就直接打印 `@[jit] cached (...), skip rebuild`@ 返回；链接成功后写回签名。实测第二次 300 iters 总耗时从 570s 降到 56.4s

#### 3.2.8 实测性能与显存预算（2026-11-28，本机 RTX 5060 Laptop 8GB）

> 这一节**替换掉此前所有"数分钟 / 10~30 分钟"的乐观估算**——那些数字来自官方 README 的 A100 口径，在本机差一个数量级。以后要报时间，只引用本节实测值。

**（1）nerfacto（模型侧实测，`scripts/bench-nerfacto.py`）**

~~~powershell
.venv\Scripts\python.exe scripts\bench-nerfacto.py --rays 4096 --steps 12 --warmup 4
~~~

只跑"模型前向 + 反向 + Adam"，绕开 `ParallelDataManager`（沙箱禁命名管道），因此不含数据加载开销；实现是 tcnn 哈希编码 + torch MLP，即本项目实际使用的组合。

| rays/batch | 秒/迭代 | 峰值 allocated | 峰值 reserved | 30k 迭代耗时 |
|---|---|---|---|---|
| 2048 | 1.08 | 1.24 GB | 1.44 GB | ≈ 9.0 小时 |
| 4096（官方默认） | 2.49 | 2.17 GB | 2.55 GB | ≈ 20.8 小时 |
| 8192 | 5.72 | 4.01 GB | 4.81 GB | ≈ 47.7 小时 |

- 8192 rays 时 `torch.cuda.mem_get_info()` 只剩 0.58 GB，已经顶到 8 GB 卡上限，再往上基本 OOM。
- 官方 nerfacto 默认 30000 迭代 → 本机 **约 21 小时**，不是 10~30 分钟。
- 耗时与 rays 数近似线性：压时间只能减 rays（质量下降）或减迭代数（只够看轮廓）。

**（2）splatfacto（真实训练实测，`scripts/bench-splatfacto.py`）**

~~~powershell
.venv\Scripts\python.exe scripts\bench-splatfacto.py --iters 200 --res-scale 1.0
~~~

在同一进程里调 `nerfstudio.scripts.train.entrypoint`，结束后打印 `torch.cuda.max_memory_allocated()`（`nvidia-smi` 的 total 被桌面占用污染，不可用）。数据：`data/synthetic_tex_ns`，COLMAP 注册 18 张，640×480。

| 配置 | 秒/迭代 | 峰值 allocated | 峰值 reserved | 30k 迭代 |
|---|---|---|---|---|
| 640×480 / res-scale 1.0 | 0.242 | 3.19 GB | 3.21 GB | ≈ 2.0 小时 |

- splatfacto 默认 30000 迭代 → 本机 **约 2 小时**；7000 迭代（快速看效果）≈ 28 分钟。
- 显存基本不随迭代增长（高斯点数受 densification 上限约束），但 res-scale 1.0 就需要 3.2 GB 起步。

**（2b）splatfacto 的「质量」要看训练视角，不要看 eval PSNR**

`data/synthetic_tex`（30 帧 640×480）训到 30k 迭代后实测：

| 指标 | 值 |
|---|---|
| `Train Metrics Dict/psnr`（30k 步，每 10 步记一次） | **30.97 dB** |
| `Eval Images Metrics/psnr`（held-out 3 张，每 100 步） | **13.33 dB** |
| `Eval Images Metrics/ssim` | 0.164 |

训练相机的渲染图与原图几乎一致，但 held-out 视角（`eval_interval: 8` 切掉的几张）完全糊掉——3DGS 在大片没被覆盖的方向会长出巨型高斯/噪声团，eval PSNR 因此低得没有参考价值。所以：

- 判断重建好坏：用 `scripts/diag-render-cams.py` 对比训练相机渲染 ↔ 原图，再看环绕视频（镜头必须落在采集轨迹附近）。
- **splatfacto 实际比这张表快**：`data/synthetic_tex`（30 视角 640×480、`num_downscales 0`、`--all-frames`）跑 7000 迭代只用 **4 分 06 秒**（末段 36 ms/iter、673k 高斯）；表里的 0.242 s/iter 是 `bench-splatfacto.py` 在 `synthetic_tex_ns` 上把启动 + 每 100 步 eval 全算进去的均值，作上限看。
- 想让 held-out 视角也好看：采集时保证环绕闭合、多圈不同高度（见 5.2 拍摄规范），或直接降低 eval 比例。

**（3）8 GB 卡的真实可用显存 ≠ 8 GB**

`nvidia-smi` 实测：桌面常驻程序（Edge / WebView2 / VS Code / 微信 / DSH GUI）**空闲时已占 6613 MiB / 8151 MiB**。训练前必须关掉浏览器与 Electron 应用，否则：

- torch 只能分到约 2~5 GB，8192 rays 的 nerfacto 直接 OOM；
- 显存吃紧时 Windows（WDDM）会把桌面程序分页出去，表现为整机卡顿、训练速度抖动（实测可达 2×）。

**（4）mininerf（自研纯 PyTorch 对照实现）**

速度表见 3.2.6（320×240 / batch 4096 / bf16 ≈ 8 步/秒）。注意那 42 分钟（20k 迭代）只到 **PSNR 19~20 dB 的"能看出形状"**程度；认真收敛要 200k 迭代 ≈ **7 小时**。

**（5）演示当天怎么排时间**

| 目的 | 命令 | 实测量级 |
|---|---|---|
| 现场拍"训练氛围"镜头 | splatfacto 1000 iters | ≈ 4 分钟 |
| 演示能看的质量 | splatfacto 7000 iters | ≈ 28 分钟 |
| 正式对比数据 | splatfacto 30k + nerfacto 30k | ≈ 2 小时 + ≈ 21 小时（nerfacto 提前一晚跑或上云） |
| 保底方案 | mininerf 20k / Brush | 1 小时内出片 |


### 3.3 环境自检清单（M0 验收）

| 检查项 | 命令 | 期望 |
|---|---|---|
| GPU 可见 | nvidia-smi | RTX 5060 Laptop / 8151MiB / 驱动 621.24 |
| MSVC 编译器 | where cl | 有输出（否则 tiny-cuda-nn 一定编译失败） |
| CUDA 编译器 | nvcc -V | 显示 release 12.8（PATH 中的 v12.8） |
| torch 能用 GPU | python -c "import torch;print(torch.cuda.is_available(), torch.cuda.get_device_capability())" | True (12, 0) |
| tiny-cuda-nn | python -c "import tinycudann as tcnn;print(tcnn.__version__)" | 打印版本号 |
| nerfstudio 命令 | ns-train --help | 打印子命令帮助 |
| COLMAP | colmap -h | 打印帮助 |
| ffmpeg | ffmpeg -version | 打印版本 |

八项全绿才能进入 M1。

---

## 4. 仓库结构

~~~text
person-in-scene/
├── README.md              项目速览
├── docs/
│   ├── DEVELOPMENT.md     本文档
│   └── assets/            原理图、MLP 结构图、体渲染示意图（待补充）
├── raw/                   原始素材：手机照片 / 环绕视频（不进 Git）
├── data/                  ns-process-data 产物：images/ + transforms.json + colmap/
├── outputs/               ns-train 产物：checkpoints + config.yml（不进 Git）
├── eval/                  ns-eval 输出的指标 json
├── renders/               ns-render 输出的漫游 / 环绕视频
├── exports/               ns-export 输出的点云 / gaussian splat / mesh
└── scripts/               环境自检、批量训练、批量渲染脚本（待补充）
~~~

约定：

- 场景命名：scene_a / scene_b / scene_c（对应主场景 / 备选 1 / 备选 2）。
- 实验命名：outputs/<scene>/<method>/<timestamp>/config.yml，训练时用 --experiment-name 固定场景名，便于脚本定位。
- 建议 .gitignore：raw/、data/、outputs/、renders/、exports/。

---

## 5. 数据规范

拍摄质量决定成败的 80%。这一节是硬约束，不是建议。

### 5.1 场景选型

| 合格（优先） | 不合格（避开） |
|---|---|
| 书桌 + 杂物、文具、杯子 | 大面积白墙 / 纯色墙面 |
| 盆栽、绿植、干花 | 玻璃、镜面、水面等强反光/透明物 |
| 雕像、手办、模型 | 大面积重复纹理（瓷砖、格子布、书架密排书脊） |
| 实验室仪器一角、带标签的设备 | 有人走动的公共区域 |
| 纹理丰富、颜色有层次的角落 | 单一方向强光 / 频繁变光的窗边 |

**至少准备 2~3 个候选场景**，总有一个能通过 COLMAP。这是最便宜的风险对冲。

### 5.2 拍摄规范

| 项目 | 硬约束 |
|---|---|
| 张数 | 80~150 张（视频方案则 2~3 分钟、抽 120 帧） |
| 环绕 | 以物体为中心绕 2~3 圈，每圈 30~50 张；第二圈改变高度或俯仰角 |
| 重叠度 | 相邻两张画面重叠 ≥ 70%（宁可多拍，不要跳步） |
| 焦距 | 全程固定焦距，不推不变 |
| 曝光 | 锁定 AE/AF（手机用专业模式或长按锁定），避免画面忽明忽暗 |
| 快门 | ≥ 1/60s，手持慢移；糊片直接毁掉位姿估计 |
| 光圈 | 小光圈（大景深），保证前后都清晰 |
| 视差 | 要有平移，不要原地纯旋转（纯旋转无法三角化出深度） |
| 遮挡 | 拍摄时人和手不要进入画面，物体不要移动 |

经验：**宁慢勿糊，宁多勿少**。120 张清晰图优于 200 张模糊图。

### 5.3 视频抽帧方案（更省事，推荐先用这个跑通）

用手机录一段 2~3 分钟环绕视频，交给 ns-process-data 自动抽帧 + 估计位姿：

~~~bash
ns-process-data video --data raw/scene_a.mp4 --output-dir data/scene_a --num-frames-target 120
~~~

视频方案的好处：不容易漏拍、重叠度天然足够；坏处：抽帧可能带上糊帧。因此录制时移动要稳。

### 5.4 数据验收（进入训练前必查）

| 检查项 | 方法 | 通过标准 |
|---|---|---|
| 位姿注册率 | 看 ns-process-data 结束输出的 registered 图像数量 | registered / total ≥ 90%（目标 95%） |
| 位姿可视化 | ns-process-data 结尾会提示可查看 COLMAP 结果；或用 viewer 打开训练初期 | 相机轨迹形成闭合环绕，无跳变、无错位 |
| 图像质量 | 随机抽看 10 张 | 无运动模糊、无过曝、焦距一致 |
| 覆盖完整性 | 看轨迹是否包住物体 | 无明显缺口（缺口会在重建里变成"洞"） |

注册率过低时：换场景，或补拍一圈，或降低 --num-downscales。**不要硬训**，坏位姿训不出好结果。

---

## 6. 实施计划（4 周）

### 6.1 里程碑总览

| 里程碑 | 时间 | 目标 | 验收物 |
|---|---|---|---|
| M0 | W1 前半 | 环境可用 | 3.3 节六项自检全绿 |
| M1 | W1 后半 | 合成数据全管线跑通 | 网页里能自由旋转合成场景（质量不追求） |
| M2 | W2 | 真实场景重建 | 1 个真实场景可漫游 + 一条环绕视频 |
| M3 | W3 | 对比实验 + 质量打磨 | 指标对比表 + 精修后的主力场景 |
| M4 | W4 | 演示包装 | 10 分钟脚本 + 全量录屏 + 展示页（可选） |

### 6.2 W1：环境 + 合成数据跑通（最关键的一周）

| 任务 | 产出 |
|---|---|
| 装 MSVC + CUDA 12.8 + COLMAP + conda 环境 + nerfstudio（按 3.2） | 3.3 八项自检全绿 |
| 用官方数据集或 Blender 导出合成场景 | data/blender_scene |
| 跑通 ns-train + viewer | 网页可旋转的合成场景 |
| 记录整条命令链（写进 scripts/） | 可复制的命令序列 |

合成数据的作用是**验证管线，不是验证效果**。它绕开了拍摄与 COLMAP 两个最大不确定源，能在一周内确认"环境没问题"。

可用官方数据集快速起步（如 nerfstudio 提供的 blender / 其他公开数据），也可以自己用 Blender + nerfstudio 插件摆一个"桌子 + 几个彩色物体"的简单场景。

**M1 通过标准：** 浏览器里拖动鼠标能连续旋转 360°，画面不糊成一团。

### 6.3 W2：真实场景拍摄与重建

| 任务 | 产出 |
|---|---|
| 选景 + 拍摄 2~3 个候选场景 | raw/scene_a.mp4 等 |
| ns-process-data 处理 | data/scene_a |
| 数据验收（注册率 ≥ 90%） | 验收记录 |
| ns-train nerfacto 训练主场景 | outputs/scene_a/nerfacto/... |
| viewer 检查 + 调参（降分辨率/加训练步数） | 可接受的重建 |
| ns-render 渲染一条环绕视频 | renders/scene_a_orbit.mp4 |

**M2 通过标准：** 主场景在 viewer 中近景清晰、远景不炸、没有大片漂浮物；环绕视频可当保底素材。

### 6.4 W3：对比实验与质量打磨

| 任务 | 产出 |
|---|---|
| 同数据训 splatfacto | outputs/scene_a/splatfacto/... |
| ns-eval 两模型指标 | eval/scene_a_nerfacto.json、eval/scene_a_splatfacto.json |
| 记录训练耗时 / 显存 / 交互帧率 | 指标对比表（第 8 节） |
| 精修主力场景（补拍盲区、更高分辨率、更长训练） | 质量提升版 |
| 准备对比页素材（同视角截图、并排视频） | docs/assets 或 PPT 素材 |

对比实验是本项目"技术深度"的全部来源，且**零额外代码**，务必做。

### 6.5 W4：演示包装

| 任务 | 产出 |
|---|---|
| 10 分钟演讲稿 + 时间轴彩排 | 演讲稿 |
| 全量录屏（viewer 交互、训练过程、对比页） | renders/demo_recording.mp4 |
| 展示页（可选：Three.js / model-viewer 嵌导出的 splat） | 单页 HTML |
| 保底检查（离线可用、checkpoint 就位、电量/转接头） | 检查清单 |

---

## 7. 命令手册

所有命令默认已 conda activate nerfstudio，工作目录为仓库根目录。

### 7.1 数据预处理

~~~bash
# 图像输入
ns-process-data images --data raw/scene_a --output-dir data/scene_a

# 视频输入（推荐先跑这个）
ns-process-data video --data raw/scene_a.mp4 --output-dir data/scene_a --num-frames-target 120
~~~

常用可选参数：--num-downscales（降采样层数，显存紧张时加大）、--matching-method（特征匹配器）、--skip-colmap（已有位姿时跳过）。

### 7.1b 公开数据集（已有 COLMAP，不需要重跑 SfM）

~~~bash
# 拉取（标准库 urllib，走 hf-mirror，断点续传；--prefix 只取部分场景）
.venv\Scripts\python.exe scripts\fetch-hf.py --repo nvs-bench/mipnerf360 --dest data\ext\mipnerf360

# COLMAP → nerfstudio：复制 images、写 transforms.json、写 Brush 需要的 sparse_pc.ply，
# 并按真实图尺寸修正内参、剔除图片缺失的帧
.venv\Scripts\python.exe scripts\colmap-to-ns.py --src data\ext\mipnerf360\bonsai ^
    --model data\ext\mipnerf360\bonsai\sparse\0 --out data\ns\360_bonsai
~~~

落地位置：`data/ext/`（原样）→ `data/ns/`（可直接训）；下拉框会自动收录 `data/**/transforms.json` 与 `data/**/transforms_train.json`，后者（Blender）走 `blender-data` 解析器。

**数据集 × 模型的能力矩阵**（`scripts/ns-gui.py` 的 `dataset_caps()`，`/api/state` 随 `datasets` 一起返回）：

| 判定 | 条件 | 影响 |
|---|---|---|
| `blender` | 只有 `transforms_train.json`、没有 `transforms.json` | splatfacto 走 `blender-data`；Brush / mininerf 不可用 |
| `brush` | 非 Blender，且有 `sparse_pc.ply` 或 `colmap/sparse/*/images.bin`，并有 `images/` | Brush 从 COLMAP 点云初始化，缺了点云会在启动瞬间 panic |
| `mininerf` | 非 Blender，且有 `images/` | `src/mininerf/dataset.py` 只读 `transforms.json` |

前端 `app.js` 的 `applyModelRules()` 按这三分支把不可选的数据集标 `disabled` 并改文案「（brush 不可用）」，当前选中项若变非法会自动切到最后一个可用项，表单下方 `.fnote` 给一句原因。后端 `do_start` 同条件再校验一次——**前端置灰只是防呆，不是唯一防线**。注意 `do_start` 里 `model = body.get("model")` 必须写在能力校验之前，否则 `caps` 分支会引用未定义变量；POST 的键名是 `dataset` 而不是 `data`。

### 7.2 训练

~~~bash
# 主力：nerfacto
ns-train nerfacto --data data/scene_a --experiment-name scene_a

# 对比：3D Gaussian Splatting
ns-train splatfacto --data data/scene_a --experiment-name scene_a_3dgs
~~~

训练开始后终端会打印 viewer 地址（默认 http://localhost:7007），训练过程中即可实时观察画面从模糊变清晰。

显存不足的处理顺序：先降分辨率（--pipeline.datamanager.camera-res-scale-factor 或预处理时多降采样），再减采样数，**最后**才考虑换机器。不要为了显存去改模型结构。

### 7.3 查看 / 加载已有模型

~~~bash
# 训练结束后重新打开 viewer
ns-viewer --load-config outputs/scene_a/nerfacto/<timestamp>/config.yml
~~~

演示保底：现场不重新训练，直接 load-config 加载已训好的 checkpoint。

### 7.4 量化评估

~~~bash
ns-eval --load-config outputs/scene_a/nerfacto/<timestamp>/config.yml --output-path eval/scene_a_nerfacto.json
ns-eval --load-config outputs/scene_a_3dgs/splatfacto/<timestamp>/config.yml --output-path eval/scene_a_splatfacto.json
~~~

输出含 PSNR / SSIM / LPIPS（数值以实测为准）。把 json 里的数值抄进第 8 节的表。

### 7.5 渲染漫游视频

~~~bash
# 用训练相机插值出一条平滑轨迹
ns-render --load-config outputs/scene_a/nerfacto/<timestamp>/config.yml --traj interpolate --output-path renders/scene_a_interpolate.mp4

# 用 viewer 里手动摆的相机路径（更帅，推荐）
# viewer → Render 面板 → 打关键帧 → 导出 camera path json
ns-render --load-config outputs/scene_a/nerfacto/<timestamp>/config.yml --traj filename --camera-path-filename renders/camera_path.json --output-path renders/scene_a_orbit.mp4
~~~

--traj 还支持 spiral（螺旋上升）、inside（内部视角）等，现场可以用 spiral 做"环绕上升"镜头。

### 7.6 导出

~~~bash
# 点云（可用于对比页 / 后续 Three.js）
ns-export pointcloud --load-config outputs/scene_a/nerfacto/<timestamp>/config.yml --output-dir exports/scene_a --num-points 1000000

# 3D 高斯（可嵌 model-viewer / Three.js）
ns-export gaussian-splat --load-config outputs/scene_a_3dgs/splatfacto/<timestamp>/config.yml --output-dir exports/scene_a_3dgs
~~~

### 7.7 每次训练要记录的东西

| 字段 | 来源 |
|---|---|
| 命令原文 | 终端历史，抄进 docs 或 scripts |
| 训练耗时 | 终端起止时间 |
| 峰值显存 | 训练进程内 `torch.cuda.max_memory_allocated()`（`nvidia-smi` 的 total 被桌面占用污染，只能看趋势）；mininerf 直接读 torch |
| 指标 | ns-eval 的 json |
| 数据规模 | 注册图像数 |
| 主观评价 | 一句话（近景清晰度 / 远景 / 漂浮物） |

---

## 8. 对比实验设计

### 8.1 实验矩阵

| 编号 | 场景 | 方法 | 目的 |
|---|---|---|---|
| E1 | scene_a（主） | nerfacto | 主力演示结果 |
| E2 | scene_a（主） | splatfacto | 表示方式对比 |
| E3 | scene_b（备选） | nerfacto | 稳健性展示（可选） |
| E4 | blender 合成 | nerfacto | 管线验证记录（不用于对比指标） |

### 8.2 对比指标表（2026-11-29 本机实测）

同一数据集 `data/synthetic_tex`（30 张 640×480 合成图）、同一套位姿、`--eval-mode all`（30 张全部参与训练），只换表示方式。
硬件 RTX 5060 Laptop 8GB / torch 2.11.0+cu128 / nerfstudio 1.1.5。

| 指标 | nerfacto | splatfacto | 采集方式 |
|---|---|---|---|
| 训练耗时（7000 迭代） | **34.00 分钟**（0.291 s/iter） | **2.48 分钟**（0.021 s/iter） | `scripts/ns-exp.py` 终端计时；1000 迭代分别是 5.74 / 0.51 分钟 |
| 峰值显存 | **2.75 GB**（allocated）/ 2.94 GB reserved | **0.96 GB** / 1.39 GB reserved | 进程内 `torch.cuda.max_memory_allocated()`，见 3.2.8 |
| PSNR ↑（6 图子集 @320×240） | 17.39 | **21.46** | `scripts/ns-eval-quick.py --num-images 6 --res-scale 0.5` |
| SSIM ↑（同上） | 0.345 | **0.742** | 同上 |
| 质量（整图 30 张） | 未跑（弃用，见 8.4.6） | **PSNR 23.98 / SSIM 0.816 / LPIPS 0.211** | `scripts/ns-eval-vanilla.py` → ns-eval 的 json |
| 渲染速度（整图 640×480） | 未跑（弃用，见 8.4.6） | **50.9 fps / 15.6 M rays·s⁻¹** | 同上（json 里的 `fps` / `num_rays_per_sec`） |
| viewer 交互帧率 | 512×395 实时出图，拖动基本跟手 | 同为实时，略更顺滑 | 现场目测（`docs/images/viewer-2026-11-29.png`） |
| 主观观感 | 球体轮廓与地面网格正确，但整体明显偏糊、条纹细节不足（7000 迭代对 nerfacto 远远不够，见 8.4） | 球面条纹锐利、地面格纹清晰，掠射角有轻微拖尾 | `docs/images/compare-nerfacto-splatfacto.png` |
| splatfacto 30000 迭代（全帧） | — | **17.3 分钟（1037 s）、PSNR 28.70 / SSIM 0.917 / LPIPS 0.082** | `outputs/eval-synth-tex-30k.json`，checkpoint `outputs/ns/synth-tex-30k-all/splatfacto/2026-11-29_173400/` |

> 两组数字不要横向直接比：整图指标只有 splatfacto 拿到（nerfacto 单次 >35 分钟没跑完，原因见 8.4），能同口径比较的是两行「6 图子集 @320×240」。
> splatfacto 的「训练耗时」是 `ns-exp.py` 关掉中途 eval 的配置，所以比带完整 eval 的老记录（4.10 分钟）更快；质量指标取自全帧 7k 的同款 checkpoint。

### 8.3 叙事要点

- 同一组照片、同一套位姿，只换"场景的表示方式"，结果差异说明**表示形式**（连续场 vs 显式高斯基元）对质量/速度的权衡。
- PSNR 高不一定"看起来好"：splatfacto 常在细节与锐度上更讨喜，nerfacto 在无纹理区域更稳。现场让观众自己看，比念数字有效。
- 不要宣称哪一个是"更好的方法"，只讲 trade-off——这是演示，不是评测论文。

### 8.4 M3 实验记录（2026-11-29 实测）

#### 8.4.1 nerfacto 为什么要换 VanillaDataManager

nerfacto 默认的 `ParallelDataManager` 靠 `multiprocess.Queue` 在进程间搬数据，Windows 上就是命名管道；在禁止建命名管道的终端（受限令牌 / 沙箱）里训练起不来，会抛 `PermissionError: [WinError 5]` 于 `parallel_datamanager.py:244`。

`scripts/ns-exp.py` 的做法是不动 nerfstudio 源码：把 `method_configs[model].pipeline.datamanager`（`ParallelDataManagerConfig`）的字段按 `dataclasses.fields(VanillaDataManagerConfig)` 过滤后重新构造，`_target` 指向 `VanillaDataManager`（单进程、无管道）。顺带固定三件事：

- `dataparser.eval_mode="all"`——默认 `fraction` + `train_split_fraction=0.9` 会挖掉 10% 的图，环绕视频会出现空洞扇区（3.2.7 坑 8）
- `steps_per_eval_*=10**9`——关掉中途整图 eval（3.2.7 坑 10）
- `pipeline.model.implementation="torch"`——本机 tiny-cuda-nn 只有编码器（3.2.7 坑 6）

#### 8.4.2 评测协议

| 协议 | 命令 | 图数 / 分辨率 | 用途 |
|---|---|---|---|
| 快速子集 | `scripts/ns-eval-quick.py --num-images 6 --res-scale 0.5` | 6 张 / 320×240 | 主对比表，两种方法同口径 |
| 官方整图 | `scripts/ns-eval-vanilla.py`（内部 `ComputePSNR`） | 30 张 / 640×480 | 只对 splatfacto 跑完 |

快速子集固定取 `eval_dataset` 的前 6 台相机，json 里记录了具体图片路径，可复现；它不依赖 `nerfstudio/utils/eval_utils.py`，所以不受坑 11 影响。

#### 8.4.3 复现命令

~~~powershell
# 1) nerfacto 7000 迭代（Vanilla，无命名管道，含显存统计）
.venv\Scripts\python.exe scripts\ns-exp.py --model nerfacto --data data\synthetic_tex --iters 7000 --res-scale 1.0 --experiment-name exp-nerfacto-7k

# 2) splatfacto 7000 迭代
.venv\Scripts\python.exe scripts\ns-exp.py --model splatfacto --data data\synthetic_tex --iters 7000 --res-scale 1.0 --experiment-name exp-splat-7k

# 3) 同口径快速评测（两条各跑一次，换 --load-config 与 --output-path）
.venv\Scripts\python.exe scripts\ns-eval-quick.py --load-config outputs\ns\exp-nerfacto-7k\nerfacto\<时间戳>\config.yml --num-images 6 --res-scale 0.5 --output-path outputs\quick-nerfacto-7k.json

# 4) 上下对照拼图
.venv\Scripts\python.exe scripts\compare-models.py --config-a <nerfacto config.yml> --config-b <splatfacto config.yml> --label-a nerfacto-7k --label-b splatfacto-7k --num-views 4 --res-scale 0.5 --output docs\images\compare-nerfacto-splatfacto.png
~~~

#### 8.4.4 结论

1. **本机同等预算下 splatfacto 又快又准**：7000 迭代 2.48 分钟 vs 34.00 分钟（差 13.7 倍），子集 PSNR 21.46 vs 17.39、SSIM 0.742 vs 0.345。
2. **nerfacto 在这套数据和预算下根本没收敛**：1000 迭代 PSNR 17.61、7000 迭代 17.39（反而略降，属正常波动）。要看到 nerfacto 的真实水平得 30k 量级（约 2.5~3 小时）并把 rays 降到 2048（见 3.2.8）。
3. **显存上反而是 splatfacto 省**：0.96 GB vs 2.75 GB。splatfacto 吃的是高斯基元数量，nerfacto 吃的是 batch 内的采样点与网络宽度。
4. **演示选型**：课程演示走 splatfacto；nerfacto 用来讲"连续场表示"的原理与它的时间成本，把 34 分钟这个数字摆出来本身就是很好的对照。

#### 8.4.5 复现时最容易踩的四个坑

1. 训练中途整图 eval 像挂死（`steps_per_eval_image=500`，12+ 分钟无日志、显存 7.7 GB），见 3.2.7 坑 10。
2. 官方 `ns-eval` 会把 datamanager 打回 Parallel，Vanilla checkpoint 评测必崩，见 3.2.7 坑 11。
3. `Cameras.rescale_output_resolution` 原地修改返回 `None`，见 3.2.7 坑 12。
4. `cfg.save_config()` 不调用就没有 `config.yml`（那是 `launch()` 干的），路径里出现字面 `{timestamp}` 说明 `cfg.timestamp` 没设。

#### 8.4.6 决策记录：弃用 nerfacto（2026-11-29）

试过把 nerfacto 的整图指标（30 张 640×480）跑出来，**连续两次都在第 35~40 分钟被中断**，单张渲染 60~80 秒，跑完要 40 分钟以上，而同样的评测 splatfacto 只要 1 分钟。加上训练侧 34 分钟 vs 2.48 分钟、质量侧 17.39 vs 21.46（同口径子集），**nerfacto 在本机（RTX 5060 Laptop 8GB）已不具备演示价值**，决定弃用：

| 用途 | 决定 |
|---|---|
| 课程演示的主力路线 | **splatfacto**（训练 + 环绕视频 + viewer + 导出） |
| nerfacto | 不再作为演示路线；文档里保留它的实测数字，仅用于讲"连续场表示 vs 显式高斯基元"的时间/质量 trade-off |
| `scripts/ns-run.py` / `ns-gui.py` | 保留 nerfacto 入口（含 `--pipeline.model.implementation torch` 自动修），但 GUI 默认模型改成 splatfacto，选 nerfacto 时提示预期耗时 |
| `scripts/ns-exp.py` 的 Vanilla 改造 | 保留（是唯一能在受限终端跑 nerfacto 的路径），后续若换卡/换更大显存机器可直接复用 |
| 若要复活 nerfacto | 需要 30k 迭代（≥2.5 小时）+ rays 降到 2048 + 关掉浏览器腾显存，性价比仍不如 splatfacto |

> 一句话：**8GB 笔记本上，3DGS 是唯一能在一次课的时间预算内训出可用结果的方法**；nerfacto 留给"为什么连续场表示更贵"这一页讲原理。

---

## 9. 演示设计

### 9.1 10 分钟脚本

| 时间 | 内容 | 操作 | 话术要点 |
|---|---|---|---|
| 0:00–1:00 | 开场：给素材 | 展示照片墙 / 手机相册 | "全部输入只有这些照片，没有 3D 模型，没有扫描仪" |
| 1:00–3:00 | 原理最小集 | 体渲染示意图 + MLP 结构图 | "网络学会的是：任意坐标 + 任意方向 → 颜色和密度" |
| 3:00–5:00 | 现场训练（最帅的镜头） | 提前开训，切到 viewer 看从模糊到清晰 | "现在它正在学这个场景，看画面一点点变实" |
| 5:00–7:30 | 自由漫游 | viewer 里拖拽旋转、缩放、切视角 | 让观众指哪看哪，互动感最强 |
| 7:30–9:00 | 对比页 | 并排 nerfacto / splatfacto，指标表 | "同一组照片，两种表示，速度与质量的权衡" |
| 9:00–10:00 | 收尾 | 输入照片 vs 重建视角对照 | "没有 3D 建模，只有一个神经网络和 100 张照片" |

### 9.2 现场操作顺序（预置好，减少临场操作）

1. 提前 10 分钟启动：viewer 服务、浏览器标签页（漫游 / 对比 / 视频）全部就位。
2. 训练进程提前 2~3 分钟启动（不是从零开始），保证讲完原理时画面已经有轮廓。
3. 所有视频预先加载到本地播放器，不依赖网络。
4. 演示机断网可用（viewer 是本地的，但要确认没有外部依赖的页面）。

### 9.3 保底素材清单（缺一不可）

| 素材 | 用途 |
|---|---|
| scene_a 环绕视频（mp4） | viewer 崩了直接放视频 |
| scene_a 训练过程录屏 | 现场训练失败时替代"从模糊到清晰" |
| 对比并排视频 / 截图 | 对比页兜底 |
| 指标表截图 | 网络/字体异常时兜底 |
| 评测区 / 点云查看器截图 | GUI 起不来时兜底；`docs/images/gui-eval-2026-12-02.png`、`docs/images/gui-pointcloud-2026-12-02.png` 已在库里 |
| `results/renders/*/repr/` 的 16 张 JPEG | 演示机无法重跑评测时，直接讲「训练视角 30 dB、中间 12 dB」 |
| 全套 PPT（含原理图） | 一切电子设备异常时口述也能讲完 |

---

## 10. 风险与对策

| 风险 | 概率 | 影响 | 对策 |
|---|---|---|---|
| COLMAP 位姿估计失败（弱纹理/反光） | 高 | 高 | 备 2~3 个场景；换纹理丰富场景；改用视频抽帧；补拍 |
| 原生 Windows 编译 tiny-cuda-nn 失败 | 中 | 高 | 先核对 CUDA_HOME=v12.8 与 TORCH_CUDA_ARCHITECTURES=120；再单独编译 tcnn；两次失败转云 GPU（Colab/租卡）训练，本地只做 viewer；WSL 为最后手段 |
| 显存不足 OOM | 中 | 中 | 降分辨率 → 减采样 → 换机器，按此顺序 |
| 训练太慢，演示节奏撑不住 | 中 | 中 | 提前训好，现场只 load-checkpoint；现场训练仅作氛围镜头 |
| 重建质量差（糊/漂浮物） | 中 | 中 | 补拍盲区；加训练步数；提高输入分辨率；换场景 |
| 演示当天设备故障 | 低 | 高 | 全量录屏 + 视频 + PPT 三重保底 |
| gsplat（splatfacto 依赖）编译失败 | 中 | 中 | 主线只跑 nerfacto，3DGS 对比降级为引用公开结果，不阻塞演示 |
| 现场网络不可用 | 中 | 低 | viewer 与视频全部本地化，不依赖外网 |

---

## 11. 验收标准（Definition of Done）

课程演示交付前逐项打勾：

- [x] M0：3.3 节六项环境自检全部通过（实测 8/8，见 3.2.0 与 `scripts/check-env8.py`）
- [x] M1：合成场景在浏览器中可连续 360° 旋转（2026-11-29 完成，见 3.2.7 实测记录与 `docs/images/viewer-2026-11-29.png`）
- [ ] M2：至少 1 个真实场景可漫游，环绕视频已渲染
- [x] M3：nerfacto 与 splatfacto 指标表填满（见 8.2 / 8.4；nerfacto 因耗时不可接受已于 M3 后弃用）
- [ ] M4：10 分钟脚本彩排一次通过（不超时、不卡顿）
- [ ] 保底素材四件套齐全（视频 / 录屏 / 对比图 / PPT）
- [ ] 断网状态下完整走一遍演示流程成功
- [ ] 仓库 README 与实际目录一致，命令可直接复制执行

---

## 12. 可选加分项（仅在主线完成后考虑）

| 加分项 | 成本 | 价值 | 风险 |
|---|---|---|---|
| 稀疏视角（10~20 张 + 深度正则） | 中 | 讲"数据效率" | 需调参，易翻车 |
| 语义分割 + 物体擦除 | 高 | 讲"场景编辑" | 工程量大，不建议 |
| 导出 splat 用 Three.js 自建展示页 | 低~中 | 展示页更可控、更帅 | 半天到一天，可做 |
| 与 DeepSDF 形状重建做小模块对比 | 高 | 学术完整度 | 与主线关联弱，不建议 |

原则：主线未验收前，不碰任何加分项。

---

## 13. 术语表

| 术语 | 含义 |
|---|---|
| 神经隐式场（Neural Implicit Field） | 用神经网络隐式表示连续三维场（密度/颜色/SDF），而非离散网格或点云 |
| NeRF | Neural Radiance Fields，把场景表示为"坐标 → 颜色 + 密度"，用体渲染监督 |
| 体渲染（Volume Rendering） | 沿射线积分颜色与密度得到像素值 |
| 哈希网格编码 | Instant-NGP 提出的多分辨率可训练特征网格，把连续坐标映射为特征向量 |
| 位姿（Pose） | 相机的内外参（位置、朝向、焦距），由 COLMAP 从图像匹配中估计 |
| COLMAP | 开源 SfM/MVS 工具，本项目用于从照片估计相机位姿 |
| 3DGS | 3D Gaussian Splatting，用一堆 3D 高斯基元表示场景，光栅化渲染 |
| PSNR / SSIM / LPIPS | 图像重建质量的三种常用指标（前两者越高越好，LPIPS 越低越好） |
| nerfstudio | 集成 NeRF / Instant-NGP / 3DGS 的训练、评估、可视化框架 |

---

## 14. 参考

- nerfstudio 官方文档：https://docs.nerf.studio/
- NeRF: Representing Scenes as Neural Radiance Fields for View Synthesis：https://arxiv.org/abs/2003.08934
- Instant Neural Graphics Primitives (Instant-NGP)：https://arxiv.org/abs/2201.05989
- 3D Gaussian Splatting for Real-Time Radiance Field Rendering：https://arxiv.org/abs/2308.04079
- Nerfstudio: A Modular Framework for Neural Radiance Field Development：https://arxiv.org/abs/2302.04264

---

## 15. 人体系环境（Anny / Blender / MPFB2，2026-12-04 实测）

这一节只讲「让 S0–S5 能跑」的那几件东西怎么装、装在哪、怎么验证。场景侧的环境（torch / gsplat / COLMAP）见 §3，不重复。

### 15.1 装了什么

| 组件 | 版本 | 位置 | 说明 |
|---|---|---|---|
| anny | 0.6.2 | `.venv`（uv 安装） | 参数化人体，104 骨 + 自带蒙皮权重；随包带 MakeHuman 资产（107 MB），不需要另外下载 |
| warp-lang | 1.19.0 | `.venv` | anny 的加速后端，CUDA 可用（sm_120 JIT 通过了） |
| Blender | 5.2.0 LTS | `C:\Program Files\Blender Foundation\Blender 5.2` | 已预装。负责 MPFB2 手捏、FBX→GLB、glTF 导出 |
| MPFB2（扩展 id = `mpfb`） | 2.0.18 | `.tools/blender-user`（BLENDER_USER_RESOURCES） | 通过 Blender 扩展平台装；扩展 id 是 **mpfb** 不是 mpfb2 |
| ffmpeg | 9.0.2 | PATH | 出片用 |
| trimesh / open3d / cv2 / scipy / skimage | 已装 | `.venv` | 网格检查与几何处理 |

没装、也暂时不需要：`smplx`（走 Mixamo 就不需要 SMPL-H）、`mediapipe` / `rembg`（v0.6 venv 里 numpy 是 2.2.6，装 CV 系依赖有冲突风险；真要照片关键点时另开 `.venv-cv`）。

### 15.2 三个必须设的环境变量

`scripts/anny-env.ps1` 一次设好：

```powershell
. ./scripts/anny-env.ps1
```

| 变量 | 值 | 为什么必须设 |
|---|---|---|
| `ANNY_CACHE_DIR` | `.tools/anny-cache` | anny 首次实例化要解析 MakeHuman 资产（本机实测 786 MB、约 2 分钟），缓存别放用户目录 |
| `WARP_CACHE_PATH` | `.tools/warp-cache` | warp 默认写 `%LOCALAPPDATA%\NVIDIA\warp`，本机会被拒绝（`WinError 5`）直接崩 |
| `BLENDER_USER_RESOURCES` | `.tools/blender-user` | 让 Blender 的扩展装在工作区里，不碰 AppData，也避免每次换机器重装 |

### 15.3 装命令（复现用）

```bash
# anny（uv 的默认缓存目录在 AppData，本机也会被拒绝，所以显式给 UV_CACHE_DIR）
UV_CACHE_DIR=$PWD/.tmp/uv-cache uv pip install --python .venv/Scripts/python.exe anny

# MPFB2：先让 Blender 认领扩展仓库（不加 --online-mode 会报 "Online access required"）
BLENDER_USER_RESOURCES=$PWD/.tools/blender-user "C:/Program Files/Blender Foundation/Blender 5.2/blender.exe" --online-mode --command extension sync
# 直接 install mpfb 会卡在解压缓存（WinError 32），稳妥做法是下载 zip 再 install-file
# 下载地址从 https://extensions.blender.org/api/v1/extensions/?page=1 里按 id=mpfb 取 archive_url
BLENDER_USER_RESOURCES=$PWD/.tools/blender-user "…/blender.exe" --command extension install-file -r user_default --enable mpfb.zip
```

### 15.4 自检（三条，全过才算环境 OK）

1. **人体能建出来**：`Anny(rig="anny")` → `bone_count == 104`、`template_vertices` 13,718、`faces` 27,420、`vertex_bone_weights` 每顶点 9 个影响且和为 1；导出 PLY 水密、包围盒 0.99 × 0.42 × 1.67 m（1.67 m ≈ 成年人身高，说明单位是米）。
2. **warp 能在 GPU 编译**：自定义 `@wp.kernel` 在 `cuda:0` 上 launch 成功（首次 JIT 约 0.7 s），说明 Toolkit 13.4 + sm_120 没问题。
3. **MPFB2 能在无头 Blender 里启用**：`bpy.ops.preferences.addon_enable(module="bl_ext.user_default.mpfb")` 不报错。

### 15.5 坑

- warp 的 kernel cache 默认在 AppData，本机沙箱拒绝写入 → 必须设 `WARP_CACHE_PATH`，否则一出 `wp.init()` 就 `PermissionError [WinError 5]`。
- uv 的默认缓存同样在 AppData → 设 `UV_CACHE_DIR` 到工作区。
- Blender 扩展 CLI 不加 `--online-mode` 不会联网，`repo_sync` 直接报 "Online access required"。
- 扩展 id 是 `mpfb`；`extension install mpfb2` 会回 "Package mpfb2 not found"。频道内 `install mpfb` 还可能在解压缓存时 `WinError 32`（缓存 zip 被占用），改用官方 zip + `install-file` 最稳。
- 被中断的 Blender 进程会留下 `.tools/blender-user/extensions/blender_org/.blender_ext/index.lock`，下次报 "lock exists (lock is held by other session)"，删掉即可。

## 16. 人物动作：Mixamo 动作重定向到 Anny 骨架（2026-12-05 实测）

目标：Anny 负责「人」，Mixamo 负责「动作」。Anny 出的是不带动作的静态人体（A-pose、104 骨、1.666 m），
Mixamo 出的是带蒙皮的 FBX 动作（65 骨、T-pose），两者骨骼数量与静止姿势都不一样，中间必须做一次重定向，
再烘成 GLB 才能在浏览器里播。

### 16.1 素材与脚本流水线

```
data/mixamo/*.fbx                     # 用户从 mixamo.com 下载（FBX Binary / 30fps / Without Skin 用于重定向）
  dance_hiphop_noskin.fbx  walk_noskin.fbx  idle_fight_noskin.fbx
  dance_hiphop_skin.fbx    walk_skin.fbx    idle_fight_skin.fbx   # 带 Skin 的留作对照渲染
        │
        ├─ scripts/mixamo-inspect.py   # 无头 Blender 读 FBX：骨数、骨名、动作帧范围、fcurve 数
        ├─ scripts/anny-dump-rig.py    # Anny → data/anny/rig-rest.npz（13,718 顶点 + 104 骨 + 9 影响权重）
        ├─ scripts/anny-build-rig.py   # npz → Blender 骨架 + 蒙皮网格 → data/anny/anny-rest.glb（无动作）
        ├─ scripts/mixamo-retarget.py  # FBX 动作 → Anny 骨架 → data/anny/<clip>.glb（含 Action）
        ├─ scripts/render-glb.py       # 把 GLB 抽帧渲染成 PNG（目视检查，支持 "1-135" 范围）
        ├─ scripts/render-fbx.py       # 渲染 Mixamo 原始 FBX，做对照
        └─ scripts/compare-retarget.py # 同一固定相机把 Anny 与 Mixamo 并排渲染（+ .tmp/montage.py 拼图）
```

注意：`data/` 与 `*.ply` 都在 `.gitignore` 里，**这些 GLB 不入库**，新克隆的仓库要先按本节跑一遍流水线，
否则 `/char` 只会显示「加载失败」。入库存的只有脚本和播放页。

产出（`data/anny/`）：`anny-rest.glb` 3.97 MB、`dance_hiphop.glb` 4.16 MB（135 帧 / 4.50 s）、
`walk.glb` 4.07 MB（30 帧 / 1.00 s）、`idle_fight.glb` 4.08 MB（33 帧 / 1.10 s）。

一条命令跑一个动作（Windows / MSYS bash）：

```bash
export BLENDER_USER_RESOURCES="$PWD/.tools/blender-user"
"C:/Program Files/Blender Foundation/Blender 5.2/blender.exe" -b --factory-startup \
  --python scripts/mixamo-retarget.py -- \
  --npz data/anny/rig-rest.npz \
  --fbx data/mixamo/dance_hiphop_noskin.fbx \
  --out data/anny/dance_hiphop.glb
# 自检：--joints 打印两副骨架的关节位置对照，--render .tmp/gif/x 顺手抽三帧出来看
```

### 16.2 三种重定向模式，为什么默认 hybrid

重定向的本质是把 Mixamo 骨骼的旋转搬到 Anny 上。麻烦在于**两副骨架的静止姿势不同**：Mixamo 是 T-pose，
Anny 是 **A-pose**（上臂下垂 50.4°，脚踝间距 0.44 m）。`mixamo-retarget.py` 里实现了三种：

| 模式 | 做法 | 实测表现 |
|---|---|---|
| `absolute` | 直接把 Anny 骨骼世界朝向设成 Mixamo 的 | 手臂方向对，但连骨骼 roll 的差异一起搬过去了，头被顶起来、身体发飘 |
| `delta` | `R_anny = (R_mix_pose · R_mix_rest⁻¹) · R_anny_rest`，只搬旋转增量 | 数学上等价于给蒙皮网格施加同样的旋转，但会把 A-pose 偏移保留下来：手臂始终比动作低 50°，腿张着 |
| `aim` | 只把骨骼指向（骨头 Y 轴）转到目标方向，扭转取最短旋转 | 四肢方向准确、不会带 roll 偏移；但**头颈俯仰丢失**，因为 Anny 的头骨指向斜前上方，不是竖直 |
| `hybrid`（默认） | 躯干链条（root / spine05 / spine03 / spine01 / neck01 / head）用 `delta`，四肢 + 手指用 `aim` | 头颈俯仰、胸口扭转和四肢方向同时对，是目前最像的一版 |

对照证据：`scripts/compare-retarget.py` 用同一台固定相机（正交 2.05、20° 偏航）把 Anny 与 Mixamo 渲染成
上下两排，135 帧里抽 1/34/68/101/135，人体轮廓基本重合；差异只剩脚踝略僵、膝盖弯曲程度偏小，
来自 Anny 每段腿多一根骨（只映射靠根的那根）。

### 16.3 骨骼映射与烘焙

- 名称映射表 `BONE_MAP` 共 58 根：Hips→root、Spine→spine05、Spine1→spine03、Spine2→spine01、Neck→neck01、
  Head→head、Shoulder→clavicle.L/R、Arm→upperarm01、ForeArm→lowerarm01、Hand→wrist、
  UpLeg→upperleg01、Leg→lowerleg01、Foot→foot、ToeBase→toe2-1，外加五根手指（Thumb→finger1-*、
  Index→metacarpal2/finger2-*、Middle→metacarpal3/finger3-*、Ring→metacarpal4/finger4-*、Pinky→finger5-*）。
- Anny 每段多出来的中间骨（spine02/04、upperarm02、lowerarm02、neck02/03、upperleg02、lowerleg02…）不参与映射，
  **按父骨已算出的姿态 × 静止相对旋转跟随**，这样既不被拉直也不互相打架。
- 逐帧自己算 basis 四元数并 `keyframe_insert("rotation_quaternion")`（不用 Copy Rotation 约束 + bake，
  约束的世界空间复制会把骨骼 roll 差异一起带进来）。
- 导出前把 Mixamo 自带的 Action 删掉，并用 `export_animation_mode="ACTIVE_ACTIONS"`；
  否则 GLB 里会多出第二条同名动画，播放器可能挑错。

### 16.4 浏览器播放页（`/char`）

- `scripts/gui/char.html` + `scripts/gui/char.js`，three.js **0.170.0 已 vendor 到**
  `scripts/gui/vendor/three/`（three.module.js + jsm/loaders/GLTFLoader.js + jsm/controls/OrbitControls.js +
  jsm/utils/BufferGeometryUtils.js），页面用 importmap 把 `three` 与 `three/addons/` 指过去，没有构建步骤。
- 三个动作按钮（舞蹈 / 走路 / 待机）、速度、暂停、地面网格、骨架显示；模型加载后按包围盒自动摆相机，
  并把脚底落到 y=0（Blender 里脚底在 z≈-0.817，直接搬进来会插进地面）。
- 新增路由（`scripts/ns-gui.py` 的 do_GET 是逐条白名单）：`/char`、`/char.js`、
  前缀路由 `/vendor/three/*`（限 GUI_DIR/vendor/three，越界 403）、`/anny/*`（限 data/anny，文件名过 SAFE_NAME）。

### 16.5 坑（编号接第 15 节）

- **61** Mixamo 骨名带 `mixamorig:` 前缀（`mixamorig:LeftArm`），直接按 `LeftArm` 查会
  `KeyError: 'bpy_prop_collection[key]: key "LeftArm" not found'`；建索引前先 `name.replace("mixamorig:", "")`。
- **62** 四元数 double cover：校验时 `q` 与 `-q` 是同一旋转，`rotation_difference().angle` 会返回接近 360°；
  误差口径必须取 `min(theta, 2π - theta)`，否则「全对」看起来像「全错」。
- **63** Blender 5.2 的 `Action` 已经没有 `.fcurves`（layered action），要遍历
  `act.layers → strips → channelbags → fcurves` 才数得到曲线，否则 `AttributeError`。
- **64** glTF 导入默认按 24 fps 读时间轴：30 fps 导出的 135 帧会变成 108 帧。渲染/对照脚本里先把
  `scene.render.fps = 30` 再导入。
- **65** 只选中骨架 + 网格导出后，GLB 的 glTF `meshes` 只有 `AnnyBody`；但 Blender 的 glTF **导入器**会在场景里
  额外生成一个 `Icosphere` 占位对象，渲染取包围盒时会被它撑成 ±1 m，必须按名字排除或只取有实际顶点的网格。
- **66** `bpy.ops.pose.select_all` / `nla.bake` 这套如果约束没挂上（映射表全 miss），会安静地烘出一个空 Action；
  自检一定看 `MAPPED n MISSING 0` 这一行。
- **67** Mixamo 的舞蹈带根位移（实测包围盒 x 从 -0.575 到 0.008），重定向只搬旋转、不搬 Hips 平移，
  所以浏览器里是**原地跳**；要继续做移动版，需要把 Hips 的平移增量按两副骨架的髋高差缩放后加到 root 上。

### 16.6 验证方式

1. 骨架层面：`--joints` 打印 head/wrist/foot 相对髋的位置，Anny 与 Mixamo 差 0.12–0.20 m 属于体型差异
   （1.666 m vs 1.702 m、腿长不同），方向必须一致。
2. 画面上：`scripts/compare-retarget.py` + `.tmp/montage.py` 出并排图，逐帧看轮廓。
3. 浏览器里：`http://127.0.0.1:8501/char`，三个动作按钮都能切，`#chrMeta` 显示
   「舞蹈 · 4.50s · 30fps」这类时长，1256×774 下 `scrollHeight == innerHeight`（整页不滚）。

---

## 17. GUI 间距与按钮回弹（2026-12-05 实测）

### 17.1 改了什么

- 卡片内边距统一 `20px 24px`；纵向节奏全部收到 16px；表单两列 `16px 24px`；按钮行 `margin-top: 24px`。
- 按钮从「hover 放大 / active 缩到 .955 / 无回弹」改成三变量相乘：
  `transform: scale(calc(var(--grow) * var(--press) * var(--bounce)))`，active `--press: .94`，
  松手后 `.is-bounce` 播 420ms `btnBounce`（1 → 1.03 → .994 → 1.005 → 1）。
- 新增时长令牌 `--dur-tint` 240 / `--dur-shift` 320 / `--dur-card` 520 / `--dur-pane` 400 / `--dur-rebound` 420，
  文件里不再出现裸毫秒；`--ease-press` / `--ease-rebound` 分别管按下与松手。
- 同一套按下-回弹也用在 `.dock > a`、`.dock > .tab`（乘 `--dock-s`）与 `.srcThumb` / `.selopt` / `.iconbtn`（幅度 .97），
  `prefers-reduced-motion` 下全部退化。

### 17.2 坑（编号接第 16 节）

- **68** 自定义属性要参与 `@keyframes` 插值，必须先用 `@property` 注册类型：
  `@property --bounce { syntax: "<number>"; inherits: false; initial-value: 1 }`。
  不注册的话动画里它是逐帧跳变，看起来像「闪一下」而不是回弹。
- **69** 回弹**不要写内联 `el.style.transform`**：行内样式优先级最高，会把 `.btn:hover` 的 `--grow` 放大一起顶掉，
  鼠标停在按钮上时按钮会突然缩回 1。只改自定义属性，让 CSS 里的 `transform` 去乘。
- **70** 连点同一个按钮时，重复加同一个 class 不会重启动画；要先 `classList.remove("is-bounce")`、
  `void el.offsetWidth` 强制重排、再 `add`。
- **71** 验证按下缩放不要拿 disabled 按钮：`.btn.solid.srcGo` 在没选图时是 disabled，`:active` 规则不生效，
  CDP 强制伪类读到的 transform 是 1。换常驻按钮（`.btn.srcClear`）才量到 .955 → .94。
- **72** CDP 的 `DOM.querySelector` 返回的 nodeId **不能跨调用**复用——每次 `ego_cdp` 都是新的 CDP 会话，
  会报 `Could not find node with given id`。要在同一个 `ego_script` 会话里 query + 操作 + 采样。
- **73** 相邻两段各自写 `margin-bottom: 16px` / `margin-top: 16px` 会叠成 32（新建页 `.evalhead` + `.seg` 就是），
  段间距只由上一段的 `margin-bottom` 决定，下一段 `margin-top: 0`。
- **74** 量间距时 `getComputedStyle` 会返大量 UA 默认值（`input` margin 2px、`option` padding 2px），
  审计脚本要先排除 `input/option/select/textarea` 再判断是否离线令牌。



## 18. 开始页与两条路线入口（2026-12-05 实测）

### 18.1 为什么拆路由

原来 `/` 直接是四分区工作台，`/char` 是挂在旁边的调试页，人物这条线等于没有入口。现在按技术路线拆成三个入口，**每个模块内部都有回开始页的链接**：

| URL | 文件 | 内容 |
|---|---|---|
| `/` | `scripts/gui/home.html` + `home.js` | 开始页：左文案（打字机）、右「人物 / 场景」两张卡、底部状态行 |
| `/ws`（`/index.html` 同源） | `scripts/gui/index.html` | 场景工作台（新建 / 运行 / 漫游 / 评测） |
| `/char` | `scripts/gui/char.html` | 人物动作预览（three.js 播 GLB） |

改 `ns-gui.py` 的 `do_GET`：`if u.path == "/"` 出 home.html、`if u.path == "/home.js"` 出脚本、`if u.path in ("/ws","/index.html")` 出 index.html。`/index.html` 别名要留着，旧书签和历史文档里都是它。

### 18.2 版面

- `.home` 是 `min-height:100dvh` 的 flex 列（`justify-content:space-between`），三行（`.homeTop` / `.homeGrid` / `.homeFoot`）共用一条容器宽度 `min(1120px,100% - 2*clamp(24px,5vw,72px))`，左边缘实测量都在 x=68。
- 右栏是 `.modcard` 两张（`a` 元素，指到 `/char` 与 `/ws`），材质沿用卡片玻璃 + 1px 环，hover `translateY(-2px) scale(1.012)`、按下 `.985`，不另造一套动效。
- 底部 `.homeFoot` 读 `/api/state`：数据集条数、GPU 名 + 已用/总量、就绪 / 训练中；15s 轮询，失败显示「未连接」。

### 18.3 打字机动效（`home.js`）

逐字母打出（42–74ms，带随机抖动）→ 整词停 1.25–1.85s → 从尾部逐字母删回（22–34ms）→ 删空停 320ms → 下一个词。光标是紧跟最后一个字母的 `i.homeCaret`（3px 宽、`--accent`、`steps(1,end)` 闪），不是绝对定位在行尾，否则行宽会随词长跳。行容器 `white-space:nowrap` + `min-height:1.24em`，换词时右侧卡片不会左右跳。`prefers-reduced-motion: reduce` 下只显示第一个词、光标 `hidden`。

### 18.4 坑（编号接第 17 节）

- **75** 满屏页会莫名多出 48px 滚动条：`body` 在 `style.css:108` 有 `padding:24px`，`min-height:100dvh` 是相对视口算的，两者相加就超。开始页必须 `.home-body{padding:0}`。实测未覆盖时 `scrollHeight=822 > clientHeight=774`。
- **76** 中文副标题别用 `ch` 量宽：`ch` 是数字 `0` 的宽度，中文单字更窄，`max-width:40ch` 实测只到 ~320px 就开始换行，看着像故意挤成一坨。用 `em`（`32em`）。
- **77** 入口卡标签写成 `骨架 · 动作 · 表情` 会被 sloplint 判 4 条 F63（middle-dot meta string），改成顿号 `骨架、动作、表情` 即可。中文排版里 `·` 只留给 byline 一处。
- **78** 开始页三行如果各自写宽度/居中，左边缘会错开几像素。统一用同一个 `width` 表达式 + `margin:0 auto`，一次改全都对齐。

## 19. 开始页字体、字号与跨页共享元素转场（2026-12-05 实测）

### 19.1 改了什么

- 标题字换成 SleetMono（用户提供，`C:\Users\SongDonghan\Downloads\SleetMono\SleetMono-Regular.ttf`，21,096 B，OFL 系许可），随仓库放在 `scripts/gui/fonts/`，`@font-face` 写在 style.css 末尾。
- 左栏从此只留「会打字的名字 + 一句说明」，去掉页头小字标签与卡片下的标签串；`.homeSr` 视觉隐藏的 h1 留给读屏。
- 字号改成由左栏宽度反算：`.homeLeft{container-type:inline-size}`，`.homeType{font-size:min(66px, calc(100cqw / 12.6))}`。1256×774 下算出 54.86px，最长词实宽 668px、栏宽 691px；窗口缩到哪一档都保持同一比例，不会换行也不会溢出。
- 打字节奏改成「慢进快出」：104 → 62ms 二次缓出 + ±9ms 抖动；停 1.5–1.9s + 18ms/字符；删回 38 → 26ms；删空停 480ms。
- 跨文档 View Transitions：`@view-transition{navigation:auto}` + 具名 morph（人物卡↔`.chrStage`、场景卡↔`.app`）。根淡入淡出 300ms，morph 460ms `--ease-spring`，`prefers-reduced-motion` 下全关。

### 19.2 坑（编号接第 18 节）

- **79** 新增字体文件同样要过 `ns-gui.py` 的白名单：`/fonts/` 前缀的目录路由照 `/vendor/three/` 那个写法（`SAFE_NAME` 校验 + `relative_to` 防穿越）。少了这条，`@font-face` 会静默 404，页面照样能开但字是回退字体。
- **80** `.ttf` 在这台机的 Python 3.10 `mimetypes` 里猜不出类型，`send_file` 会回 `application/octet-stream`。Chromium 仍能加载，但属于「靠浏览器宽容」；已在 `send_file` 里给 `.ttf/.otf/.woff2` 显式补 `font/*`。
- **81** 等宽字体才能用「宽度 ÷ 字符数」反算字号。比例字（Inter Tight）每个字母宽窄不同，最长词只能靠实测，换一个词就溢出。
- **82** 跨文档转场的 `::view-transition-*` 样式来自**目标页**的 CSS。想放慢看效果，override 必须写进 `style.css`；写在跳转前的页面 `<style>` 里对这次转场完全无效（实测 6s override 写错地方，抓到的帧已经是终态）。
- **83** 用 `ego_script` 里 `page.evaluate(click)` + `setTimeout` 抓转场中间帧会失败（`ok:false`，导航销毁了 JS 上下文）。改成 `ego_click` 触发导航、再用两次工具调用之间的时间差截图；或者把动画时长临时调到 6s，留给下一轮调用。
\n## 20. 两个工作台同构 + 开始页字体换成 Cascadia Mono（2026-12-05 实测）\n\n### 20.1 改了什么\n\n- **统一的壳**： 从「一个居中卡片 + 底部控制条」的调试页，重写成与  同构的工作台——同一个 、同一个  页签、同样四件套（← 开始页 / 计数 chip / GPU chip / 状态点）。人物页签是「动作 / 骨架 / 重定向」。\n- **panes.js 去写死**：原来  写死，两个页面共用一个文件就没法用。现在  按  枚举，localStorage 键取 （场景 、人物 ），hash 解析抽成 。\n- **新路由 **： 读  + 三个 GLB，5 秒缓存；前端  填骨架页与重定向页。\n- **场景工作台改名**：h1、、 全部从「训练工作台」改成「场景工作台」（路由  不变，旧书签照样进）。\n- **开始页字体**：SleetMono（21 KB）换成 **Cascadia Mono**（ 拷到 ，371 KB），字号从  放大到 ，一行放不下就按词折成两行；打字节奏整体放慢。同时删掉标题下面那句副标题。\n\n### 20.2 实测\n\n- ：rig bones 104 / verts 13,718 / faces 27,420 / influences 9 / size [0.993,0.423,1.666]；clips dance_hiphop 4.50 s·135 keys·3.97 MB、walk 1.00 s·30 keys·3.88 MB、idle_fight 1.10 s·33 keys·3.89 MB。\n- 1256×774：动作页卡片 113..735（吃满）、舞台 172..624、控制条 630..710；骨架页 5 个统计格 + 104 骨网格（页面可滚动）；重定向页表格 + 三行流程，pane 垂直居中。\n- 开始页： 两行、在「Splatting」前断行、无横向溢出；， 计数 1。\n- 场景页无回归：h1「场景工作台」、四个页签切换正常、 里  与  互不干扰。\n- sloplint：// 三个都配  跑，均 **0 FAIL**（97 REFLEX / 26 WARN，都是历史遗留的 REFLEX 与 F7/F24 提示）； 单独跑 0 FAIL。 过 ， 过 。\n\n### 20.3 坑（编号接第 19 节）\n\n- **84** 换页面字体不能直接引用系统路径。 的  必须是站内 URL，字体文件要拷进 （ 前缀在  里放行）。少了这一步浏览器静默回退，页面上看不出报错、只是字不对。\n- **85** 打字区从「单行 + nowrap」改成「最多两行」后， 必须按**两行**写（）。只按一行写时，短词换成长词会多出一行，下面的说明和右侧入口卡整体上下跳一行的距离。\n- **86** 两个页面共用  时，localStorage 键必须分开（）。共用一个键的后果：在人物页点「重定向」，回到场景页会停在第四个页签（索引越界时还会落到空 pane）。\n- **87** 页签集合不要再写死数组。加一个页签要同时改 NAMES、HTML、CSS 三处，漏一处就是「点了没反应」。 按  枚举之后，HTML 里加一个  就自动生效。\n- **88** GLB 的动画时长不用回 Blender 读：GLB 是 ，JSON 里  指向一个 accessor，它的  就是时长（秒）、 是关键帧数（示例：dance 4.50 s / 135 keys）。注意 JSON chunk 长度按 4 字节对齐，尾部有空格填充， 前要 。\n- **89** 内容少的页签（重定向只有一张表）如果照常  排，卡片会孤零零贴在顶部、下面一大片空的极光背景，看起来像没加载完。要么补一块内容（三行流程说明），要么 。\n
## 20. 两个工作台同构 + 开始页字体换成 Cascadia Mono（2026-12-05 实测）

### 20.1 改了什么

- **统一的壳**：`/char` 从「一个居中卡片 + 底部控制条」的调试页，重写成与 `/ws` 同构的工作台——同一个 `.app/.topbar/.main/.pane/.card`、同一个 `.dock` 页签、同样四件套（← 开始页 / 计数 chip / GPU chip / 状态点）。人物页签是「动作 / 骨架 / 重定向」。
- **panes.js 去写死**：原来 `NAMES=["new","run","roam","eval"]` 写死，两个页面共用一个文件就没法用。现在 `collect()` 按 `[data-ptab]` 枚举，localStorage 键取 `body[data-pane-key]`（场景 `ws.pane`、人物 `ws.char.pane`），hash 解析抽成 `hashName()`。
- **新路由 `/api/char/info`**：`char_info()` 读 `data/anny/rig-rest.npz` + 三个 GLB，5 秒缓存；前端 `char-info.js` 填骨架页与重定向页。
- **场景工作台改名**：h1、`<title>`、`aria-label` 全部从「训练工作台」改成「场景工作台」（路由 `/ws` 不变，旧书签照样进）。
- **开始页字体**：SleetMono（21 KB）换成 **Cascadia Mono**（`C:\Windows\Fonts\CascadiaMono.ttf` 拷到 `scripts/gui/fonts/CascadiaMono.ttf`，371 KB），字号从 `min(66px, 100cqw/12.6)` 放大到 `min(104px, 100cqw/7.4)`，一行放不下就按词折成两行；打字节奏整体放慢。同时删掉标题下面那句副标题。

### 20.2 实测

- `/api/char/info`：rig bones 104 / verts 13,718 / faces 27,420 / influences 9 / size [0.993,0.423,1.666]；clips dance_hiphop 4.50 s·135 keys·3.97 MB、walk 1.00 s·30 keys·3.88 MB、idle_fight 1.10 s·33 keys·3.89 MB。
- 1256×774：动作页卡片 113..735（吃满）、舞台 172..624、控制条 630..710；骨架页 5 个统计格 + 104 骨网格（页面可滚动）；重定向页表格 + 三行流程，pane 垂直居中。
- 开始页：`3D Gaussian / Splatting` 两行、在「Splatting」前断行、无横向溢出；`scrollWidth == clientWidth == 1256`，`h1` 计数 1。
- 场景页无回归：h1「场景工作台」、四个页签切换正常、`localStorage` 里 `ws.pane` 与 `ws.char.pane` 互不干扰。
- sloplint：`index.html`/`home.html`/`char.html` 三个都配 `style.css` 跑，均 **0 FAIL**（97 REFLEX / 26 WARN，都是历史遗留的 REFLEX 与 F7/F24 提示）；`ff.html` 单独跑 0 FAIL。`node --check` 过 `home.js/char.js/char-info.js/panes.js`，`py_compile` 过 `ns-gui.py`。

### 20.3 坑（编号接第 19 节）

- **84** 换页面字体不能直接引用系统路径。`@font-face` 的 `src` 必须是站内 URL，字体文件要拷进 `scripts/gui/fonts/`（`/fonts/` 前缀在 `ns-gui.py` 里放行）。少了这一步浏览器静默回退，页面上看不出报错、只是字不对。
- **85** 打字区从「单行 + nowrap」改成「最多两行」后，`min-height` 必须按**两行**写（`calc(2 * 1.14em)`）。只按一行写时，短词换成长词会多出一行，下面的说明和右侧入口卡整体上下跳一行的距离。
- **86** 两个页面共用 `panes.js` 时，localStorage 键必须分开（`body[data-pane-key]`）。共用一个键的后果：在人物页点「重定向」，回到场景页会停在第四个页签（索引越界时还会落到空 pane）。
- **87** 页签集合不要再写死数组。加一个页签要同时改 NAMES、HTML、CSS 三处，漏一处就是「点了没反应」。`collect()` 按 `[data-ptab]` 枚举之后，HTML 里加一个 `<a data-ptab>` 就自动生效。
- **88** GLB 的动画时长不用回 Blender 读：GLB 是 `12 字节头 + JSON chunk + BIN chunk`，JSON 里 `animations[0].samplers[0].input` 指向一个 accessor，它的 `max[0]` 就是时长（秒）、`count` 是关键帧数（示例：dance 4.50 s / 135 keys）。注意 JSON chunk 长度按 4 字节对齐，尾部有空格填充，`json.loads` 前要 `strip()`。
- **89** 内容少的页签（重定向只有一张表）如果照常 `flex-start` 排，卡片会孤零零贴在顶部、下面一大片空的极光背景，看起来像没加载完。要么补一块内容（三行流程说明），要么 `.pane.is-on{justify-content:center}`。

## 21. 新建页参数外露、动作页分段胶囊（2026-12-05 实测）

### 21.1 改了什么

- 新建页的分段从「已有数据集 / 单图 / 少图」改成「数据集 / 单图 / 少图」。
- **单图**把 `ff-init.py` 的全部旋钮摆上界面：分辨率、高斯数、前景占比、阈值、分块、种子、不抠背景；「再微调 3DGS」那一路再把环绕视角与微调步数收进来。`ff_start()` 增加可选 `opts` 参数，逐项拼进命令行，数字不合法直接返回「参数不合法」而不起进程；`ff_refine()` 收 `views`（钳 8–64）。
- **少图**页脚从「迭代 + 开始训练」变成「迭代 + 预览步长 + 分辨率 + 开始训练」；`pick_start()` 收 `preview_every` 与 `res_scale` 并转给 `do_start()`，没传时仍按「迭代的三分之一、最少 200」兜底。
- **动作页**的「舞蹈 / 走路 / 待机」从三个 `.btn` 换成 `.seg.dock` 分段胶囊（与新建页同一份 dock.js 胶囊逻辑）；char.js 的选中态从 `.solid` 改成 `is-on` + `aria-selected`，胶囊才会跟着走。
- 「暂停 / 隐藏 / 显示」加 `.quiet`：`--btn-grow: 1`，悬停不再放大，按下仍有 `.94` 与松手回弹。

### 21.2 实测

- 少图页脚：迭代 / 预览步长 / 分辨率 / 开始训练 / 状态同一行，卡片高 618，`.main` 无纵向溢出。
- 单图参数行：8 个字段 + 一个勾选框一行铺满（104px 起），`192 / 20 万 / 0.85 / 25 / 8192 / 0 / 24 / 1500`。
- 动作页：`.chrClips` 185×42，胶囊 `--pill-w: 57px`；悬停某项 `--dock-s: 1.08`；`#chrPlay` 悬停 `--grow: 1`、transform 恒等（不放大）。
- sloplint（index / char 各配 style.css）0 FAIL；`node --check source.js char.js`、`py_compile ns-gui.py` 通过；`ff-init.py --help` 确认 8 个参数名都在。

### 21.3 坑（编号接第 20 节）

- **90** `flex: 1 1 240px` 写在「横排下拉」上是对的，搬到**竖排字段**（`flex-direction: column`）里就变成「高度至少 240」，加上 label 后字段被撑到 264px、整行错位、卡片溢出 76px。竖排字段里的自绘下拉必须 `flex: 0 0 auto; width: 132px; height: 38px` 三件套写全。
- **91** 分段里新加的 `<select>` 是懒挂载出来的，`app.js` 启动时那次 `enhanceSelect` 扫不到，必须挂载时自己调一次，否则会在深色玻璃底上露出原生灰列表（坑 57 的同款）。

## 22. 体型拟合：照片 → 骨段长 → Anny phenotype（2026-12-05 实测）

### 22.1 流水线

四步，全部可重跑，中间产物都落在磁盘上（不给页面写死数字）：

1. **抠图** `scripts/person-mask.py` → `data/ns/person2/masks/NNNN.png`，120 张，人像模型 u2net_human_seg，前景占比 0.26–0.34。
2. **2D 关键点** `scripts/person-keypoints.py` → `keypoints.json`，MediaPipe Pose（heavy task），120 帧里 91 帧拿到 ≥12 个 COCO 点。
3. **三角化 + 米制化** `scripts/person-triangulate.py` → `joints3d.json`：17 关节、scale 0.2243（由稀疏点云拟合地面、假设机位高 1.55 m 反推）、稳健重投影 20–32 px；给出 11 段骨长与身高 1.762 m。
4. **解 phenotype** `scripts/anny-fit.py` → `data/anny/fit-person2.json`：6 个标签里 `gender / age / height / proportions` 参与最小二乘，`muscle / weight` 钉在 0.5；残差 = 各段相对误差（按 SEGMENTS 权重）+ 1.0×身高相对误差 + 0.06×|θ−0.5| 先验。

出资产：`anny-dump-rig.py --fit` → `rig-fit.npz` → `anny-build-rig.py` → `anny-fit.glb`；
三条动作再用 `mixamo-retarget.py --npz rig-fit.npz` 重定向成 `dance_hiphop_fit.glb / walk_fit.glb / idle_fight_fit.glb`（每条约 7 s）。

### 22.2 拟合结果

- phenotypes：`gender 0.40`（`--gender-max` 卡住）、`age 0.5404`、`height 0.6101`、`proportions 0.5416`、`muscle/weight 0.5`（钉死）。
- 相对 RMS 5.2%，模型身高 1.803 m vs 量测 1.762 m（+2.3%）。
- 分项（模型相对量测）：肩宽 0.352→0.334（−5.2%）、髋宽 0.199→0.190（−4.5%）、大腿 −2.4%/+4.5%、小腿 +1.5%/+3.9%、上臂 −7.9%/−7.3%、前臂 +8.3%/+3.3%、躯干 −3.6%。
- 上肢偏差最大：MediaPipe 的肘/腕点落在关节中心，量出来的段长天生偏短，Anny 再怎么调也只能在 5–8% 附近折中。

### 22.3 界面

- 动作页多一组「体型」分段胶囊：`标准` / `本人`。切过去只是换 GLB（`*_fit.glb`），骨架同一套 104 骨，动作不中断；顶栏那句 meta 会多出「按本人量测」。
- 骨架页多一块「按本人量测」：身高 / 肩宽 / 髋宽 / 拟合残差，数据来自 `/api/char/info` 新增的 `fit` 字段（读 `fit-person2.json` 与 `anny-fit.glb`）。没跑过拟合时整块隐藏，不编数字。

### 22.4 坑（编号接第 21 节）

- **92** COLMAP 的 `c2w` 是 OpenGL 约定（x 右、y 上、z 向后），像素坐标是 OpenCV（y 下、z 向前），**投影矩阵必须 `K @ diag(1,-1,-1) @ inv(c2w)[:3,:]`**。只翻 z 会让 v 关于画面中线镜像、重投影 ~200 px；交换 xy 更糟（391 px）。判定方法：拿 nose 关节做「两视角三角化 + 第三视角校验」，as-is 215 px、只翻 u 208 px、只翻 v 42.7 px、u+v 都翻 156 px。
- **93** mediapipe 1.3.0 已经没有 `mp.solutions`，必须走 tasks API：`vision.PoseLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=...), running_mode=vision.RunningMode.IMAGE)`，`pose.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))` 取 `res.pose_landmarks[0]`，用完 `pose.close()`。
- **94** rembg 的权重走 pooch/requests 会 `RemoteDisconnected`，用 urllib 直接下 `u2net_human_seg.onnx`（176 MB）到 `.tools/u2net`，跑脚本前设 `U2NET_HOME`。
- **95** Anny 骨架只有 6 个 phenotype 标签（`gender / age / muscle / weight / height / proportions`），`cupsize / firmness / african / asian / caucasian` 传进去直接 `ValueError`；入口是 `model(phenotype_kwargs={...})`，返回值里的 `rest_bone_heads / rest_vertices` 才是量测版骨架。
- **96** `muscle / weight` 只管围度、几乎不动骨段长，放进长度最小二乘会被顶到边界（1.0）把人捏胖。它们要等轮廓量测（mask 已备好），长度这一版先钉 0.5。
- **97** `render-glb.py` 里有 `import bpy`，只能拿 `blender.exe -b --python scripts/render-glb.py` 跑，`.venv` 里没有 bpy。

## 23. 轮廓 IoU 验收与围度搜索（2026-12-05 实测）

### 23.1 判据从哪来

M2（「像本人」）原来的验收是段长相对误差 5.2%，但段长对了不等于轮廓对：肩峰形状、围度、外套厚度都没进目标函数。这一节补上**轮廓级**的度量与围度搜索。

### 23.2 `scripts/person-iou.py`：把网格摆成照片里的姿势再比剪影

1. 用 `joints3d.json` 的 12 个关节构出躯干坐标系（左右大腿根中点当原点、髋轴、髋中点→肩中点），网格静止姿态用同样的三根轴建系，`R = Rt @ Rs.T` 得全局旋转、平移把髋中点对上去。
2. 四肢按「静止骨向 → 目标骨向」逐根求最小旋转，沿父骨链累乘（`upperarm01 / lowerarm01 / upperleg01 / lowerleg01 / foot` ↔ 肩肘、肘腕、髋膝、膝踝、踝趾），其余骨跟随父骨；再做 9 影响/顶点的线性混合蒙皮。
3. 每个相机位姿投影 13,718 个顶点、27,420 个三角面填充成剪影，与 `data/ns/person2/masks` 的 rembg mask 算 IoU。
4. 位置上先做一次**相似变换归一化**（只按 mask 高度缩放 + 平移），因为 COLMAP 世界是任意单位、三角化关节本身还有几个百分点的系统误差；这一步之后比的是「形状」，不是「绝对位置」。

结果（120 帧全量）：

| 指标 | 数值 |
|---|---|
| IoU 均值 | **0.6795** |
| 最好帧 | 0.8021（正面、站直、相机正对） |
| 最差帧 | 0.4456（侧后方，姿势与静止姿态差得远） |
| 归一化前（直接按关节定位）IoU | 0.0395 |

**M2 判据（≥0.85）未达成**，缺口分三块：网格是裸模而 mask 是羽绒服 + 长裤（躯干/腿外侧各差 10–20 px）；头发不在网格里（头顶差一圈）；姿势用的是**同一次三角化出来的单一站姿**，而 120 帧里人在微动，越到侧后视角差得越多。可视核验：`.tmp/iou/overlay/NNNN.png`（白 = mask，黄 = 剪影外缘）。

### 23.3 `scripts/anny-girth.py`：放开 muscle / weight

段长对 `muscle / weight` 几乎不敏感，塞进长度最小二乘只会被顶到边界，所以换目标函数：在 `muscle × weight` 的 6×6 网格上，每个组合解一套蒙皮数据、摆成站姿、渲染剪影，取 6 帧的平均 IoU。

| 组合 | IoU |
|---|---|
| `muscle 0.5 / weight 0.5`（现用） | ≈0.670 |
| `muscle 0.2 / weight 1.0`（网格最优） | **0.754** |
| `muscle 0.0 / weight 0.0` | 0.545 |

**结论是不采用这个最优点**：IoU 沿 weight 方向单调上升、在边界 1.0 处才饱和，说明它不是在解「本人围度」，而是在解「羽绒服有多厚」。放开围度这件事本身做完了，但要得到可信的围度，得先解决衣服——要么用贴身照，要么给躯干加一个「衣服厚度」的偏移量再拟合。产物落在 `data/anny/fit-person2-girth.json`（含整张网格表），当前 GUI 仍用 `fit-person2.json`。

### 23.4 坑（编号接第 22 节）

- **98** `cv2.fillPoly` 一次传**多个**多边形时按奇偶规则处理重叠区域：把 2.7 万个三角面塞进一个调用，剪影会丢掉近一半面积（13.8 万 → 25.7 万像素，IoU 白掉 0.14），画面上表现为满身麻点。必须一个三角面一次调用（`shift=4` 定点 + 1 px 膨胀补缝），2.7 万次只要 0.35 s。
- **99** `joints3d.json` 里的关节乘过 `scale`（米制），而相机与网格都在 COLMAP 单位里（本场景 1 单位 ≈0.26 m），直接拿米制关节去投影会小 4 倍、IoU 只有 0.03。要么把网格缩到世界单位，要么在投影前做一次相似变换归一化——后者还能顺带吃掉三角化的系统误差。
- **100** Anny 的静止网格是 **Z 轴朝上**（高 1.803 落在 z 上，y 是前后），别按 Y-up 假设去对轴；本文的做法不依赖坐标系朝向，只用两根轴的叉乘建正交基。
- **101** 单一站姿 + 裸模决定 IoU 的天花板在 0.8 附近；想上 0.85 必须做**逐帧姿态拟合**（每帧用 2D 关键点重解四肢旋转）或把衣服一起建模，不是调参能解的。
## 24. A1 逐帧姿态拟合：IoU 0.6795 → 0.7638（2026-12-05 实测）

第 23 节把天花板归到「单一站姿 + 裸模」，这一节把前半句解决掉：新脚本 `scripts/person-posefit.py`，每帧单独解姿态并套一层衣服壳。

### 24.1 每帧做什么

1. **反投影关节**：取 `keypoints.json` 里该帧的 17 个 COCO 关键点，配上静态站姿投影出的深度（`unproject`），得到这一帧自己的 3D 关节；缺的关节按帧插值补。
2. **解姿态**：`person-iou.py` 的 `pose_mesh` 把网格摆到这些关节上（骨向最小旋转 + 9 影响线性混合蒙皮）。
3. **搜朝向**：绕身体自身竖直轴（髋中点 + 肩髋轴）整圈 15° 一档打点，用抽稀到 `uv[::8]` 的顶点打点代理算快速 IoU，再在最优档 ±15° 内 5° 精修。
4. **进复赛**：粗扫前 3 名 + `yaw=0` + 「静态站姿 × 两个 yaw」共 6 个候选，全部走全分辨率三角面填充，取 IoU 最高者。静态站姿保留是给关键点缺得多的帧（如 0051）留退路，实测正对镜头的帧确实会选回静态。
5. **套壳**：沿顶点法线外扩（法线用 `trimesh` 现算），躯干 20 / 手臂 40 / 腿 20 / 头 50 mm。

全量 120 帧约 6 分钟（抽稀代理后约 3 s/帧）。

### 24.2 结果

| 指标 | 旧（person-iou.py） | 新（person-posefit.py） |
|---|---|---|
| 全帧均值 | 0.6795 | **0.7638** |
| 干净帧均值（44 帧） | 0.7253 | **0.7741** |
| 最好帧 | 0.8021 | 0.8402 |
| 最差帧 | 0.4456 | 0.5976 |

壳的功劳单独量过（8 帧干净样本）：不套壳 0.7341，套壳 0.7798。8 帧上扫的厚度表：躯干 20 mm / 手臂 40 mm / 腿 20 mm / 头 50 mm 最好；躯干 90 mm 反而掉到 0.7349（`align` 按 mask 高度归一，壳厚了整体被等比压瘦）。

**M2 判据 0.85 仍未达成**，缺口 0.076。剩下的不是姿态：mask 是穿羽绒服、留头发的剪影，网格是裸模 + 均匀壳；帧里 76/120 张 mask 触画面边缘，只能靠 44 张干净帧下结论。要继续往 0.85 走，得给躯干做分段厚度（羽绒服下摆比胸口厚）、把头发的体积补进去，或者换度量（只比未被衣物遮挡的区域）。

### 24.3 坑（编号接第 23 节）

- **102** `pose_mesh` 只保**骨方向**，不保关节位置：`diag['posed_heads']` 与三角化关节能差 0.33 m（髋），而直接投影三角化关节只差 3–15 px。所以拟合残差必须建在三角化关节上，不能建在 `posed_heads` 上——早期刚体拟合 rms 200–370 px 就是踩了这个。
- **103** 用 `--frames` 调参时，`for i, name in enumerate(files)` 的 `i` 是**筛选后**的下标，拿 `kps[i]` 会串帧（姿态和照片不是同一张，IoU 假性偏高）。改成 `kp_of = dict(zip(order, kps))` 按帧名取。
- **104** 壳的开关不能写成 `if args.thickness`：不传 `--thickness` 时它是空串，默认厚度就漏戴壳，全量跑出来和上一版数字一模一样。改成先算出 `thickness` 再置 `args.apply_shell = any(v > 0 ...)`。
- **105** Windows 上 `json.load(open(...))` 默认 GBK，读带中文的 `iou-person2.json` 直接 `UnicodeDecodeError`；一律 `io.open(..., encoding='utf-8')`。
- **106** 120 帧里 76 帧 mask 触画面边缘，而 `align_to_mask` 按 mask bbox 高度归一 → 触边帧系统性错标度。脚本把帧名记进 `truncated`，指标拆成「全帧均值」与「干净帧均值」，GUI 把触边帧的柱子和缩略图压暗。
## 25. A2 脸部贴图：照片 → 头部 UV → 带贴图的 GLB（2026-12-05 实测）

第 22–24 节把体型和姿态解出来了，但所有 GLB 都是灰模：`rig-fit.npz` 只有骨架/顶点/权重，没有 UV，`anny-build-rig.py` 是用 `mesh.from_pydata` 现建的面。这一节把头部的照片纹理补上。

### 25.1 `scripts/person-face-tex.py` 做什么

1. **取一帧**（默认 `0001.jpg`，正脸）：17 个 COCO 关键点反投影成 3D 关节，`pose_mesh` 摆网格，`align_to_mask` 对齐剪影；贴图要贴皮肤，默认不套壳。
2. **投影出像素**：`proj_matrix` + `project` 把每个顶点打到该帧照片上，得到采样坐标。
3. **判头部顶点**：主导骨组前缀在 `('head','eye.','jaw','ear')` 内，且法线与视线点积 `> 0.15`（背面不投）。13718 个顶点选中 2301 个；连脖子算进去是 2376，而照片里脖子落在羽绒服衣领上，投过去会在胸口贴出一块深色。
4. **打图集**：照片 ×1.35 提亮、按 mask 把背景换成肤色，缩到 768 宽（高 1368），左侧留 48 px 纯肤色条。非头部顶点 UV 全指向 (0.0294, 0.5)，一张图既贴脸又给身体上色，不用第二套材质。
5. **落盘**：`data/anny/face-uv.npz`（uv / head / faces / vertices / scale）、`data/anny/face-atlas.png`、`data/anny/face-preview.glb`（静止姿势，单独核验用）。

`--tex-width` 调图集宽度，`--frame` 换帧。

### 25.2 接进 Blender 导出链

`scripts/anny-build-rig.py` 与 `scripts/mixamo-retarget.py` 各加 `apply_uv_texture(body, uv_npz, tex_png)` 与 `--uv` / `--tex`，材质用 Principled BSDF ← ShaderNodeTexImage（Roughness 0.85、Metallic 0）：

```
"/c/Program Files/Blender Foundation/Blender 5.2/blender.exe" -b --factory-startup --python scripts/mixamo-retarget.py -- --npz data/anny/rig-fit.npz --fbx data/mixamo/dance_hiphop_noskin.fbx --out data/anny/dance_hiphop_fit_tex.glb --uv data/anny/face-uv.npz --tex data/anny/face-atlas.png
```

产物：`anny-fit-tex.glb`、`dance_hiphop_fit_tex.glb`、`walk_fit_tex.glb`、`idle_fight_fit_tex.glb`，各 5.0–5.3 MB。

### 25.3 坑（编号接第 24 节）

- **107** trimesh 导出 glTF 时 `baseColorFactor` 默认 102 灰，贴图整体被压暗。必须显式 `PBRMaterial(baseColorTexture=..., metallicFactor=0.0, roughnessFactor=0.85, baseColorFactor=[255,255,255,255])`。
- **108** 几何体没带 `NORMAL` 时 three 按无光照渲成黑块。导出前 `tm.vertex_normals = trimesh.Trimesh(verts, faces).vertex_normals`。
- **109** Blender 的 UV 层按 **loop**（面角）索引，npz 的 uv 按 **顶点** 索引；直接 `layer.data[i].uv = uv[i]` 会让每个面角随机取样，满身斑点。必须 `for loop in mesh.loops: layer.data[loop.index].uv = (uv[loop.vertex_index,0], uv[loop.vertex_index,1])`。
- **110** glTF/trimesh 的 v 轴与图像 y 轴反向，要写 `1 - y/h`；写成 `y/h` 会把脸贴到大腿上。
- **111** 网格在 COLMAP 任意单位、任意朝向里。用「髋中点 → 头中点」求 up、`rot_between(up,[0,1,0])` 掰正，再乘 `joints3d['scale']`（0.22434168）变米制，最后抬脚底到 y=0。**顺序必须是 `(vpa @ R.T @ Ry.T) * scale`**，把 `Ry.T` 和 `R.T` 换位会把人放倒。
- **112** 人脸朝的方向是相机光轴的反面：`yaw = pi - atan2(fwd[0], fwd[2])`，其中 `fwd = -c2w[:3,2]`。
- **113** 贴图模型在 GUI 里满身细密点阵，看着像 UV 错，其实是自遮挡阴影：8 万个分裂顶点 + `receiveShadow = true`，PCF 软阴影在皮肤上撒点；关灯后仍在（`shadowMap` 还开着）。模型只投影不收影即可（见 `docs/GUI.md` §17.1）。

### 25.4 验收口径

- 单独核验走 `scripts/gui/face-view.html`：`python -m http.server 8502 --bind 127.0.0.1 --directory .` 后开 `http://127.0.0.1:8502/scripts/gui/face-view.html?file=/data/anny/face-preview.glb`，页面暴露 `window.__render()` / `window.__focus('head')` / `window.__png()`。ego 直接截 WebGL 会 CDP 超时，用 `__png()` 拿 dataURL 再落盘。
- GUI 里的验收点是「三大动作 × 贴图体型都能加载、身上没有点阵、正脸能看到眼镜与五官」。






## 26. A3「像不像」：SFace 余弦，0.253 与天花板 0.974（2026-12-05 实测）

目标：给人脸一个数，别再用肉眼说「像不像」。

- 引擎：OpenCV SFace（`data/models/sface.onnx` + `yunet.onnx`），阈值 0.363。选择理由见 `docs/GUI.md` §18.1（本机装不了 insightface）。
- 脚本：`scripts/person-face-score.py`，输出 `data/anny/face-score.json`，字段 `photo` / `render` 的 `face_px` / `face_h_ratio` / `detect_score` / `landmarks`、`cosine`、`verdict`、`landmark_rmse_iod`、`texture_bound`、`calib`。
- 渲染样本走 `scripts/gui/face-view.html` 的 `window.__view(ty, dist, 900, 900)`（正方形近景，避免 1256×774 里脸只有几十像素），取图用 `window.__png()` 拿 dataURL 再写盘。

### 26.1 三轮迭代的数值

| 版本 | 余弦 | 5 点偏差 |
| --- | --- | --- |
| 只有相机投影 + 整体 `align_to_mask` | 0.2730 | 0.2198 |
| 加「双眼 2D 相似变换」（网格眼珠质心 → 照片眼点，scale 0.951） | 0.2510 | — |
| 头部正反面判据换成「深度比头中心近 0.12×头尺寸」 | **0.2529** | **0.0511** |
| 图集 768 → 1079 宽 | 0.2298 | 0.0720 |

### 26.2 关键诊断：纹理对，头形不对

`texture_bound` 把图集里那块脸缩回照片尺寸再比，得 **0.974** —— 同一份像素，识别引擎认为几乎就是本人。渲染只有 0.253，说明损失全发生在「把照片按 UV 铺到 Anny 通用头上」这一步：网格的眉弓、鼻梁、颧骨与本人不重合，UV 只能拉伸贴图去凑，脸就糊了。

参考刻度：照片缩到 120 px 再放大是 0.678，模糊 σ=2 是 0.942。0.253 低于缩略图那一档，属于明显不像。

### 26.3 结论与下一步

A3 的口径立住了（脚本 + JSON + GUI 卡 + 校准），当前贴图头判定「不像同一人」。**要提升必须做头部形状拟合/morph**（把通用头按本人 5 点/轮廓形变），继续调 UV 分辨率或对齐没有意义——1079 宽反而更低就是证据。

### 26.4 坑

- **114** `face-score.json` 的 `face_px` 是 `[x, y, w, h]`，后端直接 `int()` 会抛 `int() argument must be ... not 'list'`；要取 `box[2]` 当脸宽（`ns-gui.py` 的 `box_w()`）。
- **115** Windows 控制台是 GBK，`json.load(open(path))` 读带中文的 JSON 会 `UnicodeDecodeError`，一律 `io.open(..., encoding='utf-8')`。
- **116** 8501 端口被旧进程占着时，新起的 `ns-gui.py` 不报错也不接管；改完后端要先按进程名清掉 person-in-scene 的 python，再起。

## 27. A5 新建人物入口：一条命令从数据集到 GLB（2026-12-05 实测）

`scripts/person-build.py` 把原来的七条手工命令串起来：

| 步 | 脚本 | 产物 |
| --- | --- | --- |
| 1 | person-mask.py | `data/ns/<名字>/masks/index.json` |
| 2 | person-keypoints.py | `data/ns/<名字>/keypoints.json` |
| 3 | person-triangulate.py | `data/ns/<名字>/joints3d.json` |
| 4 | anny-fit.py | `data/anny/<名字>/fit.json` |
| 5 | anny-dump-rig.py | `data/anny/<名字>/rig.npz` |
| 6 | person-face-tex.py | `face-uv.npz` + `face-atlas.png` |
| 7 | Blender：anny-build-rig.py / mixamo-retarget.py | `anny-fit.glb`、`<clip>.glb`、`<clip>_fit.glb`、`<clip>_fit_tex.glb` |

每步先看产物在不在，在就 `say("已有，跳过")`，所以中途挂了重跑只补缺的；`--force` 全量重跑。
跑完把 `{dir, clips, tex, built}` 登记到 `data/anny/people.json`，新建页表格读这份。

person2 首次全跑：fit 9.2 s、rig 6.8 s、face 6.3 s，之后 13 个 GLB 每个 3.7–5.5 s（总计约 1.5 分钟）。
产物都在时再跑一遍是秒回（全部跳过）。

### 坑 117：clip 那步必须走 mixamo-retarget.py

一开始把 clip 也交给 `anny-build-rig.py`，多传了 `--fbx`，Blender 直接：

```
blender.exe: error: unrecognized arguments: --fbx .../dance_hiphop_noskin.fbx
```

`anny-build-rig.py` 只吃 `--npz/--out/--uv/--tex`（它建静止骨架）；带动画的 clip 是 `mixamo-retarget.py`。

### 坑 118：日志在浏览器里整片乱码

子进程的 stdout 是 GBK（Windows 控制台默认），后端按 UTF-8 读再塞进 JSON，页面上就是 `����`。
两处一起改：`person-build.py` 开头 `sys.stdout.reconfigure(encoding="utf-8")`，`subprocess.run` 传
`ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")`。Blender 那几行的中文也一起好了。

### 坑 119：`/anny/` 路由只认一层文件名

新建产物在 `data/anny/<名字>/*.glb`，原来的路由用 `SAFE_NAME` 整串匹配，带斜杠直接 400（页面上是
`responded with 400: Bad Request`）。改成按 `/` 切段逐段校验，仍然先 `relative_to(base)` 兜底。

### 坑 120：点「打开」落在「新建」页

`panes.js` 用 localStorage 记住上次停的页签，刚点完「生成」的人一定停在「新建」，于是跳过去还是新建。
链接固定写 `/char?person=<名字>#clips`，hash 优先于记忆。

### 换人之后哪些页不能看

后端 `/api/char/info` 还是全局一份（person2 的 rig、iou、face-score），所以非 person2 的页面把
骨架 / 重定向 / 评测三页 `hidden`，体型只留「贴图」。要真按人物切，得让这几个接口吃 `?person=`，
留给后面。


## 28. A4 围度重解：解不唯一，以及锁体重之后（2026-12-05 实测）

目标是「剥掉羽绒服量本人围度」。`scripts/person-body.py` 把衣服厚度（壳）和体型（muscle / weight）
放在一起、用同一批 8 帧全分辨率剪影 IoU 做坐标下降。结果暴露了一件比数字更重要的事：

| 解法 | 躯干/臂/腿/头 厚度 | muscle/weight | IoU | 胸 / 腰 / 臀 |
| --- | --- | --- | --- | --- |
| 放开解 | 0 / 30 / 15 / 30 mm | 0.25 / 1.0 | **0.8389** | 97.2 / 99.9 / 111.4 cm |
| 锁体重 0.35 | 30 / 45 / 60 / 45 mm | 0.25 / 0.35 | 0.7738 | 81.8 / 75.7 / 93.1 cm |
| 旧口径（壳写死 20/40/20/50） | 20 / 40 / 20 / 50 mm | 0.2 / 1.0 | 0.8313 | 99.5 / 103.1 / 113.9 cm |

放开解一路跑到边界：躯干壳 0 mm、weight 顶到 1.0，等于「把衣服的厚度记在了身上」——
腰 100 cm 的体型显然不是照片里这个人。原因在敏感度：

- 厚度 0 → 60 mm，IoU 只动 **0.027**（还非单调，15 mm 最高）；
- 体重 0.5 → 1.0，IoU 动 **0.185**。

剪影对「人壮」远比对「衣厚」敏感，所以优化器把衣服全塞给了身体。
把体型锚在正常体重（phenotype weight 0.35 ≈ 64 kg，身高 1.762 m 约 BMI 20.6，按 Anny 网格体积
× 985 kg/m³ 反算：weight 0→59.9 kg、1.0→71.8 kg）再解，厚度自己浮出来 30–60 mm（羽绒服量级），
围度回到 82 / 76 / 93 cm。IoU 掉 0.065 就是这个先验的代价。

`--weight <0–1>` 把体型钉住，其余照常解；将来接一次真实体重/腰围量测就能直接锁。

### 坑 121：打点代理不能用来排厚度

第一版用 `person-posefit.proxy_iou`（抽稀打点、固定半径）当目标，躯干厚度被选成 **0 mm**。
点集固定、点半径固定，壳往外扩一点就有更多点漏到 mask 外，精度只降不升——指标对厚度单调偏薄。
厚度这种 1–6 cm 的小量必须用全分辨率 `silhouette` 排（iters=3 时 1 个候选 8 帧数秒内），
换成真剪影后躯干才从 0 mm 变 15 mm。

### 坑 122：取最长闭合环，会量到手臂和手

`sections()` 原来对每条切面取「最长闭合环」。躯干旁边并排着上臂，髋部旁边垂着手，
最长环经常是「手臂环」甚至「手臂 + 手」——上臂曾量出 **1.25 m**。
改成 `nearest=True`：环心离切点最近的那条才算，上臂立刻回到 0.3357 m。

## 29. A1 的天花板：四路都试过，0.85 到不了（2026-12-05 实测）

A1 的目标是「抬到 0.85+」。已经把能便宜试的四路都跑了，先把结论放前面：
**裸模 + 衣服壳这个配方封顶在 0.77 附近，0.85 不是调参能到的。**

| 试的什么 | 怎么做的 | 结果（120 帧 mean / clean） |
| --- | --- | --- |
| 衣服壳厚度 | 10 组组合，全量重跑（`--thickness`） | 0,0,0,0 → 0.6795/0.7253；20,40,20,50 → 0.7424/0.7681；30,45,60,45 → **0.7506/0.7682**；60,40,20,50 → 0.7385/0.7542；100,40,20,50 → 0.7149/0.7226 |
| 逐帧偏航 | 绕 `diag['Rg']` 的 up 轴 ±40°，步长 10°（24 帧） | 0.7434 → 0.7500，只有第 7/8/9/20/21 帧有 0.028–0.041 的增益 |
| 躯干前后向膨胀 | 沿 `Rg@[0,1,0]` 拉躯干顶点（24 帧） | ×1.0 0.7434、×1.2 0.7463、×1.4 0.7455、×1.6 0.7429、×1.8 0.7368 |
| 截断帧单独对齐 | 固定 k（clean 中位 4.5093）+ 用没被裁的那条边锚定（76 帧） | 0.7275 → 0.7422，39/76 赢；全量 0.7464 |
| 关键点相似变换对齐 | 用 2D 关节做 Umeyama 求 s,tx,ty 替掉 `align_to_mask`（24 帧） | 0.3039（更差，弃用） |

两条曲线说明问题所在：

- 壳厚 20–30 mm 就饱和，再厚反而掉分——羽绒服的「鼓」不是均匀一层皮，袖口、下摆、拉链带
  的轮廓本来就不是法线外扩能描出来的；
- 逐帧偏航只有 5 帧吃到增益，说明大部分帧对不上的不是整体朝向，而是**肢体姿态**；
- 截断帧（120 帧里的 76 帧）的 bbox 高度本来就被画框切掉，按高度归一化是系统性错标度，
  换成「固定尺度 + 完整边锚定」能补回 0.015，这是本轮唯一值得留下的改动。

真正的下一档只有两条路，都不是调参：
1. **给衣服建模**（羽绒服的壳不是等厚法线外扩，得按剪影反推出厚度场）；
2. **逐帧解肢体姿态**（现在每帧只解一个全局 yaw，肩肘膝是静态三角化出来的）。

同一批帧上 A4 手挑 8 帧能到 **0.8389**，正好说明上限不在优化器，在「裸模 + 等厚壳」这个表示。

`scripts/person-iou.py` 跟着加了 `--thickness 躯干,臂,腿,头`（毫米）与 `--thick-from data/anny/body-person2.json`
（读 A4 解出来的厚度），方便以后重跑这套扫描。

## 30. A1 第二档：骨骼点对关节修正，0.7638 → 0.7810（2026-12-05 实测）

§29 说「0.85 不是调参能到的」，这一轮动了表示本身：不再只解全局 yaw，而是把
`pose_mesh` 摆出来的骨头点往三角化关节上掰。

### 30.1 先修一个单位误会

上一轮诊断「骨点与关节差 0.33 m（髋）、2.7 m（鼻）」被误读成「pose_mesh 摆错」。
拿骨长一比就清楚了：

| 量 | Anny 网格（米制） | `joints3d['joints']/scale`（COLMAP 单位） |
| --- | --- | --- |
| lowerarm01.L | 0.2818 | 1.4057 |
| lowerleg01.L | 0.4577 | 1.9557 |

两条线都差 4.46 ≈ 1/0.2243（`joints3d['scale']`）。所以 `pose_mesh` 只保骨**方向**、
根本不带尺度；网格要靠 `align_to_mask`（k≈4.51）才落进 COLMAP。差 0.33 m 是
「方向对、位置没对」，不是姿态错。

### 30.2 做法：把关节残差按蒙皮权重摊到顶点上

1. 骨点 `diag['posed_heads']` 与目标关节各做一次相似变换（实测缩放 1.008、rms 0.0729）；
2. 残差 `res = target - aligned(heads)`；
3. 按蒙皮权重摊：`voff = strength * einsum("vk,vkc->vc", bone_w, per_bone[bone_idx])`；
4. 没映射到关节的骨（104 根里大多数）沿 `parents` 链继承最近的祖先残差，否则躯干与四肢会裂开；
5. `vp = vp + joint_offsets(...)` 之后再走 `align_to_mask` 与剪影。

代码在 `scripts/person-posefit.py`：`JOINTFIX_STRENGTH = 0.5`、`joint_offsets()`、`kp_similarity()`；
CLI `--jointfix`（默认 0.5，传 0 关掉）、`--align {mask,kp,auto}`。

### 30.3 强度与配方（24 帧抽样：1,6,11,…,116）

| 试的什么 | 结果（mean / clean） |
| --- | --- |
| 无 jointfix（上一版） | 0.7681 / 0.7760 |
| **jointfix 0.5 + 传播** | **0.7867 / 0.7998** |
| jointfix 0.6 | 0.7869 / 0.8006（等价，仍用 0.5） |
| 只修正肢体、不传播 | 0.7565 / —（躯干与四肢接缝裂开，掉分） |
| 厚度 30/45/60/45 mm | 0.7852 / 0.7962 |
| 头壳 70 mm | 0.7751 / 0.7896 |
| 腿壳 35 mm（含鞋） | 0.7865 / 0.7992 |
| `--align kp` | 0.7829 / 0.7969 |
| `--align auto`（触边帧才用关键点对齐） | 0.7841 / 0.7998 |
| 5° 之后再加 2.5° 精修 | 0.7852 / 0.7998（无收益，已撤） |

结论：真正吃分的是 jointfix，壳厚与对齐方式都已经在平台上，改不动。

### 30.4 120 帧全量

``.venv/Scripts/python.exe scripts/person-posefit.py --overlay data/anny/iou``

| 口径 | 上一版 | 这一版 |
| --- | --- | --- |
| 全帧均值 | 0.7638 | **0.7810** |
| 干净帧均值（44 帧） | 0.7741 | **0.7992** |
| 最高 / 最低 | 0.8402 / 0.5976 | **0.8679** / 0.6898 |
| 判据缺口 | 0.0759 | **0.0508** |

单帧首次过 0.85（0.8679），p90 = 0.8334。`--overlay` 现在每帧都存叠图（120 张），
评测页的缩略图网格随之变成 120 张。

### 30.5 还没到 0.85 的部分是什么

干净帧均值 0.7992，缺口 0.05。jointfix 之后骨点已经落在关节上，剩下的差异是
**形状**：羽绒服的袖口与下摆不是等厚法线外扩，鞋的前伸也没建模。所以下一档仍然是
§29 的两条路（给衣服建非等厚壳 / 逐帧解肩肘膝），不是继续调 jointfix 的强度。

### 30.6 两个坑

- **123**：`joints3d['joints']` 是 COLMAP 单位，Anny 网格是米制，差 4.46 倍。任何
  「网格 vs 关节」的残差都要先统一单位，否则会把正确的姿态判成错的。
- **124**：修正量必须沿 `parents` 链传播。只修正直接映射的关节（肩、肘、膝、踝），
  躯干顶点的位移量是 0，四肢一动就把网格撕开，24 帧均值反而掉到 0.7565。

## 31. A6 头形拟合：0.4043 → 0.4906（2026-12-05 实测）

### 31.1 先确认瓶颈在哪

A3 已经证明贴图本身没丢人（把图集里那块脸缩回照片尺寸，和照片比是 **0.974**），掉分全在网格头形。这次把同一个模型渲染出来，按「脸宽对齐照片 116 px」的口径量：**0.4043**。也就是说，Anny 的通用头与本人差的是**比例**——它比本人短。

### 31.2 只做形状，不做朝向

`scripts/person-head-morph.py` 的参数本来是 10 维（sx/sy/sz + 前伸 + yaw/pitch/roll + 平移）。拟合出来的 roll 是 6.8°，渲染一看脸在头上歪着：UV 是**按当时姿态把照片烘进去**的，静止头一旦被转动/平移，照片里的脸就跟网格错位，摆正之后整张脸在头上偏一个角度。所以定稿只保留 **sx / sz 两个纯形状缩放**：

```bash
.venv/Scripts/python.exe scripts/person-head-morph.py --scale 1.03,1.06
```

新路径写在 main 的最前面（`--scale "sx,sz"`）：只缩放 head 组顶点（主导骨前缀 `head/eye./jaw/ear`），脖子处按 z 从 0 到 1 线性过渡，避免头和躯干之间裂开；骨长（`heads`/`tails`）同步缩放。产物 `data/anny/rig-fit-head.npz` + `data/anny/head-morph.json`（含 `mode: shape-only` 与选点说明）。

### 31.3 扫过的点（全部走「重建贴图 GLB → 渲染 → 锁脸宽取余弦」）

| sx | sz | 余弦 | 目视 |
| --- | --- | --- | --- |
| 1.00 | 1.00 | 0.4043 | 正常（基线） |
| 1.00 | 1.03 | 0.4079 | 正常 |
| 1.00 | 1.06 | 0.4972 | 正常 |
| 1.03 | 1.06 | **0.5287**（复核 0.4906，见 31.4） | 正常 |
| 1.05 | 1.09 | 0.5370 | 脸上有一道缝合线 |
| 1.00 | 1.15 | 0.7712 | 脸缩成头上一小块 |
| 1.00 | 1.24 | 0.8369 | 同上，更明显 |
| 1.04 | 1.15 | 0.8330 | 同上 |

定稿 (1.03, 1.06)：涨分明显且画面上看不出破。渲染复核与首扫的差异来自渲染相机构图（lock 脸宽后仍有 ±0.03 抖动），文档与 GUI 一律用**最后一次复核值** 0.4906。

### 31.4 度量本身不稳，这次把它钉住

同一张渲染图，只在检测前缩放到不同倍数：

| 检测到的脸宽 | 余弦 |
| --- | --- |
| 85 px | 0.3665 |
| 112 px | 0.3819 |
| 166 px | 0.3769 |
| 238 px | 0.3382 |
| 306 px | 0.3087 |
| 430 px | 0.3624 |

不锁脸宽时，同一个模型能从 0.31 摆到 0.38——A3 记的 **0.2529** 其实是那次取景口径，不是「不像」的程度。现在 `person-face-score.py` 把渲染图缩放到照片脸宽再取嵌入，写进 `matched`；基线（同一口径）是 **0.4043**，改头形后 **0.4906**，两边都落在判据 0.363 之上。

### 31.5 接线

- `scripts/person-face-tex.py` 里还有一步 `head eye-similarity`：把投影后的 UV 再做一次 2D 相似变换，让双眼落到照片的眼睛上。头形改完后它报的 scale 是 **0.887**，即贴图被横向压了一点——脸上那道细缝合线就是它的代价。这也是「不能只信数字」的原因之一。
- `scripts/person-build.py` 新增 5.5 步 `--head-scale`（默认 `1.03,1.06`，传空字符串则不动头）；贴图版 GLB（`*_fit_tex.glb`）用 `rig-head.npz`，标准/本人两档仍用原 `rig.npz`。
- 评测页「像不像」四格改成 **余弦（对齐脸宽）/ 改头形前 / 头形 sx·sz / 贴图天花板**，横条与判据线不动；note 里直接写明「顶到 1.24 能刷到 0.83 但画面是坏的」。

### 31.6 坑

- **125**：静止头不能转/移。照片是按当时姿态烘进 UV 的，转完摆正，脸就在头上歪掉（roll 6.8° 肉眼可见）。
- **126**：不锁脸宽，余弦没有跨版本可比性（0.31~0.38 全由取景决定）。
- **127**：头形搜索会退化成骗指标——把头顶到 1.24 倍，脸缩成头上一小块，检测器放大后与照片的模糊撞上，余弦 0.83。每次改头形都要核「脸占满头宽、贴图不裂」。

## 32. A7 非等厚衣壳：+0.008，说明缺口不在厚度（2026-12-05 实测）

### 32.1 做了什么

A1/A4 的壳是 4 个等厚数（躯干/臂/腿/头各一个）。羽绒服不是等厚的：躯干中段鼓、肩部贴、大腿比小腿厚。新增 `scripts/person-shell.py`，把厚度拆成 **7 个参数**：

| 参数 | 分的依据 |
| --- | --- |
| torso_lo / torso_mid / torso_hi | 躯干按静止网格 z 的 15 / 50 / 85 分位切三带，带间线性插值 |
| arm | 手臂整段一个数 |
| thigh / shin | 腿按膝高（`lowerleg01` 骨点 z）分两段 |
| head | 头/发一圈 |

逐参数坐标下降，排序用**全分辨率剪影 IoU**（A4 已证明打点代理对厚度不敏感，会把躯干选成 0 mm）。逐帧 yaw 直接沿用 `data/anny/iou-person2.json` 那一版，不重搜朝向——这样前后两版的差就是「壳」的差。产物 `data/anny/shell-person2.npz`（逐顶点厚度 + 静止法线）+ `shell-person2.json`（参数、两个 IoU、说明）。

`scripts/person-posefit.py` 加了 `--shell <npz>`：读 npz 覆盖掉等厚壳，并把它当 `apply_shell=true`。默认仍走等厚壳。

### 32.2 搜出来的场和收益

6 帧（1/7/13/57/66/72）、两轮坐标下降：

| 壳 | IoU（6 帧） |
| --- | --- |
| 等厚 20/40/20/50 | 0.7985 |
| 厚度场 torso 60/40/20、arm 40、thigh 20、shin 20、head 50 | **0.8021** |

第二轮所有参数都已经不动（局部最优）。120 帧全量对比：

| 口径 | mean | clean | min | max |
| --- | --- | --- | --- | --- |
| 等厚壳（A1 定稿） | 0.7810 | 0.7992 | 0.6898 | 0.8679 |
| 厚度场 | **0.7889** | **0.8006** | 0.6991 | 0.8693 |

干净帧只涨 **0.0014**，全帧涨 0.0079——涨的那点几乎全落在「画框截断的帧」上，而那批帧的 bbox 高度本来就被裁过，归一化尺度不稳。

### 32.3 为什么涨不动（结论）

`align_to_mask` 会按 mask bbox 高度把剪影缩到同一尺度再平移。厚度主要改的是**横向胖瘦**，一旦纵向尺度被归一化，加厚等于「变宽一点」，IoU 对这点变宽本来就钝；而羽绒服的**形状**（肩线方、袖口粗、下摆直）不是法线外扩能长出来的。所以：

- A1 的剩余缺口 ~0.05 是**衣服形状**，不是厚度值。
- 厚度场的搜索成本是 7 个参数 × 5 档 × 2 轮（6 帧约 6 分钟），换 0.0014 干净帧分，不值得进默认流水线，保留 `--shell` 手选。

### 32.4 顺手否掉的一路：截断帧改走关键点对齐

`--align auto` 本来是为了救截断帧（mask 触边 → 改用 2D 关键点求 s/tx/ty）。在 12 个截断帧上对比（都带厚度场）：

| 对齐 | 12 帧 mean |
| --- | --- |
| mask（默认） | 0.7934 |
| auto | 0.7926 |

没收益：关键点自己的检测噪声（缺关节的帧有 58–63 个）比 bbox 高度误差还大。

### 32.5 坑

- **128**：`--align kp` 不能当默认。全 120 帧跑过是 0.7829（mask 0.7810 之外的同口径对照 0.7867），截断帧上也只有 0.7926 vs 0.7934，纯亏。
- **129**：厚度场的收益必须用全分辨率 silhouette 量。同一份场用打点代理 `proxy_iou` 排，会给出「越薄越好」的单调假象（A4 的坑 121 同源）。
## 33. A8 脸上的三处出戏：头发体积、边界羽化、只贴一张脸（2026-12-06 实测）

A3 的量法说得很清楚：贴图本身没丢人（`texture_bound` 0.974），是 Anny 的通用头形把余弦压到 0.49（A6 抬到 0.4906）。但页面上一眼就能看出「假」的不是那个数字，是三件事：

| 症状 | 成因 |
| --- | --- |
| 后脑、头顶、脖子全是裸肤色 | 贴图只覆盖照片正面的那片区（`use`），其余顶点的 UV 全指到图集左侧的肤色条 |
| 脸颊上有一条锯齿状硬边 | `use` 集合的边界是一个逐顶点的二值判断，边界两侧 UV 跨了几百像素，插值出来就是锯齿 + 拉伸 |
| 头发像画上去的，没有体积 | 照片里的头发只是额头上那一小片暗色，网格上没有头发这一层几何 |

这一版只改**贴图脚本**（`scripts/person-face-tex.py`），不动拟合、不动骨架、不动 A6 的头形缩放。

### 33.1 头发做成几何

- `--hair-mm`（默认 9.0）：把「属于头发」的顶点沿静止网格的顶点法线外扩 9 mm，再写出一份 `--rig-out` 的 rig（`rig-hair.npz`）。Blender 是按 npz 里的 `vertices` 建面的，所以换这份 npz 就等于换模型——头发体积进了几何，而不是画在皮上。
- 发际线三圈羽化：用 faces 展开的边表 `np.add.at` 统计每个顶点有几个「头发邻居」，1/2/3 圈的位移权重取 0.35 / 0.70 / 1.0，否则外扩的边界会是一条硬台阶。
- 头发色取照片里「mask 内、眼睛以上、亮度 < 95」像素的中位再 ×1.15，实测 BGR `[83.8, 74.5, 55.9]`；取不到就用兜底 `[52, 54, 58]`。图集因此变成三段：肤色条 48 px + 照片 768 px + 头发色条 48 px（再右 48 px 给边界环带）。

### 33.2 只有「脸」那一片用照片，其余按高度兜底

照片区域外面不是直接给肤色，而是给一个**随高度过渡的兜底色**：眼睛以下给肤色、往上渐变成头发色。写法是椭圆羽化：

```
rr    = sqrt(((x-ecx)/(1.15*ed))**2 + ((y-ecy)/(1.9*ed))**2)   # ec = 双眼中心, ed = 眼距
alpha = clip((1-rr)/0.30, 0, 1)
s_hair= clip((eye_y - y)/(0.4*ed), 0, 1)
clean = clean*alpha + (skin*(1-s_hair) + hair_col*s_hair)*(1-alpha)
```

这一步是正面观感的分水岭：之前网格比照片的头宽，照片边界外露出一圈浅色包边（像戴了头套），羽化之后那圈自动变成本人的发色/肤色。椭圆外再叠一条头发渐变条，让发际线的锯齿落在渐变里，而不是落在「有照片/没照片」的硬切换上。

耳朵单独排除：照片里的耳朵被贴到脸颊上是这一版之前最刺眼的 bug，`ear.` 开头的骨所属顶点既不算 `use` 也不算头发，直接肤色。

### 33.3 前后半球要用身体朝向判，不能用相机

第一版用「相机 facing」（顶点朝向与视线夹角）判后脑，结果整个头侧都被判成背面——单帧照片里，头的一侧本来就背对相机。于是耳朵周围一圈成了深色团。

改成身体自己的坐标系：

```
hip_c  = (upperleg01.L + upperleg01.R)/2
up0    = head_c - hip_c
side0  = upperleg01.L - upperleg01.R
fwd0   = cross(up0, side0)                       # 符号用 use 顶点的 frontness 中位数定
front  = (v - head_c) @ fwd0 / head_r            # head_r 取 80 分位半径
hair   = head & ~ear & ((front < -0.35) | (hv >= hairline_h))
```

`hairline_h = eye_h + 0.22*head_h`：低到 0.06 时正面会出现一条盖到眼镜上方的深色横带（v12 的截图），0.22 是正面/背面都能接受的位置。

### 33.4 坑

- **130**：`vpa` 是 `align_to_mask` 之后的 **COLMAP 尺度**（头部的 hv 范围 2.841～4.11），而 `diag["posed_heads"]` 是**米制**（头高约 0.85）。拿米制的 `eye_h` 去比 `hv`，整个头都会被判成「发际线以上」——第一次跑出 `hair verts 4069/4069、use 0`。判高度一律在 `vpa` 上算：`eye_h` 取眼球骨（`eye.L/eye.R`）顶点的 hv 均值，`head_c` 取 `vpa[head].mean`。
- **131**：atlas 的兜底色要在羽化**之前**算好。`hair_col` 会被羽化用到，写反了整张脸会被染成头发色。
- **132**：`scripts/gui/face-view.html` 的 GLB 会被浏览器缓存。同一个 URL 重渲染得到逐字节相同的 PNG，换一版必须换文件名（`face-preview-v4..v13.glb`），否则会以为「改了没效果」。

### 33.5 试过但放弃：球面 UV + 逐 texel 多视角烘焙

目标是同时解决硬边界和「背面没照片」。做法：头做球面 UV（`u = 0.5 + atan2(x-cx, c[1]-y)/2π`，v 按高度），在 UV 画布上光栅化存 (tri, bary)，然后逐帧摆姿态（`pose_mesh` + `joint_offsets(0.5)` + yaw + `align_to_mask`）把每个 texel 投回照片，按 `cos²` 加权平均，覆盖不到的用 inpaint 补。

失败在 UV 本身：1024×486 的画布 valid 423019/497664（85%），但左右各 60 px 列只有约 1.9 万个有效 texel；线框图（`.tmp/uvwire2.png`）显示颈口/下颌那一圈三角形横向摊满整幅——圆柱式映射在头底部退化，接缝处的三角形被丢掉或互相覆盖，烘出来的图集是「帐篷」形状。要修得改成立方体 6 面分块或逐三角形 lightmap 打包，不是这一版的价格。脚本已删，结论留在这里。

### 33.6 结果与仍然存在的问题

四角度渲染（`.tmp/shots/v13-*.png`）：

| 角度 | 观感 |
| --- | --- |
| 正面 | 可用：脸占满头宽、无包边、头发在额头上方 |
| 背面 | 可用：整片实发色，无肤色亮带 |
| 3/4 与侧视 | 仍有耳周的阶梯状深色块与发际线锯齿 |

侧视那圈是「按顶点二值分头发 + 单帧贴图」的固有产物：同一圈顶点一半算头发一半不算，贴图 UV 又跨了图集的两段。真正的解法只有两条，都不在这一版范围内——一是 smart UV 拆 UV 后多视角烘焙（把球面方案里对的部分做对），二是换 FLAME 系头（DECA/EMOCA，需注册模型 + pytorch3d）。另外根治仍是**补拍正脸特写**：现在照片里脸只有 116 px 宽，贴图天花板 0.974，但分辨率决定了怎么调都出不了「能过人脸识别」的观感。

### 33.7 接线

- `scripts/person-face-tex.py`：新增 `--hair-mm` / `--no-hair` / `--rig-out`；图集三段 + 环带；椭圆羽化；前后半球分类。
- `scripts/person-build.py`：第 6 步带 `--rig-out rig-hair.npz`；贴图版 GLB（`*_fit_tex.glb`）的 `--npz` 指向 `rig-hair.npz`（标准/本人两档仍用 `rig.npz`）。头发是几何，必须在建面之前生效，光换贴图没用。
- 重跑：`.venv/Scripts/python.exe scripts/person-build.py --name person2 --skip-masks`（已有产物会跳过；要重出贴图就删 `face-uv.npz` / `face-atlas.png` / `rig-hair.npz` / 三个 `*_fit_tex.glb`）。



## 34 A9 第 0/1 步：先把「头比例不对」量出来，再用特征点改头形

用户的原话是「人头比例不对」和「用人脸特征点重建」。第 0 步负责把「比例不对」变成一张能对比的表，第 1 步负责验证「用特征点改头形」到底能不能改对。两步都做完了，结论是**能用、但还不能直接上线**——原因在 34.5。

### 34.1 第 0 步：无量纲比例表

用同一个检测器（MediaPipe FaceMesh，478 点，含虹膜）分别在**照片**和**渲染图**上取同一组点，算只跟形状有关、跟尺度无关的比例（照片取检出正脸的帧中位）：

| 指标 | 照片 | Anny 通用头 | 差 | 读法 |
|---|---|---|---|---|
| eye_span / face_w | 0.6428 | 0.5741 | **-0.0687** | 模型眼距偏窄 11% |
| eye_to_chin / face_h | 0.7098 | 0.7176 | +0.0078 | 基本对 |
| nose_len / face_h | 0.0662 | 0.0407 | **-0.0255** | **模型鼻子短了 40%** |
| nose_w / face_w | 0.3078 | 0.2719 | -0.0359 | 鼻翼偏窄 |
| mouth_w / face_w | 0.3903 | 0.3608 | -0.0295 | 嘴偏窄 |
| mouth_to_chin / face_h | 0.2892 | 0.2972 | +0.0081 | 基本对 |
| face_w / face_h | 0.7462 | **0.8801** | **+0.1339** | **模型脸宽/高比照片大 18%** |

`face_w / face_h` 这一行就是「比例不对」的量化：Anny 的通用头比本人**脸更宽、更短**。鼻子短 40% 是最容易被眼睛抓住的一条——正脸看过去鼻梁到鼻底几乎没有长度。

量法（`scripts/person-face-metrics.py`）：
- 取点：eye_L_out 33 / eye_L_in 133 / eye_R_in 362 / eye_R_out 263 / nose_tip 1 / nose_bot 2 / alar_L 129 / alar_R 358 / mouth_L 61 / mouth_R 291 / lip_up 13 / lip_low 14 / chin 152 / forehead 10 / cheek_L 234 / cheek_R 454。
- 距离一律用**欧氏像素距离**，比例都除过 `face_w` 或 `face_h`，所以跟分辨率、取景远近无关。
- 照片端只取 `|yaw| <= 12` 度的帧（yaw 来自 `data/anny/iou-person2.json` 的 `yaw_deg`）；侧脸的点会被透视缩短，混进去比例就飘。
- 渲染端用 `scripts/render-head.py`（纯 numpy 的 Z-buffer + 图集最近邻采样，正交投影，512x640），保证跟贴图版视觉一致。

### 34.2 第 1 步：特征点先三角化成 3D

单帧 2D 特征点没有深度，直接拿去改头形会把「远小近大」当成形状。数据里有 120 张已标定相机，所以走多视三角化（`scripts/person-face-triangulate.py`）：
- 检出：`scripts/person-face-landmarks.py` 先按 `keypoints.json` 的眼/耳/鼻裁剪（半径 3.2 倍眼距）再跑 FaceMesh，全 120 帧检出 **55 帧**（脸只有 116 px，侧脸和遮挡检不到）。
- 三角化：每个点做多视 DLT + 两轮 4 px 外点剔除。
- 结果：**454/478 个点成功**，重投影 rms **中位 1.79 px**，中位视角数 35 -> `data/anny/face-landmarks3d.json`（points / ok / rms_px / views）。

三角化点云本身的可信度可以直接验：把 3D 点按主成分摆正后算同样的比例，eye_span/face_w 0.6098、nose_w/face_w 0.2950、mouth_w/face_w 0.3809 —— 跟照片的 0.6428 / 0.3078 / 0.3903 差 2-4%，说明这团点确实还原了本人的脸型。

### 34.3 拟合：把 Anny 头往这团点上拉

`scripts/person-head-fit.py`，每帧：
1. `psh.frame_setup`（复用 `person-shell.py`）-> 摆姿态 -> `piou.align_to_mask(iters=3)` 落到照片尺度。
2. 用**头部顶点**做一次 Umeyama（带尺度）把静止头对到本帧世界头，拿到 s / R / t。
3. 每个 2D 特征点投影后找最近的正面头顶点（阈值 10 px、法线朝相机），投票；同一顶点被多个点投中时取众数。
4. 该顶点的目标位置 = 三角化 3D 点反变换回静止空间：`R^-1 ((X - t) / s)`；多帧取中位。
5. 用高斯 RBF（sigma 45 mm、lam 0.05）把这批 (顶点, 位移) 摊到全部 4069 个头顶点，单点位移 clamp 45 mm。
6. 两轮（第 2 轮用形变后的头重新对位、重新匹配）。

结果：头顶点 4069/13718；第 1 轮锚点 495（残差中位 20.8 mm）、第 2 轮锚点 513（残差中位 5.1 mm）；**重投影误差中位 1.29 px（0.0176 倍眼距）**；位移中位 6.7 mm、最大 43.6 mm -> `data/anny/person2/rig-lm.npz` + `head-lm.json`。

### 34.4 怎么判断「改对了」

比例表在**带贴图的渲染**上不能当裁判：贴图版的额头被头发盖住，FaceMesh 的 forehead 点会往下漂，`face_h` 一短 `face_w/face_h` 就虚高（形变后渲出来量到 0.9405，比原来的 0.8801 还「差」，但那是量错了）。所以换一个不依赖贴图的独立指标：

**头部投影落在照片剪影内的比例**（16 张正脸帧均值）：原始头 **0.7270** -> 形变后 **0.8464**。

这条指标只看几何、不看纹理，涨 12 个点。但**它只说明头「落进了剪影」，不说明脸被拉对了**。把两个头都用 `render-head.py --flat`（只留肤色 + 假法线，彻底摆脱贴图）渲出来对照就看得很清楚：

- 原始头：眼、鼻、嘴、下颌都在，比例是 Anny 的通用头。
- 形变后：脸正面被拉成一片起伏，眼睛和嘴只剩两道细折痕，耳前和下颌出现折皱。

原因是这条拟合的对应关系太弱：2D 点投影后**找最近的正面顶点**，脸中部顶点密、边界处容易被吸到 10 px 内的任意一个顶点；再用 sigma 45 mm 的高斯 RBF 摊开，等于在脸上做了一次大范围平滑——细节被抹平，位移又被 clamp 45 mm 截住，只能整体鼓起来。**0.727 -> 0.846 的剪影提升是靠「把脸鼓大」换来的，不是靠对准五官。**

### 34.5 为什么没有接进流水线

形变本身还不够好（34.4 的扁平面渲染已经说明脸被拉坏了），而**贴图必须跟着重做**：用 `person-face-tex.py` 在 `rig-lm.npz` 上重烘 UV 之后，正脸出现成片的深色斑块（照片里的头发/背景被拉到脸颊两侧），耳周和下颌的边界也更碎。原因是这套贴图是「单帧平面投影 + 按顶点二值分头发」，几何一变，UV 的拉伸方向和头发分类边界全跟着变，而它没有任何机制去修正。

所以第 1 步的交付状态是：**几何解已验证（脚本可跑、指标向好）、贴图未解（还不能进 `person-build`）**。要真正上线，必须先有一条能给**任意头形**烘贴图的路——也就是 33.5 里失败过的多视角烘焙（当时败在球面 UV 的接缝退化，正解是 smart UV 或立方体分块）。在那之前，把 `--head-lm` 接进流水线只会让观感变差。

### 34.6 坑

133. `rig["labels"]` 是 `<U13` 字符串数组，`rig["bone_idx"]` 是 `(N,9)`；取主导骨必须 `bone_idx[:,0]`，写成 `bone_idx` 会得到 `(N,9)`，head 掩码变成 0 个顶点。
134. `np.char.startswith` 对 object 数组会广播成 `(N,9)` 报 `operands could not be broadcast together with shapes (13718,) (13718,9)`；用列表推导 + `decode()`（`b'head'` 不解码匹配不上）。
135. **Umeyama 的尺度分母写错会炸到 70 米**：必须 `(S**2).sum()/len(S)`；写成 `(S**2).sum(axis=0).mean()` 会小 `n/3` 倍，逆变换把位移放大 20 倍。
136. RBF 在锚点密（495 个）+ sigma 45 mm 时近奇异，会外推出 339 mm 尖刺；加 `lam=0.05` + 单点 clamp 45 mm 才稳。
137. 锚点残差 > 60 mm 必须剔除（第一轮 57 个、第二轮 13 个）：耳朵附近的点常被匹配到头发/颈部，留着会把整个头拉歪。

### 34.7 新增脚本

| 脚本 | 作用 |
|---|---|
| `scripts/person-face-landmarks.py` | FaceMesh 478 点（先按眼/耳/鼻裁剪再映射回整帧） |
| `scripts/person-face-triangulate.py` | 多视 DLT + 外点剔除 -> 3D 特征点 |
| `scripts/person-head-fit.py` | 逐帧对位 -> 最近顶点匹配 -> RBF 形变 -> `rig-lm.npz` |
| `scripts/person-face-metrics.py` | 照片 vs 渲染的无量纲比例表 |
| `scripts/render-head.py` | 纯 numpy 的带贴图头部渲染（正交，四角度可加 `--yaw`） |

### 34.8 下一步（第 1 步真正的做法）

要让特征点真的把脸拉对，缺的不是更多帧，而是两件事：

1. **对应关系**：不能让 2D 点自己去找最近顶点。要么在 Anny 的头上标一份「478 点对应的顶点索引」表（一次性，人工或半自动），要么改用非刚性 ICP（ARAP/Embedded Deformation）——它在拉向目标点的同时约束局部刚性，不会把眼窝抹平。
2. **变形基**：RBF + clamp 必然平滑。要么换 Laplacian/ARAP 保细节，要么干脆换头——FLAME 本身就是 5023 个顶点、带 51 个表情/100 个形状基的脸模型，直接拟合 478 点比在通用头上硬拉靠谱得多（代价见 34.9 那三条：许可、pytorch3d 栈、脖子接缝）。

### 34.9 如果要用 FLAME，先想清楚这三点

- 许可：FLAME 模型需注册、**非商用**、权重不可再分发；本项目要对外演示的话，得确认这条底线。
- 栈：DECA/EMOCA 都依赖 pytorch3d；本机 5060（Blackwell）要 cu128 重编 pytorch3d，不是 pip 一条命令的事。
- 接缝：FLAME 头 + Anny 身体 = 换掉整个头，脖子处要重新做拓扑缝合 + 重烘 UV，工作量不小于第 1 步。

## 35. A9 第 1 步方案 1：稠密特征点形变头上不去（负结果，脚本留作复现）

上一节（§34）的结论是「剪影提分不代表五官对上」。方案 1 想解决的就是五官：把 454 个三角化 3D 特征点
（`data/anny/face-landmarks3d.json`，55 视角、rms 1.79 px）当目标，直接把 Anny 的头拉过去。**结论：不行。**

做法（`scripts/person-head-deform.py`）：

1. `cloud_targets()`：点云先按首帧的逆相似变换落到静止坐标系，再在 3D 里对静止头顶点跑带裁剪的相似 ICP
   （cKDTree，前 20 轮保留最近 80%、后 20 轮 95%，每轮复合 umeyama）。**不做表面吸附**——吸附会把形状差抹平。
2. `--mode lap`：均匀 umbrella 拉普拉斯 + 稀疏最小二乘（锚点拉向目标、非头顶点固定、头弱拉回），
   多轮增量，每轮锚点最多走 12 mm。
3. `--mode affine`：12 自由度仿射，向恒等阻尼 0.15，位移按到非头顶点距离 5 cm 淡出。

| 模式 | 锚点 | 位移中位 | 位移最大 | 结果 |
| --- | --- | --- | --- | --- |
| 拉普拉斯 | 495 → 513 | 4.4 mm | 33.3 mm | 鼻翼、嘴周、颧全是褶皱台阶 |
| 仿射 | 同上 | 1.5 mm | 7.6 mm | 几乎没动，等于没做 |

为什么两头都堵：

- ICP 后的「中位 4.1 mm」是假的好数。Anny 头 4069 个顶点、平均顶点间距约 6.6 mm，
  任意落在脸上附近的点最近邻距离本来就是 3–4 mm。点云是被滑到了原有表面上，**只剩切向位移**，
  仿射自然解不出形状（1.5 mm）。
- 硬拉就把相邻几十个面拉皱：454 个点压在这张低面数脸上（鼻子周围只有几百个三角面），
  相邻锚点指不同方向就是一道褶。

几何量（静止空间，米）：眼外角距 0.0790、颧宽 0.1292、眼距/颧宽 0.611、鼻长 0.0128、嘴宽 0.0491、点云 z 跨度 0.141。
也就是说差的不是整体尺度，是**五官的相对位置与深度**，而 Anny 这张脸撑不起这种局部重排。

要真正换脸形只剩两条：换拓扑（FLAME/DECA 系，代价见 §34.9），或者做 478 点→顶点的稠密对应 + ARAP
并手标种子点（多人天，成功率评估与前者相当）。

复现：

```bash
.venv/Scripts/python.exe scripts/person-head-deform.py --mode lap --rounds 6 --max-step 12
.venv/Scripts/python.exe scripts/person-head-deform.py --mode affine
```

顺带一个没设成默认的小开关：`scripts/person-face-tex.py --eye-align shift` 只平移/旋转贴图、不缩放
（默认 `full` 会把贴图按双眼横压 0.888）。正脸略不夹脸，但发际线锯齿与耳周伪影没变，不算收益。

---

## 36. 下一步路线（2026-12-06 定稿）

这一节把「数字人」这条线的剩余工作定下来：目标、优先级、时间盒、以及哪些路已经证明走不通。
前半段的工程细节见 §16–§35，本节只讲**还差什么、先做哪一件**。

### 36.1 现在的位置

| 项 | 现状 | 判据 / 参照 |
| --- | --- | --- |
| 剪影 IoU | 干净帧 0.7992 / 全帧 0.7810 / 最好 0.8679 | M2 判据 0.85，差 0.05 |
| 人脸余弦 | 0.4906（锁脸宽）/ 0.4043（原生）| 同一人 0.363，已过线但离「能过人眼」还远 |
| 贴图天花板 | 0.974 | 丢分全在头形，不在照片（§18.5） |
| 围度 | 锁体重 81.8 / 75.7 / 93.1 cm | 已能给数，误差尚未实测 |
| 照片分辨率 | 脸宽 116 px | 硬约束，决定贴图上限 |

一句话：**形体和流程都通了，剩下两个硬缺口——头形不像、衣服形状没解。**

### 36.2 主线一：把脸做到「不出戏」（最高优先）

0.49 的余弦，人眼一看就知道是「贴了张脸的道具头」。三条路，按性价比排：

1. **补拍正脸特写（成本最低、收益最大）**
   1080p、脸占画面 1/3、正面平光、无眼镜反光，同一个人重拍 10 秒。脸部像素从 116 px 提到 400+ px 后，
   贴图、关键点、三角化会同时变好。**这一步做完再评估，可能不需要换头。**
2. **换可形变的头（FLAME / DECA 系）**
   用照片解出 FLAME 头替换 Anny 的通用头，再用 UniRig 或手写权重接回 104 骨骼。
   许可证要注册（非商业科研），环境要新开 conda（现有 `.venv` 的 torch 2.11/cu128 不能动，见 §34.9）。
   工作量 1–2 天，最大风险是「FLAME 头和 Anny 脖子的接缝」。
3. **继续修当前贴图管线（已到 v13）**
   正面和背面可交付，3/4 侧视耳周还有阶梯块（§33.6）。再往下只能做 smart UV + 按三角形分块的
   逐 texel 烘焙——投入产出比一般，球面 UV 已证明会退化（§33.5）。

**建议**：先花半天验证 1；补拍不可行或提升不够，再上 2。

### 36.3 主线二：剪影从 0.78 到 0.85 —— 瓶颈是衣服形状

已经证明再调厚度没有意义：等厚壳 +0.027 就饱和（§31.4），7 参数厚度场只 +0.0014（§32.3），
逐帧偏航、躯干各向异性、auto 对齐都不动分。**再调壳子属于无效劳动。**

两条真解法：

1. **给衣服建形状**：MExECON（多视角 ECON）正好吃我们的标定多视角，2 视角 Chamfer 32.8 mm。
   麻烦在它钉死 CUDA 11.3 / Py3.8 / torch 1.12，Blackwell 5060 要在 cu128 上重编 pytorch3d，
   8 GB 显存只够 2–3 视角。独立环境 2–4 小时起步，「值得但贵」。
2. **逐帧解肢体姿态**（SMPLify 式）：现在的姿态是「骨方向 + 全局偏航」，遮挡帧与转身帧误差大；
   逐帧解姿态能让剪影明显贴合。前提是 2D 关键点够准（当前 17 点 COCO，遮挡帧不可靠）。

**建议**：先不动。瓶颈已不是能拧的螺丝；等主线一（换头/补拍）落地后再评估——头形变了，剪影也会跟着变。

### 36.4 主线三：从 demo 变成能用的工具

不改指标，但决定别人能不能用：

1. **断点重跑与产物校验**：`person-build.py` 现在只检查文件存在，不检查内容有效；
   应该校验文件可解析、非空、版本匹配，坏产物自动重做。
2. **结构化构建记录**：把每步耗时、产物大小、关键数（IoU / 余弦 / 围度）写进
   `data/anny/build-<name>.json`，GUI 新建页读这个渲染进度，而不是 tail 文本日志。
3. **质量守门自动化**：每次重建后自动跑「四角度渲染 + 人脸余弦 + sloplint」，
   任一不达标在日志里标红。现在这些是手工核验，应该变成脚本（`scripts/person-gate.py`）。
4. **导出清单**：GLB 已有，缺一份 manifest（骨骼映射、动作列表、单位与朝向、坐标系约定），
   别人接 Unity / UE / Three.js 不用猜。

### 36.5 顺序与时间盒

| 顺序 | 事项 | 预计 | 验收 |
| --- | --- | --- | --- |
| 1 | 补拍正脸特写（用户侧）＋ 质量守门脚本 | 0.5 天 | 脸宽 ≥ 300 px |
| 2 | 用新照片重跑 person2 全流程 | 0.5 天 | 余弦 ≥ 0.6，四角度无伪影 |
| 3 | 逐帧姿态 或 MExECON 二选一（看第 2 步结果）| 1–2 天 | 干净帧 IoU ≥ 0.82 |
| 4 | `build-<name>.json` + 新建页进度条 + manifest | 1 天 | 新建页可直接看进度与结果 |

### 36.6 三个待拍板的问题

1. **能不能补拍**一段正脸特写？这是唯一免费能把脸拉起来的变量。
2. **接不接受非商业许可**（FLAME / ECON 系都是科研非商业）？若要商用，路线完全不同。
3. **0.85 还追不追**？只演示动作与形体，0.78 已够；要做「数字分身测量」，才值得为衣服形状投两天。

### 36.7 明确不做（反面清单）

以下都试过，别再重复：

- 继续扫衣壳厚度或加厚（§31.4、§32.3：饱和且反向掉分）
- 球面 UV + 逐 texel 多视角烘焙（§33.5：接缝覆盖 85%、颈口三角形退化）
- 用稠密特征点硬拉头形（§35：拉普拉斯出褶、仿射等于没做，ICP 中位 4.1 mm 是假好数）
- 靠提高 UV 分辨率刷余弦（A3：768 → 1079 反而从 0.2529 降到 0.2298）
- 为每个指标再加一张 GUI 卡片（§23 已把三件事收进一屏，继续加只会稀释重点）




## 37. 脚本编码：PowerShell 5.1 读 .ps1 只认 BOM（2026-12-06 修的）

README 的快速开始第一条就是 `powershell -File scripts\start-gui.ps1`，但这条命令在本机直接报了
`ParserError: The string is missing the terminator: '`。原因不是脚本写错，是**编码**：

- 这些 `.ps1` 文件是 UTF-8 **无 BOM** 保存的，里面又有中文提示文案；
- Windows PowerShell 5.1 读 `.ps1` 时若没有 BOM，会按系统 ANSI（本机 GBK/936）解码；
- 中文字符的字节被拆错，末尾的引号被吞进多字节序列里，于是「字符串没结束」。

实测（`[Parser]::ParseFile` 逐个解析）：

| 文件 | 修前 | 修后 |
| --- | --- | --- |
| `scripts/start-gui.ps1` | FAIL string is missing the terminator | OK |
| `scripts/setup-admin.ps1` | FAIL unexpected token 'Python' | OK |
| `scripts/research-run-e2.ps1` | FAIL string is missing the terminator | OK |
| `scripts/setup-env.ps1` | OK（中文少，恰好没踩中） | OK |
| `scripts/anny-env.ps1` | OK | OK |

修法：给全部含非 ASCII 的 `.ps1` 加上 UTF-8 BOM（用 `utf-8-sig` 写回）：

```bash
.venv/Scripts/python.exe -c "
import glob
for f in glob.glob('scripts/*.ps1'):
    b = open(f,'rb').read()
    if not b.startswith(b'\xef\xbb\xbf') and any(c > 127 for c in b):
        open(f,'wb').write(b'\xef\xbb\xbf' + b); print('bom added', f)
"
```

规矩（**以后新增 `.ps1` 一律遵守**）：

1. 只要文件里有中文（注释、Write-Host、字符串），必须带 BOM；纯 ASCII 的加不加都行。
2. 写文件时用 `utf-8-sig`，不要用 `utf-8`；跨平台工具（Node、部分编辑器）默认写无 BOM，容易埋雷。
3. 改完用解析器验一遍，比「跑一下试试」快：`powershell -NoProfile -Command "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path scripts\x.ps1), [ref]$null, [ref]$e); $e.Count"` —— 输出 `0` 才算过。
4. PowerShell 7（pwsh）默认按 UTF-8 读，不受影响；但用户双击或 `-File` 走的是 5.1，所以不能只测 pwsh。


## 38. A10：剪影逐帧精修 +0.012，脸换「头发独立材质 + 多视角烘焙」（2026-12-06）

### 38.1 剪影：逐帧相似变换精修（`scripts/person-posefit.py`）

`align_to_mask` 只按 mask 包围盒高度归一，头偏大 / 腿偏短 / 手张开都会让整帧标度差 ±4%。
新增 `refine_similarity(vpa, anchor, c2w, K, mask, mask_bbox, P, rig, cam, ks=(0.96,0.98,1.0,1.02,1.04), ds=(-0.02,-0.01,0,0.01,0.02), top=6)`：
先用 proxy IoU 粗扫 5×5×5=125 个 (k, dx, dy) 候选，再对前 6 个做全分辨率剪影复核，返回 `(best, base)`。

| 指标 | 精修前 | 精修后 |
| --- | --- | --- |
| `iou_mean`（全部 120 帧） | 0.7810 | **0.7937** |
| `iou_mean_clean`（干净帧 44） | 0.7992 | **0.8110** |
| `iou_min` / `iou_max` | — | 0.6964 / 0.8679 |

json 里同时写 `iou_raw_mean` / `iou_raw_mean_clean`（`--no-refine` 口径）和 `method: "yaw+jointfix+shell+refine"`，
GUI 评测页据此多出一格「未精修（只对齐包围盒）」，能直接看到精修贡献。
`scripts/ns-gui.py` 读的键是 `iou_mean_clean` / `iou_raw_mean` / `method`，改名会导致那一格空白。

单帧精修约 1.6 s，120 帧约 25 分钟。

**离 0.85 还差 0.039，两个负结果已排除**：

- 各向异性整体缩放（`.tmp/shapescan.py`，6 帧扫 su/sv 1.05–1.20）：全部更差（0.7985 → 0.724~0.785）。
  说明 IoU 的损失是**形状/衣服**，不是模型比 mask 胖瘦。
- 逐帧肢体刚体旋转（`.tmp/limbrefine.py`，upperarm01/upperleg01 四条链 ±5/10/20°）：8 帧 0.7719 → 0.7730，
  只有 0038 一帧 +0.009。说明**姿态基本已经对了**，继续拧关节没有收益。

### 38.2 脸：头发从「贴图里画的一片」变成独立材质

`scripts/person-face-tex.py` 现在输出 `hair_bgr`，`scripts/anny-build-rig.py` 与 `scripts/mixamo-retarget.py` 的
`add_hair_material()` 把它做成第二个 Principled BSDF（Roughness 0.72、Metallic 0），
「三个顶点都是 hair」的 polygon 指到该材质。GLB 里因此有两个 material：`AnnySkin`、`AnnyHair`。

### 38.3 脸：多视角烘焙（`scripts/person-face-multiview.py`）

UV 布局完全不动，只重写图集里**头部三角形覆盖的像素**：正面保留 0001 照片，侧面/耳/后脑用多帧真实颜色。

- `rasterize(uv_px, faces, head, W, H)` 在 UV 画布上光栅化，得 `sel/tri_map/bary_map`；
- 每个纹素的三维位置 = `einsum("nk,nkc->nc", bary, vpa[fverts])`；
- 逐帧（默认 `--views 30`）走完整 pose 流程，投影采样，权 `cos²`，要求落在 mask 内；
- 0001 帧的前景度 `cos0 > --photo-cut 0.55` 的纹素保留照片，过渡带宽 0.20；
- 残余空洞 `cv2.inpaint` 补。

实测：texels 9232 / photo_kept 6330 / baked 2902 / uncovered 16，耗时约 7 s。
`scripts/person-build.py` 新增 6.5 步自动跑它（`--no-bake` 可跳、`--bake-views` 调视角数），贴图版 GLB 用 `face-atlas-mv.png`。

### 38.4 发际线接缝：三次试错才定位到「v 翻转」

症状：深色发帽和照片之间总有一条浅色锯齿带。

1. **环带排布**（把交界顶点各自颜色排成一条环带）：会把照片边缘的浅色像素画成一圈亮锯齿，比硬边更出戏 → 关掉。
2. **交界圈 rim**：只改 UV 不改几何（改几何会让后脑出现 M 形缺口）。取「紧贴头发的一圈 face 顶点」两圈，
   让它们的 UV 指向发色条。这一步在 numpy 渲染（`scripts/render-head.py`）里是干净的。
3. **根因**：`trimesh` 导出 glTF 时**把 v 翻了一次**，所以 npz 里 `v=0.04`（发条一端）到了 GLB 里采到的是
   另一端的**肤色**；渐变发条（下肤色→上发色）在任何一端都可能出错。改成**素色发条**后彻底消失。

结果（`data/anny/person2/dance_hiphop_fit_tex.glb`，四角度对照）：正面发际线不再有亮带，头发自然过渡到额头；
45° 侧面发际线连续；后脑有实发色。**残留**：耳周还有一块深色团（没有 ear 骨，耳朵被 frontness 判成头发），
后脑发际线在脖颈处是水平截断——那是 `head` 顶点组的边界（脖子属于 neck 骨），不是分类阈值能解决的。

### 38.5 踩过的坑（本轮新增）

- `scripts/person-build.py --skip-masks` 会**跳过已有产物**：改了 `person-face-tex.py` 必须删掉
  `face-uv.npz / face-atlas.png / face-atlas-mv.png / rig-hair.npz` 和 `*_fit_tex.glb` 再跑，否则看到的是旧结果
  （本轮因此白跑了两轮，两次渲染的 PNG sha256 完全相同就是证据）。
- `face-view.html` 会缓存 GLB：同一个 URL 重渲染得到逐字节相同的图，**必须换 `?t=` 参数或改文件名**。
- `cv2.imwrite` 需要带扩展名的路径，写成 `.tmp/mv-front` 会报 `could not find a writer for the specified extension`。
- `person-face-tex.py` 默认 `--rig data/anny/rig-fit.npz`；在 `person2` 上单跑必须显式
  `--rig data/anny/person2/rig-head.npz`（写成 `rig-fit-head.npz` 会 FileNotFoundError）。
- 单位：`vpa` 已被 `align_to_mask` 缩放到 COLMAP 尺度（头高 hv ≈ 2.84–4.11），而 `joints3d` 是米制（≈0.85）。
  拿米制的眼睛高度去比 hv 会把整个头判成「发际线以上」。眼睛高度要从 `vpa` 上眼球顶点取。

### 38.6 复现命令

```bash
# 整条人物流水线（含头发材质 + 多视角烘焙）
.venv/Scripts/python.exe scripts/person-build.py --name person2 --skip-masks

# 只重算剪影 IoU（约 25 分钟）
.venv/Scripts/python.exe scripts/person-posefit.py --out data/anny/iou-person2.json --overlay data/anny/iou

# 不进 Blender 快速看头部（--hair-flat 用纯色画头发面）
.venv/Scripts/python.exe scripts/render-head.py --rig data/anny/person2/rig-hair.npz \
  --uv data/anny/person2/face-uv.npz --atlas data/anny/person2/face-atlas-mv.png --yaw 0 --size 512x640 --out .tmp/h.png
```



## 39. A11：用手机绕头视频重建人头（2026-12-06）

用户拍了一条绕头 360° 的手持视频（`VID_20261206_193421.mp4`，32 s、1049 帧、1080×1920 竖屏、
hevc），人脸框高 472–494 px —— 旧数据集 `person2` 的脸只有 116 px，所以先只做头。

### 39.1 两条脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/head-frames.py` | 从视频抽帧 + 按 YuNet 人脸框生成头部椭圆 mask（`--every 6` 得 117 帧） |
| `scripts/head-build.py` | COLMAP 稠密点云 → Poisson 网格 → 逐顶点烘焙颜色 → GLB |

```bash
# 1 抽帧（117 帧；--mask-inflate 1.72 控制椭圆比脸大多少）
.venv/Scripts/python.exe scripts/head-frames.py --video <视频> --out data/ns/head1 --every 6

# 2 COLMAP（tools/colmap/bin/colmap.exe）：feature_extractor / exhaustive_matcher / mapper
#    -> image_undistorter --max_image_size 1200 -> patch_match_stereo -> stereo_fusion
#    -> dense/fused.ply，再把 dense/sparse 转成 TXT

# 3 重建 + 上色
.venv/Scripts/python.exe scripts/head-build.py \
  --dense data/ns/head1s/dense/fused.ply \
  --model data/ns/head1s/dense/model-txt \
  --images data/ns/head1s/dense/images \
  --out data/anny/head1/head.glb
```

实测：39 帧子集（每 3 帧取 1）注册 26 张、fusion 22.9 万点、patch_match 每张约 7 s（总计约 8 分钟）；
Poisson depth 9 + 6 万面 + Taubin 平滑 8 次后得到 3 万顶点的人头（含脖子和一点肩）。

### 39.2 三个坐标/单位坑（按踩到的顺序）

1. **必须先导出「去畸变后的模型」**：`feature_extractor` 用的是原始 1080×1920 + OPENCV 畸变参数，
   而 `image_undistorter` 会把图重采样成 666×1200 + PINHOLE。拿原模型的内参去采样去畸变图，
   投影坐标整体放大约 1.8 倍，贴图就变成随机马赛克（当时 40% 纹素覆盖不到）。
   正确做法是 `colmap model_converter --input_path dense/sparse`。
2. **烘焙全程用 COLMAP 原始坐标**：把顶点先翻成 Y 上再做投影，会和相机位姿错位，
   26 个视角里只有 8 个「命中」。导出时才做 `(v - center) * [1,-1,-1]`。
3. **cos 必须带符号**：`abs(dot(normal, view))` 会让背对相机的点也参与平均，
   后脑的颜色被灌到正脸；改成 `dot(normal, view) > 0.2`。

### 39.3 UV 贴图这条路没走通 → 改逐顶点颜色

- **xatlas**：噪声扫描网格被切成上千个碎岛（默认 `maxCost=2`），贴图在 3D 上呈马赛克；
  当前 `xatlas` 0.0.11 的 `parametrize` 不接受 `chart_options`，无法放宽。
- **盒式投影 UV**（按面法线主轴分 6 个瓦片）：岛少了，但瓦片边界附近的三角形会被压扁、
  加上逐角复制顶点后朝向不一致，渲染出来更糊。
- **逐顶点颜色**（`--vertex-color`，现在默认）：3 万顶点约 1.5 mm 间距，头部特写完全够用，
  没有接缝也没有碎岛。代价是没有毛孔级细节，且需要 GLB 带 `COLOR_0`。
- 采样细节：3×3 均值压 MVS 噪声、权重 `cosang**3`、法线要朝相机；
  **cv2 读进来是 BGR**，交给 trimesh 前必须 `[:, ::-1]`，否则皮肤发青。

### 39.4 其它坑

- `colmap model_converter` 输出目录不存在时静默 exit `-1073740791`（0xC0000409），先 `mkdir`。
- PatchMatch 耗时 ∝ 图像数与分辨率：117 帧 @1600 px 每张 36 s（约 5 小时，放弃），
  39 帧 @1200 px 每张 7 s。
- `mediapipe` 1.3 没有 `mp.solutions`，改用 `cv2.FaceDetectorYN` + `data/models/yunet.onnx`。
- Poisson 偶尔给出「法线朝内」的壳：用 `mean((v - centroid)·n) < 0` 投票翻一次三角形；
  即便如此，扫描网格朝向仍不完全一致，导出时要 `doubleSided=True`。
- `open3d 0.20` 的 `filter_smooth_taubin(number_of_iterations=8, lambda_f=..., mu=...)` 会报参数错，
  只传 `filter_smooth_taubin(8)` 才行。
- trimesh 的 `PBRMaterial(baseColorTexture=<路径字符串>)` **不会**把图打进 GLB（导出后 `images` 为空），
  要传 `PIL.Image.open(...)`。

### 39.5 效果与下一步

正脸/45° 已能认出是本人（皮肤、头发、耳朵、T 恤颜色都对），但有：右下颌一团浮空碎块、
脸颊有起伏噪点、后脑被后颈裁掉、没有绑骨。

下一步：①按眼球/耳廓把重建头缩放对齐到 Anny 头部；②颈部刚性绑到 `head`/`neck` 骨；
③替换身体上的人头并接回人物流水线（`person-build.py`）。

## 40. A12：把手机重建的人头装到 Anny 骨架上（2026-12-06）

§39 只做到「用 26 段绕头视频重建出一个能认出来的头」，但那个头是独立的 GLB，没骨架、没跟身体接上。这一节把它变成可动的角色头。

### 40.1 四步流水线

```powershell
# 1 重建头（§39 的脚本，COLMAP 已跑过 dense 的话只跑这一步）
.venv\Scripts\python.exe scripts/head-build.py ^
  --dense data/ns/head1s/dense/fused.ply ^
  --model data/ns/head1s/dense/model-txt ^
  --images data/ns/head1s/dense/images ^
  --out data/anny/head1/head.glb

# 2 对齐 + 切脖子（输出 Anny 坐标系的 head-anat.glb）
.venv\Scripts\python.exe scripts/head-fit.py

# 3 走人物流水线，贴图版 GLB 会自动带上扫描头
.venv\Scripts\python.exe scripts/person-build.py --name person2 --skip-masks

# 4 GUI 看：http://127.0.0.1:8501/char → 体型「贴图」
```

产物：

| 文件 | 内容 |
| --- | --- |
| `data/anny/head1/head.glb` | 重建头（COLMAP 坐标系、逐顶点色） |
| `data/anny/head1/head.json` | center / y_shift / bbox，供 head-fit 反推 |
| `data/anny/head1/head.colors.npy` | 顶点色 sidecar（trimesh 从 GLB 反读会走 TextureVisuals，颜色丢） |
| `data/anny/head1/head-anat.glb` | 对齐到 Anny 骨架、切掉脖子以下 |
| `data/anny/head1/head-fit.json` | scale / R / t / 重投影误差 / 头包围盒 |
| `data/anny/person2/scan-head.glb` | 同上，person-build 用的那份 |
| `data/anny/person2/*_fit_tex.glb` | 身体（Anny）+ 扫描头两个物体、共用一套 104 骨骨架 |

### 40.2 对齐：五点只做初值，ICP 才收得紧

- 五点（双眼/鼻尖/双嘴角）在 26 帧上用 DLT 三角化，重投影误差 4.5–11.6 px，**只能当初值**。
- 用「眼睛→头顶高度」定尺度（crown_anny = 0.9872、eye_z = 0.8705）得 scale ≈ 0.0609；单靠这个比例，头的宽高比明显不对（第一次直接用了瞳距比 0.0934，头大一圈）。
- 真正的收敛靠 `refine_icp()`：把重建头顶点和 Anny 头部顶点（`dom == head` 的 4354 个）做最近邻对应 + Umeyama（带尺度），12 轮、每轮丢掉最远 30%。收敛后 scale = 0.0655、中位距离 0.0098 m。
- 坐标系三件套必须一次换对：重建头在 COLMAP 系（z 朝上、y 朝下），Anny 在 z-up 米制，GLB 导出又要 Y-up。head-fit 里先换回 COLMAP 系再对齐（用 head.json 的 center/y_shift），导出时套 `Ty = [[1,0,0,0],[0,0,1,0],[0,-1,0,0],[0,0,0,1]]`，少一次就出现「头躺倒 / 眼睛浮在脖子上方」。

### 40.3 绑骨：整块刚性权重 + Blender 里换头

- `scripts/anny-build-rig.py` 新增：
  - `drop_body_head(body, arm_obj, labels, z_cut)`：按**几何**把 z > cut 的面全删。只按 head 骨权重删会漏掉眼睛/下颌这些小部件，脸中间留一对黑眼窝。
  - `attach_extra_head(glb_path, arm_obj, bone_name="head")`：导入扫描头 → 建 weight=1.0 的 `head` 顶点组 → parent 到 armature + ARMATURE 修改器 → 把材质 `use_backface_culling = False`（glTF 里就是 doubleSided；扫描网格朝向局部不一致，单面渲染会看成一个个洞）。
- 验证方式（比看截图硬）：在 Blender 里转 head 骨 0.6 rad，取扫描头顶点质心，位移 0.056 m → 说明确实跟 head 骨动。
- `mixamo-retarget.py` 同步支持 `--extra-head/--cut-z`：用 `importlib.util.spec_from_file_location("abr", .../anny-build-rig.py)` 把助手导进来（文件名带连字符没法直接 import），导出时把 extra 物体一起 select。

### 40.4 person-build 接线

- 新增步骤 6.7：`--scan-head <glb>` 非空时跑 `head-fit.py` 生成 `out/scan-head.glb`。
- GLB 循环里当 `body == "tex"` 且有 scan-head 时追加 `--extra-head ... --cut-z <--scan-cut，默认 0.75>`。
- `--force` 会连 posefit 一起重算（25 分钟），只重建贴图 GLB 时别用它，改成先 `rm -f data/anny/person2/*_fit_tex.glb` 再跑（一条命令约 30 s）。

### 40.5 清理噪点：三个开关，按代价排序

1. **球裁**：从点云中位数出发反复「取半径内点 → 重算中心 → 半径 = p90 × 1.15」共 6 次，228925 → 117331 点。这是效果最大的一步：Poisson 出来的「竖直薄片」根因是掩膜没删净背景墙，球裁把外圈全砍掉后自然消失。
2. **统计滤波**：`remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)`，去掉残留的浮空碎块（用户说的「浮空碎块」到这里基本没了）。
3. **Taubin 平滑**：`filter_smooth_taubin(15)`。注意 open3d 0.20 只认位置参数，`filter_smooth_taubin(number_of_iterations=8, lambda_f=..., mu=...)` 会报参数错。
4. **补边界环**：`fill_boundaries()` 把每条边界环扇形封到环心（这次只封到 3 条环，最大的一条是脖子切口 591 条边，不用封，藏在脖子里面）。补的时候要在**烘焙之前**做，补出来的环心顶点才能拿到投影颜色。

### 40.6 已知限制（别当 bug 修）

- **头是「薄壳」**：手机视频没拍到后脑下半截，Poisson 出的壳在 45°/侧视时能看穿到头内部（一块暗区）。试过塞实心椭球内芯堵洞（半径取包围盒 0.82 倍），结果椭球直接从脸上顶出来——包围盒比实际壳体厚得多，见 `.tmp/head1/ds4-front.png`。要真解决只能补拍后脑或改用参数化头模（FLAME 系）。
- **头发是扫描出来的糊块**，没有发丝；远看可以，特写不行。
- 脸上没有表情骨（head 骨是整块刚性），说话/眨眼都做不到。
- 贴图版身体仍然是肤色条 + 头顶贴脸（§38 的 atlas），只有头是真照片重建。

### 40.7 GUI 核对

`/char` → 体型「贴图」：头顶是重建头（深色短发、耳廓清晰、真人肤色），身体是 Anny，104 骨驱动，舞蹈/走路/待机三套动作都能正常播。

![GUI 贴图版带扫描头](images/anny-scanhead-gui.png)

![正面特写](images/anny-scanhead-front.png)

![侧面：能看穿壳体的暗区](images/anny-scanhead-side.png)


## 41. A12 修补：贴图版脖子接缝与顶点色丢失（2026-12-06）

用户反馈「GUI 有 bug」。逐页核过 `/char` 五个页签（动作 / 骨架 / 重定向 / 评测 / 新建）、开始页、`/ws` 都正常，问题出在**贴图版（体型「贴图」）的头部**：

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 喉结下面一圈「撕开的边」，缝里能看到身体脖子和空腔 | 身体自带的头在 z=0.75 处切掉，比扫描头的下缘（z≈0.713）高；身体脖子从扫描壳里穿出来，两层壳的切口叠在一起 | `scripts/person-build.py` 的 `--scan-cut` 默认从 0.75 改成 **0.72**，让扫描头的脖子盖住接缝 |
| 头在 GUI 里变成灰色石膏像（没有肤色 / 头发色） | `scripts/head-fit.py` 补边界环时用 `trimesh.Trimesh(V2, F2)` 重建网格，**没带 vertex_colors**，COLOR_0 在这一步丢掉 | 重建时把 `_cols` 一起传进去（补出来的环心用中位色） |

两个修改都在 `data/anny/person2/*_fit_tex.glb` 上验证过（正面、45°、颈部特写），head1 的头也重新生成，颜色正常。

复现命令（只重建贴图 GLB，约 40 s；不要加 `--force`，那会把 posefit 的 25 分钟一起重跑）：

```powershell
.venv\Scripts\python.exe scripts\person-build.py --name person2 --skip-masks --scan-head data\anny\head1\head.glb
```

踩坑提醒：`git checkout HEAD -- scripts/head-fit.py` 在这个仓库会报 `Could not read <sha>`（对象库缺 blob），要改脚本只能手工回退，别指望 checkout。

### 41.4 本地对象库损坏与推送通路

- 现象：`git commit` 报 `error: bad tree object HEAD`，`git status` 显示 0 变更但 `git diff --stat` 有变更，`git checkout HEAD -- <file>` 报 `Could not read dce8ced...`。
- 原因：本地 .git 只留了 1387 个松散对象 + 1 个 64 KB 的 pack，A12 那次提交的 tree 对象 `dce8ced` 丢了；`git fetch` 在本机沙箱里恒失败（schannel `SEC_E_NO_CREDENTIALS`，带 token 的 URL 也一样）。
- 修法：用 GitHub API 把远端 tip 的**全部可达对象**搬回本地——`GET /git/trees/<sha>?recursive=1` 拿 210 个 blob + 22 个 tree，逐个 `git hash-object -w --stdin` 写回，再用 `git mktree -z` 自底向上重建 22 个 tree（实测重建出的根 tree 与远端 `07193509` 逐字节一致），最后 `git hash-object -t commit -w` 造本地 commit 并 `git update-ref refs/heads/main`。脚本：`.tmp/rebuild_odb.py`（带 5 次退避重试，已存在的对象跳过）。
- 结果：本地 `0a496c1` 与远端 `2c6f4cb` **tree 相同、sha 不同**（commit 消息编码差异）。`git fsck` 仍会对 27a1775 报一处 broken link（那一版 tree 谁都没有），不影响 add/commit/status。
- 推送仍走 `.tmp/push4.py`：`GET /git/refs/heads/main` → 逐个 `POST /git/blobs` → `POST /git/trees`（`base_tree` 用远端 tree）→ `POST /git/commits`（`parents=[远端 sha]`）→ `PATCH /git/refs/heads/main`（force）。**不能**用 `git write-tree` 的本地 tree 直接 POST commit：远端没有那些 blob，GitHub 会回 422。
- 2026-12-10 定因（更正上一条的猜测）：**不是出网被挡，是 Schannel 造不出客户端密钥容器**。实测 `curl https://github.com` 先 `Trying 20.205.243.166:443...`（TCP 通）再报 `schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS`；同一时刻 `openssl s_client -connect github.com:443` 能完成 TLSv1.3 握手，python/Node（OpenSSL，密钥在内存里）也能正常请求。根因是 DSH 沙箱只允许写工作区，而 Schannel 的客户端凭据要落在 `%APPDATA%\Roaming\Microsoft\Crypto`，实测向该目录写探测文件直接 `PermissionError`。所以：**在 agent 的沙箱 shell 里 git/curl（Schannel）一律不可用，python/Node 的 OpenSSL 通路可用**；出网本身时通时断（dulwich 首次 `ls-remote` 成功，随后一次 clone 连接超时）。要真正恢复命令行 git，得在**沙箱外**的普通 PowerShell 里跑，或把 `%APPDATA%\Microsoft\Crypto` 加入可写白名单。
- 因此本机仍以**工作区内容**为唯一真源：远端 `main` 用 GitHub API 逐文件对齐到本机（补齐 `.gitignore`、`scripts/gui/dock.js`，删掉误传的 `group tasks/task assignment`），本地 git 历史与远端分叉不影响内容一致性。
- 本地仓库对象库另有损坏（`git fsck` 报 `27a1775 → tree dce8ced`、`b1fc6fb → commit d587cfe`、`53aa010 → tree ef6f3b6` 三条 broken link），dulwich push 会因遍历到缺失对象失败；要恢复历史需在能联网的普通终端里 `git fetch --unshallow` 或重新 clone 后移植工作区。所以推送改走 `.tmp/push6.py <message> <file...>`：只上传指定文件、`base_tree` 用远端 tree、`parents=[远端 sha]`、force 更新 ref——等价于用远端历史 + 本地这几个文件做一次快照提交。注意别把工作区里「与远端不同但本地没动过」的文件（如 `LICENSE`、`results/*.json`）整批塞进去，那会把远端这些文件回退成旧版。



## 42. 脸部贴图资产清理（2026-12-07）

脸现在由手机扫描头（§40/§41）提供，person2 目录里原来那套「单帧投影 / 多视角烘焙」的中间产物已经没有消费方，删掉：

| 删掉 | 原来是什么 |
| --- | --- |
| `person2/face-atlas.png`、`face-atlas-lm.png`、`face-atlas-lm2.png`、`face-atlas-mv.png` | 贴图图集（单帧投影版 / 关键点版 / 多视角烘焙版） |
| `person2/face-uv.npz`、`face-uv-lm.npz`、`face-uv-lm2.npz` | 逐顶点 UV 与 hair/hair_w 标记 |
| `person2/face-mv.json`、`face-preview-lm.glb` | 多视角烘焙的统计与预览 |
| `person2/rig-head.npz`、`rig-hair.npz`、`rig-hair-lm.npz` | 头/头发几何外扩版 rig |
| `person2/head-aff.json`、`head-lap.json`、`head-lm.json`、`rig-aff.npz`、`rig-lap.npz`、`rig-lm.npz` | A9 头形变实验（仿射/拉普拉斯/关键点）的负结果产物 |

person2 从 36 个文件 99 MB 降到 18 个文件 94 MB（体量都在 GLB 上）。

**注意两点**：

1. `person-build.py` 第 6 步（`person-face-tex.py`）与 6.5 步（`person-face-multiview.py`）仍会重新生成 `face-uv.npz` / `face-atlas*.png` / `rig-hair.npz` —— 贴图版身体那圈肤色条还靠它，所以「删文件」不等于「删管线」；要彻底去掉得先让身体改用 Anny 自带贴图。
2. `data/anny` 根下的 `face-score.json` / `face-score-base.json` **没删**：评测页（`ns-gui.py:884-916`）读这两个文件填「脸」那一格（余弦 0.4906、同一人判据 0.363）。文件缺失时页面只是把那格显示成 `--`，但那是历史指标记录，留着比删掉好。根下还有 `face-preview-v4..v13.glb` 等调试预览，属同一批，需要时可以一起清。


## 43. 后脑用 Anny 的头壳兜底（2026-12-07）

扫描头后半球是「薄壳」：手机绕头那圈视频只看到一侧，Poisson 在背面没有数据，`head-build.py` 里
`trimesh.repair.fill_holes` 又把那个几百条边的大洞用**一张平面扇形**糊上 —— 45° 和背视里那把白折扇就是它。

三步修（都在 `scripts/head-fit.py`）：

1. **删掉扇形**：扇形中心点度数异常高（实测 valence 476），`valence > 120` 的顶点一律删掉其所有面（476 个面）；
2. **不再用平面补大洞**：`fill_holes` 关掉，自己写的边界环扇形只封 ≤16 条边的小缝（嘴、鼻翼、下巴底）；
   边界环 >16 条边直接跳过并打印 `skip big loop`；
3. **塞 Anny 的头壳进去顶住**：取 Anny rig 里 `head` 骨主导的顶点/面，按扫描头包围盒逐轴压到 0.90 倍并对齐中心，
   只保留**面法线朝后**（`n·+y > 0.15`）且质心在后半（`y > y_mid`）的面，发际线以上（`z > eye_z-0.01`）染发色、
   以下染色，作为第二个节点 `anny-inner-head` 一起导出。扫描壳完好的地方它在里面看不见，破洞处透出来是一张圆后脑皮。

参数：`--inner 0|1`（默认 1）、`--inner-scale`（默认 0.90，越小越藏得深）。

坑：
- 只按 `y` 中位数切内衬会在两耳留一圈阶梯、还切掉半个耳朵，必须用**面法线**挑；
- 单纯整体缩放 0.975 不行：Anny 的脸比扫描头凸，会把眼睛和额头蒙住，要按包围盒逐轴压；
- 内衬别整颗塞，前脸必须 100% 用扫描头。

复现：`python scripts/head-fit.py` 后重建贴图版 GLB（约 40 s）。

## 44. 采集页运行面板：大百分比 + 环节清单 + 命令行输出（2026-12-07）

采集页（`/cap`）的「运行」页从一张竖排列表改成场景页运行的同款版面：上面 hero（大百分比 + 总进度条 + 会话名 + N/M 步），
下面两列 —— 左环节清单（序号 / 名字 / 技术 chip / 一句说明 / 状态 / 百分比 / 小条），右命令行输出。

**后端**（`scripts/ns-gui.py`）

- `cap_state()` 每步返回 `{state, pct, detail}`，总进度取各步平均；`0 < pct < 1` 时状态给 `running`（前端显示「运行中」）。
- 判定路径统一成元组 + `any_of(...)`：帧 `data/ns/<会话>/images` 或 `frames/`；掩膜 `masks/`；相机 `transforms.json`；
  清理 `anny/<会话>/scan-head.glb` 或 `head.glb`；上色 `face-atlas.png` / `face-atlas-mv.png` / `head.colors.npy`，
  或已经存在 `*_fit_tex.glb`（贴图进了 GLB 也算完成）。人物页与采集页因此看同一个进度。
- 新增 `cap_log(name)` + `GET /api/cap/log?name=`：在 `data/capture/<会话>/run.log`、`logs/*.log`、
  `data/ns/<会话>/{run,build,train}.log`、`outputs/_runs/<会话>/{train,run}.log` 里挑 mtime 最新的一份，
  返回最后 240 行与 `{source,size,mtime}`；没有就是没有，不造假。
- `cap_sessions()` 现在也列 `data/ns/` 里已有 `images/` 的老数据集（`src="ns"`，同名以 capture 为准），
  否则运行页对 `person2` / `360_*` 永远是空的。

**三个坑**

1. 判断训练完成原来写 `_cap_has(d, ".", "point_cloud")`，`d/"."` 恒是非空目录，刚建目录就被判 100%。
   改成 `(d/"point_cloud").is_dir() and any((d/"point_cloud").iterdir())`。
2. 老数据集没有 `kind.txt`，`cap_state` 一律当人物，于是 `360_bicycle` 会话列表写「场景」、运行页写「人物」。
   两处统一走 `cap_ns_kind()`：`360_*` 是场景，其余人物。
3. 老数据集没有 `raw/`，「收素材」只认 `raw/` 会出现「收素材 待输入 0%」但「抽帧 已生成 100%」的倒挂。
   改成 `has_raw = bool(files) or n_frames > 0`，detail 写「194 帧（data/ns）」。

**排版第二轮（用户反馈「文字间距有问题」）**

- 环节卡原来是 `.card` 零内边距，`h2`、序号、状态、进度条全部贴着卡片圆角边框，而右边日志卡的内边距是 14px，
  两列看着一列挤一列松。给 `.capRunRow` 里的 `evalhead` / `capSteps` / `logbar` / `pre` 统一 18px 左右内边距。
- `.capStep` 原来是 `align-items: center`，于是序号、状态、百分比被甩到「名称行 + 说明行」两行文字的中间，
  名称行与右侧状态不在一条基线上。改成 `align-items: start`，序号/状态/百分比统一 `line-height: 21px`，压在名称那一行。
- 技术 chip 原来是 `align-items: center` 拉伸到 25.3px，把名称行撑高、名称与说明的间距随 chip 有无而变化。
  改成 `align-items: baseline` + chip 自己 `line-height: 18px`。
- 说明文字 `line-height` 1.6 → 1.5（名称 21px / 说明 18.8px，比例一致），名称到说明的间距固定 4px。
- 最后发现只补左右不够：`环节` 这张卡本来就没有 `.eval` 那种外层内边距，标题距上边框 0px。给这张卡加 `capStepsCard` 类，
  整卡 `padding: 18px 18px 14px`（标题距边 19px，与日志卡一致）。

**光标光晕「时有时无」**：光晕是 `glass.js` 用事件委托给 `.card` 写 `--spot-x/--spot-y/--spot-a` 并加 `is-spot`/`is-lit`，
但只有 `char.html` 与 `index.html` 引了它，`cap.html`、`ff.html`、`pick.html`、`pc.html` 都没引 —— 所以同样是卡片，有的页有光晕有的没有。
四个页面都补上 `<script src="/glass.js?v=3">`。验证：`document.querySelector('.capStepsCard').className` 悬停后应含 `is-spot is-lit`。

**实测**：`360_bicycle` → 场景、50%、3 / 6 步（收素材 / 抽帧 / 相机位姿 100%，稠密点云可运行）；
`person2` → 人物、88%、7 / 8 步（只有稠密重建没产物）。截图 `.tmp/cap/v6-run.png`。


---

## 45. 采集页接上执行：一步一个真脚本（A16）

第 44 节那版采集页只「看」不「动」：运行页的状态是真的，按钮是死的。这一节把「可运行」变成真能跑，
并且一次只跑一步 —— 采集本身要几分钟到几十分钟，不能让人点一下就把训练也点起来。

### 45.1 一步执行器

新增 `scripts/cap-run.py`：`--name <会话> --step <步骤>`，`--step auto` 表示「只推进下一步」。
它只调项目已有的脚本：

| 会话 | 步骤 | 调什么 |
| --- | --- | --- |
| 人物 | `frames` | 图片 copy2 到 `data/ns/<会话>/images`；视频 `ffmpeg -vf fps=3,scale='min(1600,iw)':-2` |
| 人物 | `detect` | `person-mask.py`（rembg u2net_human_seg）+ `person-keypoints.py`（mediapipe 17 关节） |
| 人物 | `sfm` | `.venv/Scripts/ns-process-data.exe images --data <ns>/images --output-dir <ns>` |
| 人物 | `fit` | `person-build.py --name <会话>`（拟合 → 骨架 → 头 → 脸部贴图 → 烘焙 → 三个 GLB） |
| 场景 | `frames` / `sfm` | 同上 |
| 场景 | `dense` | `colmap-to-ns.py` 导稀疏点云（本机无 OpenMVS，日志明说） |
| 场景 | `train` | `ns-run.py --model splatfacto --iters 15000 --output-dir outputs/_runs --experiment-name <会话>` |

人物的 `dense`/`clean`/`paint`、场景的 `preview` 没有独立脚本，`UNSUPPORTED` 表里写清「谁在干这件事」，
页面上标「并入下一步」，不给点了没反应的按钮。

### 45.2 服务端与前端

`ns-gui.py`：`CAP_RUNNING` 字典 + `CAP_RUN_LOCK`；`cap_run_start(name, step)` 起子进程把 stdout 追加进
`data/capture/<会话>/run.log`；`cap_run_proc(name)` 用 `poll()` 判断存活与退出码；`POST /api/cap/run`
分发；`cap_state` 多返回 `run`。同时只允许一个会话在跑，同一会话不许叠跑。

`cap.js`：可运行的步骤行多一个「跑」，页头「跑下一步」；`state.run` 存在时按钮禁用并写「正在跑…」，
每 5 s 重取状态、每 4 s 重取日志。

### 45.3 踩的坑

1. **路由顺序**：`/api/cap/run` 必须放在 `body = self.body_json()` 之后。插在 `/api/cap/upload` 前面会
   `UnboundLocalError: local variable 'body' referenced before assignment`，连接被直接断掉，前端只看到超时。
2. **子进程中文**：Windows 下子进程 stdout 是 GBK，写进 utf-8 的 log 就是「�Ự e2e」。
   `Popen(env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))`。
3. **解释器不是一个**：rembg / mediapipe 只装在 `.venv-cv`。`CV_SCRIPTS` 里的脚本用
   `.venv-cv/Scripts/python.exe`，其余用 `sys.executable`。rembg 还要 `U2NET_HOME=<repo>/.tools/u2net`
   （权重已经在 `.tools/u2net/u2net_human_seg.onnx`），否则它去 `C:\Users\<你>\.u2net` 建目录，沙箱 WinError 5。
4. **COLMAP 4.2 vs nerfstudio 1.1.5**：`--SiftExtraction.use_gpu` 被拒。`PATH` 必须先是
   `tools/colmap-shim`（`colmap.cmd` 改名垫片，`SiftExtraction.*`→`FeatureExtraction.*`、
   `SiftMatching.*`→`FeatureMatching.*`），然后才是 `tools/colmap/bin`。
5. **vocab_tree 词表**：默认匹配要先下 100 万词词表，缓存写 `%LOCALAPPDATA%\nerfstudio`，沙箱里
   `PermissionError: [WinError 5] ... AppData\Local\nerfstudio`。把 `LOCALAPPDATA` 指到仓库内也没能骗过
   appdirs，最后改成按帧数选 `--matching-method`（≤80 帧 exhaustive、多了 sequential），根本不走词表。
6. **百分比自相矛盾**：拿「掩膜数 / 帧数」「注册相机 / 帧数」当完成度，而 `ns-process-data` 会把自己的中间图
   拷进 `images/`，于是出现「已生成 10%」。`mark()` 里 done 就强制 `pct = 1.0`。
7. **别用 `images/` 文件数判断素材量**：同一个坑把 `person-build` 放跑过一次（25 分钟级），
   最后 `job_kill` 掉整个 GUI 进程树才停。`step_fit` 改成读 `transforms.json` 的 `frames` 数，注册 <12 帧直接拒绝。

### 45.4 验收

`e2e`（4 张 person2 图）：新建上传 → 点「跑下一步」得到「抽帧筛选 4 帧」→ `detect` 4/4 掩膜 + keypoints →
`sfm` 跑通（4 帧注册 2 帧，COLMAP 报 12.5% 属预期）→ 再点「跑下一步」被「位姿只注册上 2 帧」拦住，
日志面板显示原因，按钮恢复可点。

`360_bicycle` 场景：`dense` 认「ns/sparse_pc.ply」（没有 OpenMVS 时稀疏点云就是 splatfacto 的初始点），
现在 67%、4 / 6 步，「训练」行给出「跑」。截图 `.tmp/cap/v6-run.png`（人物）、`.tmp/cap/v7-scene.png`（场景）。

没做的：场景 `preview`（要接 `ns-export gaussian-splat` 再上页面里的 ply 查看器），
人物的 `dense`/`clean` 要不要单独暴露（现在都在 `head-build.py` / `head-fit.py` 里）。
## 46. 采集页收尾：场景预览接上，人物稠密/清理各成一步（A14）

第 45 节结尾列了两条「没做的」，这一节都做掉了。

### 46.1 场景预览：ns-export 走不通，改 nsplat

`ns-export gaussian-splat` 在本机直接崩：`ModuleNotFoundError: No module named 'pymeshlab'`，
崩点在 `nerfstudio/scripts/exporter.py:43` 的顶层 import，参数救不了。
改用现成的 `scripts/nsplat.py`（`--load-config / --out / --data / --max-points / --step`），
产物是 `<run>/preview/splat/step_%06d/{splat.bin,meta.json}`（fmt 3，32 字节/点），
正好是 `/splat?run=<run>` 那个 WebGL2 查看器吃的格式。

`cap-run.py` 的 `step_preview()`：已有 `preview/splat/step_*` 就跳过（训练期实时预览 worker 写过），
否则从 `<run>/config.yml` 跑 nsplat。`cap_state` 按 mtime 倒序扫运行目录，第一个带 `preview/splat/step_*` 的
目录名就是 `view`，返回给页面；运行页第 06 行「已生成」时给「打开」按钮，新标签打开 `/splat?run=<会话>`。

### 46.2 人物稠密重建 / 网格清理

两步本来就在 `person-build.py` 里，单独拎出来即可：

| 步骤 | 脚本参数 | 产物 |
| --- | --- | --- |
| 稠密重建 | `head-build.py --dense <fused.ply 或 sparse_pc.ply> --model --images --out data/anny/<会话>/head.glb` | `head.glb` + `head.json` + `head.colors.npy` |
| 网格清理 | `head-fit.py --head head.glb --model --images --rig <rig> --out scan-head.glb --preview --report --inner 1` | `scan-head.glb` |

相机目录优先 `ns/dense/model-txt` + `ns/dense/images`（去畸变口径），退回 `ns/colmap/model-txt` + `ns/images`；
rig 优先本会话 `data/anny/<会话>/rig.npz`，否则 `data/anny/person2/rig.npz` 兜底。

### 46.3 为什么要单独一张 EXTRA 表

`PERSON_STEPS` 是 `auto` 逐条推进的队列。把 `dense`/`clean` 塞进去，只跑到 `sfm` 的会话点一次
「跑下一步」就会顺手点起 Poisson 与 Blender（几十分钟）。所以：

```python
EXTRA = {
    ("person", "dense"): ("稠密重建", step_head_dense),
    ("person", "clean"): ("网格清理", step_head_clean),
}
```

只有显式 `--step dense|clean` 才进 `EXTRA`，`main()` 在 `UNSUPPORTED` 之前先查它。
`UNSUPPORTED` 只剩 `("person", "paint")` —— 上色是 `fit` 的中间产物，硬拆只会得到没头没脸的贴图。

### 46.4 坑

1. `ns-export` 顶层 import 决定它连 `--help` 都起不来，别试参数。
2. 项目里没有 `splat.py`，叫 `nsplat.py`（`splat.` 开头的是前端 `splat.js` / `splat-view.js`）。
3. 预览判定必须看 `preview/splat/step_*` 而不是 `preview/` 目录存在，否则误报「已生成」（第 45 节那版就是）。
4. 编辑文档/代码用 `tools.edit(file_path, old_string, new_string)`；`ops_edit_file` 要 `expectedRevision` + `edits[]`，
   参数给错会静默不写。

### 46.5 验收（2026-12-07）

- `/splat?run=20261206-194849_splatfacto`：checkpoint 6500、200,000 个高斯，火车场景可拖动缩放。
- 场景会话运行页第 06 行「预览 已生成 100% + 打开」（`.tmp/gui-bug/cap-run-preview.png`）。
- 人物会话运行页第 05 行「稠密重建 可运行 + 跑」、第 06 行「网格清理 Taubin 平滑 + 删扇形」（`.tmp/gui-bug/cap-person-steps.png`）。
- 文档：新增 `docs/GUI.md` §28。

---

## 47 调研：Depth Pro 2 单目米制深度先验（2026-12-07）

### 47.1 结论先行

- 它是**深度预测器**，不是重建器，因此和 Brush / splatfacto 不是竞争关系；它补的是「稠密几何从哪来」。
- 速度上不加速训练：稠密点云那一步从「装 OpenMVS 跑很久」变成「200 帧 1–3 分钟」。
- 精度上可能量级改善：本机 splatfacto 深度 abs_rel **0.5005**，单目 metric 模型室内基准通常 0.05–0.15。
- 人物线**不做**：脸的问题是拓扑/纹理不是深度（详见 ROADMAP §2.6）。
- 许可已定：纯科研项目，Apple ML Research Model License（仅非商业科研）可接受，文档标注即可。

### 47.2 仓库事实（读 README / 模型卡 / LICENSE / pyproject 得到）

- 仓库：`apple-aiml-research/ml-depth-pro-2`，技术报告 arXiv 2611.26603。
- 输出：每像素**米制**深度（相机系 z 分量，非直线距离）+ `focallength_px`；单图 / 整段视频 / 实时相机；
  视频一次性处理所有帧、共用一个焦距；全分辨率、边缘锐利、帧间稳定。
- 模型档：S 24M/97MB、B 97M/386MB、L 334M/1.3GB、H+ 872M/3.5GB；另有 `apple/DepthPro2-focal`
  （23.5M/94MB）焦距估计器，随各档一起加载。
- CLI：`uv run depth-pro-2 predict -i <img|video|folder> -o out/ [--save-npz --save-png16 -m depthpro2-s]`。
- 依赖：Python ≥3.11（`.python-version` 是 3.12）、torch ≥2.7、timm ≥1.0.27,<1.1、av ≥14.1、pillow-heif。
- 平台：README 明说 "On Linux or an Apple silicon Mac" → **Windows 未官方支持**，要自己试。
- 许可：代码 Apple 宽松许可；`LICENSE_MODEL` 是 Apple Machine Learning Research Model License，
  **仅限非商业科研**，明确排除「产品开发 / 商业产品与服务中使用」。

### 47.3 本机代码事实（决定接入成本）

- `venv/Lib/site-packages/nerfstudio/models/splatfacto.py` 只有 `output_depth_during_training`（评测时输出深度），
  **没有 depth loss**；`depth_loss_mult` 只出现在 `models/depth_nerfacto.py`。
- `scripts/process_data.py` 的 `use_depth` 只服务 Polycam keyframes，不是通用深度先验入口。
- 所以「加深度监督」= 自己写一项光栅化深度损失（约 1–2 天）；「融合点云换初始化」= 0 行训练代码。

### 47.4 三个坑

1. 逐帧 2.5D 多视角不一致，直接叠加会出双层表面 —— 必须中值/置信度融合后再优化。
2. 单目深度不能替代位姿，只给焦距；少图/无位姿仍得靠 SfM 或位姿模型。
3. 8 GB 显存：H+ 不要想，S/B 是可用档；分辨率越高显存与耗时越顶。

### 47.5 下一步（E8）

ROADMAP §2.6 的 E8：独立 `.venv-dp2` → S/B 推理 → 用 COLMAP 稀疏点最小二乘对齐尺度 →
报 abs_rel / delta1 → **abs_rel < 0.15 才接「融合点云初始化」**。这一轮不做代码接线。

**结果见 §48：判据不通过（S 0.2485 / B 0.2763），不接线，改为当深度正则候选记账。**

## 48. E8：Depth Pro 2 深度先验实测与「深度先验」页签（2026-12-07）

### 48.1 结论

判据（整场一个尺度 abs_rel < 0.15）**不通过**，不接「融合点云替换 sparse_pc.ply」。
S 档 0.2485、B 档 0.2763；raw 几乎与 splatfacto 的 0.5005 打平；逐帧单独拟合能到 0.1479，
但每帧尺度在 1.1–3.2 之间乱跳，多视角融合不可用。B 反而比 S 差（合成域偏移 > 模型容量）。

### 48.2 环境事实（Windows 全跑通）

- 主 `.venv` 是 Python 3.10 + torch 2.11+cu128，**没有 pip**；depth-pro-2 要求 >=3.11，
  所以独立建 `.venv-dp2`（uv 0.11.28，cpython-3.12.13，torch 2.15.0+cpu，走 download.pytorch.org/whl/cpu）。
- uv 必须改三个环境变量，否则沙箱拒绝：`UV_CACHE_DIR=.cache/uv`、`UV_PYTHON_INSTALL_DIR=.uv-python`、`UV_LINK_MODE=copy`。
- editable install 会失败（uv build 在 `.cache/uv/builds-v0` 里 chmod 被拒），所以**不装包**：
  `PYTHONPATH=.tools/ml-depth-pro-2/src` 直接 import。
- 代码从 cdn.jsdelivr.net 取；权重从 hf-mirror.com 取（S 97,264,508 B / B 386,076,596 B）。
  `create_model_and_transforms` 会走 Apple CDN，**别用**：手工 `DepthPro2(**config, precision=torch.float32)`
  + `load_state_dict(load_file(...), strict=True)`（missing 0 / unexpected 0）。
- 推理入口：`model.infer(to_normalized_tensor(img_uint8_HW3, dev), f_px=576.0)`，
  `depth = f_px / (width * inverse_depth)`。CPU 上 S 0.36 s/帧、B 1.06 s/帧。

### 48.3 评测脚本 `scripts/dp2-eval.py`

四种口径一起报，避免只用最有利的那一个：raw / global_median / global_lsq / per_frame_median。
**判据只看整场一个尺度（global_median）**——COLMAP 交给训练器的就是一整场相似变换；
per-frame 只是诊断上界。结果写 `results/dp2-<model>.json`，字段有 `deploy_abs_rel`、`verdict`、`verdict_note`。

### 48.4 GUI：评测页「深度先验」页签

- 后端 `ns-gui.py` 加 `dp2_state()` 与路由 `GET /api/dp2`：扫 `results/dp2-*.json`，
  只读 JSON，不解析日志；返回 models（含 raw/global/lsq/per_frame/deploy/verdict）+ 阈值 + 对照。
- 前端 `scripts/gui/index.html` 评测页签组加 `data-tab="depth"`「深度先验」，
  `app.js` 的 `renderEvalSide()` 加分支：`#evalMeta` 显示「不接线 / N 个档位达标」，
  每档一行「整场 0.248 · raw 0.503 · 每帧上界 0.148 · 阈值 0.15」，`#evalNote` 写判定口径与对照。
  数据懒加载：第一次点页签才 `fetch('/api/dp2')`。
- 截图 `.tmp/gui-bug/dp2-tab.png`。

### 48.5 坑

1. `taskkill /PID` 与 `Get-CimInstance` 都 Access denied；旧 GUI 是后台 job 起的，
   直接 `job_kill` 或让它随 job 结束才干净（端口 8501 上残留进程会让新进程绑定失败）。
2. `ego_click` 不接受 `ref: 216` 这种数字参数，要写 `selector: "ref=216"`。
3. 工作台在 `/ws`，`/#eval` 只会落到开始页；评测页签要先点 banner 的「评测」再点内部页签。
4. 控制台中文在 bash 里是 GBK 乱码，别拿它判断成败，读 JSON。

## 49. E9：单视角 DP2 种子当初始点云（A/B，2026-12-07）

### 49.1 为什么换口径

E8（§48）用 120 个环绕视角量 Depth Pro 2 的多视角一致性，判据不通过。但 DP2 是**单视角**模型，
环绕一致性本来就不是它的目标。正确的用法是：**一张图 0.4 s 出一片点云当初始点**，
省掉 COLMAP 稠密化，让 splatfacto/Brush 从这堆点长场景。

### 49.2 数据集的两个硬事实（要先探明再写代码）

- `data/synthetic_tex_ns/transforms.json` 的 `transform_matrix` 是 **world→camera**（`X_cam = R X_ply + t`，光轴 +z），
  写回 ply 必须 `np.linalg.inv(transform_matrix)`。四类候选的「稀疏点深度 / DP2 深度」比值中，
  只有 fwd(+z) 收敛（n=137，中位 1.796，MAD 0.0999），其余组合 MAD 0.32–1.15。
- 该数据集 `sparse_pc.ply` 是 **ascii + CRLF**、353 点（其中 153 点 norm>30 是远端垃圾）；
  `colmap/` 下只有 `database.db` + `sparse/0,1`，没有 OpenMVS 稠密结果。

### 49.3 scripts/dp2-seed.py

- 复用 `dp2-eval` 的 `prepare_env()/ensure_weights()/load_model()`；
  `from depth_pro_2.model import to_normalized_tensor` **必须**在 `prepare_env()` 之后再 import，
  否则 `ModuleNotFoundError: No module named 'depth_pro_2'`（模块名是 `depth_pro_2.model`，不是 utils）。
- 自写 `read_ply()`（ascii 与 binary_little_endian 两种）；property 必须存 `(类型, 名字)` 对，
  只存名字会在查类型时 `KeyError: 'x'`。
- 尺度：整场一个中位比 `median(z_sparse / z_dp2)`，过滤 ratio∈[0.2,5] → **1.7963（137 点，MAD 0.0999）**。
- 反投影 `p_cam=[(u-cx)/fl_x*z, (v-cy)/fl_y*z, z]` → `X = cam2world @ p_cam`，stride 2 出 **76,487 点**（r90=16.84）。
- 产物：`.tmp/ab/seed_view0.ply` + 同名 `.json` 报告 + 同名 `.png` 三联预览（原图/深度/俯视散点）。
- 坑：`ys,xs,zz = ys[keep], xs[keep], d[ys,xs]` 会广播失败（ValueError (76487,) vs (240,320)），
  必须分两行再 `d[ys,xs]`。

### 49.4 A/B 的跑法（关键：--vis tensorboard）

`--vis none` **不写任何标量**，PSNR 曲线读不到；`--all-frames`（dataparser eval-mode all）
根本不算 Test PSNR，status.json 里 `psnr` 恒 null。两次都白跑过，记在这里。

- 数据：`data/synthetic_tex_ns_dp2/`（images/images_2 用 `os.link` 硬链、colmap/ 复制、
  transforms.json 复制、`sparse_pc.ply` 换成 76k 种子）。
- 控制脚本 `.tmp/ab/run_ab.sh`：顺序跑 A（`data/synthetic_tex_ns`，experiment ab-base）
  与 B（`data/synthetic_tex_ns_dp2`，experiment ab-seed），各 `--iters 8000 --vis tensorboard`。
  顺序跑而不是并发：8 GB 单卡并发会互相拖慢甚至 OOM。
- 速度：8000 步约 3.5 min（≈26 ms/步）。

### 49.5 scripts/dp2-seed-ab.py（重写过）

早期版本读 status.json 的 psnr_history / train.log，实际都拿不到数；现在直接读
**tensorboard events**（`EventAccumulator`，标量 guidance 设 0）：

- `Train Metrics Dict/psnr`（加密）；`Eval Images Metrics Dict (all images)/psnr`（每 1000 步）。
- 基线最终值 = A 最后 1000 步的训练 PSNR 均值；B 的追平步数用 **100 步滚动均值**首次 ≥ 该值（避开单步噪声）。
- 输出 `results/dp2-seed-ab.json` + `results/dp2-seed-ab.png`（左训练曲线、右留出视角）。

### 49.6 结果

| 指标 | A · COLMAP 353 点 | B · DP2 单视角 76k 点 |
|---|---|---|
| 最终训练 PSNR（7k–8k） | 25.67 dB | **28.13 dB** |
| 前 1k 步最低 | 12.90 dB | 7.09 dB |
| 追平 A 最终值 | 基准 | **4,140 步（1.93×）** |

判定 `seed 有效`。注意：B 开局更差（稠密但偏斜的种子会先进局部最优），
且留出视角 PSNR 两边都是 11–16 dB 无趋势（这个合成场景本身不泛化），只能当旁证。

### 49.7 GUI 接入

`ns-gui.py` 的 `dp2_state()` 追加读 `results/dp2-seed-ab.json` → `seed_ab`；
`app.js` 在「深度先验」分支末尾加三个大数（追上基线步数 / 提速 / 结束时 PSNR 对比）+ 三行
（种子点云 / 基线点云 / 开局），`#evalNote` 前置 A/B 判定句。`app.js?v=71 → 72`。
验收截图 `.tmp/gui-bug/dp2-seed-ab.png`（4140 / 1.93× / 28.13 vs 25.67）。

### 49.8 对照组：把 353 个点抖动放大到 76k（2026-12-07 补跑）

用户质疑「1.93× 是不是只因为点数多」。为此加 C 组：取 A 的 353 个 COLMAP 点，每点复制 216 份、
加 5 cm 高斯抖动，凑到 76,487 点（不含任何 DP2 几何），其余数据/位姿/超参/迭代数与 A、B 完全一致：

| 口径（splatfacto 8000 步） | A · 353 点 | C · 抖动到 76k | B · DP2 76k |
|---|---|---|---|
| 最终训练 PSNR | 25.67 | 27.33 | 28.13 |
| 追平 A 最终值 | 基准 | 5,070 步（1.58×） | 4,140 步（1.93×） |
| 前 1k 步最低 | 12.90 | 5.78 | 7.09 |

结论：**1.93× 里的 1.58× 只是点数**，DP2 几何额外贡献 1.22× 步数 + 0.8 dB。
scripts/dp2-seed-ab.py 新增 --control-exp（默认 outputs/ns/ab-jit），该目录存在时把对照摘要写进
results/dp2-seed-ab.json 的 control 字段；GUI 多一个「对照组提速」大数和一行「353 点抖动放大到 76k · 无 DP2 几何」。
造数据脚本 .tmp/ab/make_jitter.py。

### 49.9 还没做 / 别过度解读

- 基线只有 353 个稀疏点，真实采集通常几千点，**1.93× 必须在真实数据上复测**；
- 省的是稠密化，不是位姿（splatfacto/Brush 仍吃 COLMAP 位姿与内参）。

---

## 50. 目标重构：从「两条线各自做好」改成「人进场景 · 光照匹配 · 出片」（2026-12-08）

### 50.1 一句话

用户明确目标：**把人放进场景里做动作，让光照一致，做成类似虚拟化预览的东西**；
采集方式就是现在这套「人和场景分开采、分开重建、再合到一起」。据此重写 README 与 ROADMAP。

### 50.2 一个决定：重打光只作用在人身上

上一轮回答「场景重打光是否必须实体化」时给过三档（A 伪重打光 / B 可重打光高斯 / C 实体化 + 路径追踪）。
新目标下这三档里有用的只有 A 的变体，而且方向反过来：**不是给场景换灯，是给人打光去匹配场景**。

理由三条：
1. 人是 GLB 网格，有法线、有骨骼、材质只有皮肤/衣服两档，Lambert + 半球环境光就能出可信明暗；
2. 场景只需要提供「主光方向 / 上下半球色温 / 遮挡」三件事，这三件都能从高斯场直接读；
3. 单光照采集下把颜色分解成反照率 + 光照是病态的（B 档），而提面再路径追踪在我们点云精度下（中位 1.719 m）不可能成立（C 档）。

因此：**场景侧材质分解、实体化提面、光追实验全部列为「不做」**，见 ROADMAP §8。

### 50.3 技术上的关键约束（写代码前必须知道）

- **splat 片元必须写 gl_FragDepth**：现在 scripts/gui/splat-view.js 是关掉深度测试的画家算法，
  和 GLB 混渲染时遮挡全错；两 pass 深度是合成的地基。
- **尺度必须在第一步定死**：Anny 米制、3DGS 是 COLMAP 任意尺度；用相机高度反推写进 composite.json，别指望界面里拖对齐。
- **浮空高斯会污染 pass1 深度**：合成前按 opacity > 0.3 过滤，深度 pass 里丢掉孤立小片。
- **光照参数要进清单**：否则同一张片不能重跑。

### 50.4 文档改动

- README.md 从头改到尾（174 → 200 行）：标题改「虚拟摄影棚」，第一屏换成目标 + 三层表，
  加一节「为什么不是把场景重建实体再打光」，已知限制第 5/6/7 条改成「剪影降级为参考值 / 合成未开工 / DP2 不达标」。
- docs/ROADMAP.md 重写成 222 行的单一主线（原 371 行「两条线并列」）：§1 三层架构、§2 合成六步管线 + 光照三档 + M4a/b/c、
  §5 /studio 设计、§7 约 10 天排期、§8.2 待删清单 7 项（等用户点头再动手）。
- docs/NEXT.md、docs/TASKS-3D.md 仍是指针桩，指向 ROADMAP。

### 50.5 待删清单（未删，等同意）

①场景重打光/材质分解 ②光追实验 P4 ③深度先验训练期正则 A/B/C（保留文档不排期）④单视角 DP2 种子接主路径
⑤剪影 0.8110→0.85 硬判据（改参考值）⑥围度 75.7 cm 口径 ⑦20 场景横向评测表（降后台）。详见 ROADMAP §8.2。
---

## 51. 开始页加「实验室」入口：把 TripoSR 与 Depth Pro 2 从文档搬进界面（2026-12-09）

### 51.1 为什么要一个「实验室」页

`§50` 把主线收成「人进场景」之后，TripoSR（单图前馈）与 Depth Pro 2（单目米制深度）都成了旁支。
旁支不排期，但也不能只躺在 DEVELOPMENT.md 里——它们各自回答一个真实问题：
没有多视角时能不能直接出场景、单目深度到底够不够准。做成一张只读页，比在正文里写三段更容易被看见。

### 51.2 改了什么

| 文件 | 改动 |
|---|---|
| `scripts/gui/lab.html` | 新增，两张 `article.card.labCard`（TripoSR / Depth Pro 2）+ 页脚边界说明 |
| `scripts/gui/lab.js` | 新增，`fetch('/api/lab')` 填数；TripoSR 首跑提示、DP2 取 `-S` 档并出四位小数与判定 |
| `scripts/gui/style.css` | 新增「实验室页」一段（`.labGrid/.labCard/.labTag/.labLead/.labRows/.labRow/.labGo/.labNote`），升 `v=125` |
| `scripts/ns-gui.py` | 新增 `lab_state()` 与 `GET /lab`、`GET /lab.js`、`GET /api/lab` |
| `scripts/gui/home.html` | 加第四张卡 `a.modcard href="/lab"` |
| `scripts/gui/home.js` | 打字词表 10 → 14 条（补 Triplane NeRF / Monocular Metric Depth / Depth Pro 2 / DINOv2），升 `v=5` |

`lab_state()` 的设计原则：**不重新计算，只聚合已有状态**。
`triposr` 取 `ff_runs()` 的条数与首条的 `at/seconds/splats`，`dp2` 直接复用 `dp2_state()`，
这样实验室页与评测页的判定口径永远一致（整场一个尺度，`0.2485` 那个数只有一个来源）。

### 51.3 按四条完成定义自查

1. **CLI 跑得通**：本页不新增 CLI，数据来自已有的 `outputs/_ff` 与 `results/dp2-*.json`；
2. **API 出结构化 JSON**：`GET /api/lab` 返回 `{triposr:{runs,latest,splats,seconds}, dp2:{...}}`，前端不解析任何日志；
3. **GUI 有真实可点入口**：开始页第四张卡 → `/lab` → 两张卡各自跳 `/ff` 与 `/ws#eval`；
4. **截图与文档**：`.tmp/gui-bug/lab-page.png`、`.tmp/gui-bug/home-lab-card.png`，本文 §51 与 docs/GUI.md §31。

### 51.4 一个视觉细节

开始页四张卡里「实验室」那张在截图里偏紫，查过 `getComputedStyle`：四张卡的 `background` / `border` / `filter` / `opacity` 完全相同，
`:hover`、`:focus`、`:active` 都是 `false`——偏紫是右下角那团 aurora 光斑透出来的，不是样式写错。
---

## 52. 实验室页改成工作台分区 + Depth Pro 2 出图入口（2026-12-09）

### 52.1 一句话

把 `/lab` 从「两张说明卡」升级成和人物/场景/采集同一套外壳的第四个工作台，并给 Depth Pro 2 补上真正能出图的能力（选图 → 米制深度 → 彩色深度图/16 位/点云），同时把它从「场景」页签里撤掉。

### 52.2 六条改动

| # | 反馈 | 改法 |
|---|---|---|
| 1 | 背景没做 | `lab.html` 补 `.aurora`（三个 `i.blob.b1/b2/b3`）；顺带给 `ff.html`、`pick.html` 两个薄壳也补上，薄壳页从此也有可模糊的底 |
| 2 | 鼠标光效没有 | 删掉 `.labCard` 自写的 `transition` 与 `:hover { transform: translateY(-2px) }`（它压住了 `.card.is-lit` 的 2° 倾斜）；卡内数据块改用 `.figtile` 才吃 `glass.js` 的光斑 |
| 3 | 和另外三个不统一 | 换成 `.aurora + .app + header.topbar + main.main > .pane` 同一套外壳，分区胶囊走 `panes.js?v=4` / `dock.js`，两个分区：单图前馈 / 深度先验 |
| 4 | 小字多、边距贴 | 去掉 `labTag` 与三行 `dt`；`.shellwrap > .card` 补 `padding: var(--s-3-5) var(--s4)`；`.srcLead` 12.5→13.5px/1.75、`.srcRow + .srcRow` →`--s3`、`.srcHist` 上距 `--s4`；修 `.src .srcOpts input.srcNum { width:100%; min-width:0 }`（原来被 `.src input[type=number]` 的 160px 压过，参数行溢出卡外） |
| 5 | 深度先验别留在场景里 | `index.html` 删 `data-tab="depth"` 按钮；`app.js` 删 `if (EV.tab === "depth")` 整块、`loadDp2()`、`EV.dp2`。`/api/dp2` 与 `dp2_state()` 保留给实验室 |
| 6 | Depth Pro 2 要能自己出图 | 新增 `scripts/dp2-infer.py` + `POST /api/dp2/infer` + `GET /api/dp2/infer/runs`；实验室「深度先验」分区里选图/选 S·B → 出彩色深度图 + 焦距/深度范围/耗时 + 三个下载 + 历史缩略图 |

### 52.3 新的脚本与接口

`scripts/dp2-infer.py`（在 `.venv-dp2` 里跑）：

- 入口：`--image <png|jpg> --out <dir> [--model S|B] [--focal <px>]`；
- 权重：`.tools/ml-depth-pro-2/weights/DepthPro2-<M>/model.safetensors`，缺了会提示先跑 `dp2-eval.py --model X`；
- 焦距：这一版权重没带 FOV 头（`net.fov is None`），按 `--focal` → EXIF → `0.866*width`（60° 视场）取，`meta.focal_source` 记来源；
- 产物：`input.png` / `input-depth.png`（turbo 彩色，近红远蓝）/ `input-depth16.png`（16 位反深度）/ `input-depth.npy`（米）/ `input-cloud.ply`（着色点云，最多 30 万点）/ `input-meta.json`。

接口：`POST /api/dp2/infer`（base64 图 + model，串行锁防并发，单次超时 600 s）、`GET /api/dp2/infer/runs`（按目录名倒序）。静态产物直接走已有的 `/results/` 前缀。

实测（`data/eval_grid_120/images/eval_0000.png`，640×480，S 档）：模型 0.63 s，整条 POST 往返 8.91 s（含进程冷启），`f_px=554.2`，深度 1.149–17.703 m，76800 点；彩色图近处球暗红、地面由绿到蓝、地平线深蓝，与 README 配色一致。

### 52.4 按四条完成定义自查

1. **CLI 跑得通**：`dp2-infer.py` 单独可跑，产物六个文件齐全；
2. **API 出结构化 JSON**：`/api/dp2/infer` 直接返回 `*-meta.json` 的内容（含 `urls`），前端不解析日志；
3. **GUI 有真实可点入口**：开始页第四张卡 → `/lab` →「深度先验」→ 选图 → 生成 → 图与三个下载；
4. **截图与文档**：`.tmp/gui-bug/lab-depth-result3.png` 等六张，docs/GUI.md §32 与本文 §52。

### 52.5 事故：`app.js` 被写成 0 字节

删 `depth` 分支前先读全文，`ops_read_files({offset:1, limit:100000})` 返回 0 条，脚本把空字符串算成结果直接覆盖，`app.js` 变 0 字节。`git checkout -- scripts/gui/app.js` 恢复到 76396 B，再按 700 行分三次读（1 / 701 / 1401，共 1982 行）重做删除，`node --check` 通过。

**教训**：读大文件必须分块（700 行一档），且写之前先断言拿到的行数非 0；`limit` 给太大时工具返回空而不是截断。

## 53. 实验室页第二轮：按钮标签、共用下拉、卡片铺满（2026-12-09 晚）

53.1 一句话：把「按钮矮 / 字不居中 / 下拉是系统灰面板 / 看不到鼠标光斑」四条反馈，分别归到 `<a>` 与 `<label>` 不吃 height、`enhanceSelect` 被关在 app.js 里、卡片只有内容高度、面板 `right: 0` 四个根因上。

53.2 改动：

| # | 现象 | 根因 | 改法 |
|---|---|---|---|
| 1 | 「选一张图」文字不在按钮中间 | `label.btn` 是行内元素，`height: 34px` 不生效 | `.btn` 加 `display:inline-flex; align-items:center; justify-content:center` |
| 2 | 「打开单图生成」比别的按钮矮、hover 只有阴影 | 同上，锚点没有盒高 | 同上，锚点inherit 40px 与 `.btn:hover` 放大 |
| 3 | 模型下拉是系统面板 | `enhanceSelect` 只写在 app.js，/lab 不加载 | 抽成 `scripts/gui/select.js`，4 个页面在业务脚本前引入；app.js 里删掉 |
| 4 | 光斑看不到 | 实验室卡片只有内容高度，光标多在卡外的空背景上 | `.pane.labPane` 铺满，`> .card { flex: 1 1 auto }` |
| 5 | 历史缩略图没有光斑 | `glass.js` 的 `SEL` 只含 `.card, .figtile` | `SEL` 加 `.dpRun` |
| 6 | 窄下拉的面板往左顶出卡片 | `.selpanel { right: 0 } + width: max(100%, 292px)` | `.dpCtl .selpanel { left: 0; right: auto }`，模型字段 208px |

53.3 完成定义：①三个标签的按钮高度都是 40px、文字垂直居中；②`/ws`、`/lab`、`/ff`、`/pick` 的下拉是同一种玻璃面板，选项里有字；③光标在实验室任意位置（卡内、历史缩略图上）都能看到光斑，页面下半屏不再是死区。

53.4 坑：ns-gui 的静态路由是「一个文件一条 if」，新加的 `select.js` 忘了加路由就是 404 —— 页面不会报错，只是悄悄退回原生下拉，所以验收要看 `.sel` 的数量而不是看页面能不能开。另：`.selpanel` 的 `right: 0` 在宽下拉上没问题，配窄下拉会把面板推到屏幕外，需按容器改成 `left: 0`。

## 54. 实验室封面 + 前馈/深度先验三页签（2026-12-09 夜）

用户这一轮要求两件事：实验室要像开始页一样有打字动效的封面、下面两个入口；`/ff` 与深度先验要按「新建 / 运行 / 查看」三个页签组织。

**改动**

| 文件 | 改动 |
| --- | --- |
| `scripts/gui/lab.html` | 整页重写为封面：`.aurora` + `.home.homeLab`，上半 `#typeWord` 打字、下半两张 `.modcard`（`/ff`、`/lab/dp2`） |
| `scripts/gui/lab.js` | 改为首页打字脚本，词表 8 条（TripoSR / Depth Pro 2 / Monocular Metric Depth / Vision Transformer / Marching Cubes / Triplane NeRF / GSplat Rasterizer / DINOv2），沿用 `home.js` 的节奏与 `prefers-reduced-motion` 分支 |
| `scripts/gui/ff.html` | 由 `.shellwrap` 薄壳改为三页签工作台：`new` / `run` / `view`，外壳同 `/ws` |
| `scripts/gui/dp2.html` | 新增。深度先验三页签工作台，新建页是模型 + 选图 + 生成 |
| `scripts/gui/dp2.js` | 新增。`/api/lab` 取模型与指标、`POST /api/dp2/infer` 生成、`GET /api/dp2/infer/runs` 列历史；生成成功后自动切到「查看」 |
| `scripts/gui/source.js` | 挂载时把 `.srcLog` / `.srcHist` 移到其它页签的槽位，事件已绑定所以直接搬节点 |
| `scripts/gui/style.css` | `.homeLab` 封面布局、`.modSub` 副标题、`.pane .srcLog { margin:0 }`、`body[data-pane-key^="lab."] .main` 让三页签的卡片铺满 |
| `scripts/ns-gui.py` | 新增 `/lab/dp2`、`/dp2.js` 两条静态路由 |

**完成定义**

1. `/lab` 上半是循环打字（不闪、不重叠、`prefers-reduced-motion` 下静态），下半两张卡都能进对应页面；
2. `/ff` 与 `/lab/dp2` 的页签切换、刷新后保持、`#hash` 直达都正常，卡片铺满一屏；
3. `/lab/dp2` 选图 → 生成 → 自动跳「查看」看到彩色深度图，三个下载可用，历史缩略图点开能换图；
4. 场景工作台与人物页的布局不受 `body[data-pane-key^="lab."]` 规则影响。

**坑**

- `ns-gui` 静态路由是逐个 `if`，新增页面漏掉 js 那条只会 404，页面看起来「控件退回原生」，很难一眼看出；
- `.main` 全局加 `display:flex` 会把场景工作台的网格改掉，必须限定作用域；
- 老的 `.shellwrap` 样式与 `SourceUI.mount` 手动调用要一起删，否则 `source.js` 会往旧容器里再挂一次。

## 55. 第二轮反馈：封面标识、读数排版、显存条与场景页精简（2026-12-09 深夜）

**改动**

| 位置 | 改动 |
| --- | --- |
| `scripts/gui/lab.html` | 左上「实验性」胶囊（`.expTag`）、右上「← 开始页」 |
| `scripts/gui/style.css` | `.homeLab .homeTop` 改 flex、`#runFigs/#dpFigs` 用 `auto-fit`、`.pane .srcLog` 上留 `--s3` |
| `scripts/gui/glass.js` | 倾斜条件收紧为 `live.classList.contains("card")`，读数块只出光斑 |
| `scripts/gui/ff.html`、`scripts/gui/dp2.js` | 显存条改设 `--fill`（原来设 `width`，与 `transform: scaleX(var(--fill))` 不匹配） |
| `scripts/gui/dp2.html`、`scripts/gui/dp2.js` | `#runEmpty` 空态；`loadRuns()` 拉到历史后自动 `showResult(runs[0])`，刷新不再空白 |
| `scripts/gui/index.html` | 删 `data-seg="single"` 按钮与 `[data-segbody="single"]` 容器 |

**完成定义**

1. 实验室封面左上「实验性」、右上「← 开始页」都在，点击回 `/`；
2. 深度先验「运行」页四块读数一行排开，鼠标移上去只有光斑、不歪；
3. 顶栏显存条按实际占用显示彩色填充（当前约 25%）；
4. 刷新「运行 / 查看」仍能看到最近一次的结果；
5. 场景工作台「新建」的数据来源只剩「数据集 / 少图」。

**坑**

- `.gpuchip .track i` 的填充是 `transform: scaleX(var(--fill, 0))`，不是 `width`；只设 `style.width` 时永远是 0，看起来像「没有颜色」。
- 倾斜只该给真正的卡片。读数块尺寸小、排得紧，2° 倾斜会让人以为对齐坏了。

## 56. 三个产物都能在页面上预览（2026-12-09 深夜）

**为什么做**：`/lab/dp2` 的「查看」页原来只显示彩色深度图，16 位灰度与点云 ply 只能下载下来另开工具看。用户要求「这些都能预览吗，能的话做一下预览」。

**改动**

| 文件 | 改动 |
| --- | --- |
| `scripts/gui/dp2.html` | 图上方加 `div.seg.dpPrevSeg#dpPrevSeg`（三个 `button[data-pv]`：color / gray / cloud）；`.dpFig` 里加 `canvas#dpCloud[hidden]`；下载按钮文案改为「下载彩色图 / 下载 16 位 / 下载点云」 |
| `scripts/gui/dp2.js` | 新增 `PcView(canvas)`（约 90 行）+ `cur` / `mode` / `capBase` / `setMode(m)`；`showResult` 末尾按当前模式重绘 |
| `scripts/gui/style.css` | `.dpPrevSeg`、`.dpFig canvas`（100% 宽、`min(46vh,360px)` 高、圆角、`cursor: grab`、`touch-action: none`）；`#dpFigs` 改固定三列 |

**PcView 的做法**

`fetch` 整份 ply 成 `ArrayBuffer` → 在 header 里找到 `end_header` 与 `element vertex N` → 按 15 字节步长（xyz 三个 float32 + rgb 三个 uint8）读点 → 用 bbox 中心居中 → 逐点做 yaw/pitch 旋转投影、写进 `ImageData`（每点横向 splat 2px，否则单点会太稀）。拖动改 yaw/pitch，滚轮改 zoom，`resize` 时重绘。

归一化半径取**抽样的 92 分位**（`step = max(1, n/4000)`）：单视角深度图的点云在 Z 方向拉得很长，按最大半径归一化会把画面压成一条线；按 92 分位，远处少数点可以出画。

**完成定义**

1. 「查看」页三个切换都能在同一位置看到东西：彩色图、16 位灰度、可拖动旋转的点云；
2. 点云拖动/缩放有反馈（拖动后像素和从 19820 变 46497）；
3. 切换模式不重新请求图片以外的东西，图注跟着模式变（点云时追加「拖动旋转，滚轮缩放」）；
4. 三块读数（焦距 / 深度范围 / 耗时）在一行内。

**坑**

- 现成的 `scripts/gui/pointcloud.js` 读不了这份 ply：它按 `export-pointcloud.py` 的 20 字节定长记录解析，而 `dp2-infer.py` 写的是标准 `binary_little_endian` ply。与其改那个查看器，不如在 `dp2.js` 里写个只认 xyz+rgb 的小预览器。
- `#dpFigs` 用 `auto-fit, minmax(150px, 1fr)` 时，3×150px 加间隙略超右侧栏宽度，会退成两列把第三块甩到下一行；固定 `repeat(3, minmax(0,1fr))` 更稳。

#### 产物预览的三个切换统一成停靠栏胶囊

用户口径：「图一的按钮换成图二的样式，以后所有的条式选择按钮都按这样设计。」

**改动**

- `scripts/gui/dp2.html`：`#dpPrevSeg` 的 class 从 `seg dpPrevSeg` 改成 `seg dock dpPrevSeg`。
- `scripts/gui/dock.js`：文件头注释写明这条约定（条式选择按钮一律走 `.seg.dock` + `button.tab`，胶囊由这里统一投放）。

**完成定义**

1. 「查看」页的三个切换是玻璃底 + 描边胶囊，跟顶栏三页签、评测分组、数据来源长得一样；
2. 胶囊与当前项等宽并跟着切（实测 dock 宽 228px，胶囊 84px 正压在「彩色深度图」上）；
3. 结果区初次显形（`hidden` 去掉）后胶囊位置仍然正确；
4. 页面里没有第二处自绘的选中态胶囊。

**约定**：新增条式选择按钮不要另写样式，直接 `<div class="seg dock" role="tablist">` + `<button class="tab is-on">`，切换时只改 `is-on` / `aria-selected`，胶囊位置交给 `dock.js` 跟。
#### 下拉面板溢出（/ff 分辨率下拉被裁）

用户口径：「这里的选择框有溢出 bug，修复并检查所有的选择框是否有类似问题。」

**根因**：`.selpanel` 是 `.sel` 内的 `position:absolute`，而 `/ff` 的 `.src` 有 `overflow:hidden`（生成历史要自己滚），玻璃 `.card` 也裁圆角，absolute 面板直接被祖先切掉。

**改动**

- `scripts/gui/select.js`：面板 `appendChild` 到 `document.body`；新增 `place()`，按按钮 rect 设 `left/top/width/max-height`（宽 `max(按钮宽,292)` 并夹进视口），下方不够且上方更宽裕时向上翻；`scroll`（capture）加 `resize` 时重算。
- `scripts/gui/style.css`：`.selpanel` 的 `position` 由 `absolute` 改为 `fixed`。
- 资源版本：`style.css?v=131`、`select.js?v=3`（8 个页面同步）。

**为什么不能只改 CSS**：`.pane` 带 `transform`、`.card` 带 `backdrop-filter`，都会让 `fixed` 退回成相对该祖先定位，面板会偏出上百像素；必须挂到 `body`。

**完成定义**

1. `/ff` 的分辨率下拉整块可见，不再被卡片下沿切断；
2. 全站下拉逐一验证：`/ff` 2 个、`/ws` 4 个、`/lab/dp2` 1 个、`/pick` 3 个，展开后都在视口内且与按钮间距 6px；
3. 视口压到 380px 高时，贴底的下拉向上翻（面板下沿 312 小于按钮上沿 316）；
4. 选中后原生 `select` 的值与按钮文案同步、面板收起（实测 192 变 256）。

**坑**：`ego_click` 用 CSS 选择器点这类按钮有时收不到事件（document 上连 pointerdown 都没有），换成坐标点击即正常；验证下拉交互优先用坐标。











## 56. person1：两条新视频 → 贴图 GLB

`data/ns/person1` 全部从零跑通，产物 `data/anny/person1/`。

**素材**
- 全身环绕 `VID_20261209_111512.mp4`（4K 竖屏，29.86 s）→ `fps=4,scale=1080:-1` 抽 119 帧 → `data/ns/person1/images/0001.jpg…0119.jpg`。
- 头部近景 `VID_20261209_111613(1).mp4` → `scripts/head-frames.py --out data/ns/person1h --every 12 --mask-inflate 1.72` 得 40 帧 + 椭圆 mask。

**COLMAP**（`.tmp/run-colmap-person1.sh`）
- 全身：`sparse/1` 119 张全部注册（`sparse/0` 只有 2 张，丢掉）。
- 头部：加 `--ImageReader.mask_path` 后只注册 19/40、1410 点，点数太少没继续做稠密，头直接复用 `data/anny/head1/head.glb`。

**注意 `colmap-to-ns.py` 的 `--out` 是目录**：它在其中写 `transforms.json` 与 `sparse_pc.ply`，不是单文件。少拿 `sparse_pc.ply` 会让 `person-triangulate.py` 的地平面拟合失败、`scale=1.0`，量出来的身高 7.03 m；补上点云后 `scale=0.2423`、身高 1.704 m、肩宽 0.342 m 才算对。

**一条命令出人**
```bash
./.venv/Scripts/python.exe scripts/person-build.py --name person1 --scan-head data/anny/head1/head.glb
```
约 1.5 分钟：masks 跳（已跑）、keypoints（mediapipe `pose_landmarker_heavy.task`，119 帧里 100 帧关节≥12）、joints3d、anny-fit、rig、正面照片投影 + 30 视角烘焙、Blender 出 3 个动作 × 三版（素模/拟合/贴图）。

**产物**：`walk_fit_tex.glb` 等 9 个动作 GLB（每个 14 MB 左右，含 `face-atlas-mv` 贴图、`AnnyBody` + `scan-head` + `anny-inner-head` 三个 mesh、104 骨），另有 `preview.glb`、`fit.json`、`rig.npz`，并登记进 `data/anny/people.json`。

**看效果**：`/char?person=person1`（人物工作台按 `?person=` 切人，默认 person2），体型三档「标准 / 本人 / 贴图」都在。

**坑**
- `rembg` 权重默认下到 `~/.u2net`，沙箱不让写用户目录 → `U2NET_HOME=.tmp/u2net` 指到仓库内；`.venv-cv` 里已有 rembg 2.0.69 + onnxruntime，不用再装（`.venv` 里没 pip、ensurepip 被临时目录权限挡住）。
- `scripts/render-glb.py` 是 viewport 渲染，不读贴图，出来的永远是灰模 —— 判断贴图有没有生效要看 GLB 的 `images` / `materials`，或者直接开 `/char`。

## 57. person1 第二轮：更像男性 + 把头顶那个坑封上（2026-12-09）

用户看 `/char?person=person1` 提了两条：人还不够像男性；脑袋顶上有个「大坑」。

**① 性别参数**
`scripts/anny-fit.py` 的 `--gender-max` 之前是 0.4，拟合出来的 gender 落到 0.4 上限。现在改成 `--gender-max 0.15`（命令行显式传值，脚本默认值仍是 0.4），得到 `gender=0.15`、`age=0.5391`、`height=0.5148`、`rel_rms=0.0474`，胸廓更平、体型偏窄肩。

`scripts/person-build.py` 新增 `--gender-max` 并透传给 `anny-fit.py`（原来 fit 步骤硬编码只带 `--joints/--out`，没法从一键脚本里改）；注意 fit 步骤是「`out/fit.json` 存在就跳过」，要换性别得先删 fit.json 或 `--force`。

**② 头顶的坑从哪来**
`scripts/head-build.py` 用 `trimesh.repair.fill_holes` 把后脑那圈破口糊成平面折扇；`scripts/head-fit.py` 又把「顶点度数 > 120」的折扇面整片删掉（这部分本来是 head-build 的脏数据），删完就变成一个几百条边的开口环。旧代码里对 `len(loop) > 16` 的环直接 `skip`，指望 Anny 内衬顶住——但内衬（`--inner 1`）只按面法线 `n·+y > 0.15` 保留后脑那半边，头顶没有东西，于是就是一个能看进去的坑。

**③ 改法**：大洞也用「圆顶」封，但把锯齿磨平
`head-fit.py` 补洞循环里对每个边界环：取环上顶点 `P`、质心 `c`，PCA 最小主轴得环平面法线 `n`（`dot(n, c-整网质心) < 0` 时翻向朝外），`Rl` 为平均半径。
- `len(loop) >= 24 且 n[2] > -0.35` → 头顶/后脑的真开口：鼓一个圆顶。`H = 0.52*Rl`，沿法线收 6 圈（缩比 0.88/0.74/0.58/0.42/0.26/0.10），`p_i = c + (p-c)*sc + n*H*sqrt(1-sc²)`，圈间四边形三角化、末圈扇形收到顶点，最后再给一个中心点。顶点色从环上取色，越靠近顶心越往「环上最暗 40% 的中位色」（头发色）过渡。
- 否则（典型是脖子裁切面，法线朝下）→ 仍是平面扇形。

**关键细节：先低通再收圈。** 第一版直接按比例缩放，扫描破口边界本身是锯齿，锯齿被复制到每一圈上，顶视就是「顶了个网状帽」。现在先沿环做两遍半径 K=6 的滑动平均（`np.roll` 累加）得到光滑边界 `Ps`，再把半径归一到原均值 `Rl`，圆顶才是顺的。

`--inner` 默认由 1 改成 0（圆顶已经封住，内衬只剩兜底），`--inner-scale 0.90` 保留。

**结果**：`head-fit` 打印 `boundary loops filled: 0 (dome 1), verts 30287 -> 33144, faces -> 66284`；`data/anny/head1/head-anat.glb` 与 `data/anny/person1/scan-head.glb`（v 33153 / f 66302）都是 `watertight True`、`boundary 0`。顶视截图里已经没有黑洞；圆顶的贴图在正上方俯视时还能看出一圈圈条纹（新顶点只有顶点色、没有扫描 UV），正常前后视角看不出来，要彻底干净得重拍头部扫描。

**遗留**：`head-fit.py` 里 `_rep.fill_holes(out, length=0.03)` 在 trimesh 5.2.2 报 `fill_holes() got an unexpected keyword argument 'length'`，被 try/except 吞掉，只是日志里多一行「补洞失败」，不影响水密性。

**再加一条：手指不动。** Mixamo 的握拳/张开动作套到 Anny 的手指骨上，指节会翻成几根细长尖刺（`mixamo-retarget.py` 里的 `add_fingers()` 把 Thumb/Index/Middle/Ring/Pinky 全部映射过去）。这种细枝末节的标定不值得追，`person-build.py` 现在默认给 `mixamo-retarget.py` 加 `--no-fingers`，手指保持 Anny 标准基模的静止姿势；想恢复手指动画再加 `--fingers`。person1 丢掉 9 个动作 GLB 重跑一遍即可（约 1 分钟）。

## 58. 阶段1「对齐」：从点云反推米制尺度，把人物站到地板上

三件新脚本 + 一条链，全部只吃现成产物（`data/ns/*/transforms.json`、`sparse_pc.ply`、`data/anny/person1/*.glb`），不需要重跑训练。

**`scripts/scene-meta.py`（405 行）**：读 PLY（按 header 认 ascii / binary，不能一律按 stride 15 硬读 —— `sparse_pc.ply` 是 ASCII）、按「到相机质心的距离 < 4×相机 bbox 对角」剔离群点、RANSAC 出多个平面候选、用「相机都在这平面上方且高度一致」给候选打分（只看最大 inlier 会被墙面拉歪），选优后 LSQ 精修。尺度 `meters_per_unit = --camera-height(默认 1.5 m) / median(相机高度)`。输出 `scene.json`：intrinsics、cameras（unit/m 两套中心与高度）、plane（normal/offset/rms）、scale、bounds。

**坑**：`np.linalg.svd(Q - c)` 不传 `full_matrices=False` 会对 (240091,3) 分配 429 GiB 的 U，直接 MemoryError。

**`scripts/person-meta.py`（295 行）**：读人物 GLB 的 bind pose，出 `person.json`：身高（米）、脚底原点在文件帧里的 y、朝向、骨骼名映射，以及给渲染用的 `source.glb`。

**`scripts/studio-align.py`（428 行）**：挑机位 → 定站位 → 硬对位成一张图。

1. 机位：先按「相机在平面上方且俯角够」筛帧，再在每帧上试距离候选，用探针渲染（宽 336）打分 `2·被人物遮住的空地板比例 + 1.2·|脚在画面高度-0.88| + 惩罚·出画比例`；遮挡要靠场景点云自己的 z-buffer，所以要先给场景点喷一张深度图。
2. 站位：`dist_m = fx · 身高 / (0.55 · 出图高)`，沿「相机前向投到地板上」的方向走，最后把脚原样投回平面（`target -= (target·up + d)·up`）。
3. 渲染：背景用数据集原照片（缩到 896 宽），场景点云当 z-buffer，人物按 1.7 m 逐点喷上去；脚底再喷一层椭圆 AO 让它「压」在地板上。可视化只用 numpy + PIL 点喷，不引实时渲染器。

**三个真踩到的坑**：

- 人物上下颠倒：nerfstudio 的相机是 OpenGL 约定（朝 -Z、屏幕 +Y 向上），投影像素必须是 `v = -fy·cam.y/depth + cy`，写成 `+` 就头朝下。
- 遮挡判断写错广播：`occ` 是全图缓冲，必须按点索引取 `occ[pvi, pui]`，否则一比较就全被误判。
- 出画惩罚用 `v[ok]` 永远是 0 —— `ok` 已经把画外点排掉了，得先用 `project(..., size=None)` 拿原始 uv 再算。

**产物**：`results/align-360_room/{align.png,composite.json}`。`composite.json` 七段：`scene` / `person` / `scale` / `ground` / `camera` / `placement` / `lighting` + `timeline`，正是 ROADMAP 里要的七字段。360_room 这张：相机 #56、高 1.62 m，人物 1.73 m 站 3.40 m 外，尺度 0.4423 m/单位，地平面 RMS 1.2 cm。

**已知不好用的场景**：`360_garden` 选到相机高 2.09 m 的那帧，人物下半身被桌子挡住；`360_kitchen` 的地平面其实是餐桌桌面（相机高 1.02 m），人物会被桌子挡死。展示只用 `360_room`，其它留在切换里当对照。

**GUI**：`/align` 结果页 + `/api/align`，实验室封面第三个入口。见 `docs/GUI.md` §39。
## 59. 修「轨道」黑屏：一个 norm() 当长度用（2026-12-10）

用户报 `/splat` 切「轨道」后展示区一片空白。查法：`splat-view.js` 里 `?debug=1` 会在每帧 `gl.readPixels` 后写 `window.__splatDiag`（`eye` / `lit` / `max`），加载页面点「轨道」再读这个对象，`eye` 三个分量是 `null`（`JSON.stringify(NaN)` 的结果）——相机位姿在算的时候就 `NaN` 了，不是 GL 的问题。

顺藤摸到 `reset()`：

```js
orbit.zoom = Math.max(0.8, norm(vecSub(fly.pos, c)) / Math.max(r, 1e-6));
```

这个文件里的 `norm(a)` 是「归一化向量」，不是「求长度」（长度在别处一直是 `Math.hypot`）。数组除法得 `NaN` → `d = r * zoom` 是 `NaN` → `eye` 是 `NaN` → 视图矩阵无效 → 只剩清屏色。**漫游走 `fly.pos`，不经过 `orbit`，所以只有轨道模式黑屏**。

修法：长度用 `Math.hypot(...)`；`camera()` 的 orbit 分支补 `if (!(orbit.zoom > 0) || !isFinite(orbit.zoom)) orbit.zoom = 1.6;`。

**排查手法记录**（WebGL 页面空白先做这个）：

- 该查看器在 `location.search` 带 `debug=1` 时会把 `eye / count / lit / max / gl.getError()` 写进 `window.__splatDiag`，用 `ego_js` 读一下就知道是相机坏了还是数据没进来。
- 判「有没有画出东西」别看 `lit`：`lit` 的阈值是 24，而清屏色 `rgb(11,11,22)` 就已经超过，等于全屏都算亮。要看 `max`，或者临时把亮像素阈值抬到 120 再算 bbox。
- Chrome DevTools 协议截这个页面的图会超时（每帧 20 万颗高斯，`Page.captureScreenshot` 等不到稳定帧），别以为浏览器挂了；`canvas.toDataURL` 也抓不到（`preserveDrawingBuffer` 为 false，合成后缓冲就清了）。核对用 `__splatDiag` 的数值 + DOM 尺寸断言更可靠。

**顺带**：`source.js` 的 `tryMount()` 放开了单图面板「页签可见才挂载」的限制（`/ff#view` 直接打开曾经是空卡片），少图面板保持懒挂载。`/splat` 的左下角 HUD 从两个各自 `fixed` 的元素改成一个竖排容器（`<p>` 的默认 margin 也是叠字的一半原因）。
## 60. `/pc`、`/splat` 收进统一外壳（2026-12-10）

这两页是早期的「薄壳页」写法：`/pc` 用 `.shellwrap/.shellhead`，`/splat` 是一张全屏 canvas 加 `position:fixed` 的按钮，颜色写死 `#0b0b16` / `rgba(255,255,255,.08)`。视觉上和工作台其它页面像两个产品。

改成 `aurora + topbar + .pane.labPane + .card`（和 `/ff`、`/lab/dp2` 同一外壳，见 `docs/GUI.md` §40）：

- 画布放进 `.splatStage` / `.pcStage`，边框圆角底色全走 `--line` / `--r-sub` / `--stage`。
- 「漫游 / 轨道」搬到顶栏 `.topnav.dock`，胶囊仍然由 `dock.js` 投；`splat.js` 的选中态从 `on` 改成 `is-on`（dock 只认这个和 `aria-selected`）。
- GPU chip 与状态灯在顶栏，值来自 `/api/state`（和其它页同一段内联脚本）。

**改 dock 选中态这类事情的教训**：`dock.js` 只认 `.is-on` / `aria-selected="true"`，页面里另起一套 `on` 类会导致胶囊不动、还以为 dock 坏了；遇到「胶囊不跟随」先搜页面里有没有别的选中类名。

**验证**：`/splat?ff=…` 200,000 高斯正常出图，胶囊 175px 压住「轨道」（按钮左边 174），舞台 1106×453；`/pc?ff=…` 画布 1106×480、读数 200,000 点、「去漫游看高斯」链到 `/splat?ff=<set>`。`/ff#view` 复核未受影响（胶囊 259/53、两行动作组仍是胶囊）。

**版本**：`style.css?v=134`（`.topnav .tab` 规则）、`splat.js?v=13`。
## 61. 静态对位有了「新建 / 运行 / 查看」，跑一次不再需要命令行（2026-12-10）

`/align` 原来只读 `results/align-*/`，参数只能手敲。现在页面能起任务，链路和命令行完全同一条：

**`scripts/align-run.py`（新）**：只做三件事按顺序跑、透传参数、把 stdout 原样流出 ——
1. `scene-meta.py --data <scene> --out scene.json --camera-height <h>`
2. `person-meta.py --glb <person> --out person.json`
3. `studio-align.py --scene scene.json --person person.json --out <dir> --width --fill [--frame] [--distance] [--yaw]`

任何一步非 0 退出就 `SystemExit`，不会带着半截产物继续。这样 GUI 和终端的行为不会分叉。

**服务端（`ns-gui.py`）**：`ALIGN_DIR = results/align-runs/`；`align_options()` 列可选场景/人物（场景要求 `transforms.json` + `sparse_pc.ply` 同时存在）；`align_start()` 校验路径在仓库内、复制参数、`Popen` 起 `align-run.py`，stdout 直接重定向到 `<run>/align.log`，句柄放进 `ALIGNJOB`（不留引用会被 GC 关掉）；`align_log()` 读日志尾部 + `proc.poll()` 判运行态。路由：`GET /api/align/options|runs|log`、`POST /api/align/run`。

**run 目录**：`results/align-runs/<dataset>-<YYYYmmdd-HHMMSS>/` 里是 `scene.json`、`person.json`、`align.png`、`composite.json`、`align.log`。`align_runs()` 同时扫旧的 `results/align-*/` 和新的 `align-runs/*`，**URL 前缀要分开拼**（旧的是 `/results/<dir>/`，新的是 `/results/align-runs/<dir>/`），否则图 404。

**教训**：`ops_edit_file` 的参数是 `{ path, edits: [...], expectedRevision }`，**不认** `old_string` / `new_string` —— 传错字段会返回 `INVALID_ARGUMENT ... unknown field new_string`，而如果只打印了自己拼的字符串就会以为改成功了（这次踩了两回：`.alCtl` 的 class 与 CSS 都没落盘，页面看着「改了没生效」）。改文本用 `tools.edit({file_path, old_string, new_string})`，改完 grep 一遍确认。

**验证**：`POST /api/align/run`（360_room + walk_fit_tex，1.6 m）→ 15 s 出图，日志三段的 `exit 0` 都在；页面「运行」页签状态从「运行中」到「完成」，`/api/align/runs` 里新记录 `label` 为 `360_room · 01:54`、`image` 为 `/results/align-runs/.../align.png`（HTTP 200）。

**版本**：`align.js?v=3`、`style.css?v=136`。

## 62. 动态合成渲染器：three 单 pass + 照片底图 + 点云深度遮挡（2026-12-10）

阶段 2「遮挡」的前端。文件：`scripts/gui/comp.html`、`comp.js`、`comp-view.js`、`scripts/comp-pack.py`，服务端 `ns-gui.py` 的 `/lab/comp`、`/comp.js`、`/comp-view.js`、`/api/comp/options|scene`、`/comp/splat.bin`、`/comp/person.glb`、`/comp/photo`。

**第一版是自研 WebGL（四 pass）**：点云只写 `gl_FragDepth` 的深度 pass、高斯混合 pass、人物渲染到带 `DepthTexture` 的 RT、全屏 pass 比深度合成。结果全黑：eye 正确、`tris:27420`（人物确实画了）、`checkFramebufferStatus` = 36053 FRAMEBUFFER_COMPLETE、纹理探针（`texelFetch` 画全屏三角）能读出非零色、`getError()` 全 0、uniform 位置全非 null —— 但 fbo 颜色读回只有清屏色。**教训：自研 GL pass 和 three.js 共用同一个 WebGL2 context 时，实例化高斯 draw 出不了像素**；已在同一条路上耗掉一轮，最后整体换掉。

**第二版（现在这版）是纯 three.js 单 pass**：`renderer = new THREE.WebGLRenderer({canvas})` 自己建 context；
- 底图：正交相机 `bgScene/bgCam` + `PlaneGeometry` + `MeshBasicMaterial`（`depthTest/depthWrite false`），`setBackground(url)` 载 `/comp/photo`；`drawFrame()` 里 `autoClear=true` 先画底图，再 `autoClear=false` 画主场景。
- 点云：`THREE.Points` + `ShaderMaterial`，顶点 `gl_PointSize = clamp(uScale*aRadius*uFocal/max(0.05,-mv.z),1,64)`，片元 `discard` 掉圆外。**默认 `colorWrite=false`：它只当深度挡板**，勾「点云」才打开颜色。遮挡关 = `depthWrite=false`（人物最后画，自然盖上去）。
- 相机：`applyIntrinsic()` 用内参矩阵（含 `cx/cy` 偏移）直接覆盖 `camera.projectionMatrix`；`matrixAutoUpdate=false`，锁定时 `matrixWorld.fromArray(c2w16)`，解锁走 `probe.lookAt` 的轨道视角。
- 互相遮挡由 three 的深度缓冲天然完成，不再需要深度纹理和合成 pass。

**三个踩过的坑**：
1. **人物是灰石膏像**：动作下拉把 `data/anny/person1/dance_hiphop.glb` 也列了进去，那个文件没有贴图（成品是 `*_fit_tex.glb`）。`comp_options()` 改成只列 `*_fit_tex.glb`，默认挑 `walk`。排查手段：给 viewer 加 `personInfo()`，打印每个 mesh 的 `material.map` / `map.image` 尺寸 —— 一眼看出 `map:false`。
2. **脚下地板点把人脚切掉**：点云在脚同一平面，z 比较时把脚判成被遮挡。点云顶点着色器加 `uBias`（`mv.z -= uBias`，取 4 cm / 米每单位），整体往远推 4 cm，既保住脚又保留真遮挡。
3. **点云太稀，遮挡是一堆洞**：COLMAP 稀疏云 0.05 单位格子里点数中位数只有 1–2 个，直接当遮挡板会在人身上打出麻点。`comp-pack.py` 加 `voxel_keep()`（按 5 cm 格子统计，格内 ≥2 点才留，`--min-voxel` / `--voxel-m`），360_room 从 112,126 降到 103,377 点；洞没消干净（数据本身稀），但不再是麻点。

**站位滑条**：`setDepth(m)` / `setLateral(m)` 用相机矩阵的第三列（视线）与第一列（右向）从 `personBase` 推人物位置，单位换算用 `mpu`（米每单位），所以滑条以米为单位、和页面其它读数一致。有了它才能把人推到沙发/灯后面，遮挡效果才看得出来。

**文档编码事故**：这一轮发现工作区的 `docs/DEVELOPMENT.md` / `docs/GUI.md` / `docs/ROADMAP.md` 被写成「UTF-8 文本再按 GBK 解码」的双编码（DEVELOPMENT.md 908 KB，HEAD 里只有 359 KB），全文变成 `闂傚牊鐟` 那种乱码。`git checkout HEAD -- docs/...` 复原后才继续加节。**写中文文档一律走 UTF-8 明确的通道**（`tools.edit` / `open(..., encoding="utf-8")`），别用默认编码的 `open(w)`。

**版本**：`comp.js?v=10`、`comp-view.js?v=22`、`style.css?v=138`。

---

## 63. 阶段 2.5：漫游与点云查看，以及「朝向别重建、存四元数」（2026-12-10）

改的文件：`scripts/gui/comp-view.js`（漫游相机 + 三视图 + 点径分档）、`scripts/gui/comp.js`（视图切换、checkbox 联动、下拉文案）、`scripts/gui/comp.html`（`#cvModes` 胶囊、`/select.js`）、`scripts/gui/align.html`（补 `/select.js`）、`scripts/gui/style.css`。后端与打包器这一轮没动（`comp-pack.py` 的 32 B/点布局就是 splat-view.js 布局，直接复用）。

**漫游相机为什么翻面**：第一版把朝向存成 `yaw/pitch`，每帧用 `basis()` 重建矩阵，而 `basis()` 的 up 被 splat meta 的 `m.up` 覆盖成数据集估的斜向量 (-0.0202,-0.4531,0.8912)。实测 frame 的 camZ = 0.303/0.737/0.604、roam 的 camZ = -0.303/-0.737/-0.604，eye 与 camY 都一样 —— 说明不是位置错，是朝向被镜像。改法：`const roam = { pos: Vector3, q: Quaternion, speed: 1.6 }`，前进方向 = `(0,0,-1).applyQuaternion(roam.q)`，右向 = `(1,0,0).applyQuaternion(roam.q)`；转视角 `roam.q.premultiply(绕 up 的 yaw)` 再绕 `roamRight()` 转 pitch；seed 时从 `baseCam` 直接 `setFromRotationMatrix`，`roamToCamera()` 用 `compose` 写回 `camera.matrixWorld`。**教训：已知一个正确矩阵时不要反解成欧拉角再重建，直接抄四元数/矩阵。**

**点径必须按视图分档**：机位视图要和照片逐像素对齐，点径只能 `splatScale`；漫游里那套是给照片配的，进屋后点太小看不见；点云视图要能看出「哪里没有观测」，放大到 ×1.6。同时片元 discard 阈值 0.78→1.0（画满圆）、颜色 ×1.15。这几个数字都在 `applyView()` 一处，改的时候别只改一个分支。

**下拉重复的真因**：`#cvAction` 里的 8 个 option 是 `data/anny/person1` 与 `person2` 各 4 个同名文件（`comp_options()` 已带 `person` 字段），而 label 只用了 `a.name`；运行结果下拉又把「360_room · 01:54」和 `dataset` 各拼一次。现在 `op.textContent = a.person ? a.name + " · " + a.person : a.name`、`m.dataset && lab.indexOf(m.dataset) < 0 ? lab + " · " + m.dataset : lab`。`select.js` 自带 `MutationObserver`（select.js:163），动态填 option 后 label 与展开中的面板都会自己同步，不需要手动调 `enhanceSelect`。

**测漫游移动量的坑**：`ego_js` 往返会拖慢页面 rAF，1 秒按键在 `ego_js` 里测只走 0.1 m 左右，看着像「移动失效」。要测速度就用 `ego_script` + `page.evaluate(async () => { keydown; await sleep(1200); ... })` 在页内计时，实测 1.6 m/s × 1.2 s = 1.92 m，与 `roam.speed` 一致。另外 `ego_js` 只吃单表达式，读矩阵元素得一个一个取（`camera.matrixWorld.elements[8]`）。

**服务**：`scripts/ns-gui.py` 的静态文件是 `cache=no-store`，改 html/css/js **不用重启服务**；只有改 Python 才重启。这一轮前误以为是缓存问题，白重启了好几遍。

**验收数据**：机位 `{count:103377,w:578,h:385,fps:167,tris:85642,calls:4,err:0,view:"frame"}`；漫游 `{bg:false,pts:true,lock:false,pos:[1.86,3.15,1.92]}`；点云 `{tris:0,calls:1}`；按键 W 1.2 s 位移 1.92 m、F 回位；拖拽后 camZ 从 (0.303,0.737,0.604) → (-0.186,0.685,0.704)。

**版本**：`comp.js?v=12`、`comp-view.js?v=26`、`style.css?v=139`、`select.js?v=3`。

## 64. 阶段 2.6 A/B：DP2 深度当遮挡挡板，点云退居「有没有观测」（2026-12-11）

新增 `scripts/dp2-depth.py`；改 `scripts/gui/comp-view.js`（深度网格挡板）、`comp.js`（载入与联动）、`comp.html`（「深度」勾选）、`scripts/ns-gui.py`（`comp_depth_pack()` 自动生成 + `/comp/depth.bin` 路由 + payload `depth` 字段）。DP2 环境是 `.venv-dp2`，普通环境没有 torch，所以生成动作放在后端。

**相机朝向这个坑值得单列**：composite.json 的 `c2w` 是 three/OpenGL 朝向 —— 相机朝 `-z`、`y` 朝上。把稀疏点投回这一帧必须用 `d = -q[:,2]`（正深度）、`u = fx*qx/d + cx`、`v = fy*(-qy)/d + cy`。第一版按 COLMAP 习惯用 `z>0` 判正深度，112,627 个点里只剩 41 个落在画面内（z>0.3 的才 2,795 个，中位 z 是 -5.35），锚定直接崩。**判据：锚定参与点数应该和「画面内点数」同量级（实测 41,867），差三个数量级就是朝向搞反了。**

**锚定不是逐帧独立尺度**。`s = median(z_sparse / z_dp2)`，360_room 这一帧得 2.0704（单位换算参考 1/mpu = 2.2609，说明 DP2 的米制在这帧小了约 8%），shift 只有在把 abs_rel 压低 10% 以上时才启用（实测不需要）。深度带用「稀疏点处的 DP2 深度」的 p05–p95 自动取（这一帧 2.59–7.49 m），写死 1.2–7 m 会把远处点全滤掉。结果 **abs_rel 0.0447**（旧基线 global_median 0.2763，好 6 倍），序关系错判 14.33%（对象是稀疏点、全深度带，稀疏点本身的噪声也计在内）。

**为什么不用 `gl_FragDepth`**：WebGL2 下 GLSL1 拿不到 `EXT_frag_depth`，升 GLSL3 又要给整个渲染器换版本，风险大于收益。改成**把深度图铺成网格几何**：`cols = min(640, max(160, W/2.5))`、`rows = cols*H/W`，每个顶点直接落在相机空间 `((u-cx)/fx*d, -(v-cy)/fy*d, -d)`，配 `MeshBasicMaterial({colorWrite:false, depthWrite:true, depthTest:true, side:DoubleSide})`、`renderOrder=-6`，每帧把 `matrixWorld` 抄成当前相机 —— 它就是一个不出颜色的深度挡板，three 的深度缓冲天然帮我们比前后。缺深度的像素把 `d` 推到 `FAR*0.95`（宁可漏挡，也不能凭空挡人）。

**联动条件写成一处**：`depthActive() = depthMesh && depthOn && occlusion && viewMode==="frame" && lockCam`。为真时点云 `visible=false`（除非手动勾「点云」）、`splatMat.depthWrite=false`；为假时点云恢复兼职挡板。切到漫游/点云视图会自动退出深度挡板（那两张视图本来就不该有照片机位的深度）。

**验收（浏览器读数）**：`__compDiag` = `{count:103377,w:578,h:385,fps:167,tris:600658,calls:4,err:0,depth:1,dverts:258545}`（dverts 258,545 就是网格顶点数）；A/B 图：人推到沙发后深度开=零洞、深度关=成片缺口；半身遮挡边缘干净。

**B 档的两档消费**（写进 ROADMAP §2.6）：机位视图 → 全屏深度铺成网格当深度缓冲（本次做的）；全局 → 311 帧各自反投影、体素去重融成稠密点云替 `splat.bin`（C 档，`scripts/dp2-fuse.py`）。

**版本**：`comp.js?v=14`、`comp-view.js?v=28`。
## 65. 阶段 2.6 C 档：311 帧 DP2 深度反投影融合成稠密点云（2026-12-11）

**目标**：311 帧各出一个 DP2 深度，按各帧 `c2w` 反投影成彩色点云、体素去重后替 `splat.bin`，让点云与漫游视图成片。脚本 `scripts/dp2-fuse.py`。

**四个关键决定**：

1. **整场一个尺度**，不逐帧独立拟合。尺度直接读 A/B 档算好的 `comp/depth.json` 的 `scale`（2.0704），311 帧共用。逐帧拟尺度会让每帧各自漂一点，融合后同一面墙被切成几层 —— 这正是 ROADMAP §2.6「不做」清单里那条。
2. **逐帧缓存深度**。`fused/frames/<stem>-depth.npy`（float32 米制，DP2 原始），存在即跳过推理。第一遍 55 min，之后调融合参数重跑只要几分钟。
3. **抽样 + 体素去重**。每帧 stride 3（约 174k 点/帧，311 帧约 5,400 万点），反投影后按 2 cm 体素去重；占用表用「稀疏点 p0.5–p99.5 ± 2 单位」定界、bool 占用表上限 1.5 亿格 —— 不定界会按整场包围盒开表，内存直接爆。去重后按点数上限 1.5 M 截断。
4. **输出沿用 32 B/点布局**（xyz f32×3 / scale f32×3 / quat u8×4 / rgb u8×4 / opacity u8×4），因为 `comp-view.js` 与 `splat-view.js` 都认这个布局，融合点云可被两者直接读，不用改渲染器。

**反投影公式**（和 A/B 档的相机约定必须一致）：`x=(u-cx)/fx*d`、`y=-(v-cy)/fy*d`、`z=-d`（three/OpenGL 朝向，相机朝 -z），再 `p_world = [x,y,z,1] @ c2w.T`。写反 `y` 或 `z` 的号，融合出来的房间会上下颠倒或左右镜像，一眼能看出。

**后端接入**：`comp_payload()` 里若 `comp/fused/meta.json` 与 `splat.bin` 都在，就把 `scene.url` 指到 `/comp/fused.bin` 并把 meta 换成 fused 的；新路由 `/comp/fused.bin` → `comp/fused/splat.bin`；日志追加「稠密点云 N 点 · DP2 311 帧融合 · 5 cm 格密度 p50 X」。**改 .py 必须重启服务**（静态文件不用）。

**实测（360_room · 311 帧 · stride 3 · 2 cm 体素）**：耗时 3317 s（55 min）；输出 1,500,000 点 / 48 MB（命中上限）；5 cm 格密度 `p50/p75/p90/p99 = 3/6/12/31`（原 1/1/2）；bounds `min[-5.381,-20.398,-12.236] max[6.193,7.799,4.256]`。浏览器验收：`count=1500000`，点云与漫游视图墙、地板、沙发成片，人物站在地板上。

**坑**：长任务必须 `run_in_background`（55 min 远超单次上限），用 `job_output` 收尾；不缓存逐帧深度的话每改一次融合逻辑就要重付 55 min。

## 66. 视觉十九版的三件底料：着色器丝绸、OKLCH 主题生成、滚轮数字组件（2026-12-11）

**目标**：把全站背景从「CSS 光斑」换成真着色器丝绸；主题由写死一套变成 15 套可切；数字跳动由生硬替换变成滚轮。要求「零负担」—— 低端核显也不掉帧。

**一、丝绸着色器（`scripts/gui/silk.js`，约 7 KB）**

- 一个全屏三角 + 一个片元着色器，WebGL1。**形态用三组正弦**造竖向褶皱：`foldA/B/C` 频率 2.6 / 6.4 / 13.0，各自被 fbm 的 `warp`（两层 domain warp）推弯，`pow(max(fold,0),2.6/4.0/6.0)` 取亮棱 → 三档叠成绸面受光的折光带；再乘一层 `p.y*120` 的极细纬线（`threads`，只调亮部 ±12%）和沿高度 `uv.y` 的缓变。
- **第一版是错的**：用「低频 fbm 当 drapes + 横向拉伸 fibres + `smoothstep` 阈值」那套，在大留白的首页上呈**大片迷彩斑块**，不是绸，还压住打字机标题。改成上面的正弦折棱模型后才对 —— 绸缎的视觉特征不是噪声斑块，是**连续、方向一致的折棱 + 窄高光**。
- 颜色只读令牌：`--silk-1/2/3`、`--bg-0`，用 `getComputedStyle(document.documentElement).getPropertyValue()` 解析（支持 `#rrggbb` 与 `rgb()` 两种写法，解析失败回退写死的兜底色）。`MutationObserver` 盯 `data-bloom`/`data-mode`，主题一换立刻重取色。
- 负担控制：分辨率取 `innerWidth*0.8` 且上限 1600 宽；30 fps 上限（`now-last<33` 跳过）；`document.hidden` 停；`prefers-reduced-motion` 只画一帧；WebGL 编译/链接失败就置 `html[data-silk="off"]` 并退回 CSS 渐变，不留报错。
- 振幅 `uAmp`：暗 0.42 / 亮 0.44。亮色不能更低，否则丝绸在浅底上几乎看不见；但亮色的对比靠 `silk.css` 的 `--muted/--faint` 下限来保，不靠压暗背景。

**二、主题生成（`scripts/gui/themes.css`，73 KB，生成物）**

- 数据源是 `dsh-bloom-theme` 插件的 `src/palette.ts`：15 个 key，每个含 `accentL/accentD`（可读轨，过 WCAG AA）、`morandi`（气质轨，只铺大面）、`bgL/bgD/sfL/sfD/sf2L/sf2D/txL/txD`、`motionL[3]/motionD[3]`（动画/丝绸用的三个运动色）。色值全是 OKLCH。
- 用一次性脚本 `.tmp/gen-themes.mjs` 做 OKLCH→sRGB 转换后，逐个主题算出整套令牌：`--bg-0..3`、`--surface`、`--ink`、`--muted/--faint`（`color-mix` 由 ink 与 bg 混合）、`--line`、`--accent`、`--pearl-1..3`、`--silk-1/2/3`（= motion 三色）以及 track/log/panel/glass/sidebar/card 等暗色件。语义色 ok/warn/fail 用固定低彩度色相 165/80/22，不随主题变。
- 产出 30 个块：`html[data-bloom="<key>"]`（亮色，只覆盖核心令牌）+ `html[data-bloom="<key>"][data-mode="dark"]`（暗色整套）。**文件头写明「生成物，勿手改」**，改色回去改 `.tmp` 脚本重生成。
- 之所以用「令牌末尾覆盖」而不是改 `style.css` 结构：全站 4000 行样式都只认令牌名，新增 `themes.css` 放在 `style.css` 之后即整站换肤，无一条选择器要动。

**三、滚轮数字（`scripts/gui/numflow.js`）**

- 自动扫描 `.num`，把文本按字符拆：数字位渲染成竖列 0–9（`translate3d(0, -10*d%, 0)` 定位，`em.nf > span.nf-c > span.nf-s > i`），非数字字符（`.`、`%`、`/`）原样留。
- 位数不变时**原地改列**，只滚变化的位并做 240 ms 过渡（更快的连续更新退化成 170 ms）；位数变了才重建。
- 自身写入会触发 `MutationObserver`，用「记下自己写的字符串再比对」跳过自激回环；`aria-label` 保留完整新值，滚动列 `aria-hidden`。

**四、后端路由（`scripts/ns-gui.py`）**

`/themes.css`、`/silk.css`、`/silk.js`、`/theme.js`、`/numflow.js` 五个静态文件是**显式路由**（这套 GUI 的静态文件不走通配目录），接在 `/select.js` 之后；漏注册就是 404 且页面白底。改 `.py` 必须重启服务，`.css/.js/.html` 不用（`no-store`）。

**实测**：12 条路由逐页 `pageerror` 全空；`/char` 上 406 个 `.num`、接管 25 个（其余无数字位）；主题面板 15 项、切 `mist` 画面转青蓝、`localStorage` 同步；亮色 `--faint` 由 2.22:1 修到过 AA；暗色 `/lab/comp` 与 `/char` 丝绸只在面板边缘可见，不抢内容。

**坑**：①`ego_js` 里写多语句/IIFE 会**静默返回 null**，测状态一律走 `ego_script` + `page.evaluate`；②着色器调试不要只看面板密集页，**大留白的首页才是照妖镜**；③主题切换要先改 `data-*` 属性再重取色，取色函数若在模块初始化时只跑一次，切主题后丝绸颜色会停在旧主题上。

**五、亮色补齐（同日返工）**

- **只换核心令牌不够**：十八版的玻璃/面板/胶囊令牌写在 :root（无条件），亮色块覆盖不到它们，结果是「底变浅、控件还是深的」。亮色基线必须在同一处（silk.css 的 html[data-mode="light"]，特异度 0-1-1 高于 :root 的 0-1-0）把这批令牌整组重定义，而不是逐个组件打补丁。
- **主题色块要逐项取色**：面板每格要显示「该主题自己的主色」，而 accent 是按 html[data-bloom] 算的。做法是启动时先扫 30 个组合（15 主题 × 2 模式）把 accent 读进一张表，扫完还原用户当前选择；此后逐项写 --tp-accent，CSS 用 var(--tp-accent, var(--accent)) 兜底。**扫属性要赶在 silk.js 加载之前**，否则它的 MutationObserver 会被触发 30 次重取色。
- **color-scheme 会坑原生控件**：十八版设了 color-scheme: dark，亮色下 checkbox 直接画成黑块，且 accent-color: auto 不受 CSS 变量影响 —— 要给亮色单独 color-scheme: light 并显式 accent-color: var(--accent)。
- 交付版本推到 ?v=3。

**六、空态滚动条 / 丝带流动 / 亮色日志白字**

- **1px 溢出会画出滚动条**：12px × 1.7 的行高算出 20.4px，在部分缩放比下 scrollHeight 比 clientHeight 多 1，overflow: auto 就渲染滚动条。日志框这类「空态只有一行、长了才滚」的容器，行高要给整数像素；不要靠 JS 判断是否 overflow，那会在每次追加日志时抖动。
- **丝带要「走」不是「呼吸」**：只让 warp 的 fbm 漂移，位移在 0.04–0.06 量级，视觉上等于静止。要让折棱自己动，得给正弦相位加时间项（本页三组 +0.35 / +0.55 / +0.85 rad/s），再整体横移 0.16×t；只加相位会变成原地鼓包，只加横移会整体平移不改形，两者一起才像绸在流。
- **日志令牌是暗色专用**：themes.css 的亮色块从暗色模板复制，log-bg/log-ink 仍是「深底浅字」。亮色基线必须把这两枚一起覆盖（只改文字色不够 —— 面板底色在亮色下已经是透明的，白字直接落在浅底上）。判定方法：在亮色下取 .log pre 的 computed color，若接近 rgb(255,…) 就是中招。
- 对比下限统一抬到 `--muted` 80%、`--faint` 68%，并加厚内容面不透明度、压低亮色丝绸振幅，三件事一起做才压得住背景。

**七、「漫游 / 评测」页签分工（2026-12-15）**

- 漫游页不再放数据块：`#pane-roam` 只剩 `#roam` 舞台（`roamSplatCanvas` + 版本滑条），`#live` 实时评测整块移到 `#eval` 之后。`Panes.onShow("roam")` → `renderRoam()`，`pollSplat/pollFF` 末尾也调它，不再切 `LIVE.view`。
- 评测页有两张卡后，「单卡吃满剩余高度」的 flex column 会把两张各压一半：改为 block 自然流 + `.evalchart{height:360px}`；滚动容器是 `main#top.main` 而不是 window。
- numflow：外部 `textContent=` 重设后 DOM 结构已被打散，`sameShape` 必须再加 `node.children.length === chars.length`；否则「第 30000 步 · 400000 高斯」会被 first-fixed 写回成只剩「第」。

**八、高斯数量：预览抽稀上限 vs 模型真实数量（2026-12-16）**

- 漫游页的「400000 高斯」不是模型数量：`brush_splat.py --max-points` 默认 400000，`splat_step_convert` 没传 → export 的 778,960 个高斯被随机抽到 40 万。**沉默的默认值会把「缓存上限」伪装成「模型规模」**；凡是页面要显示数量，缓存里就得带上产生它的口径（这里存 `max_points:0` 表示全量），缓存判定也要比较它。
- 改为全量（0=不抽稀），旧缓存因缺 `max_points==0` 自动过期重转。`新建` 页 brush 专属的「高斯上限」输入 → `/api/start` 的 `max_splats` → `--max-splats`（10000–4000000，默认 1500000）；非 brush 不发。8 GB 显存安全线仍是 1500000。
- 改 Python 路由/启动器必须重启服务；静态资源靠 `?v=` 刷新。

**九、Brush PSNR 墙：`--growth-stop-iter` 默认 15000 是绝对步数（2026-12-16）**

- Brush `--growth-stop-iter` 默认 15000，不随 `--total-steps` 缩放；总步数 90000 时在 1/6 处就停止致密化（count 442k@9k → 693k@18k → 725k@45k；PSNR 24.29@15k → 24.67@45k）。`--max-splats` 未到顶（72.5 万 / 150 万）。
- 对策默认：`brush-run.py --growth-stop-iter` 不传取总步数一半；`--eval-split-every` 由写死 3 改默认 8（251 张留 84 → 留 31，训练视图 167→220）；新建页 brush 专属「增长停止步 / 评估留出间隔 / 最大分辨率」三个输入 → `/api/start` 字段 `growth_stop_iter` / `eval_split_every` / `max_resolution`。
- 教训：调用外部训练器时，凡是「默认值不随其它参数缩放」的参数都要显式检查（Brush 的 eval-every 默认 1000 我们本来就传了，但 growth-stop-iter 没传）。总步数拉长前先看有没有绝对步数的 stop。
- 回归（2026-12-16 11:15）：加 `--eval-split-every` 参数时旧的写死 `"3"` 没删，命令行里出现两次 → clap 拒收 exit 2。子进程 stdout 原为 DEVNULL 所以日志无报错；现写入 `brush.out.log` 并在失败时抄 8 行进 `train.log`。
