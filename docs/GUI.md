# 控制台 UI 开发规范

> 适用对象：任何要改 `scripts/gui/` 的人或 agent。
> 这份文档是**规则前置**（写之前先读，照着做就不会踩）；事故复盘在 [DEVELOPMENT.md](DEVELOPMENT.md) 的坑 44–61，两边对应关系在文末「坑对照表」。
> 现状版本：`style.css?v=113`、`app.js?v=66`、`source.js?v=13`、`panes.js?v=4`、`dock.js?v=2`、`glass.js?v=3`、`pointcloud.js?v=30`、`splat-view.js?v=11`、`home.js?v=3`、`char.js?v=15`、`char-info.js?v=13`。改任何前端文件都要同步升版号，见 §3。
> 间距与回弹规则见 §6.3 / §6.4（2026-12-05 统一：卡片 20/24、节奏 16、按钮 .94 + 420ms 回弹）。

---

## 1. 三条不能破的原则

1. **一个页面只有一个 h1**（顶栏 `品牌标记 + 场景工作台` / `+ 人物工作台`），分区标题一律 `<h2 class="h2">` 或 `.label`。页头再出现第二个大标题会立刻挤掉首屏内容。
2. **颜色、字号、圆角、时长只走令牌**（§4）。文件里不允许出现裸 `#hex`（品牌 SVG 描边除外）、不允许 `transition: all`、不允许用 `color-mix()` 拼不透明度（见坑 54）。
3. **每个可交互元素都要有 `:focus-visible` 与键盘路径**；动画一律在 `@media (prefers-reduced-motion: reduce)` 里退化成静态。

---

## 2. 文件分工

| 文件 | 职责 | 不要往里塞 |
|---|---|---|
| `index.html` | 骨架：顶栏（brand h1 / 四页签 dock / 数据集·GPU·状态）、常驻运行条、四个 `.pane`、评测页 | 内联样式、业务逻辑 |
| `style.css` | 全部样式。:root 令牌 → 基础组件 → 分页覆盖 → **文件末尾按「视觉N版」追加的覆盖段** | 新的颜色字面量 |
| `panes.js` | 分区切换（`is-on` / `hidden` / hash / localStorage）、`pane:show`、`pane:once` 钩子 | 量胶囊宽度（已交给 dock.js） |
| `dock.js` | 三处停靠栏（导航 / 数据来源 / 评测分组）共用的玻璃底 + 胶囊 + 悬停放大 | 任何页面业务 |
| `glass.js` | 卡片光标光斑、边框提亮、≤3.2° 倾斜 | 与业务状态耦合的东西 |
| `app.js` | 训练状态轮询、预览、日志、评测渲染、`enhanceSelect`、`openFFInRoam` | 分区切换（panes.js 的活） |
| `source.js` | 新建三段（数据集 / 单图 / 少图）的 HTML 与逻辑，懒挂载；单图与少图的可调参数也在这里 | 全局工具函数 |
| `splat-view.js` `pointcloud.js` | WebGL2 高斯查看器 / WebGL1 点云查看器 | DOM 布局 |
| `home.html` `home.js` | 开始页（`/`）：左侧打字机文案、右侧「人物 / 场景」两张入口卡、底部状态行。动效只在左半边 | 工作台的分区逻辑（那是 panes.js） |
| `char.html` | 人物工作台（`/char`）：与 `index.html` **同一套外壳**，三个页签「动作 / 骨架 / 重定向」；见 §13 | 场景模块的页签内容 |
| `char.js` `char-info.js` | 动作页签的三维播放（three.js + GLTFLoader + AnimationMixer）／骨架与重定向页签的数据填充（读 `/api/char/info`） | 外壳与页签切换（panes.js） |
| `fonts/` | 页面用到的字体文件（现为 `CascadiaMono.ttf`，371 KB）。`ns-gui.py` 按 `/fonts/` 前缀放行 | 散落的 ttf |
| `pc.html` `splat.html` `pick.html` `ff.html` | 独立页（点云、高斯、旧入口兼容） | 共用的样式（一律引 style.css） |

加载顺序固定：`panes.js` → `dock.js` → `glass.js` → `app.js` → `source.js`（后两者依赖前面的 DOM 与全局钩子）。

---

## 3. 改完必须做的三件事

1. **升 `index.html` 里的 `?v=`**：`style.css?v=NN` / `app.js?v=NN` … 只改 CSS 就只升 CSS 那一个。浏览器缓存 `no-store` 也救不了同 URL 的旧 DOM，不升版号会看到旧样式。
2. **用 `?r=<随便一个数>` 打开页面**：`http://127.0.0.1:8501/?r=97`。
3. **后端加路由**（只在新增前端文件时）：`scripts/ns-gui.py` 的 `do_GET` 是逐条 `if u.path == "/xxx.js"` 白名单，不是静态目录。新增 `foo.js` 必须同时加一条路由，否则 404 **静默失效**（坑 44）。`send_file` 默认 `Cache-Control: no-store`。

服务启动：

```powershell
cd D:\Document\Github\person-in-scene
.venv\Scripts\python.exe scripts\ns-gui.py --port 8501 --no-browser
```

---

## 4. 令牌

- **基础令牌**在 `style.css:4` 的 `:root`（`--bg-*` `--surface` `--ink` `--muted` `--line` `--accent` `--r` `--s1..--s5` `--dur-*` `--ease-*` `--veil-*`）。
- **深色玻璃层**在文件末尾的「视觉六版」段（`style.css:2203` 起）：`--lg-bg` `--lg-line` `--panel-solid` `--r-glass` `--pill-at` `--pill-w` `--dur-pill` `--ease-pill` `--spot-*` `--tilt-*` `--btn-grow` `--btn-shrink`。
- 间距只用 `--s1..--s5`（4/8/16/24/32），圆角只用 `--r` / `--r-sub` / `--r-card` / `--r-glass`。写死 `13px` 这种数就是下一次「间距不一致」的来源。
- 字号阶梯：11（微）/ 12 / 12.5 / 13（正文控件）/ 13.5（卡片标签）/ 15–16（分区标题）/ 大数字（`.pct` 用 `--display`）。不要再引入 14、17、18。
- 不透明度面板必须用 `--panel-solid` 实色打底，**不要靠 `color-mix` 把半透明叠到 99%**（坑 54，视觉上仍透字）。

---

## 5. 布局

- 顶栏 `topbar`：左 brand（h1）+ 中 dock 四页签 + 右 chips；`gap` 与内边距走令牌。
- 主区 `main` 单列，四个 `.pane` 互斥显示（`hidden` + `is-on`）。**没有侧栏、没有导轨**。
- 每个分区的第一层只放 `.card`。卡片默认 `display:flex; flex-direction:column`，让「列表/画布」吃满剩余高度，而不是靠 `min-height` 猜。
- **不要留大块空白**。三条检查法：
  1. 卡片在分区里要铺满可用高度（`flex:1 1 auto` + 内部子块 `flex:1 1 0`）；
  2. 日志、画布这类「越长越好」的块用 `flex:1 1 0`，**不要用 `auto`**（`auto` 会让它按内容撑到天上，坑 60）；
  3. 表单只有一屏字段时不要为了撑满而留空——让卡片按内容收高、在分区里居中。
- 单列两行的网格（评测 `bare` 模式）必须写全 `grid-template-rows: auto minmax(0, 1fr)`；只写一行会让第一行被反算成剩余高度，而画布 `min-height` 溢出压住列表（坑 56）。
- 有固定高度上限的滚动区（历史列表、日志）要同时定 `min-height`（够看见 2–3 行）与 `max-height`；缩略图墙这类「一屏整行」的用 JS 算整行高度（坑 55）。

---

## 6. 三件交互层

### 6.1 停靠栏与胶囊（`dock.js`）

- 结构：`<nav class="dock"><span class="tabpill" aria-hidden="true"></span><a …></a>…</nav>`，选中项加 `.is-on` 和 `aria-selected="true"`。
- 胶囊位置/宽度由 JS 写 `--pill-at` / `--pill-w`（像素），位移交给 CSS 的 `translate` 过渡；移动途中加 `.is-move` 做一次 `pillFlow` 拉伸（1 → 1.06 → .993 → 1），到位回弹。
- 悬停放大：按指针到各项中心距离 `1 + 0.08·e^(-d²/62²)`（`SPREAD=62`、`GROW=0.08`），当前项的放大量同时喂给胶囊，所以胶囊跟手一起呼吸。
- **胶囊一律绝对定位在 dock 的 padding box 上**：`.tabpill` 的 `top/bottom` 与 dock 的 `padding` 对应，否则会和栏边框贴成「双层胶囊」（坑 52）。三处 dock 都要跟着改。
- 不要为了「好看」给 dock 加内阴影/外发光；深色卡面上那圈外阴影看起来像折射。

### 6.2 卡片光斑与倾斜（`glass.js`）

- 事件委托在 `document` 上，rAF 里按卡片 rect 写 `--spot-x` / `--spot-y` / `--spot-a` / `--tilt-x` / `--tilt-y` 并加 `.is-lit`；移出时 `reset()` 归零。`MAX_TILT = 3.2`（度）。
- **倾角不要超过 4°**，只给小卡（`.figtile`）与大卡片的光斑；**倾斜只能在 `.is-lit` 上加 `transform`**——常驻 `transform` 会给卡片内的 `position:fixed` 浮层建包含块，下拉面板会跑到错误位置。
- 边框提亮用 `::before` + `mask-composite: exclude` 裁 1px 环，不要用 `box-shadow` 拼整串阴影令牌（坑 45）。
- `prefers-reduced-motion` 或 `pointer: coarse` 时整体跳过，不做任何光斑/倾斜。

### 6.3 按钮：按住收缩 + 松手回弹

- 三个变量相乘：`--grow`（hover 1.055）、`--press`（active `.94`）、`--bounce`（松手动画），
  `transform: scale(calc(var(--grow) * var(--press) * var(--bounce)))`——按下是「在放大尺寸上按压」，不是回到 1。
- `--bounce` 必须用 `@property { syntax: "<number>"; inherits: false; initial-value: 1 }` 注册，才能被 `@keyframes` 插值（未注册的自定义属性在动画里是逐帧跳变）。
- 松手回弹：`app.js` 在 `pointerup` / `keyup(Enter|Space)` 时给按钮加 `.is-bounce`，`animation: btnBounce var(--dur-rebound) var(--ease-out)`
  （0% 1 → 26% 1.03 → 54% .994 → 78% 1.005 → 100% 1），`animationend` 摘类。
  连点同一个按钮要先 `classList.remove` + `void el.offsetWidth` 强制重排，否则动画不会重播。
- **不要用内联 `style.transform` 做回弹**：会覆盖掉 hover / active 的缩放；只动自定义属性。
- 所有过渡用令牌（`--dur-rebound` 420ms / `--ease-rebound` / `--dur-press` 90ms），**旧规则特异性会压掉新规则**（坑 46）：
  改按钮缩放要同时检查 `.btn:hover:not(:disabled)` 这类旧选择器，必要时 `replace_all` 一起改，或在末尾覆盖段用同等特异性重写。
- 按钮高度统一 40px（`.btn.solid` 主按钮 240×40 或 200×40），圆角 999（胶囊）；禁用态只降透明度、不改尺寸。
- 同一套「按下 .94 / 松开回弹」也用在 `.dock > a`、`.dock > .tab`（乘 `--dock-s`）、`.srcThumb`、`.selopt`、`.iconbtn`（幅度 .97）。

### 6.4 间距节奏

- 卡片内边距统一 `20px 24px`（`.pane.is-on > .card`），不再按分区各写一套（原来 run 是 24 均匀、roam/eval 是 20/20/16、new 是 18/20/16）。
- 纵向节奏一律 16px：段与段之间只留 `margin-bottom: var(--s3)`，下一段 `margin-top: 0`（新建页 `.evalhead` 16 + `.seg` 16 叠成 32 就是这么来的）。
- 表单两列 `gap: 16px 24px`；按钮行 `margin-top: 24px`；列表头 `margin-bottom: 8px`；缩略图墙 `.drop` 内 `gap: 8px; padding: 24px`。
- 头部几何（topbar padding 10/18、gap 14、brand gap 9、dock padding 5/6、seg gap 3）是刻意调过的，不要在「对齐 4px 栅格」时顺手改掉。
- 新增时长令牌：`--dur-tint` 240ms（颜色/边框）、`--dur-shift` 320ms（阴影）、`--dur-card` 520ms（卡片位移/进度条）、`--dur-pane` 400ms（分区入场）、`--dur-rebound` 420ms（回弹）。不要在文件里再写裸毫秒。

---

## 7. 控件

- **页面上只要有 `<select>`，就必须加载 `/select.js?v=N`，且原生 `<select>` 一律 `display:none`。** 自绘下拉（`.sel / .selbtn / .selpanel`，面板底部 `--panel-solid` 实色）已经从 `app.js` 抽成独立脚本，全站共用一份；漏掉这一行就会掉回系统灰列表 —— `/lab/comp` 与 `/lab/align` 2026-12-10 都漏过，补上 `<script src="/select.js?v=3">` 才对齐 `/ff`、`/pick` 的样式。`visibility:hidden` 会露出系统灰列表，不行（坑 51）。
- **下拉选项文案不许重复**：后端 label 已经带数据集名（`360_room · 01:54`）时不要再拼一次，否则会出现「360_room · 360_room」「360_room · 01:54 · 360_room」（`comp.js` 里用 `lab.indexOf(m.dataset) < 0` 判重）。同名文件来自不同目录时补目录名，例如 `walk_fit_tex.glb · person2`，不要只显示 basename。
- 懒挂载出来的 `select` 不会被启动时那次批量增强覆盖：`select.js` 自带 `MutationObserver` 会同步 label 与展开中的面板，但给原生 `select` 加 `id`、给 `label` 加 `for` 仍然必须（坑 57）。
- 输入框/下拉统一高 38px、内边距 `0 12px`、圆角 10、边框 `1px solid var(--line)`、底色 `var(--field-bg)`、字号 13；数字框定宽 160。
- 表单布局：两列 `grid-template-columns: repeat(2, minmax(0, 1fr))` + `gap: 12px 18px`；字段名在控件上方（`label` 单独一行）；主按钮与次按钮同一行，主按钮固定宽、次按钮右对齐、最小宽 110。
- **文案**：不要在控件旁堆「选数据来源 → 起任务」这类小字说明；状态提示只留一句、能随状态变化的那句。禁止 `eyebrow` / 全大写小标签 / 中黑点串（`·` 夹在句子中间）/ 箭头贴在链接文字后面。

---

## 8. 可访问性与退化

- `html, body { overflow-x: clip }`（`style.css:104`），任何横向溢出都不该出现；新块先在 1256×774 量一遍。
- `:focus-visible` 默认 `outline: 2px solid var(--ink); outline-offset: 2px`；深色区用 `var(--accent)`。
- 分区切换同时改 `hidden`、`is-on`、`aria-selected`、`aria-current`；纯装饰元素加 `aria-hidden="true"`。
- 动画全部有 `prefers-reduced-motion` 退化；`glass.js`/`dock.js` 里还要处理 `pointer: coarse`。

---

## 9. 自检清单（提交前跑一遍）

```bash
# 1) 规范 lint：两个文件一起传，FF html 单独跑（混跑会误报）
node C:/Users/SongDonghan/.dsh/skills/hallmark/scripts/sloplint.mjs scripts/gui/index.html scripts/gui/style.css
node C:/Users/SongDonghan/.dsh/skills/hallmark/scripts/sloplint.mjs scripts/gui/ff.html
# 2) 语法
node --check scripts/gui/app.js && node --check scripts/gui/source.js && node --check scripts/gui/dock.js && node --check scripts/gui/glass.js && node --check scripts/gui/panes.js
# 3) 后端
.venv/Scripts/python.exe -m py_compile scripts/ns-gui.py
```

目视（浏览器 1256×774，`?r=N`）：

1. 四个分区各截一张，检查：分区铺满、无横向溢出、卡片底边不出屏、无半截图；
2. 切页签看胶囊移动是否拉长回弹、位置是否与选中项等宽等高；
3. 悬停卡片看光斑与 2–3° 倾斜、移出是否复原；悬停按钮看放大、按下看「在放大上压」；
4. 下拉面板是否实色、是否盖住应盖住的层；tab 键走一遍焦点环。

量测（浏览器控制台）：

```js
getComputedStyle(document.querySelector(".card")).borderRadius
document.querySelector('.dock [aria-selected="true"]').getBoundingClientRect()
document.querySelector(".tabpill").getBoundingClientRect()   // 两者应等宽等高、位置差 == dock padding
document.querySelectorAll("select").forEach(s => getComputedStyle(s).display) // 全 none
```

切页签必须 `dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true}))`；`a.click()` 对部分元素无效。少图/单图分段是懒挂载的，要先点「新建」再点分段。

---

## 10. 提交

- 版本号升过、docs 更新过、sloplint 0 FAIL，再提交。
- 本机 git 传输不可用（schannel `SEC_E_NO_CREDENTIALS` / openssl `Connection was reset`），推送走 `.tmp/fixpush2.py`：从本地 HEAD 取 tree → 逐 blob 上传 → 建 tree/commit → 移动 ref → 本地对齐。**`PUSH_PARENT` 必须传远端当前 tip**，否则 422 Parent SHA does not exist；161 个 blob 约 4 分钟，必须后台跑。
- git 传输恢复后这段可以删掉，改用普通 `git push`。

---

## 11. 坑对照表

| 症状 | 根因 | 坑号 |
|---|---|---|
| 新加的 js/css 404，控制台无报错 | `ns-gui.py` 白名单未加路由 | 44 |
| 整条 `box-shadow` 失效 | 在 box-shadow 里拼 `--lg-shadow` 这类整串阴影令牌 | 45 |
| 新按钮缩放不生效 | 旧 `.btn:hover:not(:disabled)` 特异性更高 | 46 |
| 去掉页头 h1 后版面错位 | runstrip 压卡片 / 历史列表撑高 / 评测画布没吃满 | 47 |
| 下拉露出系统灰列表 | 用 `visibility:hidden` 藏原生 select | 51 |
| 胶囊和栏边框像双层 | 胶囊没落在 padding box 内 | 52 |
| 悬停放大的按钮被裁 | 容器 `overflow` + 无内边距 | 53 |
| 面板仍透出底下的字 | 用 `color-mix` 叠不透明度 | 54 |
| 缩略图墙底部总被切一半 | 高度没按整行算、列表有 `min-height` | 55 |
| 评测列表压住 x 轴标签 | 单列网格只写了一行 `grid-template-rows` | 56 |
| 懒挂载的 select 仍是原生 | 批量增强只跑了一次 | 57 |
| 单图选图后图片压住操作行 | `.drop` 没长高也没裁剪 | 58 |
| 日志卡撑到天上 / 下半截空 | flex 用了 `auto` 而不是 `0` | 60 |
| 松手后按钮不弹 / 只有第一下有效 | `--bounce` 没注册成 `<number>`，或没强制重排 | 61 |
| 回弹把 hover 放大顶掉 | 用内联 `style.transform` 写回弹 | 62 |
| 量 `:active` 缩放永远读到 1 | 按钮处于 disabled，伪类不生效 | 63 |
| 两段之间空 32px | 上一段 `margin-bottom` 与下一段 `margin-top` 叠加 | 64 |
| 满屏页总多出 48px 滚动 | `body` 的 `padding:24px` 与 `min-height:100dvh` 相加 | 65 |
| 中文副标题提前换行 | 用 `ch` 量中文宽度 | 66 |
| 入口卡标签被 lint 判 F63 | 用 `·` 连排标签，改成顿号 | 67 |
| 新字体静默回退成系统字体 | 字体没拷进 `scripts/gui/fonts/`、或 `/fonts/` 路由没放行 | 79 / 84 |
| 竖排字段里的下拉高得离谱 | 横排的 `flex: 1 1 240px` 在 column 字段里 basis 变成了高度 | 90 |
| 打字换词时下方内容上下跳 | 两行文案的 `min-height` 仍按一行算 | 85 |
| 人物页签把场景页签的选中态顶掉 | 两个页面共用了同一个 localStorage 键 | 86 |
| 人物页和场景页长得不一样 | 人物页自己另写了一套外壳/页签样式 | 87 |
| 重定向页卡片悬在顶部、下面空一片 | 内容少的 pane 没做垂直居中 | 89 |

---

## 12. 开始页（`/` 与 `/ws` 两条入口）

路由分工（都在 `ns-gui.py` 的 `do_GET` 白名单里）：

| URL | 文件 | 说明 |
|---|---|---|
| `/` | `home.html` | 开始页：选「人物」还是「场景」 |
| `/ws`（`/index.html` 同源） | `index.html` | 场景工作台（新建 / 运行 / 漫游 / 评测） |
| `/char` | `char.html` | 人物工作台（动作 / 骨架 / 重定向），外壳与场景工作台同构，见 §13 |

- 两条路线都**必须能回到开始页**：`/ws` 顶栏右侧 `.homeBack`（「← 开始页」），`/char` 页头同样是「← 开始页」指向 `/`。开始页不是一次性 splash，用户随时可以回。
- 开始页按「左侧文案 + 右侧两张卡」两栏；`.homeTop` / `.homeGrid` / `.homeFoot` 三行用同一个 `width:min(1120px,100% - 2*clamp(24px,5vw,72px))` + `margin:0 auto`，**左边缘才会对齐在一条线上**（实测都在 x=68）。
- `.home-body{padding:0}` 不能省：`body` 在 `style.css:108` 有 `padding:24px`，不覆盖会让 `min-height:100dvh` 溢出 48px（坑 65）。
- 标题字是 **Cascadia Mono**（`/fonts/CascadiaMono.ttf`，371 KB，从 `C:\Windows\Fonts\CascadiaMono.ttf` 拷进来，`@font-face` 在 style.css 末尾）。等宽字体宽度可预测，字号就能用容器宽度反算：`.homeLeft{container-type:inline-size}` + `.homeType{font-size:min(104px, calc(100cqw / 7.4))}`，7.4 ≈ 最长词「Gaussian」8 字符 × 每字符 0.6em 再留一点余量。1256 宽下算出约 104px（被上限夹住）。
- 一行放不下就**按词换行成两行**（`white-space:normal` + `overflow-wrap:normal` + `text-wrap:balance`）：实测「3D Gaussian / Splatting」在「Splatting」前断开，不会把单词从中间切开（`overflow-wrap:anywhere` 才会切词，禁用）。
- 因为最多两行，`.homeType` 的 `min-height` 必须是 **两行**（`calc(2 * 1.14em)`）：只留一行高度时换词会上下跳，右侧卡片也跟着抖（坑 85）。
- 打字机动效只在 `home.js` 一处：逐字母打出 `(150 - 62*t²) ± 10`ms（t 为进度，起手慢、越打越快）、整词停 `2400–2850ms + 22ms/字符`、逐字母删回 `(54 - 16*t) ± 5`ms、删空停 640ms、每轮起手 620ms。光标 `.homeCaret` 是 `inline-block`（`width:4px`、`height:.84em`、`vertical-align:-.04em`），跟在最后一个字母后面，打字时加 `.is-typing` 停闪。
- `prefers-reduced-motion: reduce` 下只显示第一个词、光标 `hidden`，不做逐字母动画。
- 右侧卡片只用现成的卡片材质与按钮级反馈（`translateY(-2px) scale(1.012)`，按下 `.985`），不另做一套动效。卡里只有一个大标题加一枚 SVG 箭头（不能写成 `→` 文本，会被 sloplint F63 判「箭头粘在标签上」）。
- 排版只留三样东西：大写化后的技术名、一句说明、两张卡。页头的小字标签、卡片下的标签串、标题下面那句副标题都去掉了；页面标题用 `.homeSr` 视觉隐藏，留给读屏。

### 12.1 共享元素转场

- 全局 `@view-transition { navigation: auto }`（style.css 末尾），三页共用同一份样式，跨文档转场自动生效。
- 具名 morph：`.modcard[href="/char"]` 与目标页 `.chrStage` 共用 `view-transition-name: mod-char`；`.modcard[href="/ws"]` 与工作台 `.app` 共用 `mod-scene`。点卡进页时是那张卡长大成目标容器，回来时反向缩回。
- 时长：根节点淡入淡出 300ms `--ease-out`，卡片 morph 460ms `--ease-spring`（比淡入慢一点才看得出是同一个东西）。`prefers-reduced-motion: reduce` 下全部 `animation: none`。
- 转场伪元素的动画样式由**目标页**的 CSS 决定：调试时想放慢，必须把 override 写进 style.css，写在旧页面的 `<style>` 里对跨文档转场无效（坑 82）。
- 副标题宽度用 `max-width:32em`，**不要用 `ch`**：中文单字比 `0` 窄，`40ch` 实测只到 ~320px 就提前换行（坑 66）。
- 底部状态行复用 `/api/state`：数据集条数、GPU 名 + 显存占用、就绪 / 训练中；15s 轮询，失败显示「未连接」。它只是状态，不放「现在能干什么」这类说明。

---

## 13. 两个工作台同构（场景 / 人物）

场景工作台（`/ws`）与人物工作台（`/char`）**共用一套外壳**，只换页签与 .pane 内容。加人物功能时不要另起一个页面，直接加页签。

### 13.1 结构对齐

两边都是：`.app > header.topbar`（brand + h1 品牌名 + `nav.topnav.dock` 页签 + `.topright` 的「← 开始页」/ 计数 chip / GPU chip / 状态点）→ `main.main > section.pane[data-pane]`。页签按钮统一 `<a class="tab" data-ptab="xxx" href="#xxx">`，由 `panes.js` 枚举（不再写死 NAMES 数组，坑 87）。

| | 场景工作台 | 人物工作台 |
|---|---|---|
| 页签 | 新建 / 运行 / 漫游 / 评测 | 动作 / 骨架 / 重定向 / 评测 |
| 数据源 | `/api/state` `/api/runs` … | `/api/char/info`（骨骼 / 顶点 / GLB 时长，见 §13.2） |
| 顶栏 chip | `N 数据集` | `N 动作` |
| localStorage 键 | `ws.pane` | `ws.char.pane`（`body[data-pane-key]`） |

### 13.2 `/api/char/info`

`scripts/ns-gui.py` 里的 `char_info()`，5 秒缓存，返回三段：

- `rig`：读 `data/anny/rig-rest.npz`（`allow_pickle=True`，键 `vertices/faces/labels/parents/heads/tails/bone_indices/bone_weights`）→ 骨数 104、顶点 13,718、三角面 27,420、每顶点 9 影响、尺寸 `[0.99, 0.42, 1.67]`。
- `bones`：104 个骨名，直接铺成 .rigbones 网格。
- `clips`：扫 `data/anny/{dance_hiphop,walk,idle_fight}.glb`，**解析 GLB 的 JSON chunk**，用 `accessors[sampler.input].max/count` 拿时长与关键帧数（不用 Blender 重开，坑 88）；源文件按 `data/mixamo/<key>_noskin.fbx` 配对。

### 13.3 三个页签的排版

- **动作**：卡片吃满视口高度（`.pane[data-pane="clips"].is-on{flex:1 1 auto}`），里面 `.chr` 是 `minmax(0,1fr) auto` 两行——舞台吃剩余高度、控制条固定在底部。舞台 `min-height:300px`，三维画布用 `ResizeObserver` + `pane:show` 双重触发重算（页签隐藏时画布尺寸是 0）。
- **骨架**：5 个统计格（骨/顶点/三角面/影响/尺寸）+ A-pose 说明 + 104 骨网格，内容长，页面正常滚动。
- **重定向**：一张动作表（源文件、时长、关键帧、GLB 大小）+ 三行流程说明（读静止矩阵 → 求旋转增量 → 写回导出）。内容少，pane 用 `justify-content:center` 垂直居中，否则卡片孤零零悬在顶部（坑 89）。
- **评测**：IoU 统计格 + 逐帧柱状图 + 叠图核验 + 围度网格，见 §16。

动作页签里有两处控件值得单说：

- **「舞蹈 / 走路 / 待机」不是三个按钮，是第二组分段胶囊**：`.chrClips.seg.dock` + 三个 `button.tab[data-clip]`。选中态用 `is-on` + `aria-selected`（不是 `.solid`），dock.js 的 MutationObserver 盯着这两个属性，胶囊才会滑过去。
- 工具行里的「暂停 / 隐藏 / 显示」是**只要回弹、不要放大**的按钮：加 `.quiet`（`--btn-grow: 1`），悬停尺寸不动，按下仍有 `--press` 与松手 `--bounce`（坑 61 那套）。

### 13.4 文案

- 不要在页面上写「已修复」「已验证」这类结论；数字都来自 `/api/char/info` 的实测返回值。
- 表里的动作名用中文（舞蹈 / 走路 / 待机），文件名用 `.rtFile` 等宽显示。

---

## 14. 新建页的可调参数（单图 / 少图）

三个分段现在都按「能改的都摆出来」做，参数直接进请求体，后端再拼成命令行；不传就退回脚本默认值。

### 14.1 数据集（原「已有数据集」）

沿用 `#fModel`、`#fIters`、`#fRes`、`#fPrev`、`#fAll`、`#fLive` —— 这些本来就有，只是分段名从「已有数据集」缩短成「数据集」。

### 14.2 单图（`source.js` 的 `SINGLE_HTML` / `mountSingle`）

| 控件 | 请求字段 | 传给 `ff-init.py` | 默认 |
|---|---|---|---|
| 分辨率 | `resolution` | `--resolution` | 192（256 更细、更吃显存） |
| 高斯数 | `points` | `--points` | 200000 |
| 前景占比 | `fg_ratio` | `--fg-ratio` | 0.85 |
| 阈值 | `threshold` | `--threshold` | 25 |
| 分块 | `chunk` | `--chunk` | 8192 |
| 种子 | `seed` | `--seed` | 0 |
| 环绕视角 | `views` | `ff-views.py --views` | 24（8–64） |
| 微调步数 | `iters` | `splatfacto --iters` | 1500 |
| 不抠背景 | `no_bg` | `--no-remove-bg` | 关 |

后端 `ff_start(image_name, data_b64, opts)` 逐项校验，参数不是数字就返回「参数不合法」，不会起进程。`ff_refine` 另外收 `views`（钳在 8–64）。

### 14.3 少图（`FEW_HTML` / `mountFew`）

| 控件 | 请求字段 | 说明 | 默认 |
|---|---|---|---|
| 迭代 | `iters` | splatfacto 总步数 | 3000 |
| 预览步长 | `preview_every` | 每多少步存一次预览（`--steps-per-save`） | 500 |
| 分辨率 | `res_scale` | 训练图像下采样比例 | 1.0 |

没传 `preview_every` 时后端仍按「迭代的三分之一、最少 200」兜底，老调用方式不变。

### 14.4 排版

- 参数在 `.srcOpts` 里：`grid-template-columns: repeat(auto-fit, minmax(104px, 1fr))`，字段名在上、控件在下，一屏放 8 个字段不换行。
- **竖排字段里的自绘下拉必须显式给 `height: 38px` 和 `flex: 0 0 auto`**：`.srcRow .sel{flex:1 1 240px}` 是给横排写的，在 column 字段里那个 240 会变成高度，字段一下被撑到 264px（坑 90）。
- 新增的 select 是懒挂载出来的，要自己调一次 `window.enhanceSelect(sel)`，否则会掉回原生灰列表（坑 57）。

## 15. 体型两版：标准 / 本人

- 动作页工具行多一组分段胶囊 `#chrBody`（`标准` / `本人`），排在「动作」胶囊后面、速度前面，和页签共用 `.seg.dock` 的胶囊逻辑。切过去只是换 GLB：`/anny/dance_hiphop.glb` → `/anny/dance_hiphop_fit.glb`，三套动作各有一份 `_fit` 版本，骨架都是同一套 104 骨，所以动作不中断。
- `char.js` 里 GLB 缓存键带体型后缀（`dance_hiphop@fit`），来回切不会重复下载；顶栏 meta 在本人版会多出「按本人量测」。
- 骨架页多一块「按本人量测（`fit-person2.json`）」：身高 1.80 m / 肩宽 33.4 cm / 髋宽 19.0 cm / 拟合残差 5.2%。数据来自 `/api/char/info` 的 `fit` 字段；没有 `fit-person2.json` 时整块 `display:none`，不写占位数字。
- 后端 `char_info()` 只读磁盘：`fit-person2.json` 的 phenotype、残差、11 段模型长与目标长，外加 `anny-fit.glb` 的大小。拟合重跑后刷新页面就变。

## 16. 评测页（轮廓 IoU / 叠图 / 围度网格）

第四页签 `data-ptab="eval"`，把 `person-posefit.py`（逐帧姿态 + 衣服壳，接替早先的 `person-iou.py`）与 `anny-girth.py` 的产物搬上面：120 帧轮廓 IoU 曲线、叠图核验、6×6 围度网格。

### 16.1 数据来源（都在 `/api/char/info` 的 `eval` 字段里）

| 来源文件 | 内容 | 页面上长成 |
|---|---|---|
| `data/anny/iou-person2.json` | `iou` 数组 120 个值 + `iou_mean_clean` / `clean_frames` / `truncated` / `thickness_m` / `jointfix` | 均值（干净帧）0.7992 / 全帧均值 0.7810 / 最高 0.8679 / 最低 0.6898 / 缺口 0.0508（判据 0.85 减干净帧均值）+ 柱状图，触边帧柱与缩略图都压暗 |
| `data/anny/iou/*.png` | `--overlay` 输出的叠图（白=mask，黄=模型剪影） | 左侧大图 + 右侧缩略图网格 |
| `data/anny/fit-person2-girth.json` | `cells`（muscle × weight 36 点）+ `chosen` + `note` | 围度矩阵表 + 高亮选中格 + 两段说明 |

`eval` 字段整体为 `null` 时整页退化成「还没有评测产物」，不显示 0 或占位数字。

### 16.2 排版三条硬规矩

- **图表容器必须写死高度**：`.card` 是固定高度的 flex 列，`.iouChart{height:140px}` 会被 flex-shrink 压成 1px——改成 `flex: 0 0 140px; min-height: 140px` 才立得住。
- **同理 `.rtWrap` 要 `flex: 0 0 auto`**，否则围度表被压成 0 高、整块消失。
- **卡片高度按页面分开**：`.pane[data-pane="eval"].is-on > .card{flex:1 1 auto}` 是场景评测页要的（画布吃满分区），但人物评测的内容（曲线 140 + 叠图 425 + 围度表）本来就超一屏，照搬会让卡片定高、大图从底框漏出去。所以用 `body[data-pane-key="ws.char.pane"]` 把人物页改回「卡片按内容长、整页滚」，场景页不受影响。
- **叠图区是横向两段**：`.iouViewer{display:flex}`，大图 `.iouBig` 固定 `width:228px`（图是 9:16），缩略图区 `flex:1 1 auto` + `grid-template-columns: repeat(auto-fill, minmax(76px,1fr))`。把大图塞进 grid 的 `1fr` 列会在两侧留大片空白。

### 16.3 缩略图标签

76px 宽放不下「第 1 帧 · 0.802」，截断成「第 1 帧 · 0.」就白做了。所以拆成两处**绝对定位覆盖在图上**（不再占一行）：

- 左上 `em.num`：帧号，9.5px + `--thumb-chip` 底。
- 底部 `span.num`：IoU 三位小数，背景 `linear-gradient(to top, var(--thumb-scrim), transparent)`。

两个颜色都是令牌（`--thumb-scrim` / `--thumb-chip`），写在 `style.css` 的 `:root` 里——sloplint 会因「colour literal outside tokens」直接判 FAIL。

### 16.4 重跑

``.venv/Scripts/python.exe scripts/person-posefit.py --overlay data/anny/iou` 之后刷新页面就变；`data/` 在 .gitignore 里，所以仓库里没有叠图，克隆后先跑一次脚本才能看到图（`#iouBig` 的 `src` 是占位的首帧，缺图时 JS 会把它 `display:none`）。

### 16.5 口径：干净帧均值、衣服壳、截断帧

- **判据看「干净帧均值」，不是全帧均值**。120 帧里 76 帧的 mask 触到画面上/下/左/右边缘（脚或头顶被裁），而 `align_to_mask` 是按 mask 的 bbox 高度归一的，被裁过的帧会系统性错标度。脚本把触边帧记进 `truncated`，页面把它们的柱子和缩略图压暗（`.iouBar.is-cut{opacity:.3}` / `.iouThumb.is-cut img{opacity:.55}`），并把「干净帧均值 + 干净帧数」单独列成第一格。
- **壳的厚度是扫出来的，不是拍的**：躯干 20 / 手臂 40 / 腿 20 / 头 50 mm。8 帧干净样本上不套壳 0.7341、套壳 0.7798；躯干再厚会掉（`align` 按 mask 高度归一，壳一厚整体被等比压瘦，躯干反而填不满）。
- **不传 `--thickness` 时走 `DEFAULT_THICKNESS`**，靠 `args.apply_shell` 判断戴不戴壳；只有 `--no-thickness` 是零厚度。曾经把判断写成 `if args.thickness`，结果默认值那次跑出来壳没生效、数字和上一版一模一样。
- **骨骼点对关节修正（jointfix）是这一版的主要来源**：`pose_mesh` 只保骨方向、不保关节位置，髋部骨点与三角化关节差 0.33 m。按蒙皮权重把关节残差摊到顶点上（强度 0.5、缺失骨沿 parents 链继承），120 帧全量把全帧均值从 0.7638 抬到 0.7810，干净帧 0.7741 → 0.7992，首次出现单帧 0.8679。
- **柱状图的纵向映射**是 `IOU_LO=0.55` / `IOU_HI=0.86`（早先 0.40/0.90 时所有柱子挤在顶部、看不出差异），`is-hi` / `is-mid` / `is-lo` 的分档阈值仍是 0.78 / 0.62。
## 17. 体型第三版：贴图（照片贴脸）

- 动作页体型胶囊从两格变三格：`标准` / `本人` / `贴图`（`data-body="std|fit|tex"`）。`char.js` 的 `urlFor` 按体型拼后缀：`std` 空、`fit` → `_fit`、`tex` → `_fit_tex`；缓存键仍带 `@` + 体型，来回切不重复下载。
- 贴图版顶栏 meta 追加「· 照片贴脸」，骨架页的「按本人量测」块不变。
- `/anny/` 前缀路由早就在 `ns-gui.py` 里放行，新增 GLB 不用改后端。
- 文件对照：`/anny/dance_hiphop_fit_tex.glb`、`walk_fit_tex.glb`、`idle_fight_fit_tex.glb`（各 5 MB 上下；`data/` 在 .gitignore 里，克隆后要自己跑一遍导出）。

### 17.1 渲染上必须改的一处

贴图模型身上会出现一片细密点阵。**不是贴图错，是自遮挡阴影**：模型 8 万个分裂顶点，`o.receiveShadow = true` 让身体吃自己的深度图，PCF 软阴影就在皮肤上撒点子；把灯关掉（`key.castShadow=false`）点子仍在，因为 `shadowMap.enabled` 与 `receiveShadow` 都还开着。

修法：模型只投影、不收影 —— `o.castShadow = true` 但 `o.receiveShadow = false`，地面 `floor` 照旧收影；另补 `key.shadow.bias = -0.0006` / `normalBias = 0.02` 兜底。改完 `tex6.png`、`tex7-walk.png` 两帧都干净。

### 17.2 已知局限

- 只有**正面头部**有照片，后脑、脖颈、身体全是图集左侧那条 48 px 肤色条；转到背面是光头皮 + 肤色，不是头发。
- 头顶有一圈照片投影接缝（头部顶点按「法线朝相机」筛出来，筛选边界与照片边缘不重合）。




## 18. 评测页加「像不像」：人脸嵌入余弦

第四页签中间多一块：**余弦（对齐脸宽）0.4906 / 改头形前 0.4043 / 头形 sx 1.03、sz 1.06 / 贴图天花板 0.974**，下面一条 0~1 的横条，填色是余弦、虚线是判据（0.363），再一行文字解释怎么读。

数据来自 `scripts/person-face-score.py` → `data/anny/face-score.json`，`char_eval()` 读成 `eval.face`，`char-info.js` 的 `paintFace()` 画。没跑过脚本就只留一句「跑 … 后这页会自动出现」。

### 18.1 为什么不是 insightface / ArcFace

本机 `.venv` 没有 pip、也没有 onnxruntime，装 insightface 要拉 280 MB 的 buffalo 包还得编译。改用 **OpenCV 自带的 SFace**（`sface.onnx`，37 MB；`cv2.FaceRecognizerSF` + `cv2.FaceDetectorYN`，OpenCV 5.1 原生支持），同一人阈值 **0.363** 是官方口径，不同人典型 0.0–0.3。模型放 `data/models/`（`data/` 被 .gitignore 忽略，克隆后要自己下）。

### 18.2 四个数怎么读

- **余弦（对齐脸宽）**：照片正脸 vs three.js 渲染出来的贴图头，各取一次嵌入算余弦；两边都先缩放到「脸宽 = 照片脸宽」，再比。这是「像不像」本身。
- **改头形前**：同一套口径、头没捏之前。两个数放一起才看得出这一版动了什么。
- **头形 sx / sz**：头组顶点的横向/纵向缩放，来自 `data/anny/head-morph.json`。
- **贴图天花板**：把图集里那块脸缩回照片尺寸再和照片比。它衡量**贴图管线**有没有把人弄丢，与网格无关。

**这次实测：天花板 0.974、改头形前 0.404、改完 0.491。** 贴图没丢人，掉分全在**网格头形**（Anny 通用头比本人短一截），所以瓶颈是头部形状拟合，不是分辨率——图集从 768 宽提到 1079 宽，余弦反而 0.2529 → 0.2298。

!旧版记的 0.2529 是「不锁脸宽」口径，同一张渲染图脸宽 85~430 px 时余弦能从 0.31 摆到 0.38（见 18.5），所以那一版和现在这一版不能直接比。

### 18.3 指标灵敏度（判断 0.25 到底多差）

脚本顺手把照片自己折腾一遍再自比，写进 `calib`：

| 处理 | 余弦 |
| --- | --- |
| 原图自比 | 1.000 |
| 缩到 120 px 再放大 | 0.678 |
| 高斯模糊 σ=2 | 0.942 |
| gamma 0.7 | 0.991 |

0.25（旧口径）比「120 px 缩略图」那一档还低一大截，属于肉眼也认不出的程度，不是算法敏感。

### 18.4 横条的写法

`.faceMeter` 是 `position:relative` 的 10 px 圆角条，`.faceFill` 按余弦铺宽、`.faceMark` 是 `border-left:1px dashed` 的判据线（`left: 36.3%`），标签 `<em>` 绝对定位在线上方。和 IoU 柱状图一个思路：一眼看出差距，不用读四个小数。

### 18.5 脸宽必须锁住

同一张渲染图，只在检测前把它缩放到不同倍数，余弦就变了：

| 检测到的脸宽 | 余弦 |
| --- | --- |
| 85 px | 0.3665 |
| 112 px | 0.3819 |
| 166 px | 0.3769 |
| 238 px | 0.3382 |
| 306 px | 0.3087 |

换句话说，**不锁脸宽就没有跨版本可比性**。`person-face-score.py` 现在会把渲染图缩放到照片脸宽（116 px）再取嵌入，写进 `matched`；页面上显示的就是这个数。

## 19. 新建页：选数据集，一条命令出全套 GLB

顶栏第五个页签「新建」。表格列 `data/ns` 下每个数据集做到哪一步（图数 / 相机 / mask / 关节 / 3D / 产物个数），
行尾两个按钮：

- **生成 / 重跑** → `POST /api/char/build {name}`，后端起 `scripts/person-build.py --name <名字>`，
  日志写 `data/anny/build-<名字>.log`；前端每 1.5 s 轮询 `GET /api/char/build?name=`，把日志尾巴铺到页脚的 `pre.newLog` 里，跑完补一行 `[退出码 0]` 并刷新表格。
- **打开**（只有产物存在才出现）→ `/char?person=<名字>#clips`。

排序不是按字母：已经有 mask / 关节 / 3D / 建过的人排前面。`data/ns` 里还躺着 `360_*`、`db_*`、`tanks_*` 这些场景数据集，
一路排下来十几行，人物数据集得先看见，旁边一行小字说明这些场景集点生成只会白跑一遍分割。

### 19.1 换一个人看

`char.js` 认 `?person=`：默认（不传或 `person2`）还是 `/anny/dance_hiphop.glb` 那套；
别的人走 `/anny/<名字>/<clip>_fit_tex.glb`。新建出来的产物只有本人版和贴图版，所以

- 体型段锁在「贴图」，标准 / 本人两个按钮 `disabled`（点了就是 404）；
- 骨架 / 重定向 / 评测三页先 `hidden`——它们的数据（`rig-rest.npz`、`iou-person2.json`、`face-score.json`）只有 person2 那一份，
  换个人看就是错的数字，宁可不给；
- 打开链接必须带 `#clips`：`panes.js` 会把上次停的页签记进 localStorage，不带的话点「打开」可能落在「新建」上。

### 19.2 两个排版细节

- 数据集有十几行，`#pane-new .rtWrap` 给了 `max-height: 320px` 自己滚，日志钉在下面，不用先滚完整张表才看得见进度。
- 日志框 `.newLog` 高 260 px、`white-space: pre-wrap`、`word-break: break-all`（Blender 的路径很长），跑的时候自动滚到底。


## 20. 评测页「围度」：一列锁体重、一列放开解

同一张卡片（`scripts/gui/char-info.js` 的 `paintBody`）读 `data/anny/body-person2.json` 与
`data/anny/body-person2-w035.json`，三格数字 + 七行围度：

| 格 | 读什么 |
| --- | --- |
| 剪影 IoU | `0.7738 / 0.8389`，左边锁体重、右边放开解 |
| 体型 muscle / weight | 锁定时用的 phenotype（本例 0.25 / 0.35） |
| 衣服厚度 | 锁定后浮出来的壳：躯干 30 / 臂 45 / 腿 60 / 头 45 mm |

表格两列并列：**剥掉衣服 · 锁体重**（主结论）和 **放开解**（反面教材），第三列是差。
放开解那列是「把羽绒服算进身体」的体型——胸 97.2、腰 99.9 cm，比本人粗一圈；
两列之间的差（腰 +24 cm）就是这套剪影定不了的部分，卡片底下写明了要定死只需量一次体重或腰围。

读的时候记住一件事：**这不是误差，是解不唯一**。厚度和体型在剪影里互相替代，
所以别指望靠调参把两列调到一样。

## 21. A6 头形：Anny 的头比本人短，只缩不转

评测页「像不像」那块的四格数字换成 **0.4906 / 0.4043 / 1.03 · 1.06 / 0.974** 之后，就是 A6 的结果：把 Anny 的通用头按本人**横向 ×1.03、纵向 ×1.06**，余弦从 0.4043 抬到 0.4906，跨过 0.363 判据。

### 21.1 为什么只有两个缩放

第一版把 yaw/pitch/roll 和位移也放进了参数，拟合出来的 roll 是 6.8°——渲染一看，脸在头上歪着。原因：UV 是**按当时姿态把照片烘进去**的，静止头一旦被转动/平移，照片里的脸就跟网格对不上，摆正之后整张脸在头上偏一个角度。所以定稿只保留 **sx / sz 两个纯形状缩放**（脖子处按 z 线性过渡）。

### 21.2 目视守门是必须的

| sz | 余弦（锁脸宽） | 目视 |
| --- | --- | --- |
| 1.00（原样） | 0.4043 | 正常 |
| 1.03 | 0.4079 | 正常 |
| 1.06 | 0.4972 | 正常 |
| 1.15 | 0.7712 | **脸缩成头上一小块、下巴一圈纹理撕裂** |
| 1.24 | 0.8369 | **同上，更明显** |

顶点外扩会让贴图在垂直方向被拉开，脸上出现缝合线；检测器框到的是那块小脸，再放大到 116 px 后与照片的模糊程度撞上，余弦虚高。**所以这一项永远要配着看图**：脸要占满头宽、贴图不能裂。定稿取 (1.03, 1.06)，是「余弦涨了、画面上看不出破」的最优点。

重跑：

```bash
.venv/Scripts/python.exe scripts/person-head-morph.py --scale 1.03,1.06
.venv/Scripts/python.exe scripts/person-face-tex.py --rig data/anny/rig-fit-head.npz \
  --out data/anny/face-uv-head.npz --atlas data/anny/face-atlas-head.png
```

新建页那条流水线已经内置这一步（`person-build.py --head-scale 1.03,1.06`，默认值就是它），贴图版 GLB 用捏过的头（`rig-head.npz`）再叠一层头发外扩（`rig-hair.npz`，见 §22），标准/本人两档仍用原头。

## 22. 贴图版的头发：是几何，不是画上去的

动作页切到「贴图」体型时看到的那颗头，现在有三处和之前不一样，都属于 A8（细节与踩坑见 `docs/DEVELOPMENT.md` §33）：

| 变化 | 页面上的样子 |
| --- | --- |
| 头发外扩 9 mm 成了几何 | 后脑/头顶不再是一层裸肤色，头有厚度 |
| 只有脸那一片贴照片，外面随高度过渡到发色/肤色 | 脸颊上那条锯齿硬边和额头的一圈浅色包边消失 |
| 前后半球按身体朝向分，不按相机 | 耳边不再有一圈深色团 |

侧视和 3/4 视角下，耳周仍能看到阶梯状的深色块——这是「逐顶点二分头发 + 单帧照片」的固有产物，不是渲染 bug，也不打算在移动端修（真正解法是 smart UV 多视角烘焙或 FLAME 系头，见 DEVELOPMENT §33.5/§33.6）。

贴图版 GLB 的输入 rig 因此从 `rig-head.npz` 换成 `rig-hair.npz`（头发是几何，必须在建面之前生效）。重建命令：

```bash
rm -f data/anny/person2/{face-uv.npz,face-atlas.png,rig-hair.npz} data/anny/person2/*_fit_tex.glb
.venv/Scripts/python.exe scripts/person-build.py --name person2 --skip-masks
```

## 23. 评测页重排：一屏先看三个数

评测页原来是「六格顶栏 + 图表 + 叠图 + 网格 + 两段说明 + 脸 + 围度」一路往下排，越加越长，
看到第三屏已经忘了第一屏的数。现在改成三段，每段一题：

| 段 | 回答什么 | 页面上有什么 |
| --- | --- | --- |
| 顶上总览 | 三个指标各自过没过 | 三张卡（剪影 / 脸 / 围度），点一下滚到对应段 |
| ① 剪影吻合 | 模型轮廓和照片差多少 | 六格统计 + 逐帧柱状图；叠图与口径说明折起来 |
| ② 脸像不像 | 面部身份够不够 | 四格 + 横条（0.363 判据线）+ 说明 |
| ③ 围度 | 剥掉衣服解出多少 | 三格 + 七行两列表格 + 说明；muscle × weight 网格折起来 |

细节点：

- 总览三格的数字不是另算一遍，是各自的 `paint` 函数回填到 `sumState`（`paintSum()` 统一渲染），
  所以永远和下面段落里的数是同一个来源。
- 「叠图核验」与「围度网格」默认折叠（`<details class="chrFold">`）：它们是核验用的证据，不是每次都要看。
  长段说明也折进「口径与重跑命令」。
- 围度表用 `table-layout: fixed` + 百分比列宽（14% / 35% / 35% / 16%）——不加固定布局时
  浏览器会把「部位」那一列撑到近 300 px，数字列反而挤在一起。
- 折叠面板的 `<summary>` 用正文色、悬停转墨色，箭头保留原生 marker（不自绘三角），
  面板展开后给一条分割线，避免标题和内容黏在一起。

新建页顺带改了一处：`360_*` 这种场景数据集（只有图和相机、没有人）按钮直接置灰写成「无人物」，
以前点了会白跑一遍分割、几分钟后才空手回来。

验收：`node <hallmark>/scripts/sloplint.mjs scripts/gui/char.html scripts/gui/style.css`，0 FAIL / 111 REFLEX / 26 WARN。


## 24. 新建页「打开」只给真正建成的人

**症状**：新建页里 head1 那行有「打开」，点进去是黑画布 + 顶栏一句
`加载失败：fetch for "http://127.0.0.1:8501/anny/head1/dance_hiphop_fit_tex.glb" responded with 404`。

**根因**：`char_datasets()` 过去只看 `data/anny/<名字>/ 有没有 *.glb`。head1 是「只把手机扫描头装到骨架上」的中间产物，
目录里有 `head.glb` / `head-anat.glb` / `preview-fit.glb` / `scan-head.glb` 四个网格，但**没有 rig、没有动作片**；
播放页 `char.js` 按 `<clip>_fit_tex.glb` 取名，自然 404。

**修法**（三处）：
1. 后端 `char_datasets()` 每行多给一个 `person: bool(reg.get(name))` —— 只有 `data/anny/people.json` 里登记过的人
   （即 `person-build.py` 跑到第 5 步、有 `rig.npz` 与动作片）才算「建成」；
2. `char-info.js`（§19 的表格）把「打开」的条件从 `glbs.length` 收紧成 `glbs.length && person`，
   只剩网格的行改成灰色提示「只有网格，无骨架」（`.newHint`，样式在 style.css）；
3. `char.js` 启动时先 `fetch('/api/char/datasets')` 核对本人是否建成：没建成就不发 GLB 请求，
   顶栏直接写「『head1』还没有人物模型（缺骨架）：到「新建」页点「生成」，或先跑 scripts/person-build.py --name head1」，
   并把动作/体型/播放按钮禁掉。`.tab` 不是 `.btn`，禁用态要单写一条 `.tab:disabled`。

**顺带的经验**：`.btn:disabled` 的 0.4 透明度**不会**覆盖 `.tab`（动作页的「舞蹈/走路/待机」「标准/本人/贴图」都是 `.tab`），
只加 `.btn` 规则会出现「按钮看着能点、点了没反应」。



## 25. 只有网格的数据集：头部预览

新建页里 head1 那种「只把手机扫描头装上去、没有骨架和动作片」的目录，现在点「看头部」进
`/char?head=head1#clips`，只看这一颗头。

实现（`scripts/gui/char.js`）：

- 识别：`QS.get("head")` 有值就进 HEAD 模式，`HEAD_FILES = ["head.glb", "scan-head.glb", "preview-fit.glb"]` 按顺序试，谁先加载成功用谁；
- 界面：`body.headMode` 下隐藏动作片一排、体型一排、速度/播放/骨架按钮和底部「舞蹈 · 4.5s」信息条，标题改成「头部预览」，
  右上角标注「扫描头预览 · 顶点色」；HUD 只剩「拖拽旋转 · 滚轮缩放」和「head1 · head.glb · 30,303 顶点 · 60,590 面」；
- 材质：扫描头是顶点色 + 三角面朝向不一致，必须 `side = THREE.DoubleSide`，否则背面整块消失；
- 取景：扫描头导出时脸朝 **+Z**，默认相机在 +X+Z 会看到后脑 3/4；`enterHeadMode()` 里按包围盒把相机摆到正前方
  （`camera.position = center + (0, size.y*0.05, size.y*1.9)`，`controls.target = center`），进页面就是正脸。

入口在 `char-info.js`：`glbs.length && !person` 的行把「只有网格，无骨架」换成可点的「看头部」。

**踩了两个坑**：

1. 只改 `char.js` 不升 `char.html` 里的 `?v=` 号，浏览器会用缓存里的旧脚本，
   `document.body.className` 为空就是证据；改脚本必须同步升版号（当前 `char.js?v=18`、`char-info.js?v=14`、`style.css?v=114`）。
2. 隐藏 HUD 用 CSS 就够（`body.headMode #charClipCount, body.headMode #chrClipName { display:none }`），
   不要在 JS 里改 `textContent` —— 轮询 `/api/char` 的回调随后又会把它写回去。

验收：`node <hallmark>/scripts/sloplint.mjs scripts/gui/char.html scripts/gui/style.css`。


## 26. 采集页：把手机拍的东西收进来

开始页右侧第三张卡片「采集」→ `/cap`。页面壳（topbar + dock 胶囊 + card 刻度）复用人物页，三个页签：
**新建** / **运行** / **素材**（`#new` / `#run` / `#sessions`）。

**新建**：上面一行分段控件选 **人物** 还是 **场景**，下面是圆角虚线拖拽区（`input[type=file] multiple accept="image/*,video/*"`），
右边填会话名 + 「上传并归档」。每个文件单独一次 `POST /api/cap/upload?name=&kind=&file=`，**请求体就是文件原始字节**，
服务端写到 `data/capture/<会话>/raw/`，会话类型写进 `data/capture/<会话>/kind.txt`（第一次上传时定下来）。
上传完自动跳到「运行」。

**运行**：按会话类型展示两套步骤，每步写「在干什么」和「用什么技术」。人物（八步）：

| 步骤 | 技术 |
| --- | --- |
| 收素材 | 本地归档 |
| 抽帧筛选 | ffmpeg + 拉普拉斯方差 |
| 人脸检测 | YuNet |
| 稀疏重建 | COLMAP 增量式 SfM |
| 稠密重建 | OpenMVS + Poisson |
| 网格清理 | Taubin 平滑 + 连通块过滤 |
| 上色 | 多视角投影 + 顶点色 |
| 对齐绑骨 | Umeyama + ICP / Anny |

场景（六步，训练那步换成高斯场）：

| 步骤 | 技术 |
| --- | --- |
| 收素材 | 本地归档 |
| 抽帧筛选 | ffmpeg + 拉普拉斯方差 |
| 相机位姿 | COLMAP 增量式 SfM |
| 稠密点云 | OpenMVS / 深度图融合 |
| 训练 | 3D Gaussian Splatting |
| 预览 | Gsplat 实时渲染 |

状态只有三种，全部来自**磁盘上真实存在的产物**（`/api/cap/state` 每次现算），不画假进度：
`已生成`（产物在了，比如 `sparse/`、`head.glb`、`point_cloud/`）／`可运行`（输入齐了等跑）／`待输入`（上游还没产物）。
产物同时看三处：`data/capture/<会话>/`、`data/ns/<会话>/`、`data/anny/<会话>/`，场景训练还看 `outputs/_runs/<含会话名的目录>` ——
所以老数据集（比如 `person2`）进来也能直接看到它走到第几步。

**运行页的版面**照场景页的运行抄：上面一张 hero（`.capHero`）——小字「当前采集」、一个很大的百分比、一条总进度条，
 左下会话名和「N / M 步」；下面 `.capRunRow` 两列，左列是环节清单（每行：序号、名字、技术 chip、一句在干什么、状态、百分比、小条），
 右列是「命令行输出」面板（绿点 + 日志文件相对路径 + `pre` 里最后 240 行，贴日志时保持滚动位置）。
 1000 px 以下自动变单列。日志走 `GET /api/cap/log?name=`：服务端在 `data/capture/<会话>/run.log`、`logs/*.log`、
 `data/ns/<会话>/{run,build,train}.log`、`outputs/_runs/<会话>/{train,run}.log` 里挑 mtime 最新的一份，截最后 240 行
 加上 `{source, size, mtime}` 一起返回；没有日志就明说「这个数据集不是从「新建」上传跑起来的」，不拿空白糊弄。
 运行页每 5 s 取一次 state、每 4 s 取一次 log，切走页签就清定时器。

**判定口径统一**：同一件事只认同一组路径，且写成元组 `any_of(...)` 免得两处代码各判一套。
帧=`data/ns/<会话>/images` 或 `frames/`；掩膜=`masks/`；相机=`transforms.json`；
清理=`anny/<会话>/scan-head.glb` 或 `head.glb`；上色=`face-atlas.png` / `face-atlas-mv.png` /
`head.colors.npy`，或者干脆已经有 `*_fit_tex.glb`（贴图进了 GLB 也算上色完成）。
所以同一个人物会话，人物页与采集页看到的是同一个进度。

**百分比与进度条**：hero 里一条总条 + 大百分比，每行右侧再有一个自己的小条 + 百分比。每一格都不是估的：

| 步骤 | 百分比来源 |
| --- | --- |
| 收素材 | 有 `raw/` 里就有文件 → 100%，否则 0 |
| 抽帧筛选 | 已抽帧数 / `raw/` 里的图片数（视频抽出来的帧比素材多时只报帧数，不写成「120/3 帧」） |
| 人脸检测 | `masks/` 里的掩膜数 / 帧数 |
| 稀疏重建 | `transforms.json` 的 `frames` 数 / 帧数 |
| 稠密重建 / 网格清理 / 上色 / 对齐绑骨 | 产物在就是 100%，不在就是 0（这几步没中间产物可数） |
| 训练 | `outputs/_runs/<目录>/status.json` 的 `percent`（没有就按 `step/total` 除） |
| 预览 | `preview/` 有东西 100%，否则 0 |

总进度是各步 pct 的平均。某一步 0 < pct < 1 时状态写 **运行中**（而不是「待输入」）——
产物在长出来但还没齐，就是真在跑。运行页每 5 s 重取一次 `/api/cap/state`，训练跑起来时条会自己走。
状态判定里的一个坑：判断训练完成原来写成 `_cap_has(d, ".", "point_cloud")`，`d/"."` 恒为非空目录，
于是刚建目录就被判成训完了（百分比直接 100%）。改成显式看 `(d/"point_cloud").is_dir() and any(...)`。

**素材**：两处一起列 —— `data/capture/` 下有 `raw/` 的会话，加上 `data/ns/` 里已经有 `images/` 的老数据集
 （同名以 capture 为准，因为那份才是原始素材）。行上给类型 chip、张数、段数、体积，点一行载回「运行」。
 不这样做的话，运行页对 `person2`、`360_*` 这些已经在跑的数据集永远是空的。老数据集没有 `kind.txt`，
 按名字前缀判类型：`360_*` 是场景，其余当人物；它们也没有 `raw/`，「收素材」按 `images/` 里的帧数算已完成。

**接口**（都在 `scripts/ns-gui.py`）：

- `POST /api/cap/upload?name=&kind=&file=` —— 原始字节落地 + 写 `kind.txt`，返回 `{ok, name, file, bytes}`；
- `GET /api/cap/state?name=` —— `{name, kind, files[], stages{}}`，`stages[key].state` 是 done/ready/todo；
- `GET /api/cap/sessions` —— `{sessions:[{name, kind, images, videos, bytes, src}]}`，`src` 是 `capture` 或 `ns`；
- `GET /api/cap/log?name=` —— `{source, size, mtime, lines[]}` 或 `{source:null}`。

**五个坑**：

1. `do_POST` 开头原来无条件 `body = self.body_json()`，它会把请求体读空；上传必须放在它**之前** return，
   否则 `rfile.read(n)` 拿到 0 字节，写出一堆 0 字节文件。
2. Windows 上 `ThreadingHTTPServer` 默认 `allow_reuse_address = True`，端口被旧进程占着时新进程也能"绑定成功"，
   于是 8501 上堆了 7 个不同版本的进程，请求轮流落到旧代码上（表现：`/cap` 有时 200 有时 404、上传永远超时、
   `taskkill` 还报 Access denied）。已改成 `allow_reuse_address = False`，冲突会直接抛错；清理时按 `job_kill` 杀后台任务。
3. 页签的胶囊底（`.tabpill`）靠 `/dock.js` 量宽度写 `--pill-w`。**cap.html 漏引 dock.js 时，胶囊只用默认宽度**，
   表现就是那圈白底明显偏窄、和页签对不上（用户截图里的"胶囊溢出"）。人物页一直有这行，新页面照抄时别漏。
4. 页签 `data-pane` 不能直接用 `new` / `run` / `sessions`：人物页有 `.pane[data-pane="new"] > .card` 那一串 flex 规则，
   会串到采集页把卡片拉满整屏。采集页的 pane key 加了前缀（`cap-new` / `cap-run` / `cap-sessions`），`#hash` 仍是短名。
5. 改 `cap.js` 必须升 `cap.js?v=`、改 `style.css` 必须升各页 `style.css?v=`；`ego_navigate` 也会吃 HTML 缓存，
   验证时带个 `?t=99` 之类的查询串强制刷新。

6. `data/ns` 里的数据集没有 `kind.txt`，最初 `cap_state` 一律当人物，于是 `360_bicycle` 在会话列表里写着「场景」、
   运行页顶上却写「人物 · 360_bicycle」，两处打架。现在 `kind` 也走同一个兜底：没有 kind.txt 就按名字前缀判。
7. 老数据集没有 `raw/`，而「收素材」第一版只认 `raw/`，于是 `360_bicycle` 出现「收素材 待输入 0%」但
   「抽帧筛选 已生成 100%」这种倒挂。改成 `has_raw = bool(files) or n_frames > 0`，detail 写「194 帧（data/ns）」。

验收：`/cap?t=99#run` 上 `360_bicycle` 应是「场景 · 360_bicycle、50%、3 / 6 步」，收素材 / 抽帧 / 相机位姿三行 100%，
稠密点云可运行，右侧日志写「这个数据集不是从「新建」上传跑起来的」；`person2` 应是 88%、7 / 8 步。

开始页的打字动画（`home.js` 的 `WORDS`）加了采集链路里的技术名：`COLMAP SfM`、`Poisson Reconstruction`、`YuNet`、`Umeyama + ICP`。

## 27. 采集页的「跑」：可运行 ≠ 真能跑

第 26 节那版运行页只读磁盘产物，按钮全是死的。这一节把它接上执行：每行「可运行」的步骤有一个「跑」，
右上角还有「跑下一步」（一次只推进一步，不会一下把训练也点起来）。

**一步执行器 `scripts/cap-run.py`**：只接项目里已经有的脚本，不另写一套算法。

| 会话类型 | 步骤 | 真跑什么 |
| --- | --- | --- |
| 人物 | `frames` 抽帧筛选 | 图片直接拷进 `data/ns/<会话>/images`，视频用 ffmpeg 按 3 fps 抽帧 |
| 人物 | `detect` 人脸检测 | `person-mask.py`（rembg u2net_human_seg）+ `person-keypoints.py`（mediapipe 17 关节） |
| 人物 | `sfm` 稀疏重建 | `ns-process-data images`（COLMAP） |
| 人物 | `fit` 对齐绑骨 | `person-build.py --name <会话>`，整条链（拟合→骨架→头→脸部贴图→烘焙→三个 GLB） |
| 场景 | `frames` / `sfm` | 同上 |
| 场景 | `dense` 稠密点云 | `colmap-to-ns.py` 导稀疏点云（本机没有 OpenMVS，日志里会明说） |
| 场景 | `train` 训练 | `ns-run.py --model splatfacto --iters 15000 --output-dir outputs/_runs` |

没独立脚本的步骤（人物 `dense`/`clean`/`paint`、场景 `preview`）在页面上标成「并入下一步」，
不给假按钮；直接调 `--step` 会返回「这一步没接：<谁来干>」。

**服务端**：`POST /api/cap/run {name, step}` → `cap_run_start()` 起 `cap-run.py` 子进程，
stdout 直接追加进 `data/capture/<会话>/run.log`（右侧面板读的就是它），内存注册表记 pid/step，
`GET /api/cap/state` 多返回一个 `run: {step, finished, code}`，页面据此把按钮写成「正在跑…」并禁用。
同时只允许一个会话在跑（抢 GPU 没意义），同一会话不许叠跑。

### 五个真坑

1. **`/api/cap/run` 别放在 `/api/cap/upload` 前面**：upload 之前没有 `body = self.body_json()`，
   插早了就是 `UnboundLocalError: local variable 'body' referenced before assignment`（连接直接断，前端只看到超时）。
2. **子进程中文输出会变乱码**：Windows 下子进程 stdout 走 GBK，写进 utf-8 的 `run.log` 就是「�Ự e2e」。
   `Popen(env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))`。
3. **rembg / mediapipe 在 `.venv-cv` 里**，主 `.venv` 没有：按脚本挑解释器（`CV_SCRIPTS`）。
   rembg 还要 `U2NET_HOME=<repo>/.tools/u2net`，否则它会往 `C:\Users\<你>\.u2net` 建缓存目录，沙箱里直接 WinError 5。
4. **COLMAP 4.2 与 nerfstudio 1.1.5 参数名不对付**：`--SiftExtraction.use_gpu` 会被拒。
   `PATH` 最前面必须是 `tools/colmap-shim`（改名垫片），后面才是 `tools/colmap/bin`。
5. **默认 vocab_tree 匹配要先下 100 万词词表**，缓存目录又是 `%LOCALAPPDATA%\nerfstudio`（沙箱不可写）。
   改成按帧数选 `--matching-method`：≤80 帧用 exhaustive，多了用 sequential，都不需要词表。

### 数字口径

已完成的一步强制 `pct = 1.0`。第一版拿「掩膜数 / 帧数」「注册相机 / 帧数」当完成度，
而 `ns-process-data` 会把自己的中间图也拷进 `images/`，于是出现「已生成 10%」「已生成 20%」这种自相矛盾的组合。

场景的 `稠密点云` 认 `ns/sparse_pc.ply`：没有 OpenMVS 时，稀疏点云就是 splatfacto 的初始点。

`fit` 之前有一道闸：读 `transforms.json` 的 `frames` 数，注册不到 12 帧直接拒绝
（`person-build` 一跑就是几十分钟，素材不够的时候别让人白等）。

验收（2026-12-07）：新建 `e2e` 传 4 张图 → 点「跑下一步」得「抽帧筛选 4 帧」→ `--step detect` 出 4/4 掩膜与 keypoints
→ `--step sfm` 跑通 COLMAP（4 帧里注册上 2 帧，exhaustive 匹配按预期选了 16 张图里的 2 张）→ 再点「跑下一步」被
「位姿只注册上 2 帧」拦住。场景 `360_bicycle` 现在 67%、4 / 6 步，「训练」一行给出「跑」按钮。
## 28. 采集页收尾：场景预览接上，人物稠密/清理各成一步

第 27 节里还有四个步骤挂着「并入下一步」：人物 `dense` / `clean` / `paint`、场景 `preview`。
其中三个是真有脚本可跑的，只是当初没接；场景 `preview` 更是整条场景链的终点——训练完不能转着看，
等于白训。这一节把它们补上，只剩人物 `paint` 还挂在「并入下一步」（它其实是 `fit` 里的一环）。

### 场景预览：绕开 ns-export

第一反应是 `ns-export gaussian-splat`，但它在本机直接崩：

```
ModuleNotFoundError: No module named 'pymeshlab'
```

崩在 `nerfstudio/scripts/exporter.py:43` 的顶层 import——没装 pymeshlab 就整个 CLI 起不来，
换参数也救不了。所以改走项目里已有的 `scripts/nsplat.py`：读 nerfstudio 的 `config.yml`，
按检查点把高斯导成网页查看器吃的 `splat/step_%06d/{splat.bin,meta.json}`（fmt 3，32 字节/点）。

```bash
python scripts/nsplat.py --load-config <run>/config.yml --out <run>/preview --data ns
python scripts/nsplat.py --load-config ... --out ... --step 0      # 0 = 用检查点里记的步数
```

页面这侧不用新写查看器：`/splat?run=<run>` 就是 Brush 与 splatfacto 共用的那个 WebGL2 高斯页
（`splat.html` + `splat-view.js`），它自己会调 `/api/splat_steps` 列出 `step_*` 再加载。

**导出位置和判定**：`step_preview()` 先看 `<run>/preview/splat/step_*`，已经有就直接打印
「已经有 N 片高斯预览」跳过（实时预览 worker 在训练期就写过一部分，别重复导）；
没有才从 `config.yml` 跑 nsplat。`cap_state` 的场景分支按 mtime 倒序扫 `outputs/_runs` 与
`outputs/ns`，第一个带 `preview/splat/step_*` 的目录名就是 `view`，随状态一起返回给页面。

**页面**：第 06 行状态「已生成」时不再给「跑」，给一个 `打开`（`class="btn capStepRun"`，
新标签打开 `/splat?run=<会话>`）。判断条件写死成 `key === "preview" && st === "done" && state.view`，
没导出过就还是老实显示「跑」。

### 人物稠密重建 / 网格清理：暴露成独立一步

这两步本来就在 `person-build.py` 里，只是被整条链盖住了；单独拎出来只需要给对参数：

| 步骤 | 跑什么 | 产物 | 页面判据 |
| --- | --- | --- | --- |
| 稠密重建 | `head-build.py --dense <fused.ply 或 sparse_pc.ply> --model --images --out data/anny/<会话>/head.glb` | `head.glb` + `head.json` + `head.colors.npy` | `dense/fused.ply`、`head.glb`、`scan-head.glb` 任一存在 |
| 网格清理 | `head-fit.py --head head.glb --model --images --rig <rig> --out scan-head.glb --preview --report --inner 1` | `scan-head.glb`（贴图 GLB 正是拿它当 extra head 用） | `scan-head.glb`、`head-anat.glb` 任一存在 |

相机目录有个先后：优先 `ns/dense/model-txt` + `ns/dense/images`（去畸变后的稠密口径），
退回 `ns/colmap/model-txt` + `ns/images`。rig 优先本会话的 `data/anny/<会话>/rig.npz`，
没有就用 `data/anny/person2/rig.npz` 兜底（head1 这种只有头的会话就是这样）。

### 为什么不放进 PERSON_STEPS

`PERSON_STEPS` 是 `auto` 模式逐条推进的队列。把 `dense`/`clean` 塞进去，一个只跑到
`sfm` 的会话点「跑下一步」就会顺手把 Poisson 和 Blender 也点起来，几十分钟起步；
它们更适合手动挑。所以单独建一个 `EXTRA` 表：

```python
EXTRA = {
    ("person", "dense"): ("稠密重建", step_head_dense),
    ("person", "clean"): ("网格清理", step_head_clean),
}
```

只有显式 `--step dense` / `--step clean` 才走它，`main()` 在 `UNSUPPORTED` 报错之前先查这张表。
`UNSUPPORTED` 现在只剩一条 `("person", "paint")`——上色确实是 `fit` 的中间产物，硬拆只会得到
一张没头没脸的贴图。

### 三个坑

1. **`ns-export` 是死路**：顶层 import 决定它连 `--help` 都出不来，别在参数上浪费时间。
2. **`splat.py` 不存在**：项目里叫 `nsplat.py`，参数是 `--load-config / --out / --data / --max-points / --step`。
   （`splat.` 开头的老脚本只有 `scripts/gui/splat.js` 与 `splat-view.js`。）
3. **预览目录要在页面刷新前就有**：`cap_state` 只认 `preview/splat/step_*`，只建了 `preview/` 目录
   不认（第 27 节那版就是只看目录存在，会误报「已生成」）。

### 验收（2026-12-07）

- `/splat?run=20261206-194849_splatfacto`：checkpoint 6500、200,000 个高斯，火车场景能拖能滚（`.tmp/gui-bug/splat-run.png`）。
- 场景会话运行页：第 06 行「预览 已生成 100% + 打开」（`.tmp/gui-bug/cap-run-preview.png`）。
- 人物会话运行页：第 05 行「稠密重建 可运行 + 跑」，技术名改成「Poisson 表面重建」；第 06 行「网格清理 Taubin 平滑 + 删扇形」（`.tmp/gui-bug/cap-person-steps.png`）。

## 29. 评测页「深度先验」页签：把一次负结果摆出来

E8 的 Depth Pro 2 测完是**判据不通过**（整场一个尺度 abs_rel 0.2485 / 0.2763，阈值 0.15）。
按「每干完一个活都要在 GUI 里看得见」的规矩，负结果也得有个能点的地方——不然下次又有人问「那个深度模型试过没」。
所以评测页签组加了第六个页签「深度先验」，只读 JSON、不画图。

**后端**：`ns-gui.py` 加 `dp2_state()` 与路由 `GET /api/dp2`。

- 扫 `results/dp2-*.json`（`scripts/dp2-eval.py` 的产物），每份取 `summary`：
  `model / frames / seconds_per_frame / threshold`、四种口径 `raw / global_median / global_lsq / per_frame_median`、
  `deploy_abs_rel`、`verdict`、`verdict_note`。
- 顶层再给 `ok`（几档达标）、`threshold`、`reference`（splatfacto 0.5005）和一句 `note`，
  把判定口径讲清楚：**只有整场一个尺度算数**，逐帧单独拟合只是上界。

**前端**：`index.html` 的 `#evalTabs` 加 `data-tab="depth"`，`app.js` 在 `renderEvalSide()` 里加一个分支，
放在 `if (!d) {…}` 之前（这一屏不依赖 `/api/eval`，只依赖 `/api/dp2`）：

- `#evalMeta` 写「不接线」或「N 个档位达标」；
- 每档一行：名字 + 「120 帧 · 0.36 s/帧」+ 「整场 0.248」+ 「raw 0.503 · 每帧上界 0.148 · 阈值 0.15」；
- `#evalNote` 写判定口径并附 `（对照 splatfacto 0.5005）`。

数据懒加载：第一次点页签才 `fetch('/api/dp2')`（`loadDp2()`），读完再 `renderEval()` 一次。
`app.js?v=66 → 67`。

**验收**：`/ws` → 点 banner「评测」→ 点内部「深度先验」，`#evalMeta` 是「不接线」，
上面四个大数是最好那档的「整场 / raw / 每帧上界 / 阈值」，下面两行按整场口径排：`DepthPro2-S … 整场 0.248`、`DepthPro2-B … 整场 0.276`（`.tmp/gui-bug/dp2-tab.png`）。

### 三个坑

1. `ego_click` 的 ref 要走字符串：`selector: "ref=216"`，传 `ref: 216` 数字会报「provide either selector or x/y」。
2. 工作台在 `/ws`，`http://127.0.0.1:8501/#eval` 只会落到开始页；而且 banner 上那个「评测」是 pane 页签，
   内部还有一层 tabs，两级都要点。
3. 8501 上的旧服务是后台 job 起的，`taskkill /PID` 与 `Get-CimInstance` 都会 Access denied；
   让它随 `job_kill` 结束，再把新进程重新起成后台 job（`allow_reuse_address = False` 下端口不会假绑定）。

## 30. 评测页「深度先验」页签加单视角种子 A/B（2026-12-07）

E8 的负结果（多视角 abs_rel 0.2485/0.2763）留在页签上半屏；新增的是 E9 换用法的正结果，
两件事放在同一屏上，读的人能看出「不是模型不行，是用法不对」。

**后端**：`dp2_state()` 末尾追加读 `results/dp2-seed-ab.json`，塞进返回值的 `seed_ab`
（verdict / note / steps / match_step / speedup / base_final / seed_final / seed_early / base_early / points / scale）。
注意 `models` 那个 glob 是 `results/dp2-*.json`，会把 `dp2-seed-ab.json` 也扫进来——
它没有 `summary` 字段，循环里 `continue` 跳过，不影响。

**前端**（`app.js` 的 `EV.tab === "depth"` 分支，写在 `return` 之前）：

- 再加三个 `evalFig`：追上基线步数（4140）/ 提速（1.93×）/ 结束时 PSNR（28.13 vs 25.67）；
- `rows()` 可以调第二次（`list.innerHTML` 只在函数开头清一次）：种子点云 / 基线点云 / 开局对比三行；
- `#evalNote` 把 A/B 的 `verdict_note` 前置，拼上原来的 E8 判定句。

**对照组（2026-12-07 补跑）**：`seed_ab` 多带一个 `control` 字段（353 点抖动放大到 76k 的口径），
前端在三个大数后追加 `evalFig("对照组提速", control.speedup + "×")`，并在 `rows()` 第二次调用之后再补一行
「对照组 / 353 点抖动放大到 76k · 无 DP2 几何 / 第 5070 步追上（1.58×）/ 最终 27.32 dB」。
`app.js?v=72 → 73`，验收截图 `.tmp/gui-bug/dp2-seed-control.png`（1.58× 大数 + 对照组行）。

`app.js?v=71 → 72`。

**验收**：`/ws` → banner「评测」→ 内部「深度先验」，第一屏四个 E8 大数下面多出 4140 / 1.93× /
28.13 vs 25.67 三个数，列表里三行是种子 76,487 点（1.80× 尺度、第 4140 步追上）、基线 353 点 25.67 dB、
开局 7.1 vs 12.9。截图 `.tmp/gui-bug/dp2-seed-ab.png`。

## 31. 开始页第四个入口「实验室」：把没上场的两条技术摆出来（2026-12-09）

主路径收成「人进场景」之后，TripoSR 与 Depth Pro 2 都不在链路上。这两样各自回答一个还没被回答的问题
（没有多视角时能不能直接出场景 / 单目深度到底够不够准），所以做成一张只读页，而不是塞回主流程。

**页面**：`scripts/gui/lab.html` + `scripts/gui/lab.js`，路由 `/lab`。两张 `article.card.labCard` 并排：

- **TripoSR**（标签「单图前馈」）：一句话「一张照片直接出一个能走进去的高斯场景，不用 COLMAP、不用训练，约 30 秒」；
  数据取 `/api/lab` 的 `triposr.runs / latest / splats / seconds`；`runs === 0` 时显示「还没跑过，点下面的入口就是第一次」，
  否则显示「已跑 N 次，最近 <时间> · <秒> s · <高斯数> 个高斯」；右下入口 `/ff`（单图生成）。
- **Depth Pro 2**（标签「只做训练期正则」）：一句话「单张图出每个像素的米制深度和焦距，用来量几何，或者当训练期的深度监督」；
  数据取 `/api/lab` 的 `dp2.models`，优先选 model 以 `-S` 结尾且 `deploy_abs_rel` 非空的那一档（与评测页同一口径：**整场一个尺度**）；
  显示四位小数 +「模型名 · 帧数 · 阈值 · 参考 splatfacto 0.5005」；结论按 `verdict` 分「可接线」/「不接主路径：<note>」；
  右下入口 `/ws#eval`（评测页的深度先验页签）。
- 页脚一句「两条都留着，但不排期：它们回答的是「没有多视角时怎么办」和「深度到底够不够准」」，把边界写在卡外面。

**后端**：`ns-gui.py` 加 `lab_state()` 与三个路由 `GET /lab`、`GET /lab.js`、`GET /api/lab`。
`lab_state()` 只做聚合，不重复算任何东西：

- `triposr` ← `ff_runs()` 的条数与 `runs[0]` 的 `at / seconds / splats`；
- `dp2` ← 直接调 `dp2_state()`（和评测页共用一份 JSON 口径）。

数据来源仍是 `outputs/_ff` 的 run 目录与 `results/dp2-*.json`，**GUI 只读 JSON，不解析日志**。

**样式**：`style.css` 新增 `.labGrid / .labCard / .labTag / .labLead / .labRows / .labRow / .labGo / .labNote` 一小段，
卡片沿用开始页那套 `.card` 玻璃质感，只补 hover 抬升与 640px 单列；所有尺寸都走既有令牌（`--s3 / --s4 / --s-3-5 / --lg-shadow-lift`），不新造变量。

**开始页**：`home.html` 在「采集」卡之后加第四张 `a.modcard href="/lab"`（标题「实验室」+ 同一条箭头）；
`home.js` 的打字词表从 10 条扩到 14 条，补上 `Triplane NeRF / Monocular Metric Depth / Depth Pro 2 / DINOv2`，
让封面自己把这两条技术的名字念出来。

版本号：`style.css?v=124 → 125`（8 个页面同步）、`home.js?v=4 → 5`、`lab.js?v=1`。

**验收**：`/lab` 两张卡并排、数据到位（TripoSR 未跑过 → 首跑提示；Depth Pro 2 → 0.2485 与「不接主路径」），
开始页出现四张卡且打字动画能滚到 Depth Pro 2。
---

## 32. 实验室页改版：从「两张说明卡」变成工作台的一个分区（2026-12-09）

第一版 `/lab` 是薄壳页（`.shellwrap` + 两张 `article.labCard`），交付后收到六条反馈：背景没做、鼠标光效没有、和另外三个工作台不像一套、小字太多、深度先验不该留在「场景」页签、Depth Pro 2 应该有自己出图的能力。这一节记改法。

### 32.1 外壳：跟 `cap.html` / `char.html` / `index.html` 同一套

`<body>` 第一层是 `.aurora`（三个 `i.blob`），然后 `.app > header.topbar + main.main > .pane[data-pane]`。顶栏左边品牌 + 分区胶囊（`单图前馈` / `深度先验`），右边 `← 开始页`、GPU 芯片、状态灯。分区切换直接用 `panes.js?v=4`（`data-ptab` / `data-pane` / hash / localStorage），胶囊宽度交给 `dock.js`。

薄壳页的 `.shellwrap` 只保留给 `/ff` 与 `/pick`（它们是「从别处点进来的一次性页面」，不该有分区栏），但同样补上了 `.aurora`，否则玻璃卡没有可模糊的背景，光斑也看不出来。

### 32.2 鼠标光效：先删掉把它压住的那两条样式

`glass.js` 的委托只看 `.card, .figtile`，写 `--spot-x/--spot-y/--spot-a` 与 `--tilt-x/--tilt-y`；`.card.is-lit` 才有 2° 倾斜。旧版 `.labCard` 自己写了 `transition` 和 `.labCard:hover { transform: translateY(-2px) }`，与 `.card.is-lit` 同权重且更靠后——光斑照得到，倾斜永远不生效。改版把这一段整块删了，lab 卡只保留 `.card` 本体，卡内的数据块统一用 `.figtile`（否则不吃光斑）。

### 32.3 Depth Pro 2 自己出图：`scripts/dp2-infer.py` + 两个接口

| 位置 | 内容 |
|---|---|
| `scripts/dp2-infer.py` | CLI：`--image` `--out` `--model S|B` `--focal`。读 `.tools/ml-depth-pro-2/weights/DepthPro2-<M>/`，`DepthPro2(precision=float32)` 严格加载；模型自带的 FOV 头这次没随权重下发（`net.fov is None`），所以焦距按 `--focal` → EXIF → `0.866*width`（60° 视场假设）的顺序取，来源写进 meta |
| `POST /api/dp2/infer` | 收 `{name, data(base64), model}`，写 `results/dp2-infer/<YYYYmmdd-HHMMSS>_dp2/`，`subprocess` 调脚本，返回该次 `*-meta.json` |
| `GET /api/dp2/infer/runs` | 扫 `results/dp2-infer/*/`，按目录名倒序，每项带 `urls` |
| `results/dp2-infer/<set>/` | `input.png`、`input-depth.png`（turbo 彩色，近红远蓝）、`input-depth16.png`（16 位反深度）、`input-depth.npy`（米）、`input-cloud.ply`（最多 30 万点的着色点云）、`input-meta.json` |

前端：模型下拉（S 约 0.4 s/张、B 约 1 s/张）→ 选图 → 「生成深度图」，出彩色图 + 焦距 / 深度范围 / 耗时三块 + 三个下载（彩色 PNG / 16 位 PNG / PLY）。下面「生成过的」是历史缩略图，点一下把那一组结果重新铺开（`pane:show` 时重拉 `/api/dp2/infer/runs`）。

### 32.4 深度先验从「场景」页签里撤掉

`index.html` 删掉 `data-tab="depth"` 的按钮，`app.js` 删掉 `if (EV.tab === "depth")` 整块、`loadDp2()`、`EV.dp2` 字段。**`/api/dp2` 与 `dp2_state()` 留着**——实验室页的「整场拟尺度 abs_rel」还要用同一份 JSON，口径只有一个来源。

### 32.5 薄壳页的边距与小字

- `.shellwrap > .card` 补 `padding: var(--s-3-5) var(--s4)`：`.pane.is-on > .card` 本来就有内边距，薄壳页的 `.card` 没有，字一直贴着卡边。
- `/ff` 参数行最后一个输入框原来溢出卡外：`.src input[type=number] { width: 160px }` 比 `.srcOpts .srcNum { width: 100% }` 更具体。补一条 `.src .srcOpts input.srcNum { width: 100%; min-width: 0 }`。
- 小字：`.srcLead` 12.5 → 13.5px / 1.75，`.srcRow + .srcRow` 12 → `--s3`，`.srcHist` 上距 `--s4`，去掉实验室页的 `labTag` 角标与三行 `dt` 小字，改成一段正常字号说明。

版本：`style.css?v=126`（8 个页面同步）、`lab.js?v=3`。验收截图在 `.tmp/gui-bug/`：`lab-single.png`、`lab-depth.png`、`lab-depth-result3.png`、`ff-aurora.png`、`pick-aurora.png`、`ws-eval.png`。

## 33. 按钮、下拉与「光斑看不到」的三处根因（2026-12-09 晚）

33.1 按钮文本不居中、按钮偏矮：`.btn` 基础规则只写了 `height: 34px`，但页面里有一批按钮是 `<a>` 或 `<label>`（`/lab` 的「打开单图生成」「选一张图」、结果区的三个下载按钮）。行内元素不吃 height，盒子只剩行高，文字看起来压在底部，锚点还比 `<button>` 矮一截。修法是给 `.btn` 加 `display: inline-flex; align-items: center; justify-content: center;`，之后 a / label / button 三种标签同一个 40px 高度、同一套 hover 放大。

33.2 下拉样式不统一：`enhanceSelect`（把原生 `select` 包成 `.sel` + `.selbtn` + 自绘 `.selpanel`）原先写在 `app.js` 里，只有 `/ws` 加载 app.js 才能吃到，`/lab`、`/ff`、`/pick` 一律是系统灰面板。现抽成独立 `scripts/gui/select.js`（`window.enhanceSelect`，加载时自动增强文档里已有的 select），由 `/ws`、`/lab`、`/ff`、`/pick` 在业务脚本之前引入；`app.js` 里那份删除，避免两套实现各自漂移。ns-gui 的静态路由是一个文件一条 `if`，新增 `/select.js` 路由（漏了就是 404，页面悄悄退回原生下拉）。

33.3 光斑「看不到」：`.card` 的液态玻璃（`glass.js` 写 `--spot-x/--spot-y`，`.card` 背景的 radial-gradient 与 `.card::before` 的描边高光消费它们）一直都在，但实验室的两个分区卡片只有内容高度（约 270px），页面下半屏是空背景，光标多数时候落在卡外，自然看不到光斑。给实验室的 pane 加 `.labPane`，`.pane.labPane.is-on { flex: 1 1 auto } > .card { flex: 1 1 auto }`，让卡片像另外三个工作台一样铺满一屏。同时 `glass.js` 的 `SEL` 加上 `.dpRun`，生成过的缩略图也有光斑与 2° 倾斜。

33.4 窄下拉的面板会顶出卡片：`.selpanel` 默认 `right: 0`（`/ws` 的数据集下拉本身很宽），`.dpCtl` 里的模型下拉只有 208px，292px 的面板会往左伸出卡片甚至出屏。补 `.dpCtl .selpanel { left: 0; right: auto }` 与 `.dpFieldModel { min-width: 208px }`。

版本：`style.css?v=127`（8 页同步）、`app.js?v=74`、`lab.js?v=4`、新增 `select.js?v=1`。截图：`.tmp/gui-bug/lab-select3.png`（自绘下拉）、`lab-glow2.png`（光标在卡上）、`lab-btn-hover.png`（按钮放大）。

截图 `.tmp/gui-bug/lab-page.png`、`.tmp/gui-bug/home-lab-card.png`。

## 34. 实验室有了自己的封面，前馈与深度先验拆成「新建 / 运行 / 查看」（2026-12-09 夜）

### 34.1 实验室开始页 `/lab`
实验室不再是一进来就两张说明卡，改成一个和主开始页同构的封面：

- 上半部分：与 `/` 完全相同的打字动效（`lab.js` 里复刻 `home.js` 的 `typeDelay` / `eraseDelay` 与 2.2–2.65 s 停留），词表是实验室真正用到的东西：
  `TripoSR` / `Depth Pro 2` / `Monocular Metric Depth` / `Vision Transformer` / `Marching Cubes` / `Triplane NeRF` / `GSplat Rasterizer` / `DINOv2`；
- 下半部分：两张入口卡，`/ff`（单图前馈）与 `/lab/dp2`（深度先验），副标题一行说清「它是什么 + 产出什么」，不再有角标和三行小字。

布局靠 `.homeLab` 一组规则：`.homeGrid` 单列两行（`minmax(0,1fr) auto`），上半行给打字、下半行给卡；`.homeLabCards` 两列等宽；窄屏 700px 以下退成一列。

## 35. 封面标签、四块读数与两处交互修正（2026-12-09 深夜）

- **实验室封面左上加了「实验性」胶囊**（`.expTag`：21px 高、`999px` 圆角、`--line-strong` 描边 + `--chip-bg` 底），右上加了「← 开始页」；`.homeLab .homeTop` 改成 flex，返回链接 `margin-left: auto` 贴右。
- **四块读数排一行**：`.evalfigs` 默认 3 列，4 个数会甩一块到第二行、右边留一条大空白；`#runFigs`、`#dpFigs` 覆盖成 `repeat(auto-fit, minmax(150px, 1fr))`。
- **读数块不再倾斜**：`glass.js` 的倾斜条件从「小卡」收紧成「小卡且带 `.card`」，`.figtile` / `.dpRun` 只保留光斑。四块紧挨着排的时候，2° 倾斜会让边线看起来像错位。
- **显存条不显色**：`.gpuchip .track i` 用的是 `transform: scaleX(var(--fill, 0))`，而新写的页面设的是 `style.width`，所以永远是 0 宽的灰条。改为 `style.setProperty("--fill", ratio)`（`ff.html` 内联脚本与 `dp2.js` 各一处）。
- **刷新后「运行 / 查看」不再空着**：`loadRuns()` 拉到历史后，如果详情区还隐藏，就把第一条 `showResult()`；`运行` 页另加 `#runEmpty` 空态（「还没有跑过；到新建里选一张图生成一次」），有结果时隐藏。
- **场景工作台的「单图」撤掉**：前馈已经搬进实验室，`index.html` 删掉 `data-seg="single"` 按钮和 `[data-segbody="single"]` 容器，数据来源只剩「数据集 / 少图」。
## 36. 三种产物都能在页面上看（2026-12-09 深夜）

「查看」页原来只有彩色深度图能看，另外两个只能下载。现在图上方有一排分段切换：**彩色深度图 / 16 位灰度 / 点云**，三个都在同一块画布位置换：

- **彩色深度图**：就是 `*-depth.png`（turbo 配色，近红远蓝）。
- **16 位灰度**：`*-depth16.png`，近白远黑，浏览器直接显示。它适合当进一步处理的输入（16 位精度比 8 位彩色高）。
- **点云**：`*-cloud.ply`（binary_little_endian，xyz float32 + rgb uint8）。不再依赖 `pointcloud.js`——那个查看器读的是 `export-pointcloud.py` 的 20 字节格式，跟这里的 ply 不兼容，所以在 `dp2.js` 里写了一个 90 行的 2D canvas 预览器：`fetch` 二进制 → 解析 header 里的 `element vertex N` → 按 bbox 居中 → 球形归一化 → 逐点投影写 `ImageData`。

点云可以拖动旋转（`pointerdown` + `pointermove` 改 yaw/pitch）、滚轮缩放。归一化半径取**抽样的 92 分位**而不是最大半径：单视角深度图的点云在 Z 方向拉得很长，按最大值归一化会把画面压成一条线。

三块读数改成固定三列（`#dpFigs`），`auto-fit` 会因为 3×150px + 间隙略微超出右侧栏而退成两列、把第三块甩到下一行。





### 34.2 两个页面都是三页签工作台
`/ff` 与 `/lab/dp2` 的外壳与人物、场景、采集完全一致（`.aurora` + `.app` + `.topbar`），分区名统一是 `new` / `run` / `view`，切换走 `panes.js`（`data-pane-key` 分别是 `lab.ff.pane`、`lab.dp2.pane`）。

- **新建**：唯一的输入区。`/ff` 是 `SourceUI` 挂载的 `[data-src="single"]`；`/lab/dp2` 是「模型 S/B + 选图 + 生成深度图」。
- **运行**：本次运行的模型、焦距、深度范围、耗时四块数字 + 原始日志（`/ff` 是训练日志，`/lab/dp2` 是 `dp2-infer.py` 的输出）。
- **查看**：已生成的结果。`/lab/dp2` 是彩色深度图 + 三个下载 + 生成过的缩略图；点缩略图原地换图。

实现上的一个取巧：`source.js` 在挂载时把 `.srcLog` 与 `.srcHist` 两个节点 `appendChild` 到 `[data-single-slot="log"]` / `[data-single-slot="hist"]` 上。事件早就绑在节点自身，搬家不影响行为，也就不必把 `source.js` 的渲染逻辑拆开重写。

### 34.3 新增路由
| 路由 | 文件 | 说明 |
| --- | --- | --- |
| `GET /lab/dp2` | `scripts/gui/dp2.html` | 深度先验工作台 |
| `GET /dp2.js` | `scripts/gui/dp2.js` | 深度先验的三页签逻辑 |

`/api/lab`、`/api/dp2/infer`、`/api/dp2/infer/runs` 与 `/results/dp2-infer/` 静态产物沿用上一版，没有改动。

### 34.4 坑
- `ns-gui` 的静态路由是一个文件一条 `if`，新增页面必须同时加 `/xxx.html` 与 `/xxx.js` 两条，否则 404、页面静默退回原生控件。
- `.pane.labPane.is-on > .card { flex: 1 1 auto }` 只有在父级是 flex 时才生效；给 `.main` 加 `display:flex` 必须限定在 `body[data-pane-key^="lab."]`，否则会改掉场景工作台的网格布局。

### 37. 条式选择按钮统一成停靠栏胶囊

`/lab/dp2`「查看」页的 彩色深度图 / 16 位灰度 / 点云 一开始是自制的深色圆角块（`.seg` + `.tab.is-on` 自带选中态），跟顶栏分区、数据来源、评测分组那套玻璃胶囊不是一回事。

做法：`#dpPrevSeg` 补上 `dock` 类（`class="seg dock dpPrevSeg"`），选中态胶囊交给 `dock.js`——它扫描页面里所有 `.dock`，自动插入 `.tabpill`，按当前 `.is-on` 项的 `offsetLeft` / `offsetWidth` 定位，并在 `MutationObserver`（class / aria-selected）、`ResizeObserver`、`pane:show` 三种时机重新贴合。

**约定（以后照此办理）：凡是条式选择按钮，都写成 `<div class="seg dock">` + `<button class="tab">`（或 `a`），页面自己不再画选中态胶囊。** 现在 `#capKind`、`#chrClips`、`#chrBody`、`#evalTabs`、数据来源、`#dpPrevSeg` 都是这一套。

**坑**：`#dpPrevSeg` 初始带 `hidden`，`dock.js` boot 时量到的是 0 宽；胶囊能在元素显形后回到正确位置，靠的就是上面那两个观察器，别顺手摘掉。
### 38. 下拉面板改成视口定位（修 /ff 的溢出）

**现象**：`/ff` 的「分辨率」下拉一展开就被切掉半截，面板下沿刚好停在卡片下边。

**根因**：面板原来是 `.sel` 里的 `position:absolute`。`/ff` 的 `.src` 为了自己滚加了 `overflow:hidden`（`style.css` 里「单图/少图：生成历史接着卡片剩下的高度长」那段），玻璃卡 `.card` 也要裁圆角，于是 absolute 面板被祖先直接裁掉。

**做法**（`select.js`）：

1. 面板不再挂在 `.sel` 里，改成 `document.body.appendChild(panel)`；
2. `position: fixed`，展开时按按钮 `getBoundingClientRect()` 算 `left` / `width` / `max-height`，宽取 `max(按钮宽, 292)` 并夹在视口内；
3. 下方放不下且上方更宽裕时翻到按钮上方（`place()` 里的 `up` 分支），再夹一次视口，保证面板整块可见；
4. `scroll`（capture，`.main` 自己滚也算）与 `resize` 时重算，面板不会留在原地。

**为什么要挂到 body**：`.pane` 有 `transform`（进场用），`.card` 有 `backdrop-filter`，这两个都会给后代造新的包含块，`fixed` 会退回成「相对这个祖先定位」，面板就飘到离按钮一百多像素的地方。挂到 body 才是真正的视口坐标。
## 39. 动作按钮封装、漫游 HUD 叠字与「轨道」空白（2026-12-10）

**三处症状**

1. `/ff`「查看」页生成历史每行末尾的「漫游 / 点云」是两颗各自带玻璃底的按钮，直接漂在行尾，没有容器，看着不像一套控件。
2. `/splat` 左下角「漫游 / 轨道」控制条与下面的操作提示压在一起；`/ws` 漫游舞台里 `.splathint` 也和 `.splatctl` 抢同一行。
3. `/splat` 切到「轨道」整块画布全黑，什么都没有。

**修法**

- `.srcActs` 从「flex + 6px 间距」改成一颗胶囊容器（`height: 32px; padding: 2px; border-radius: 999px; background: var(--chip-bg)`），里面的 `.btn.srcAct` 改成无底内块（`height: 26px`、透明背景、悬停才出底色）。动作组从此是一块玻璃，两颗按钮是里面的分段。
- `/splat` 把 `.splatctl` 与 `.hint` 一起装进 `.hudbot`（`position: fixed; left: 20px; bottom: 16px; flex-direction: column; gap: 8px`），两者不再各自 `fixed`；`.hint` 是 `<p>`，默认的上下 margin 也一并清零（原来 44px 的按钮和 16px 的提示在视觉上直接叠住，就是被这个 margin 顶上去的）。
- `/ws` 的 `.splathint` 从「右下角贴边」改成「控制条上方整行」：`left: 10px; right: 10px; bottom: 44px`，舞台再窄也不会压到按钮。

**「轨道」空白的根因**

`splat-view.js` 的 `reset()` 里：

```js
orbit.zoom = Math.max(0.8, norm(vecSub(fly.pos, c)) / Math.max(r, 1e-6));
```

`norm()` 在这个文件里返回的是**归一化后的向量**，不是长度。拿一个数组去除半径得到 `NaN`，`orbit.zoom` 变 `NaN` 之后，`camera()` 里 `d = r * orbit.zoom`、`eye` 全都成了 `NaN`，`lookAt` 的视图矩阵整块无效，于是画布只剩清屏色。漫游模式不走 `orbit`，所以只有「轨道」黑屏。

改成 `Math.hypot(fly.pos[0]-c[0], fly.pos[1]-c[1], fly.pos[2]-c[2])`，并在 `camera()` 的 orbit 分支加一道兜底：`if (!(orbit.zoom > 0) || !isFinite(orbit.zoom)) orbit.zoom = 1.6;`。

**顺手修的一处**：`source.js` 的 `tryMount()` 原来要求挂载点所在 `.pane` 是 `.is-on` 才挂。`/ff` 的 `[data-src="single"]` 在「新建」页签里，直接打开 `/ff#view` 时「查看」页签永远是空的。现在 `data-src="single"` 的面板不看在不在显示中，先挂上（它很轻：一个下拉 + 一次 `/api/ff_runs`）；少图那 120 张缩略图仍然懒挂载。

**验证**：`/ff#view` 有 2 条历史、动作组是 112×32、`border-radius: 999px`、`background: rgba(255,255,255,.06)`；`/splat` 切轨道后 `__splatDiag.eye` 从 `[null,null,null]` 变成 `[-1.65,0.97,2.08]`（亮像素 bbox 294×331）；`/ws` 漫游里 `#splatHint` 600–616、`#liveSplatCtl` 624–650，8px 间距不重叠。

**版本**：`style.css?v=133`、`splat-view.js?v=12`、`source.js?v=4`。
## 40. 点云页与漫游页换成同一套外壳（2026-12-10）

`/pc?ff=<set>` 与 `/splat?ff=<set>` 原来各写各的：`/pc` 用 `.shellwrap` + `.shellhead`（没有 aurora、没有顶栏），`/splat` 干脆是一张 `position:fixed` 的画布加几颗自己画颜色的按钮。两页现在都换成和 `/ff`、`/lab/dp2` 一模一样的外壳：

```
body[data-pane-key] > .aurora + .app > header.topbar + main.main > .pane.labPane > section.card
```

- 顶栏品牌位写「点云」/「漫游」，`.topright` 是 `← 单图前馈`、GPU chip、状态灯。
- 漫游页的「漫游 / 轨道」从浮在左下角的裸按钮升格成顶栏的 `.topnav.dock` 停靠栏：胶囊由 `dock.js` 投放，选中态认 `.is-on`（`splat.js` 的 `syncBtns()` 随之改成切 `is-on` + `aria-selected`，不再切 `on`）。这也是全站约定 —— 条式选择按钮一律 `.seg.dock` / `.topnav.dock` 加胶囊，页面自己不要画选中态。
- 卡片是 `evalhead`（标题 + 等宽读数）+ 一块 `.splatStage` / `.pcStage` 舞台 + `splatFoot` / `pcfoot` 控制行。读数、提示、按钮都在卡片流里，没有再 `position:fixed` 贴在视口上。
- 舞台边框 / 圆角 / 底色全部用令牌（`--line`、`--r-sub`、`--stage`），换主题跟着变。

**CSS 补的一条**：`.topnav a` 之前只认 `<a>`，漫游页的模式切换是 `<button>`（要触发行为不跳转），补了 `.topnav .tab` 一并清掉浏览器默认外观，选中/悬停/胶囊三个状态的规则也扩到它。

**返回入口跟着来路走**：`splat.js` 里 `/splat?ff=` 回 `/ff#view`（← 单图前馈），`/splat?run=` 回 `/`（← 工作台）。`/pc` 永远是 `/ff#view`，它的「去漫游看高斯」链到同名 set 的 `/splat`。

**验证**：`/splat` 顶栏两颗 `.tab`、胶囊 175px 正压「轨道」、舞台 1106×453、控制行 638–704（视口 774）；`/pc` 画布 1106×480、读数 200,000 点、`.pccard h2` 为「稀疏点云」（品牌位已经有一个「点云」，不再重复）。
## 41. 静态对位拆成「新建 / 运行 / 查看」，并把三页签定成新功能的硬要求（2026-12-10）

`/align` 之前只有「结果」一个页签，只能在仓库里跑 `scripts/studio-align.py` 再回来看图。现在它和 `/ff`、`/lab/dp2` 一样是三个页签，能直接选参数跑一次：

- **新建**：场景（`data/ns/*` 里同时有 `transforms.json` 与 `sparse_pc.ply` 的那些，下拉里带帧数）、人物（`data/anny/*/*_fit_tex.glb`）、相机高度（默认 1.6 m）、占画比（0.55）、机位帧（-1 = 自动挑相机）、朝向（留空 = 面向相机）。「生成对位」起一次三步流水线。
- **运行**：状态 / 场景 / 人物三块读数 + 一个滚动日志。日志是 `align-run.py` 的原样 stdout（三条命令行 + 每一步的 `exit`/耗时），页签在跑的时候每 1.2 s 轮询一次；跑完自动把「查看」刷出来。刷新页面之后这块会回填最近一次的日志，不会空着。
- **查看**：还是原来那套图 + 七条读数（`.alRows`），上方胶囊按机位高度离 1.6 m 越近越靠前。手动跑的几次在标签上带时间后缀（`360_room · 01:54`），和早期落在 `results/align-360_room/` 的那张区分开。

**约定（从这里起生效）**：新增功能页一律至少给「新建 / 运行 / 查看」三个页签 —— 新建收参数、运行看过程、查看翻结果。只有一张结果图不算功能完整。

**顺手修的两处**：①手动跑的结果落在 `results/align-runs/<dataset>-<时间>/` 里，`align_runs()` 原来一律拼 `/results/<目录名>/...`，图 404；现在按 `d.parent == ALIGN_DIR` 拼 `/results/align-runs/<set>/...`。②`占画比/朝向`这一行原来被 `.dpGo { margin-left: auto }` 顶到最右，`朝向` 的占位文案被压到只剩半截；`.alCtl` 里把按钮归零、`朝向` 单独 240px。

**验证**：`/align#new` 表单一行五个字段、朝向 240px、按钮紧跟其后；点「生成对位」→ 自动跳「运行」并流日志（三步 4.0 s + 3.5 s + 7.9 s，共约 15 s）→「查看」出现 `360_room · 01:54` 胶囊，点开是第 64 帧、相机高 1.96 m、站位 2.60 m、图 896×597。

**版本**：`style.css?v=136`、`align.js?v=3`。

### 39. 实验室多了一个入口：静态对位（阶段1 的图能在页面上看）

**新页面** `/align`（`scripts/gui/align.html` + `align.js`）：一张图一栏读数，说明它是「scene-meta → person-meta → studio-align」这条链的产物。上方场景切换用的是同一套胶囊（`.seg.dock` + `button.tab`），顺序按「机位高度离 1.6 m 越近越可信」排，所以 `360_room` 排在第一个 —— 花园那张相机高 2.09 m，人物下半身被桌子挡住，只能当反例。

**服务端**：`ns-gui.py` 新增 `align_runs()`（扫 `results/align-*/`，读 `composite.json` 拼 `/results/...` 的 URL）、`/align`、`/align.js`、`/api/align` 三条路由。和 `dp2_runs()` 一样只读产物，不在页面里算几何。

**读数排版**：一开始把 7 条读数塞进 `.evalfigs`（那是「大数字 + 小标签」的网格），`dt`/`dd` 混排后「机位」和它的值被拆到两行。改成 `.alRows` / `.alRow`（`flex`，标签定宽 74px），一条一行。

**封面第三个入口**：`lab.html` 加了一张 `a.modcard`（「静态对位」），`.homeLabCards` 的列从固定 `repeat(2,...)` 改成 `repeat(auto-fit, minmax(210px, 1fr))`，宽屏一行三块，701–900px 两列，700px 以下一列。

**验收**：`/ff` 两个、`/ws` 四个、`/lab/dp2` 一个、`/pick` 三个下拉全部展开后都在视口内、与按钮间距 6px；把视口压到 380px 高时贴底的下拉会向上翻（面板下沿 312 小于按钮上沿 316）。

**约定**：以后新增下拉直接写 `<select>` 即可，`select.js` 加载时会自动增强；不要在卡片内部另写绝对定位面板。

## 42. 动态合成（`/lab/comp`）：会动的人走进场景，和点云互相遮挡（2026-12-10）

阶段 2 的页面。拿一次静态对位的产物（`composite.json` + `sparse_pc.ply`）当场景，把人物换成会播动作的 GLB，用同一个相机渲染：照片当底图、点云当遮挡板、人物播 `walk_fit_tex.glb`。人走到钢琴 / 沙发 / 落地灯后面就该被挡住 —— 这正是这一阶段要验的东西。

**三个页签**（按 §41 立的规矩）：

- **新建**：对位结果（默认挑名字里带 `room` 的那次，garden 的地平面估计不稳）+ 动作 GLB。动作下拉只列 `*_fit_tex.glb`：`dance_hiphop.glb` / `walk.glb` 这些中间文件没有 uv 贴图，选中渲染出来是一尊灰石膏像。「载入合成」把它拉进查看页。
- **运行**：一条状态块（对位结果 / 场景点数 / 人物）+ `/api/comp/scene` 的日志，点云打包命中缓存时会写「复用」。
- **查看**：画布 + 页脚控制带。左侧是锁定机位 / 遮挡 / 点云三个开关，中间是动作下拉、播放暂停、时间轴，右侧是「前后」「左右」两个站位滑条（±2 m / ±3 m，把人推到家具后面才看得出遮挡）和复位视角。读数在高斯数之后接画布尺寸、fps、动作时间。

**画布是 letterbox 的**：照片那帧是 1557×1038，按内参比例缩到舞台里居中，两侧留深色，不做裁切 —— 这是「相机看到什么就是什么」，裁了就不是同一个机位了。

**验收**：`/lab/comp` 载入 360_room → 103,377 个高斯、画布 647×431、人物带肤色贴图（之前是灰的，见 DEVELOPMENT.md §62 的贴图坑）。把「左右」推到 +1.6 m、「前后」+0.6 m，人站到沙发与落地灯后面：开「遮挡」时灯罩和沙发会在人身上切出前后关系，关掉则人物整片盖在家具上（`.tmp/comp-occ-a.png` / `comp-occ-b.png`）。勾「点云」能看到那层点压在照片上的分布。

**版本**：`comp.js?v=10`、`comp-view.js?v=22`、`style.css?v=138`。

---

## 43. 合成查看页的三种视图：机位 / 漫游 / 点云（2026-12-10）

阶段 2.5。不新开页面 —— `/lab/comp` 的「查看」页里多一排胶囊 `#cvModes`（机位 / 漫游 / 点云），和人物状态共用一份 viewer，切视图不丢动作时间与站位。

| 视图 | 相机 | 画什么 | 用来判断 |
|---|---|---|---|
| **机位**（默认） | 锁 composite 内参 | 照片底图 + 人物 + 点云当深度挡板 | 单帧对不对（与阶段 2 逐像素一致） |
| **漫游** | 自由，起始点就是 composite 机位 | 高斯 + 人物，**关掉照片底图** | 人站得对不对、侧面背面会不会穿帮 |
| **点云** | 同漫游 | 103,377 个稀疏点按真实颜色画圆点，人物隐藏 | 这个角度有没有观测支持（盲区一眼可见） |

**键位（漫游/点云两视图通用）**：拖动转视角、`W/A/S/D` 平移、`Q/E` 升降、`Shift` 加速 4×、滚轮调速、`F` 回机位。页脚读数补上「点云 / 578×385 / 166 fps / 步速 1.6 m/s」，步速随滚轮变。

**为什么两视图必须关掉照片底图**：那张照片只在 composite 那一个机位、那一个视锥里成立。一转身还贴着它看，透视就是错的，比没有底图更误导。所以切到漫游/点云就 `setBackground(null)`，并同步把「锁定机位」勾选置灰（镜头已经交给漫游了，勾着不动等于骗人）、「点云」勾选置灰（这两种视图本来就是点云）。

**坑：漫游相机翻面**。第一版用 `yaw/pitch` 绕「世界 up」重建朝向，而 `up` 被 splat meta 里数据集估出来的斜向量 (-0.0202, -0.4531, 0.8912) 覆盖，结果漫游的 camZ 与机位 camZ 符号完全相反（frame 0.303/0.737/0.604，roam -0.303/-0.737/-0.604，eye 与 camY 却一样），满屏只剩十几个近点点斑。改成**朝向直接存四元数**（`roam.q`，`roamForward = AXIS_Z.applyQuaternion`），转视角时 `premultiply` 绕 up 转 yaw、绕 `roamRight()` 转 pitch，从机位 seed 时 `setFromRotationMatrix` 直接抄矩阵 —— 从此不存在「重建朝向」这一步，也就不会翻面。

**坑：点云在漫游里太大/太暗**。点径按视图分：机位 `splatScale`（必须跟照片对齐）、漫游 ×1.3、点云 ×1.6（原来取 `min(splatScale, 0.55)` 在漫游里只有零星几个小点）；片元 discard 阈值从 0.78 放到 1.0（画满整圆，不再留缺口），颜色乘 1.15（稀疏点云在黑底上太暗）。

**坑：下拉（两处，已写进 §7 规范）**：`/lab/comp` 与 `/lab/align` 之前都漏了 `/select.js`，掉回系统灰列表；`#cvAction` 的选项还把 `data/anny/person1`、`person2` 的同名 GLB 显示成两行一样的字，运行结果下拉又拼出「360_room · 01:54 · 360_room」。现在文件名补目录名（`walk_fit_tex.glb · person1`）、后端 label 已含数据集名就不再拼。

**验收**：载入 360_room → 机位视图与阶段 2 一致（`105–103k` 高斯、人物带肤色贴图）；切漫游能走进房间、绕到钢琴背面、`F` 回位；切点云人物隐藏、地面与墙的轮廓和照片对得上；下拉面板是玻璃实色、文案不重复。

**版本**：`comp.js?v=12`、`comp-view.js?v=26`、`style.css?v=139`、`select.js?v=3`。

## 44. 遮挡换成「DP2 深度挡板」：开着是连续整片，关掉退回点云就全是洞（2026-12-11）

阶段 2.6 A/B 档。页脚控制带在「点云」后面多一个 **深度** 勾选（默认开）。它只在**机位视图 + 锁定机位 + 遮挡勾着**时生效，四件事一起满足才走深度挡板，否则照旧用稀疏点云切前后。

- **开着**（默认）：场景遮挡来自 DP2 单帧深度图 —— 一张 640×427 的深度网格挡在相机前，人物被家具切出前后关系，**边缘连续、没有零星空洞**。日志会写「深度挡板 640×427 格 · 锚定 scale 2.07 · abs_rel 4.5%」。
- **关掉**：退回阶段 2 的稀疏点云当挡板。5 cm 格里 3/4 只有 1–2 个点，人物身上就被切成一块块。

**怎么验的**（360_room · walk_fit_tex.glb）：把「前后」推到 0.6 m、「左右」推到 1.6 m，让整个人站到沙发和落地灯后面 —— 深度开：**人完全被家具挡住，一个洞都没有**；关「深度」：人身上被点云打出成片的缺口。退到前后 0.25 m / 左右 1.25 m 是半个身子：腿被沙发挡、上半身露出，交界处是一条干净的边。取消「遮挡」：人整片贴在家具前面。

**为什么不再让点云兼职挡板**：照片底图是稀疏点云撑起来的（点只覆盖有观测的地方），拿它当深度 = 拿「有没有观测」当「远还是近」，洞是必然的。DP2 给的是逐像素连续深度，序关系对，遮挡才成片。

**降级链**：没有 `.venv-dp2` → 日志写「缺 .venv-dp2，跳过深度挡板」；该结果目录没有/不新鲜 `comp/depth.json` → 后端自动跑 `scripts/dp2-depth.py`（13 s 左右），失败就写日志并退回点云挡板。页面不会因为深度缺失打不开。

**验收读数**：`__compDiag` = `{count:103377,w:578,h:385,fps:167,depth:1,dverts:258545,view:"frame",err:0}`。

**版本**：`comp.js?v=14`（内部 import `comp-view.js?v=28`）。
## 45. 稠密点云：311 帧 DP2 深度融成 150 万点，漫游与点云视图这才成片（2026-12-11）

**之前什么样**：点云视图与漫游视图画的是 COLMAP 稀疏点（103,377 点）。5 cm 格里 3/4 只有 1–2 个点，墙和地板是麻点，房间只有轮廓。

**现在**：`/lab/comp` 的 payload 自动优先用融合点云 —— 有 `comp/fused/splat.bin` 就用它（1,500,000 点 / 48 MB / 32 B 一点），没有才退回稀疏 `splat.bin`。载入日志会写「稠密点云 1500000 点 · DP2 311 帧融合 · 5 cm 格密度 p50 3」。机位视图没变（还是照片底图 + 深度挡板），变的是点云与漫游两张视图：墙、地板、沙发连成整片，人在漫游里也站在地板上。

**怎么生成**（不用开浏览器）：

```
cd nerf-scene-demo
./.venv-dp2/Scripts/python.exe scripts/dp2-fuse.py --set align-360_room --stride 3 --voxel 0.02 --max-points 1500000
```

跑一次约 **55 分钟**（311 帧 × 单帧 DP2 约 4.6 s），逐帧深度缓存在 `results/<run>/comp/fused/frames/*-depth.npy`，重跑命中缓存、只重算融合。产物：`comp/fused/splat.bin` + `meta.json`（帧数、体素、密度分位、bounds、耗时）。

**怎么回退**：删 `comp/fused/` 即可，payload 立刻回到稀疏点云；前端不用改。

**验收读数**：5 cm 格密度 p50 **3** / p75 6 / p90 12 / p99 31（原 1 / 1 / 2）；`__compDiag.count = 1500000`；漫游视图 `view:"roam"`、点云视图 `view:"points"` 下房间成片可辨。

**注意**：`.py` 改过要重启 `ns-gui.py` 才生效；`fused/` 不进 git（`results/` 已被忽略），换机器要按上面的命令重跑。

## 46. 视觉十九版：动态丝绸背景、15 套 Bloom 主题、滚轮数字（2026-12-11）

**之前什么样**：12 个页面各自带一段 `.aurora` 三团模糊光斑（CSS 动画），全站只有一套暗玫瑰令牌，颜色写死在 `style.css` 的「视觉十八版」段里，换配色只能改代码。

**现在**：

- **背景**是 WebGL 片元着色器画的动态丝绸（`silk.js`），铺在所有页面最底层。颜色不写死，只读 CSS 令牌 `--silk-1/2/3`（绸面三色）、`--bg-0`（底）、`--ink`；换主题等于换这三个色，着色器不认识任何具体色值。
- **主题**有 15 套，取自 dsh-bloom-theme 插件的 OKLCH 色板，每套一个「印记字 + 中文名 + 一句诗」：黛蓝·黛、朱砂·朱、桃夭·桃、天青·天、竹青·竹、赭石·赭、青金·金、琥珀·琥、落霞·霞、青莲·莲、草色·草、橙黄·橙、银红·银、粉霞·晓、轻黄·桂。每套都有浅色/深色两种模式。
- **数字**凡带 `.num` 类的，自动变成机械滚轮：每位数字是一列 0–9，值变了只滚动变化的那几位（不重建 DOM）。`aria-label` 保留完整数值，给读屏用。

**怎么用**：

1. 右上角（没有顶栏的页面在右下角）有一枚主题按钮，显示当前主题的印记字，点开是面板：上面「浅色 / 深色」二选，下面 15 项网格。
2. 也可以代码切：`window.__bloom.set("mist", "dark")`、`window.__bloom.get()`、`window.__bloom.themes`。选择存 `localStorage` 的 `bloom-theme` / `bloom-mode`，跨页面保持；默认 `dawn` + `dark`（延续原玫瑰暗调）。
3. 页面上写 `class="num"` 就会被滚轮接管；`prefers-reduced-motion` 下不接管，直接显示静态数字。

**接入要写什么**（新页面照抄）：

```html
<link rel="stylesheet" href="/themes.css?v=2">
<link rel="stylesheet" href="/silk.css?v=2">
...
<script src="/theme.js?v=2"></script>
<script src="/silk.js?v=2"></script>
<script src="/numflow.js?v=2"></script>
```

`theme.js` 会自己摘掉页面上残留的 `.aurora` 节点，所以旧页面不用手工删光斑。`home.html`（独立落地页，没有顶栏）不在 12 页里，仍是旧样式。

**亮色模式的对比下限**：`silk.css` 末尾有一段 `html[data-mode="light"]`，把 `--muted` / `--faint` 压到 `color-mix(in srgb, var(--ink) 72%/58%, var(--bg-0))`。不加这段时 `--faint` 实测只有 **2.22:1**（AFA5A9 on 近白底），次级导航项发灰读不出来；加了之后过 AA。暗色令牌本来就够，不动。

**回退**：删掉三个 `<script>` 与两个 `<link>` 就回到纯 CSS 背景（页面底色由 `--bg-0` 决定，不会白屏）。`window.__silk` 若为 undefined 说明 WebGL 不可用，`html[data-silk="off"]` 下走 `silk.css` 里的静态渐变兜底。

**验收读数**：12 条路由（`/`、`/index.html`、`/pick`、`/ff`、`/pc`、`/splat`、`/char`、`/cap`、`/lab`、`/lab/dp2`、`/align`、`/lab/comp`）逐页 `pageerror` 全空；每页 `canvas#silk` 在、`.themeBtn` 在、`.aurora` 数量 0；`/char` 上 `.num` 命中 406 个、实际接管 25 个；切 `mist` 后画面整片转青蓝且 `localStorage` 同步。

**注意**：静态文件不加缓存（`no-store`），改 html/css/js 刷新即生效；但新增的 5 个路由在 `ns-gui.py` 里是显式注册的，**第一次加要重启服务**。

### 46.1 亮色补齐：深胶囊、暗面板、印记字三处返工（2026-12-11）

第一版亮色只换了底色，控件还留着暗色，用户一眼看出三处：

1. **胶囊太深**：「数据集 / 少图」这类分段控件在亮色下仍是暗底。根因是 style.css 的「视觉十八版」把整套 veil / glass / panel / card / lg / sb 令牌写在 :root 上（无条件生效），亮色块只覆盖了 bg / ink / accent 这些核心令牌。修法：silk.css 的 html[data-mode="light"] 里按「浅玻璃」基线把这批令牌整组覆盖一遍（白纱 + line-strong 描边，面板用 bg-1 兑白），暗色一个字不动。
2. **切换页太暗**：主题面板用的是 panel-bg，同属上面那批，一并变浅；面板里的「浅色/深色」药丸跟 accent 走，主题一换就换色。
3. **方框不要字、名字用主题色**：tpSwatch 从「单字印记」改成**纯色块**（24×24、圆角 7），tpBody b 用该主题自己的主色。色值由 theme.js 在启动时把 15 套 × 2 模式的 accent 各读一次存进表（此刻 silk.js 还没加载，扫属性不会触发它的重取色），再逐项写 --tp-accent；切明暗会跟着变。顶栏那枚按钮的小方块也一起改成色块。
4. **附带的原生控件**：十八版把 color-scheme 定成 dark，亮色下 input[type=checkbox] 画成黑块。silk.css 给亮色加 color-scheme: light，并给勾选框/单选/滑杆加 accent-color: var(--accent)。

**验收**：亮色（桃夭）下 /index.html、/pick、/lab/comp、/char 四页——分段胶囊与卡片为浅玻璃、主题面板白底可读（panel-bg 解析为 color-mix(in srgb, #FFFDFE 86%, #fff)）、勾选框与滑杆为主色、色块与色名逐项对应（黛蓝蓝、朱砂红、竹青绿…）；暗色面板与原来一致（深底 + 主题色块）。资源版本 ?v=3。

### 46.2 三条体验瑕疵：空态滚动条、丝带不动、日志白字（2026-12-11 晚）

1. **只有一行也长滚动条**：新建页的日志框空态只有「选一个数据集，点「生成」。」一行，右侧却挂着一条滚动条。原因是 font-size 12px × line-height 1.7 = **20.4px**，行盒小数在部分缩放/DPR 下使 scrollHeight 比 clientHeight 多 1px，overflow: auto 就画出滚动条。改成整数 **line-height: 20px** 后消失（内容真长到超过 max-height 时照常滚）。

2. **丝带不动**：原来只有 warp 的 fbm 在极慢漂移（t = uTime×0.35，位移系数 0.04–0.06），整屏看上去像一张会呼吸的静态图。改成让折棱本身走起来：整体横移 `q = p + vec2(t*0.16, sin(t*0.7 + p.x*1.1)*0.06)`（t = uTime×0.55），三组折棱再各加自己的时间相位（+t×0.35 / +t×0.55 / +t×0.85），丝缕沿竖直向上流（`(q.y + t*0.10)*120`）。1.4 s 内两张首页截图能看出折棱整体右移并改形。

3. **字体压在背景上看不清**：亮色下训练日志整片是**白字浅底**。因为 themes.css 的亮色块把 `--log-bg / --log-ink` 也按暗色写了一套（近白字），而日志面板本身的底色在亮色下已经被其它规则改成透明。修法是在 silk.css 的亮色基线里补上这两枚：`--log-ink` = ink 88%，`--log-bg` = bg-1 兑白。同时把亮色的对比下限整体抬一档：`--muted` 72%→**80%**、`--faint` 58%→**68%**；内容面不透明度也加厚（卡片 .58→**.76**、面板 86%→**94%**、玻璃 .46→.62、输入 .68→.80、顶栏 .44→.62），并把亮色丝绸振幅 0.44→**0.36**，让绸面只在边角出现、不压字。

**验收**：/index.html 运行页日志为深字浅底、行与行可读；/char 新建页空态日志框无滚动条；首页暗色 1.4 s 前后截图折棱位置与形状均有变化；暗色面板、暗色日志（仍是浅字深底）无回退。资源版本：style.css **v=141**、silk.css **v=6**、silk.js **v=4**。

### 46.3 少图缩略图墙压住页脚（/pick 与工作台「少图」）

`source.js` 的 `fitGrid()` 按视口把缩略图墙折成**整行**高度（`rows = floor((innerHeight - top - tail - 12 + gap) / (rowH + gap))`），行数被 `max(2, …)` 兜底。工作台那页的 `.srcGrid` 有一条 `.pane[data-pane="new"]` 作用域的 `overflow-y: auto`，所以「行数算少」只是滚一下；但 `/pick`（独立页）没有那层作用域，网格是 `overflow: visible` —— 算 2 行、实际 3 行时，第三行**直接画到页脚的迭代 / 开始训练输入框上面**，看起来像按钮压在图上。

两处一起改：
1. `style.css` 的基础 `.srcGrid` 补 `overflow-y: auto; overscroll-behavior: contain;` —— 高度由 JS 折算，但溢出必须自己滚，不能再溢到兄弟节点上（工作台那条作用域规则继续覆盖滚动条样式）。
2. `fitGrid()` 的底部余量 `- 28` 改 `- 12`，同视口下能多留一整行。

**验收**：/pick 1080×774 —— 墙 h=305 / scrollHeight=463，页脚 top=492 在墙 bottom=480 之下，重叠量 **-12px**；工作台「少图」墙 bottom 581、页脚 top 593，同样 -12px，两处都不再压字。资源版本：style.css **v=142**、source.js **v=5**（工作台 **v=14**）。

**补一条**：日志条的标题「训练日志」当时还是白字 —— 它用的是 `--rail-ink`（rail 是暗色侧栏那套令牌，写在 :root 上，亮色块没覆盖）。亮色基线里一并把 `--rail-ink / --rail-ink-2 / --rail-ink-3` 指回 `--ink / --muted / --faint`。判断方法：亮色下 `.logtitle` 的 computed color 若是 `rgb(245,244,241)` 就是没覆盖。












## 47. 合成场景向导：选场景 + 选人物 → 进度与参数 → 自动进入查看（2026-12-15）

`/lab/comp` 的「新建」原先只能选**已有**的对位结果和动作去载入。现在它能**在 GUI 里从头跑一次合成**：选一个重建好的场景、一个重建好的人物，给一组机位参数，点「开始合成」。

### 47.1 新建页

- 「场景」`#cmpScene`：来自 `GET /api/compose/options` 的 `scenes` —— `data/ns` 下带 `transforms.json` + `sparse_pc.ply` 的目录（19 个）；已知 Brush 训练结果且已导出的标「名字 · N 帧 · Brush 30000」（当前 `360_room · 311 帧 · Brush 30000`）。
- 「人物」`#cmpPerson`：`data/anny` 下带贴图的 `*_fit_tex.glb` / `*_flame.glb`，共 10 个。
- 「机位参数」折叠（`details#cmpParamsBox`）七项，留空 = 交给对齐脚本自己挑：相机高度（`#cmpCamH`，默认 1.6）、占画比（`#cmpFill`，0.55）、朝向 `#cmpYaw`、机位帧 `#cmpFrame`、人-相机距离 `#cmpDist`、输出宽度 `#cmpWidth`（896）、采样点 `#cmpSamples`（260000）。
- 原来的「对位结果 + 动作 → 载入合成」收进「打开已有合成（不重新跑）」折叠 `#cmpOldBox`，一条都不删。

### 47.2 运行页

点「开始合成」→ `POST /api/compose/run`（body：dataset / person / camera_height / fill / yaw / frame / distance / width / samples）→ 返回 `{ok, set}`，页面切到「运行」页签，每 700 ms 轮询 `GET /api/compose/status?set=`。

- 进度条 `#cmpProgFill` + `#cmpProgPct` + `#cmpProgText`（「当前步骤 · 用时 x s」）。
- 六步清单 `#cmpSteps`：读场景元数据 → 读人物元数据 → 单帧硬对位 → 打包场景点云 → 接 Brush 外观（3DGS）→ DP2 深度挡板；每步有 ✓/…/✗ 状态、耗时、一行结果 note（无可用的 Brush run 时第 5 步标「跳过」并保留点云兜底）。
- 参数值 `#cmpValues`：逐个 `div.figtile`（dt/dd）显示已产出的数字 —— 相机高度、占画比、朝向、人-相机距离、机位帧、米/单位、人物身高、地面拟合 RMS、场景点云、采样点、可见/遮挡点、输出图、点云兜底高斯、兜底半径、**场景 3DGS、3DGS 中位半径、Brush 导出**、深度挡板、深度模型。
- `#cvLog` 显示 `compose.log`；顶部四个格子 `#cvFigs` 填 状态 / 场景 / 人物 / 高斯。

### 47.3 完成与接口

- 完成 → 自动 `loadScene(set, person)` 并切「查看」页（`Panes.show('view')`），之后的载入/切动作与原来一致。
- 后端：`scripts/compose-run.py`（六步子进程：`scene-meta.py` → `person-meta.py` → `studio-align.py` → `comp-pack.py` → `brush-to-comp.py` → `dp2-depth.py`）写 `results/align-runs/<set>/progress.json`、`compose.log`、`composite.json`；`ns-gui.py` 新增 `compose_options()` / `compose_start()` / `compose_status()` 三个函数与 `COMPOSEJOB` 全局。
- 新运行目录里：`comp/`（含 `comp/brush/splat.bin` + `meta.json`，如果该数据集有已完成的 Brush run）、`align.png`、`compose.log`、`composite.json`、`person.json`、`progress.json`、`scene.json`。

**验收（2026-12-15）**：`360_room` + `data/anny/person1/walk_flame_fit_tex.glb`，机位参数全空，点「开始合成」→ 进度 3% → 63%（12 个参数值卡片已出）→ 100% 自动切「查看」；`diag.count = 102356`、`fps = 165`、`err = 0`、`window.__bootErr = []`；set `360_room-20261215-002808`。三次运行 30.7 s / 40.2 s（PowerShell POST）均成功。
**资源版本**：`comp.js?v=20`、`style.css?v=144`。

### 47.4 补丁：合成向导接上 Brush 3DGS 外观（2026-12-15）

- 问题：向导产出的 set 走「漫游」档很糊——`comp_payload` 的场景三档优先级里它只命中第三档 `comp/splat.bin`（`comp-pack.py` 打的 102,356 个各向同性点球，只用来验遮挡）。已手工跑过 `brush-to-comp.py` 的 `align-360_room` 才有第一档 `comp/brush.bin`（778,960 个各向异性高斯）。
- `scripts/compose-run.py`：在 `comp-pack` 与 `dp2-depth` 之间新增第 5 步 **`brush-comp`（接 Brush 外观 3DGS，权重 .20）**；`find_brush_run(ds)` 自动找 `outputs/_runs/<run>/status.json` 里 `model=brush`、`data` 等于当前数据集、`state=finished` 且有 `export_*.ply` 的最新 run；调 `brush-to-comp.py --run <run> --dir <新 set>`。新增 `--brush-run`（指定）与 `--no-brush`（关闭，回到点云兜底）；没有可用 run 时该步 `skipped`。进度值新增 `场景 3DGS`、`3DGS 中位半径`、`Brush 导出`。
- `scripts/brush-to-comp.py`：新增 `--dir` 与 `resolve_align_dir(dir, set)`，现在能写 `results/align-runs/<set>/comp/brush/`（原 `--set` 只找 `results/<set>`）；`--set` 变可选。
- `scripts/gui/comp.html`：新建页说明改六步；`docs/ROADMAP-LOCAL.md` §11.10 同步。
- 验收：旧 set `360_room-20261215-002808` 回填 `comp/brush/` 后 reload → `diag.count = 778960`、`gsOn = true`、`err = 0`，漫游档清晰（`.tmp/brushfill-roam.png`）。端到端新跑 `360_room-20261215-020201`：41.7 s、六步 2.5→100%、`brush-comp done 778960 点 · 23.8 MB · export_30000`、`dp2-depth DepthPro2-B · abs_rel 5.55%`。

## 48. Brush 实时评测：eval_<step> → live.jsonl（2026-12-15 夜）

- 问题：「实时」区块（`#live`）对 Brush 只有一行灰字「brush 没有实时评测」，顶部「当前运行」卡是 `PSNR —` + 「第一个检查点之后出现 PSNR 曲线」。原因是 Brush 非 tty 不打印 PSNR，`brush-run.py` 一直写 `psnr: null / psnr_history: []`；但开训带了 `--eval-save-to-disk`，每个 `--eval-every` 步在 `<run>/eval_<step>/` 落的整批留出视角 PNG 一直没人拿来算。
- 新增 `scripts/brush_live.py`：把 `eval_<step>/*.png` 与 `data/ns/<ds>/images/<同名>` 的 GT 逐张比 PSNR（与 `brush-eval.py` 同口径：预测图 bilinear 缩放到 GT 尺寸），均值写一行 `{step, ts, views, psnr, psnr_std, bl_psnr:null, abs_rel:null, view:"live/step_%06d_view.png", source:"brush-eval"}` 到 `<run>/preview/live.jsonl`，并把该步第一张留出图拷到 `preview/live/step_%06d_view.png`。
- `scripts/brush-run.py`：后台线程 `_live_loop`（2 s 一跳，不挡进度轮询）调 `brush_live.update()`；主循环用 `_live_hist()` 把 `preview/live.jsonl` 读成 `status.json` 的 `psnr_history`，`psnr` 取最后一条；收尾 join 线程并补算一次。
- 落盘时机：`update(settle=1.2)` 只在 eval 目录最后一张 PNG 写完 >1.2 s 后才算（Brush 是一张一张写的：首测 400 步只数到 60/96 张、600 步 29 张、800 步 22 张，各步口径不一）；已有记录 `views` 少于实际张数会重算并重写整份 jsonl。
- `scripts/gui/app.js`（v76）：有 live 记录就按普通检查点走（PSNR 曲线 + 留出图 + 列表）；`bl_psnr` 为 null 时不显示「低频 PSNR」小格，列表里的「低频 —」与「点云未与真值比对」（`source==="brush-eval"`）也隐藏；空态文案统一「等第一个检查点」。
- 回填：`brush_live.py --run outputs/_runs/20261215-231554_brush` → 6 步（500…3000）PSNR 16.29 / 18.13 / 18.86 / 19.47 / 19.73 / 20.06 dB（每步 96 张留出视角），并把 psnr 与 psnr_history 补进该 run 的 `status.json`。页面反映：实时区块曲线 500→3000、顶部卡片 PSNR 20.06。
- 验收：短训自测 run（tanks_train 800 步、eval-every 200、`.tmp/brush-live-test2.log`）训练中写 4 条 `views=96` 的记录，PSNR 13.324 / 15.128 / 16.426 / 17.134 dB，`status.json` psnr=17.134 / psnr_history 4 条；自测 run 已挪到 `.tmp/selftest-runs/`，最新 run 仍是 `20261215-231554_brush`。截图 `.tmp/brush-live-final.png`。
- 未做：BL-PSNR（要逐帧 FFT，暂 null）、SSIM/LPIPS 未进在线曲线；2026-12-14 两轮 360_room 历史 run 还没回填。

## 49. 「漫游」与「评测」拆开：漫游页只放可漫游的 3DGS 舞台（2026-12-15 夜）

- 用户指正（2026-12-15）：原「漫游」页签里只有一堆实时评测数据，「正常来说漫游页会显示一个可以用来漫游的东西，数据应该写在评测页」——「你把漫游和评测混为一谈了」。§48 的 `#live` 整块（曲线 + 留出图 + 指标 + 列表）被搬去「评测」页。
- `scripts/gui/index.html`（`style.css?v=144→145`、`app.js?v=76→77`、`numflow.js?v=3→4`）：
  - `#pane-roam` → `<section class="roam card" id="roam">`：`#roamMeta` + `.roamstage`（`#roamSplatCanvas` 画布、`#roamEmpty`、`#roamSplatCtl` 漫游/轨道 + `#splatSpeed`、`#splatHint`）+ `.roamnav`（`#roamPrev` / `#roamRange` / `#roamNext` / `#roamStepText`）。只留一个能拖能走的高斯舞台。
  - `#live`（实时评测卡）移到 `#pane-eval` 的 `#eval` 之后：`#live` 去掉 splat 相关节点（`liveSplatCanvas/liveSplatCtl/liveSplatEmpty`），`liveCtl` 只留三键（跨视角 / 几何 / 点云）→ CSS `#liveCtl{grid-template-columns:repeat(3,minmax(0,1fr))}`。
- `scripts/gui/app.js`：`SVIEW` 改绑 `roamSplatCanvas`；`Panes.onShow("roam")` 改调 `renderRoam()`；新增 `renderRoam()` —— 有 `SPL.steps` 就显示舞台与版本滑条并 `SVIEW.load(...)`；没有就只写空态文案（`还没有导出可漫游的高斯 —— 当前 3000 / 90000 步`、`roamMeta=等第一次导出`）。删除 `liveSplatMode()` 和 `renderLive()` 里的 splat 分支；`livePrev/liveNext/liveRange` 只改 `LIVE.idx`；`pollSplat/pollFF` 末尾改调 `renderRoam()`，不再把 `LIVE.view` 自动切成 splat；`openFFInRoam` 不再设 `LIVE.view`。
- `scripts/gui/style.css` 尾部：`.roamstage{position:relative;border-radius:var(--r-sub);overflow:hidden;background:var(--stage);aspect-ratio:16/10}`、`.roamstage canvas` 绝对铺满、`.roamnav` 一行 flex 滑条、`.roamstep` 小字 nowrap。评测页有两张卡后不能再沿用「单卡吃满剩余高度」的 flex column：`.pane[data-pane="eval"].is-on{display:block}`、`.eval{margin-bottom:16px}`、`.evalbody{flex:initial;grid-template-rows:auto;align-items:start}`、`.evalchart{height:360px}`、`.evalside{overflow:visible}`。注意整个页面的滚动容器是 `main#top.main`，不是 document。
- numflow.js 的一个 bug 这次被重设文本的读数触发：外部 `textContent = ...` 之后 `.num` 节点里只剩一个文本节点，但 `sameShape` 只看状态里的 `st.cols`，误判为同形走「只改滚动条」更新 → 第一个 fixed 字符（「第」）把整串设成首字。修：`sameShape` 必须同时满足 `node.children.length === chars.length`，否则整块重建。
- 验收（2026-12-15 深夜）：临时把 12-14 的 room-1297 run 变最「新」（挪走 231554 run、前移 134744 status.json mtime）→ reload 切「漫游」：大舞台载入 3DGS，滑条「上一版/下一版」、「第 30000 步 · 400000 高斯」、「共 10 次导出」正确（`.tmp/split-roam-with-data.png` / `.tmp/split-roam-with-data-nav2.png`）；再还原（mtime 回 12-14 14:23:47，run 挪回）→ 空态 `.tmp/split-roam-restored.png`，`/api/state` 回到 brush-tanks_train 20.063。评测页两张卡正常：`.tmp/split-eval-fixed-top.png` / `.tmp/split-eval-fixed-mid.png` / `.tmp/split-eval-final-top.png`。

## 50. 高斯数量：40 万只是预览抽稀上限，现在全量预览 + Brush 上限可自定义（2026-12-16）

- 起因：漫游页显示「第 30000 步 · 400000 高斯」，用户问是不是太少、能不能自定义。查证：`scripts/brush_splat.py` 的 `--max-points` 默认 400000，而 `ns-gui.py` 的 `splat_step_convert` 与 `brush-run.py` 的 `make_splat` 都没传这个参数 → `export_30000.ply` 的 **778,960 个高斯被随机抽到 40 万**；每步 count 都停在 400000 就是抽稀的痕迹。模型本身是 778,960（comp 页一直是全量）。
- 全量预览：`brush_splat.py` 改 `max_points=0` 语义为「不抽稀」（`pack_splats`：`if max_points and n > max_points:`），meta 新增 `"max_points"`（0=全量）。`splat_step_convert`、`brush_splat()`、`brush-run.make_splat` 都显式 `--max-points 0`；三处缓存判定要求 `meta.max_points == 0`，**旧 40 万缓存（无此字段）自动判过期重转**（`splat_steps` 只对有 PLY 的 Brush step 判）。实测 export_30000 → count 778,960 / 24.9 MB / 6.3 s；8502 自测 `/api/splat_steps?run=20261214-134744_brush` 返回 778960。
- 训练上限可调：`新建` 页模型选 brush 时多出「高斯上限（brush）」数字输入（`#fMaxWrap` / `#fMax`，默认 1500000，min 10000 / max 4000000 / step 100000；`grid-column:1/-1` 独占一行，换成 splatfacto 等自动 hidden）。`app.js` 起训 body 带 `max_splats`（非 brush 恒 0）；`ns-gui.py do_start` 的 brush 分支校验 10000–4000000 后追加 `--max-splats N`，不填=启动器默认 1500000。`--max-splats` 只是上限，最终高斯数由致密化决定；8 GB 显存建议 ≤ 1500000。
- 版本：`index.html` 的 `app.js?v=77→78`（html 自身 no-store 不需 ?v）。
- 验收（8502 临时实例，未动 8501 用户自己起的服务）：`.tmp/maxsplats-form3.png` 表单；截获的 `/api/start` body：brush → `max_splats:800000`，splatfacto → `0`；`max_splats=5` → 报错「高斯上限要在 10000–4000000 之间（8 GB 显存建议 ≤ 1500000）」。**改 `.py` 必须重启 GUI 服务**，只刷新页面旧进程不认新参数。
- 未改：`comp-pack.py` 600000（点云兜底档）、`brush-to-comp.py` 1500000（comp 页全量实测 778,960）、`brush-render-video.py` 900000（视频渲染另说）。

## 51. Brush 的三个默认值坑：致密化停止步 / 评估留出间隔 / 最大分辨率（2026-12-16）

- 起因：用户问「PSNR 为什么卡在 24.6 不上涨」。查 `brush_app.exe --help`：`--growth-stop-iter` 默认 **15000（绝对步数，不随 `--total-steps` 变）**；`brush-run.py` 没传 → 90000 步的 run 从 15000 步起不再致密化。实测 `outputs/_runs/20261216-102537_brush`：高斯 9,000 步 442,255 → 18,000 步 692,902 → 45,000 步 724,885（基本停长），PSNR 15,000 步 24.29 → 45,000 步 24.67（+0.38 dB / 30,000 步）。不是 `--max-splats` 到顶（只用了 72 万 / 150 万）。
- `scripts/brush-run.py`：新增 `--growth-stop-iter`（不传 = `max(1000, iters // 2)`，超过 iters 截到 iters）、`--eval-split-every`（默认 8，原写死 3）。cmd 追加这两个参数；`status.json` 的 `base` 里记 `growth_stop_iter` / `eval_split_every`；train.log 首行打印「致密化停止 N 步，评测间隔，留出间隔每 N 张」。
- `scripts/ns-gui.py do_start` 的 brush 分支：读 `growth_stop_iter`（0=自动，100–iters 否则报错）、`eval_split_every`（2–50）、`max_resolution`（128–4096；GUI 传的是乘过缩放的最终像素宽，缺省仍 640×res_scale）。
- `scripts/gui/index.html`：模型选 brush 时显示两行 `.brushOnly`：`#fGrowth` 增长停止步（默认 0，占位「自动 = 迭代的一半」）、`#fSplit` 评估留出间隔（3/5/**8**/10，默认 8）、`#fMaxRes` 最大分辨率（默认 640），连同原 `#fMax` 高斯上限。`app.js?v=78→79` 的 `applyModelRules()` 统一改 `document.querySelectorAll(".brushOnly")` 的 hidden；开训 body 多了 `growth_stop_iter`、`eval_split_every`、`max_resolution`（= fMaxRes × fRes）。
- 验收（**不实际开训**）：8502 临时实例（新代码）→ 模型切 brush：两行 brushOnly 显示、默认 0 / 8 / 640；拦截 `/api/start` 的 body：`{max_splats:1500000, growth_stop_iter:0, eval_split_every:8, max_resolution:640}`；用非法值打 `/api/start`：growth 999999 → 「增长停止步要在 100–30000 之间…」、split 1 → 「评估留出间隔要在 2–50 之间…」、max_resolution 99999/100 → 「最大分辨率要在 128–4096 之间」；未产生新 run 目录。py_compile / node --check 通过。截图 `.tmp/brush-options-form.png`。
- 没做：没有用新参数复测（用户说不要直接复测）；正在跑的 `20261216-102537_brush`（旧参数）未动。生效要重启 8501 服务。
- **回归（2026-12-16 11:15）**：加参数时旧的 `"--eval-split-every", "3"` 还留在 `brush-run.py` 的 cmd 列表里，新的一行又追加了一次 → Brush clap 报 `error: the argument '--eval-split-every <EVAL_SPLIT_EVERY>' cannot be used multiple times`，exit 2，界面 0 步秒失败（`20261216-111501_brush` / `20261216-111553_brush`）。**子进程 stdout 之前丢给 DEVNULL，日志里看不见这条报错**。修：删掉旧行；子进程输出改写到 `brush.out.log`，非零退出时把末 8 行抄进 `train.log`。冒烟（300 步、growth 150、split 8）：exit 0，eval 100/200/300、留出 32 张、PSNR 16.29 dB，run 已移到 `.tmp/selftest-runs/`。
