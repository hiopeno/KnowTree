# KnowTree 可视化看板（Dashboard）深度美化与排版重构计划

> **目标定位**：在不破坏离线零依赖、纯整数模型与全部交互/安全契约的前提下，对 `src/knowtree/viz.py` 内嵌单页静态看板进行系统性视觉升级——重点重构**知识点详情抽屉（Leaf Detail Drawer）**的排版、信息层级与阅读舒适度，并同步减噪升级**顶部概览、知识树热力图、趋势图时间轴与待巩固清单**，使其达到沉静、精致的学术/研究工作台质感。

---

## 0. 硬性约束与红线（必须 100% 遵守）

1. **零外部依赖 & 离线单文件**：严禁引入 `<link href>`、`<script src>`、Google Fonts 或任何外链图标/CDN；所有图标使用极简内联 `<svg>`，仅保留 1 个内联 `<script>` 块与 `#knowtree-data` JSON 块。
2. **严守历史视觉与内容约定（绝不倒退）**：
   - **禁止**重新引入 `.context-tag` 或任何蓝色胶囊/艺术徽章来包裹背景描述；
   - **「新学内容与背景」**：严格保持 `新学内容：` 在上、`背景：` 在下，两者使用完全一致的字体、字号与文字颜色；附件超链接（`.source-link`）直接追加在 `背景：` 描述的末尾（同字号克制下划线，带 `target="_blank" rel="noopener noreferrer"`，本地缺失文件显示 `（本地文件已移除）`，无胶囊）；若无 `context` 文本仅有附件时渲染为 `背景：<a class="source-link"...>`；
   - **「节点专属变更轨迹」**：保持纯粹的分数演化记录（时间 · 信号/跳过原因 + 分数变化 + 当次 `note`），**绝不**重复渲染新学内容、背景或附件链接；
   - **严格遵守 `AGENTS.md`**：替换旧样式即删除死 CSS，不留废弃类与并行样式。
3. **保留全部 DOM ID 与 `tests/test_viz.py` 的 JavaScriptCore (`jsc`) 切片锚点**：
   - 必须保持现有核心元素 ID 不变（`user-meta`、`legend-bar`、`kpi-grid`、`dist-bar`、`tab-count-tree/trend/review`、`tree-search`、`only-measured`、`btn-expand-all`、`btn-collapse-all`、`tier-filter-chips`、`tree-root`、`trend-chart`、`timeline-filter-chips`、`timeline-root`、`review-filter-chips`、`review-root`、`drawer-backdrop`、`leaf-drawer`、`drawer-breadcrumb`、`drawer-title`、`drawer-close`、`drawer-body`）；
   - 必须保持 `tests/test_viz.py` 中 `_js_section` 依赖的 JS 函数签名与注释边界不变：
     - `  function esc(val)` → `  function safeSourceHref(` → `  function formatDateTimeMinute(` → `  function highlightText(` → `  // ---- View 1:`
     - `  const treeState = {` → `  function renderTree() {` → `  function renderTierChips()`
     - `  function openLeafDrawer(path)` → `  function closeLeafDrawer()`
     - `  function renderTimeline()` → `  // ---- View 4:`
   - 抽屉分区标题必须保留精确标记 `<h3>历史误区</h3>`、`<h3>新学内容与背景</h3>`、`<h3>节点专属变更轨迹</h3>`（若要加条目计数徽标，放在同级包裹容器 `<div class="drawer-section-head"><h3>...</h3><span class="section-count">N</span></div>` 中，不要破坏 `<h3>...</h3>` 内部文本！）；
   - `背景：` 行所在容器为单个 `<div class="learning-line">背景：...<a class="source-link" ...>...</a>...</div>`，内部不要在链接前插入额外 `</div>`，以免破坏 `jsc` 测试中对背景行的切片断言。
4. **不碰无关文件**：仅改动 `src/knowtree/viz.py` 及必要的 `tests/test_viz.py` 回归断言；严禁改动 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md` 或任何后端评分/存储 Schema；不要自动 `git commit`。

---

## 1. 设计语言升级：沉静学术研究工作台风格（Editorial Research Workspace）

### 1.1 色彩与表面层次（CSS Variables 重构）
- **背景与卡片表面**：
  - 页面底色改为温润纸感浅灰白 `--bg: #f5f6f8`（带极轻微径向顶部柔光或保持纯洁微暖底色，避免廉价渐变）；
  - 卡片表面 `--surface: #ffffff`，次级表面 `--surface-alt: #f8f9fb`，柔和悬停面 `--surface-hover: #f1f4f9`；
  - 细腻边框体系：`--border: #e5e8ef`、`--border-strong: #cfd6e4`；
  - 高可读性墨色文字：`--text: #111827`、`--text-muted: #4b5563`、`--text-subtle: #6b7280`；
  - 主强调色改为克制沉稳的深石板蓝/学术青靛 `--accent: #2563eb`（浅色态 `--accent-soft: #eff6ff`，边框 `--accent-border: #bfdbfe`）。
- **六档掌握度语义色（降刺眼、提和谐）**：
  - 保留 6 档语义色相辨识度（灰 / 珊瑚红 / 暖琥珀 / 天蓝 / 翡翠绿 / 暖金），微调背景与描边饱和度，使浅底徽章温润不刺眼；
  - 统一圆角体系（`--radius-lg: 16px`、`--radius: 12px`、`--radius-sm: 8px`）与柔和分层阴影（`--shadow-sm`、`--shadow`、`--shadow-drawer`）。
- **排版细节**：
  - 优化系统无衬线字体栈与 `font-feature-settings` / `-webkit-font-smoothing: antialiased`；
  - 所有数值、分数、日期时间统一 `font-variant-numeric: tabular-nums`；
  - 长路径、长标题与长 URL 统一做 `overflow-wrap: anywhere` / 合理的单行省略，杜绝横向撑爆。

---

## 2. 核心重点：知识点详情抽屉（Leaf Detail Drawer）全面重构

针对当前抽屉偏窄（`460px`）、面包屑重复、ISO 时间戳裸露、「新学内容与背景」错用 `.timeline-item` 导致左杠错位、分区无呼吸感等问题，做以下 6 项深度改造：

### 2.1 抽屉容器与头部（`.drawer` & `.drawer-head`）
- **宽度与动效**：宽度提升至 `width: min(580px, 94vw)`；遮罩增加轻度毛玻璃 `backdrop-filter: blur(4px)`；滑入动效改为顺滑减速曲线 `transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1)`；自定义细滚动条。
- **去重后的结构化面包屑（`#drawer-breadcrumb`）**：
  - 修复当前 `学科 / 课程 · 课程/模块/节点` 重复显示课程名的问题：从 `leaf.path` 拆出父级层级（去掉末尾节点自身名），渲染为清爽的 `学科 › 课程 › 模块 › 分组`（用柔和分隔符 `›`）。
- **抽屉头部（`.drawer-head`）**：
  - 左侧面包屑（`12px`，`--text-subtle`，自然折行）+ 醒目但不笨重的知识点主标题 `#drawer-title`（`20px`，`font-weight: 700`，`line-height: 1.35`）；
  - 右侧精致圆角关闭按钮（`34px × 34px`，清晰 hover 与 focus 反馈，支持 `Esc` 关闭）。

### 2.2 掌握度 Hero 概览卡（替代散落的裸分数 + 3 个 span）
在 `.drawer-body` 顶部构建一块统一的 **`.drawer-hero`** 浅底卡片（`background: var(--surface-alt)`、`border: 1px solid var(--border)`、`border-radius: var(--radius)`、`padding: 16px 18px`）：
- **上半区**：左侧超大 `tabular-nums` 分数（`44px`，配 `/ 100` 淡色分母）+ 档位徽章 `tierPill`；右侧/下方配一条细腻的 `6px` 掌握度主进度条（按档位着色）。
- **下半区（3 列指标网格 `.drawer-meta-grid`）**：
  - 3 张等宽微信息格（白底微边框或分隔线排版）：
    1. `实测次数`：`leaf.evidence_count` 次
    2. `上次巩固`：`leaf.last_applied_date || "暂无"`
    3. `最近出现`：**修复当前直接输出原始 ISO 字符串 `2026-12-14T13:18:12+08:00` 的问题**，改用 `formatDateTimeMinute(leaf.last_seen_at, "") || "暂无"` 格式化为 `2026-12-14 13:18`！

### 2.3 「上限策略与解锁进度」美化
- 统一到更协调的视觉配色：10 格阶段进度条 `.stage-grid` 高度加大至 `28px`、圆角 `6px`、`gap: 5px`，清晰区分三态：
  - **已掌握（`.filled`）**：沉稳主色实心白字（与全站协调，不再用突兀高饱和亮紫）；
  - **已解锁待恢复（`.unlocked`）**：柔和主色浅底 + 细虚/实边；
  - **未解锁**：浅灰底 + 淡色数字。
- 下方的状态说明文字改用轻量 `.drawer-callout` 提示条（`padding: 9px 12px`、圆角 `8px`、根据是否 `cooldown_ready` 呈现浅绿提醒或浅灰说明），一目了然。

### 2.4 「历史误区」独立提示卡片列表
- 替代原本裸露的 `<ul><li>`：改为 `.misconception-list`（无默认圆点，flex 纵向间距 `8px`），每条误区为一张柔和的浅暖红底卡片 `.misconception-item`（`background: #fef2f2`、`border: 1px solid #fecaca`、`border-left: 3px solid #ef4444`、`border-radius: 8px`、`padding: 10px 12px`、`line-height: 1.6`），既醒目防踩坑又不显得生硬。
- 空态采用统一的轻量 `.drawer-empty`（柔和居中/左对齐虚线微框或克制浅灰文案）。

### 2.5 「新学内容与背景」专属笔记卡片（彻底告别错借 `.timeline-item`）
- **删除**对 `.timeline-item` 的错用，改为专属 `.learning-list` + `.learning-card`：
  - 全圆角卡片（`border-radius: 10px`、`background: var(--surface-alt)`、`border: 1px solid var(--border)`、`padding: 12px 14px`），**去掉左侧 3px 突兀竖杠与 `margin-left: 6px` 错位**；
  - 顶部一行克制的时间戳 `.learning-time`（`12px`、`--text-subtle`、等宽数字）；
  - 正文区域舒适行高（`line-height: 1.65`）：
    - 第一行：`<div class="learning-line">新学内容：...</div>`
    - 第二行（`margin-top: 6px`）：`<div class="learning-line">背景：...（附件：<a class="source-link" ...>...</a>）</div>`（无 `context` 时为 `背景：<a class="source-link" ...>...</a>`）；
  - 严格保持 `新学内容：` 与 `背景：` **完全相同的字体、字号（`13.5px`）、颜色（`var(--text)`），绝无蓝色胶囊**；
  - `.source-link` 采用精致的克制下划线（`text-decoration-color: rgba(37, 99, 235, 0.45)`，悬停变主色与实线下划线，`overflow-wrap: anywhere` 防长链接撑破卡片）。

### 2.6 「节点专属变更轨迹」精致时间线（保持纯粹分数演化）
- 使用专属 `.history-list` + `.history-item`（清晰的左对齐细时间轴或简洁圆角卡 + 左侧语义色指示点/细色条）：
  - 顶部信息行：等宽时间 `YYYY-MM-DD HH:MM` + 语义信号标识（保持原有英文信号关键字如 `applied` / `exposed` / `unfamiliar` / `misconception` / `skipped: ...` 确保所有搜索/断言兼容，同时可配清爽中文释义，如 `unfamiliar · 陌生提问`、`exposed · 导读涉猎`、`applied · 准确运用`）；
  - 右侧稳重对齐的 `.delta-pill`（`before → after (+10)`）；
  - 若有当次 `note`，在下方以柔和次级字色（`12.5px`、`--text-muted`）展示；
  - **严格禁止**在此区块渲染 `h.learned`、`h.context` 或附件链接。

---

## 3. 全页其余 4 大区域同步视觉打磨

### 3.1 顶部栏、KPI 卡片与六档分布条（View 1）
- **Topbar**：品牌名 `KnowTree` 旁配一枚极简内联 SVG 树/节点图标（`24px`，零外链），用户画像 `#user-meta` 排版更清爽，六档图例在右侧优雅折行对齐。
- **KPI 卡片（`.kpi-grid`）**：5 张卡片采用更精致的层次（顶部 2px 极淡语义色微饰或精致卡片内边距 `18px 20px`、大号 `32px` 稳重数字、悬停微阴影过渡），在宽屏 5 列等宽、中屏自适应换行不产生难看孤卡。
- **六档分布条（`.dist-bar`）**：加精致分段微间隔（`gap: 2px`）与更清晰的视觉收口。

### 3.2 标签导航与筛选工具栏
- **Tab 导航（`.tabs`）**：升级为简洁的现代标签栏（清晰的激活态指示、舒适点击热区与过渡动效）。
- **工具栏（`.toolbar`）**：
  - 搜索框 `#tree-search` 左侧嵌入纯内联 SVG 搜索图标，内部留足左 padding，聚焦态光环自然克制；
  - 复选框、按钮高度统一为 `36px`，字号与圆角一致；
  - 档位筛选芯片 `.filter-chips` 改为紧凑胶囊按钮（未选中浅灰微边、选中沉稳深色/主色），视觉比目前一排硬邦邦的矩形 `.btn` 精致得多。

### 3.3 知识树热力图减噪重构（View 2）
- **消除“四层实线边框俄罗斯套娃”**：
  - **L1 学科（`.disc-card`）**：大圆角独立白卡（`14px` 圆角 + 柔和阴影 + 稍饱满的标题头）；
  - **L2 课程（`.course-box`）**：柔和微灰底（`#fafbfd`）+ `1px` 极细边框，避免抢戏；
  - **L3 模块（`.module-box`）**：去掉外层厚重全边框，改为清爽顶部细分隔线 + 轻盈标题条（仅 `prior-only` 保持克制虚线区分）；
  - **L4 分组（`.group-box`）**：清爽左侧层级引导线 + 简洁折叠头；
  - **L4/L5 叶子行（`.leaf-row`）**：
    - 去掉 `.leaf-learning-preview` 写死的 `max-width: 520px`，改为 `.leaf-main { flex: 1; min-width: 0; }` 自动占满左侧可用宽度；
    - 舒展内边距 `10px 14px`，悬停时柔和背景高亮 + 细微左强调边与箭头/微位移反馈，明确暗示“点击打开详情抽屉”；
    - 右侧 `scoreBar` 宽度统一（`80px`）、`tierPill` 宽度视觉对齐，整棵树纵向扫视极其整洁！

### 3.4 每日趋势图 SVG、全局变更轴与待巩固清单（View 3 & View 4）
- **趋势图 SVG（`renderTrendChart`）**：
  - 补充图例与第 4 组颜色或保持清晰 4/3 系列（建议将 `exposures` 涉猎纳入趋势图柱组或与图例完全同步，视觉更完整；若新增系列记得同步更新图例 HTML）；
  - 美化柱形圆角、柔和网格虚线、清晰 X 轴底线与合理留白，SVG 整体更具数据可视化美感。
- **全局变更轴（`renderTimeline`）**：
  - 日期分组头 `.timeline-day-header` 改为柔和卡片顶栏，事件条目长路径自然换行、不挤压右侧 `delta-pill`；
  - 保持 `新学内容：` 在前、`背景：` 在后、一致字体且无蓝色胶囊。
- **待巩固清单（`renderReviewQueue`）**：
  - 每条 `.review-item` 将长路径拆为上方淡色父路径面包屑 + 下方加粗知识点名（而不是整条 `A/B/C/D` 糊在一起），右侧清晰展示“遗忘曲线到期解锁”徽章与档位，点击直接滑出详情抽屉。

### 3.5 响应式与交互细节
- `@media (max-width: 768px)`：KPI 卡片 2 列自适应、顶部栏与工具栏优雅换行、`.leaf-row` / `.timeline-item` / `.review-item` 小屏垂直合理排布、抽屉平滑全宽展示。
- 键盘与无障碍：为可点击元素和按钮补充清晰的 `:focus-visible` 焦点环样式。

---

## 4. 验收标准与验证命令

1. **视觉与布局人工自查要点**：
   - 点开任意已实测知识点抽屉：宽度舒展（`~580px`）、面包屑无重复课程名、顶部 Hero 概览卡清晰、「最近出现」为 `YYYY-MM-DD HH:MM` 而非原始 ISO 字符串、「新学内容与背景」为独立圆角笔记卡（无左粗杠错位，无蓝色胶囊，先 `新学内容：` 后 `背景：` 且字体一致，附件超链接紧跟背景末尾可点击）、「历史误区」与「节点专属变更轨迹」层次清晰且互不重复；
   - 知识树热力图无多余套娃边框，长宽屏下预览文字充分利用宽度不截断浪费，悬停与折叠动画顺滑；
   - 趋势图、变更轴、待巩固清单与空状态均协调统一。
2. **自动化测试（全部必须通过，禁止削弱任何现有断言）**：
   - `uv run --offline pytest -q`（全部 226+ 用例通过）；
   - `uv run --offline pytest -v tests/test_viz.py -k jsc`（JavaScriptCore 实测全部 PASSED，非 skipped）；
   - 在 `tests/test_viz.py` 的 `jsc` 测试中补充断言：
     - 抽屉面包屑不包含重复课程名；
     - 抽屉元数据中 `最近出现` 已格式化为 `2026-12-14 13:18`（不含原始 `T13:18:12+08:00`）；
     - 「新学内容与背景」使用 `.learning-card`（不再错用 `.timeline-item`）。
3. **实机导出验证**：
   - `uv run --offline knowtree export-viz --output /Users/hiopeno/Desktop/KnowTree/dashboard.html` 导出真实数据看板，确认零报错且样式生效。
