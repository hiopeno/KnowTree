# 第一批高保质期信源接入与「前沿简报」防杂乱信息架构重构计划

> **目标定位**：围绕 **Harness & RSI** 主线，将第一批零 Cookie 高保质期 GitHub 源（`openai/codex`、`SWE-bench/SWE-bench`、`modelcontextprotocol/modelcontextprotocol`）纳入默认订阅（总计 10 路），并同步重构 `dashboard.html` 第 4 页签「前沿简报」的组织方式与视觉层级——解决多源接入后顶部状态栏霸屏、30 期日期换行杂乱、不同性质内容混排与 `GitHub · GitHub · ...` 重复前缀问题。

---

## 0. 硬性约束与红线（必须 100% 遵守）

1. **零新增第三方依赖 & 离线单文件看板**：严禁修改 `pyproject.toml`；`src/knowtree/viz.py` 保持零外链单文件（无外链 CSS/JS/字体/CDN）。
2. **严禁自动修改知识树**：简报系统严格隔离在 `<data_dir>/briefings/`，绝不写入 `data/trees/` 或 `changelog.jsonl`。
3. **纯整数不变量（Zero Floats）**：`#knowtree-data` 与所有 CLI JSON 输出严禁出现任何 `float`。
4. **严守 `AGENTS.md`（Zero Parallel Paths）**：
   - 替换旧的平铺状态栏、旧卡片元信息拼接与旧 DOM 结构时，同步删除死 CSS 与无用分支；
   - `tests/test_viz.py` 中直接绑定旧 DOM 结构的断言必须同步更新为新契约，**严禁为了哄旧测试变绿保留双套并行路径**；最终汇报附一行清理说明。
5. **保护非简报锚点与无关文件**：
   - 保留 `src/knowtree/viz.py` 所有既有非简报 DOM ID 与 `_js_section` 切片锚点（`  function esc(val)` → `  // ---- View 1:`、`  // ---- View 5: Frontier Briefings ----` → `  // Initial render`，以及 View 1~4 全部现有锚点）；
   - 不改动后端 `BriefingItem` / `BriefingReport` Schema（前端板块归类与视角着色纯客户端派生，零数据迁移）；
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/` 内任何文件，也不要自动执行 `git commit`。

---

## 1. 第一批高保质期数据源接入

### 1.1 升级 `DEFAULT_FEEDS` 为 10 路（`src/knowtree/briefings.py`）
保留既有 6 路不变（`arxiv-agent-context-compression`、`x-elonmusk`、`github-openhands-sdk-releases`、`github-openhands-sdk-pulls`、`github-openhands-benchmarks-issues`、`arxiv-rsi`），新增 4 路：

| Feed ID | 名称 | Channel | URL | 说明 / Tags |
| :--- | :--- | :--- | :--- | :--- |
| `github-openai-codex-releases` | `GitHub · OpenAI Codex Releases` | `github` | `https://github.com/openai/codex/releases.atom` | 原生 Atom（零限流）；`["Harness", "Codex"]` |
| `github-swe-bench-swe-bench-releases` | `GitHub · SWE-bench Releases` | `github` | `https://github.com/SWE-bench/SWE-bench/releases.atom` | 原生 Atom（零限流）；`["Harness", "评测", "SWE-bench"]` |
| `github-swe-bench-swe-bench-issues` | `GitHub · SWE-bench Issues` | `github` | `http://localhost:1200/github/issue/SWE-bench/SWE-bench/open` | RSSHub API；`["Harness", "评测", "SWE-bench"]` |
| `github-modelcontextprotocol-releases` | `GitHub · MCP Spec Releases` | `github` | `https://github.com/modelcontextprotocol/modelcontextprotocol/releases.atom` | 原生 Atom（零限流）；`["Harness", "MCP", "协议"]` |

> **克制原则**：`openai/codex` 暂只默认接零限流的 `releases.atom`（避免未配 Token 时拉取高频 PR 触发 GitHub 匿名 60 次/小时限流）；配好 Token 后用户可用 `configure_briefing.py --add-github openai/codex:pulls` 随时开启。

### 1.2 增强 `src/knowtree/briefing_curator.py` 的跨源对比指引
在 `_build_prompt` 的 `github` 分渠道标准中补充一句精炼引导：
- 精选时优先关注 **Harness 双路线对比**（OpenHands SDK 容器事件流/Condenser vs OpenAI Codex 本地沙箱/工具策略）、**MCP 协议规范权衡**，以及 **SWE-bench / OpenHands Benchmarks 的评测漏洞、沙箱故障与题库勘误**。

### 1.3 扩展 `scripts/configure_briefing.py` 的 Token 提示与文案
- 新增只读辅助函数 `has_github_access_token(rsshub_dir: Path = DEFAULT_RSSHUB_DIR) -> bool`（检查 `RSSHub/.env` 是否存在非注释、非空的 `GITHUB_ACCESS_TOKEN=`）；
- 在 CLI 与交互模式新增走 RSSHub API 的 GitHub `issues` / `pulls` 订阅时，若未配置 `GITHUB_ACCESS_TOKEN`，打印一行友好提示（原生 `releases.atom` 不提示）；
- 同步将“恢复默认六路订阅”等文案更新为 **十路订阅**（含 OpenHands / Codex / SWE-bench / MCP / RSI / X）。

---

## 2. `dashboard.html`「前沿简报」防杂乱信息架构重构（`src/knowtree/viz.py`）

面对 10 路信源 + 30 期历史 + 多视角内容，将当前“平铺堆叠”改造成**紧凑控制台 + 默认按板块分组 + 三区视角视觉分层**的学术工作台布局。

### 2.1 期数切换条：单行横向滚动（`#briefing-date-chips`）
- 保持原有 `#briefing-date-chips` ID，新增容器样式 `.briefing-date-bar { display: flex; flex-wrap: nowrap; overflow-x: auto; gap: 6px; padding-bottom: 6px; margin-bottom: 14px; scrollbar-width: thin; }`，子按钮设 `flex-shrink: 0; white-space: nowrap;`；
- 即使积累 30 期历史，也严格只占 **1 行高度**，不再换行占满半屏。

### 2.2 信源健康状态栏：默认折叠摘要 + 失败前置告警（`#briefing-source-status`）
- 彻底替代 10 张彩色块同时平铺霸屏的做法：
  - 使用原生无 JS 依赖的 `<details class="briefing-health">`；
  - `<summary class="briefing-health-summary">` 默认单行展示：
    - 全部正常：`信源状态：10/10 正常（新增 N / 抓取 M） · 展开明细`；
    - 存在异常：`信源状态：8/10 正常 · 2 路异常（新增 N / 抓取 M） · 展开明细`（柔和暖琥珀微边提示）；
  - **异常显性前置**：若存在 `ok === false` 的信源，在 `<details>` 紧下方（折叠态下依然可见）渲染紧凑的 `.briefing-status.failed` 告警条（仅含失败源名与报错摘要，避免静默漏掉限流或 X 鉴权失效）；
  - 展开 `<details>` 后才以紧凑网格展示全部 `.briefing-status` 明细（含成功源与失败源）。

### 2.3 克制双维筛选与视图切换
1. **主工具栏（`.briefing-toolbar`）**：
   - 左侧 `#briefing-channel-chips`：渠道胶囊附带当期数量（如 `全部 (8)`、`GitHub (5)`、`arXiv (2)`、`X (1)`）；
   - 中间 `#briefing-search`：保留现有 `<svg class="search-icon">` 内联图标与搜索占位符；
   - 右侧 `#briefing-view-toggle`：紧凑分段按钮 **`按板块分组`**（默认 `grouped`） / **`平铺列表`**（`flat`）。
2. **次级视角筛选条（`#briefing-perspective-chips`）**：
   - 仅在当期至少有 1 条带 `PERSPECTIVES` 前缀的 `takeaway` 时渲染（`raw` 原始抓取期自动隐藏，避免空筛选条占地方）：
   - `全部视角` / `草稿纸·设计取舍` / `伤疤区·工程约束` / `卸妆区·边界反例`（附计数）；
   - 与渠道筛选、搜索框组成 AND 过滤；切换日期时若当前渠道/视角在当期不存在，自动重置回 `ALL`。

### 2.4 默认「按板块分组」归类（零后端 Schema 改动）
新增纯函数 `classifyBriefingSection(item)`，按以下**严格优先级**把每条简报归入 4 个固定语义板块之一：
1. **`eval` — `评测基准与勘误`**
   - 命中条件：`feed_id` 或 `feed_name` 含 `benchmark` / `swe-bench` / `eval`（忽略大小写），或 `tags` 含 `评测` / `SWE-bench`。
2. **`research` — `前沿研究与 RSI`**
   - 命中条件：`channel === "arxiv"`。
3. **`harness` — `Harness 底座与协议`**
   - 命中条件：`channel === "github"`（非评测类，覆盖 OpenHands SDK / Codex / MCP）或 `tags` 含 `Harness` / `RSI` / `MCP` / `Codex`。
4. **`community` — `社区信号与其他`**
   - 命中条件：`channel === "x"` 及其他兜底条目。

- **固定展示顺序**：`Harness 底座与协议` → `评测基准与勘误` → `前沿研究与 RSI` → `社区信号与其他`。
- **空板块自动隐藏**：筛选后 0 条的板块不渲染标题；每个非空板块渲染沉静分组头 `<section class="briefing-section"><div class="briefing-section-head"><h3>板块名</h3><span class="section-count">N</span></div><div class="briefing-list">...</div></section>`。
- 切换为「平铺列表」时，跳过分组头直接渲染扁平 `.briefing-list`。

### 2.5 单张简报卡片降噪精修（`.briefing-card`）
1. **消除重复渠道前缀（`formatBriefingSourceName(item)`）**：
   - 当前旧代码拼出 `GitHub · GitHub · OpenHands SDK Releases`、`X · X · @elonmusk`（测试里甚至有 `X · X`）；
   - 新增 `formatBriefingSourceName(item)`：若 `feed_name` 剥离前导 `^(?:GitHub|arXiv|X)\s*·\s*`（忽略大小写）后为空或与渠道标签完全相同，则返回 `""`（仅显示渠道微标 + 作者 + 时间，绝不出现重复）；否则返回剥离前缀后的简称（如 `OpenHands SDK Releases`、`OpenAI Codex Releases`、`SWE-bench Issues`、`MCP Spec Releases`、`@elonmusk`）。
2. **头部元信息左右分离**：
   - 左侧：圆角微标 `<span class="briefing-channel-badge ch-<channel>">GitHub</span>` + 简称（如有） + 作者（如有）；
   - 右侧：等宽日期时间 `published_at`（为空时不渲染右侧节点，彻底杜绝悬空 `" · "`）。
3. **突出「三区解剖看点」（`parseBriefingPerspective(takeaway)`）**：
   - 识别 `takeaway` 前缀并映射为柔和语义色左色条导读框：
     - `【草稿纸·设计取舍】` → `.perspective-draft`（石板蓝 `#59a3c5` / 浅底 `#f4f9fc`）
     - `【伤疤区·工程约束】` → `.perspective-scar`（暖琥珀 `#dca64a` / 浅底 `#fffaf0`）
     - `【卸妆区·边界反例】` → `.perspective-unmask`（珊瑚红 `#dd7670` / 浅底 `#fdf5f4`）
   - 内部正文仍经 `highlightText(item.takeaway, query)` 转义与搜索高亮，保证 XSS 防护与检索体验不倒退。
4. **底部脚标与响应式**：
   - 脚标左侧先轻量标签行、下接 `关联模块：` 行（如有）；右侧为克制的「复制导读提示词」按钮；
   - `@media (max-width: 768px)` 下视图切换按钮、工具栏与卡片头部自然换行，无横向撑爆。

---

## 3. 实施步骤与全离线验收清单

### 实施顺序
1. 更新 `src/knowtree/briefings.py` 的 `DEFAULT_FEEDS`（扩充至 10 路）；
2. 更新 `src/knowtree/briefing_curator.py` 的 `github` 渠道 Prompt 引导；
3. 更新 `scripts/configure_briefing.py`（新增 `has_github_access_token` 提示与十路默认文案）；
4. 重构 `src/knowtree/viz.py` 的 View 5「前沿简报」CSS / HTML / JS（删除旧平铺健康栏样式与重复拼接逻辑，严格保留全部既有 `_js_section` 切片锚点）；
5. 同步更新并扩展离线测试：
   - `tests/test_briefings.py`：断言 10 路 `DEFAULT_FEEDS` ID/URL/tags 完整且无重复，均通过 `FeedConfig` 与 `sanitize_http_url` 校验；
   - `tests/test_scripts.py`：测试 `has_github_access_token` 与添加 GitHub `issues`/`pulls` 时的 Token 提示（`releases` 不提示）、恢复默认 10 路；
   - `tests/test_viz.py`（`jsc` 实测）：
     - 同步更新绑定旧元信息格式的断言（验证不再出现 `X · X`、`GitHub · GitHub · ` 等重复前缀，且无 `published_at` 时无悬空分隔符）；
     - 新增断言：`<details class="briefing-health">` 摘要计数与失败源前置告警可见；
     - 新增断言：默认 `grouped` 视图按 `Harness 底座与协议` / `评测基准与勘误` / `前沿研究与 RSI` / `社区信号与其他` 正确分组且空板块不渲染；切换 `flat` 后无分组头；
     - 新增断言：`#briefing-perspective-chips` 按三区视角过滤与计数正确，`takeaway` 带 `.perspective-draft` / `.perspective-scar` / `.perspective-unmask` 类且搜索高亮正常工作；
     - 保留全部 XSS、不安全链接（`javascript:` / `file:`）、无浮点与复制导读提示词断言。

### 验收命令（全部必须全绿通过）
1. `uv run --offline pytest -q`
2. `uv run --offline pytest -v tests/test_viz.py -k jsc`
3. `uv run --offline knowtree export-viz --output /Users/hiopeno/Desktop/KnowTree/dashboard.html`
