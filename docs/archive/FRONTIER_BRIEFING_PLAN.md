# KnowTree 前沿简报（Frontier Briefing）与看板页签开发计划

> **目标定位**：基于本地已独立运行的 RSSHub（`http://localhost:1200`）与标准 RSS/Atom 数据源，在 KnowTree 中新增轻量级的**“前沿简报”缓冲收件箱、确定性 CLI 工具链（`knowtree briefing`）与 `dashboard.html` 第 4 页签「前沿简报」**，为日常浏览与后续 `/schedule` 每日/每周自动化简报提供可靠基础设施。

---

## 0. 硬性约束与架构红线（必须 100% 遵守）

1. **严禁自动写入知识树（核心产品边界）**：
   - RSS / X 信息流属于未消化的外部资讯缓冲层（仅读写 `<data_dir>/briefings/`）；
   - **`knowtree briefing` 绝对禁止创建、修改或写入 `data/trees/` 或 `changelog.jsonl`**；
   - 只有在用户点开某条简报并主动让 AI 在对话中导读/追问时，才通过既有对话学习闭环写入知识树。
2. **零第三方依赖（纯 Python 3.11+ 标准库 & 离线单文件看板）**：
   - `src/knowtree/briefings.py` 仅允许使用 Python 标准库（`urllib.request`、`urllib.error`、`urllib.parse`、`xml.etree.ElementTree`、`html.parser`、`email.utils`、`datetime`、`hashlib`、`dataclasses`、`json`、`pathlib` 等），禁止修改 `pyproject.toml` 引入第三方库；
   - `src/knowtree/viz.py` 延续零外链红线（无 `<link href>`、无 `<script src>`、无外链字体/CDN），仅保留 1 个 `#knowtree-data` JSON 块和 1 个内联 `<script>` 块。
3. **纯整数不变量（Zero Floats）**：
   - `tests/test_viz.py` 的 `_assert_no_floats(embedded)` 会递归检查 `#knowtree-data` JSON 与 CLI JSON 输出，**严禁出现任何 `float`**；
   - 所有数值字段（如 `fetched_count`、`new_count`、`limit`）必须严格为 `int`，时间戳统一格式化为 `str`（`YYYY-MM-DD HH:MM` 或 `YYYY-MM-DD`）。
4. **严守 `AGENTS.md` 与改动边界**：
   - 遵守“替换即删除（Zero Parallel Paths）”，不留死代码、未使用导入或兼容壳；最终汇报附一行清理说明；
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/` 内任何文件，也不要自动执行 `git commit`。
5. **保留既有看板 DOM ID 与 `tests/test_viz.py` `jsc` 切片锚点**：
   - 既有 ID（`tab-count-tree/trend/review`、`tree-root`、`drawer-backdrop`、`leaf-drawer` 等）和现有 9 个 CLI 子命令行为保持 100% 不变；
   - `src/knowtree/viz.py` 中 `tests/test_viz.py` 的 `_js_section` 依赖以下精确边界注释与函数顺序，**绝不可打破**：
     - `  function esc(val)` → `  function safeSourceHref(` → `  function formatDateTimeMinute(` → `  function highlightText(` → `  // ---- View 1:`
     - `  const treeState = {` → `  function renderTree() {` → `  function renderTierChips()`
     - `  function openLeafDrawer(path)` → `  function closeLeafDrawer()`
     - `  function renderTrendChart()` → `  function renderTimeline()` → `  // ---- View 4:`
     - `  function renderReviewQueue()` → `  // ---- Event Wiring ----`
   - 新增 View 5 的前端代码必须放在 `  // ---- Event Wiring ----` 之后（或单独以 `  // ---- View 5: Frontier Briefings ----` 分段放在 `renderReviewQueue()` 之前、不跨越上述既有切片边界，推荐放在 `  // ---- Event Wiring ----` 内部/之后、`// Initial render` 之前，使 `renderReviewQueue()` 到 `// ---- Event Wiring ----` 仍保持纯净）。

---

## 1. 数据目录与 Schema 设计（`<data_dir>/briefings/`）

在 `src/knowtree/storage.py` 的 `KnowTreeStore` 新增只读路径属性：

```python
@property
def briefings_dir(self) -> Path:
    return self.data_dir / "briefings"
```

目录下包含 3 类文件（全部通过 `atomic_write_json` 原子写入）：

### 1.1 订阅源配置：`data/briefings/feeds.json`
通用 RSS/Atom URL 列表结构，不强绑定 RSSHub 源码：

```json
{
  "schema_version": 1,
  "feeds": [
    {
      "id": "arxiv-agent-context-compression",
      "name": "arXiv · Agent 上下文压缩",
      "channel": "arxiv",
      "url": "http://localhost:1200/arxiv/search_query=all:(%22context+compression%22+OR+%22context+management%22+OR+%22memory+compression%22)+AND+all:(agent+OR+LLM)&sortBy=submittedDate&sortOrder=descending&max_results=10",
      "enabled": true,
      "limit": 10,
      "tags": ["Agent", "上下文压缩"]
    },
    {
      "id": "x-elonmusk",
      "name": "X · @elonmusk",
      "channel": "x",
      "url": "http://localhost:1200/twitter/user/elonmusk",
      "enabled": true,
      "limit": 10,
      "tags": ["X", "elonmusk"]
    }
  ]
}
```

- 字段校验约束：`id`、`name`、`channel`、`url` 非空；`url` 仅允许 `http://` / `https://`；`limit` 为正整数（默认 `10`）；`enabled` 为布尔值；`tags` 为 `list[str]`。

### 1.2 去重索引：`data/briefings/seen.json`
防止每日定时简报重复推送历史条目：

```json
{
  "schema_version": 1,
  "items": {
    "<stable_item_id>": {
      "feed_id": "arxiv-agent-context-compression",
      "title": "...",
      "url": "https://arxiv.org/abs/...",
      "first_seen_date": "2026-12-17"
    }
  }
}
```

- `<stable_item_id>` 生成规则：优先使用 RSS `<guid>` / Atom `<id>`，为空时退化为规范化 `<link>`（若仍空则用 `feed_id + ":" + title`），计算 `hashlib.sha256(...).hexdigest()[:16]`。

### 1.3 按日简报快照：`data/briefings/YYYY-MM-DD.json`

```json
{
  "schema_version": 1,
  "date": "2026-12-17",
  "generated_at": "2026-12-17 20:00",
  "mode": "curated",
  "overview": "今日围绕 Agent 上下文压缩共筛选 3 篇新论文，重点关注无损上下文管理存储审计与长程记忆压缩。",
  "sources_status": [
    {
      "feed_id": "arxiv-agent-context-compression",
      "feed_name": "arXiv · Agent 上下文压缩",
      "channel": "arxiv",
      "ok": true,
      "fetched_count": 10,
      "new_count": 3,
      "error": ""
    },
    {
      "feed_id": "x-elonmusk",
      "feed_name": "X · @elonmusk",
      "channel": "x",
      "ok": false,
      "fetched_count": 0,
      "new_count": 0,
      "error": "x.com 对未登录访客未返回 @elonmusk 推文（可在 RSSHub/.env 配置 TWITTER_AUTH_TOKEN 后解锁）"
    }
  ],
  "items": [
    {
      "id": "a1b2c3d4e5f60708",
      "feed_id": "arxiv-agent-context-compression",
      "feed_name": "arXiv · Agent 上下文压缩",
      "channel": "arxiv",
      "title": "Lossless Is Not a Benchmark Score: ...",
      "url": "https://arxiv.org/abs/2612.xxxxx",
      "author": "Author A, Author B",
      "published_at": "2026-12-17 11:55",
      "summary": "中文一句话摘要或精炼原文摘要...",
      "takeaway": "核心启发 / 与 Agent 上下文压缩的增量看点（可选）",
      "tags": ["Agent", "上下文压缩"],
      "related_modules": ["CMU 11-768/长上下文与上下文管理 (Context Management)"]
    }
  ]
}
```

- 同日多次保存处理：
  - `mode="curated"`（经 `knowtree briefing save` 写入）时以新提交的 `overview` / `items` / `sources_status` 覆盖当日快照（并可保留未在本次出现的旧 `items` 或整份以当日精炼结果为准，推荐以当次保存的完整精炼稿为准以便修订覆盖；而在 `fetch --save` 的 `raw` 模式下，若当日已有条目则按 `item.id` 去重追加新条目并更新 `sources_status`、`generated_at`）。
- 清理脚本同步：检查 `scripts/clean_local_data.py`，将 `"briefings"` 纳入 `KNOWN_DATA_DIRS`（`all` 模式下清理，若传 `--keep-config` 则保留 `briefings/feeds.json` 仅清理快照与 `seen.json`；`interactions` 模式不触碰 `briefings/`，因为它不是知识树交互痕迹）。

---

## 2. 新增核心模块 `src/knowtree/briefings.py`

### 2.1 数据结构与默认源
- `DEFAULT_FEEDS`：包含上述 `arxiv-agent-context-compression` 与 `x-elonmusk` 两路源。
- Dataclass：`FeedConfig`、`FeedFetchStatus`、`BriefingItem`、`BriefingReport`，均提供严格整数校验、`to_dict()` / `from_dict()`。
- URL 安全过滤：定义 `sanitize_http_url(url: str) -> str`，仅允许 `http://` 和 `https://`（忽略大小写及前后空白），否则返回 `""`（绝不把 `javascript:`、`data:`、`file:` 等危险协议存进简报或直接当链接渲染）。

### 2.2 HTTP 抓取与本地回环代理绕过（关键细节）
- macOS 开启系统代理（如 `127.0.0.1:7897`）时，Python `urllib.request.urlopen()` 默认会读取系统代理，从而把 `http://localhost:1200/...` 也转发给代理导致 502/连接失败。
- 因此 `fetch_feed_bytes(url: str, *, timeout: int = 15) -> bytes` 必须判断 `urllib.parse.urlparse(url).hostname`：
  - 若 hostname 属于 `{"localhost", "127.0.0.1", "::1"}`，使用 `urllib.request.build_opener(urllib.request.ProxyHandler({}))` 直连回环端口，彻底绕过系统代理；
  - 其他外网 URL 使用默认 `urllib.request.urlopen`。
- 统一设置 `User-Agent: KnowTree-Briefing/1.0` 与超时 `timeout`（整数秒）。

### 2.3 RSS 2.0 & Atom 通用 XML 解析 + HTML 清洗
- 使用 `xml.etree.ElementTree.fromstring` 解析 XML，同时支持：
  - **RSS 2.0**：`<rss><channel><item>`（提取 `title`、`link`、`guid`、`description`、`content:encoded`、`pubDate`、`dc:creator` / `author`、`category`）；
  - **Atom 1.0**：`<feed><entry>`（忽略 namespace 前缀或按 `{http://www.w3.org/2005/Atom}` 提取 `title`、`link[@rel='alternate']` 或首个 `<link href>`、`id`、`summary`、`content`、`published` / `updated`、`author/name`、`category[@term]`）。
- **HTML 清洗器**：用 `html.parser.HTMLParser` 剥离所有标签、替换 `<br>`/`</p>`/`</li>` 为空格或换行、自动 `html.unescape` 还原字符实体，并折叠连续空白，生成干净纯文本摘要；`raw` 模式下将超长摘要截断至 280 字符以内（加 `...`）。
- **时间解析**：支持 RFC 2822（`email.utils.parsedate_to_datetime`）与 ISO 8601（`datetime.fromisoformat`，兼容末尾 `Z`），统一转换为 `YYYY-MM-DD HH:MM`（转本地时区），无法解析时退化为原始日期前 16 位或空串。

### 2.4 单源故障隔离与 RSSHub 错误页识别
- 实测已知：`http://localhost:1200/twitter/user/elonmusk` 在未配 `TWITTER_AUTH_TOKEN` 时，RSSHub 返回 HTTP 503/HTML 错误页，正文含有 `x.com shows logged-out visitors no posts of elonmusk`。
- 解析阶段若遇到以下任一情况，**仅标记该信源 `ok=False` 并记录清晰中文错误，不中断其他信源**：
  1. `URLError` / `HTTPError` / `TimeoutError` / `OSError`（连接被拒时提示确认本地 RSSHub 是否已启动 `http://localhost:1200`）；
  2. 响应内容不是 XML（例如以 `<html` 开头，或 `ET.ParseError`）：尝试提取页面里的 `Error Message` 文本；若包含 `logged-out visitors no posts` 或 `twitter`，生成清晰诊断：“X 路由未登录被拒或受限（可在 RSSHub/.env 填入 TWITTER_AUTH_TOKEN 并重启 RSSHub）”；
- 确保 `arxiv` 正常拉取时，即使 `x-elonmusk` 失败，整个命令依然返回 `ok: true`（在 `sources_status` 中如实反馈 `x-elonmusk` 的 `ok: false` 与 `error`）。

### 2.5 存储读写与 `load_recent_briefings`
- `init_feeds(briefings_dir, *, force=False)`：不存在或 `force=True` 时写入 `DEFAULT_FEEDS` 到 `feeds.json`。
- `load_feeds(briefings_dir)` / `load_seen(briefings_dir)` / `save_seen(briefings_dir, seen)`。
- `fetch_briefings(...)`：拉取全部（或指定 `--feed`）已启用源，按 `seen.json` 过滤已看条目（除非 `include_seen=True`），可选 `save=True` 写入当日快照并更新 `seen.json`。
- `save_curated_briefing(...)`：校验外部传入的 JSON 载荷（AI 精炼后的简报），强制类型与整数约束，写入 `YYYY-MM-DD.json`（`mode="curated"`）并把所有含有效 ID/URL 的条目登记进 `seen.json`。
- `load_recent_briefings(briefings_dir, *, limit=30) -> list[dict[str, Any]]`：扫描 `YYYY-MM-DD.json`（排除 `feeds.json`、`seen.json`），按日期倒序加载，单个损坏文件跳过，保证绝不拖垮 `export-viz`。

---

## 3. CLI 子命令设计：`knowtree briefing`（`src/knowtree/cli.py`）

保持已有 9 个子命令完全不变，新增第 10 个顶层子命令 `briefing`，下设 4 个子动作：

1. **`knowtree briefing init [--force] [--json]`**
   - 初始化默认 `data/briefings/feeds.json`（含 `arXiv · Agent 上下文压缩` 与 `X · @elonmusk`）。
2. **`knowtree briefing fetch [--feed <id>] [--save] [--include-seen] [--timeout <int>] [--date <YYYY-MM-DD>] [--export-viz <path>] [--json]`**
   - 若 `feeds.json` 尚未创建，自动初始化默认配置；
   - 执行抓取与去重；
   - `--save` 时落盘为当日 `raw` 简报并更新 `seen.json`；传 `--export-viz` 时调用 `export_dashboard` 刷新静态看板；
   - 不传 `--save` 时仅输出抓到的新条目（供 `/schedule` Agent 筛流、总结与翻译后再喂给 `save`）。
3. **`knowtree briefing save --input <file-or-dash> [--date <YYYY-MM-DD>] [--export-viz <path>] [--json]`**
   - 从文件路径或 `-`（stdin）读取简报 JSON；
   - 原子写入 `data/briefings/<date>.json`（`mode="curated"`），登记 `seen.json`，并按需导出看板。
4. **`knowtree briefing list [--limit <int>] [--json]`**
   - 列出最近 N 天已归档的简报日期、模式、条目总数与信源健康情况。

---

## 4. `dashboard.html` 第 4 页签「前沿简报」设计（`src/knowtree/viz.py`）

### 4.1 后端数据注入（`build_dashboard_data`）
- 在 `build_dashboard_data` 返回字典中新增顶层字段：
  ```python
  "briefings": load_recent_briefings(store.briefings_dir, limit=30),
  ```
- **注意**：不要在 `stats` 里加入浮点数，且尽量不改变 `tests/test_viz.py` 已断言的现有 `stats` 含义；页签计数 `#tab-count-briefing` 直接在前端由 `DATA.briefings[0]?.items?.length || 0`（或总期数/当期条数）计算并写入，保持简单、纯整数。

### 4.2 HTML 结构与交互（`_HTML_TEMPLATE`）
1. **顶部 Tab 栏（`<nav class="tabs">`）**：
   - 新增第 4 个标签按钮：
     `<button class="tab-btn" data-tab="briefing">前沿简报<span class="tab-count" id="tab-count-briefing">0</span></button>`
   - 点击切换自动复用现有 `.tab-btn` 事件监听逻辑（切到 `id="panel-briefing"`）。
2. **第 4 面板（`<section class="panel" id="panel-briefing">`）**：
   - 包裹在 `.card-section` 中，视觉语言与全站 Editorial Research Workspace 保持高度一致：
     - **日期期数选择（`#briefing-date-chips`）**：以 `.filter-chips` 胶囊展示最近各期日期（例如 `2026-12-17 (3)`），默认高亮最新一期；
     - **筛选工具栏**：渠道筛选胶囊 `#briefing-channel-chips`（`全部` / 按当期来源生成如 `arXiv` / `X`）+ 轻量搜索框 `#briefing-search`（匹配标题、摘要、作者、标签、`related_modules`）；
     - **信源健康状态条（`#briefing-source-status`）**：紧凑展示当期每路信源的抓取结果：
       - 成功源：柔和绿/灰底胶囊（如 `arXiv · Agent 上下文压缩 · 新增 3 / 抓取 10`）；
       - 失败源：柔和琥珀/暖红警示胶囊（如 `X · @elonmusk · ⚠ 未抓取（附可读报错摘要）`），确保静默失败一目了然；
     - **简报总览框（`#briefing-overview`）**：展示当期 `generated_at`、模式标识（`AI 精炼` / `原始抓取`）与总览导语 `overview`；
     - **简报条目卡片列表（`#briefing-root`）**：每条为一张清爽的 `.briefing-card`（白底/浅灰微边、圆角、悬停微边框高亮）：
       - 头部元信息：渠道微标（如 `arXiv` / `X`）+ 信源名 + 作者（如有）+ `published_at`（等宽时间）；
       - 标题行：经 `safeSourceHref(item.url)` 校验的 `<a class="briefing-title-link" target="_blank" rel="noopener noreferrer">`（不安全或空 URL 降级为纯文本 `<span>`）；
       - 正文：优先展示 `summary`，若同时存在 `takeaway` 则在其下方以柔和导读行呈现「看点：...」；
       - 底部脚标：标签 + 可选 `related_modules` 文本标注 + 一个轻量按钮「复制导读提示词」（点击将 `请结合我的 KnowTree 帮我导读这篇前沿内容：<title> <url>` 复制到剪贴板，并在按钮上短暂反馈 `已复制`，方便用户直接粘贴进聊天或 Side Chat 触发 `exposed` + `sources` 闭环，但不自动改树）。
     - **空态**：当 `DATA.briefings` 为空时，渲染 `.empty-state`，提示如何执行 `knowtree briefing fetch --save --export-viz dashboard.html` 获取首期前沿简报。

### 4.3 JS 函数边界与安全要求
- 在 `renderOverview()` 中顺带更新 `document.getElementById("tab-count-briefing").textContent = ...`；
- 将 `briefingState` 与 `renderBriefings()`（以及辅助函数 `buildBriefingGuidePrompt(item)`）放在 `  // ---- Event Wiring ----` 之后的末尾、初始化渲染之前（或放在独立段 `  // ---- View 5: Frontier Briefings ----` 且位于 `// ---- Event Wiring ----` 之后），确保 `tests/test_viz.py` 里依赖的所有 `_js_section` 切片范围原封不动；
- `renderBriefings()` 对所有动态文本（`title`、`author`、`summary`、`takeaway`、`feed_name`、`error`、`overview`、`tags`、`related_modules`）一律通过 `esc()` / `highlightText()` 输出，杜绝任何 XSS 注入。
- 手机端 `@media (max-width: 768px)` 下优化 4 个页签换行与 `.briefing-card` 内边距/排版，确保无横向溢出。

---

## 5. 配合 `/schedule` 定时简报的闭环用法（文档内置指南）

计划实施完成后，即可在日常中使用 `/schedule` 创建每日/每周自动化任务（也可先手动试跑）：

1. **每日/每周拉取并精炼简报流程**：
   - 第一步：执行 `uv run --offline knowtree briefing fetch --json` 获取尚未推送过的新条目 JSON（不提前标 `raw` 覆盖）；
   - 第二步：由 Agent 读取 `knowtree summary --json` 了解当前关注方向（如 `CS336`、`CMU 11-768`），从 `fetch` 返回的新条目中**精简筛选出最值得读的 3–5 篇**，用简洁中文补写 `overview`、`summary`（一句话讲清方法/结论）、`takeaway`（与 Agent 上下文压缩的增量价值）与建议关联的 `related_modules`（仅作文本提示，不改树）；
   - 第三步：通过管道或临时文件调用 `uv run --offline knowtree briefing save --input - --export-viz /Users/hiopeno/Desktop/KnowTree/dashboard.html --json`，同步把精炼简报发给用户并在本地 `dashboard.html` 的「前沿简报」页签落盘。
2. **解锁 `@elonmusk` 提示**：
   - 在浏览器登录 X（建议小号）获取 `auth_token` Cookie，填入 `RSSHub/.env` 的 `TWITTER_AUTH_TOKEN=...` 并重启 RSSHub，下次抓取即自动恢复推送，无需改动 KnowTree 代码。

---

## 6. 分步实施顺序与验收标准

### 实施顺序
1. 在 `src/knowtree/storage.py` 为 `KnowTreeStore` 新增 `briefings_dir` 属性；
2. 新增 `src/knowtree/briefings.py`，实现模型、默认两路源、localhost 绕过代理抓取、RSS/Atom 解析、HTML 清洗、单源容错、去重与快照读写；
3. 在 `src/knowtree/cli.py` 注册 `briefing` 子命令（`init` / `fetch` / `save` / `list`）；
4. 在 `scripts/clean_local_data.py` 适配 `briefings/` 的安全清理策略（仅 `all` 模式清理，`interactions` 模式保留）；
5. 在 `src/knowtree/viz.py` 注入 `briefings` 数据、新增第 4 页签「前沿简报」UI/CSS/JS 与 `renderBriefings()`，严格守住既有 `_js_section` 切片锚点与无浮点约束；
6. 编写 `tests/test_briefings.py`、扩展 `tests/test_viz.py` 与 `tests/test_scripts.py`。

### 验收命令（全部必须全绿通过，禁止跳过或放宽任何断言）
1. `uv run --offline pytest -q`（全量测试通过）；
2. `uv run --offline pytest -v tests/test_viz.py -k jsc`（JavaScriptCore `jsc` 实测全部 PASSED，新增对 `renderBriefings()`、日期切换、渠道过滤、搜索、异常信源展示、XSS 与不安全 URL 防护的断言）；
3. `uv run --offline knowtree briefing --help` 与 `uv run --offline knowtree export-viz --output /Users/hiopeno/Desktop/KnowTree/dashboard.html` 实机导出零报错。
