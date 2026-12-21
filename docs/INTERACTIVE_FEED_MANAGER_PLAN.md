# 前沿简报交互式订阅源管理、Codex 联网模糊发现与本地看板服务开发计划

> **目标定位**：将 KnowTree 看板从纯静态 `file://` 升级为由 `scripts/open_dashboard.py` 自动启动/复用的**零第三方依赖本地 HTTP 服务（`127.0.0.1:<port>`）**，在「前沿简报」页签内提供 **5 大类（GitHub / arXiv / X / Blog / Telegram）订阅源管理抽屉**，支持：
> 1. **精确源添加**（统一 URL 构造、博客 RSS 自动嗅探、提交前实时测通）；
> 2. **Codex 联网模糊源发现**（`codex --search exec` + 本地 RSSHub 路由表防幻觉 + 并发实测闸门 + 样本勾选入库）；
> 3. **一键「立即拉取并精炼」**（异步后台任务 + 进度轮询 + 看板无刷新重载）。

---

## 0. 硬性约束与红线（必须 100% 遵守）

1. **零新增第三方依赖**：严禁修改 `pyproject.toml`。后端仅使用 Python 标准库（`http.server.ThreadingHTTPServer`、`concurrent.futures`、`ipaddress`、`secrets`、`hmac`、`urllib`、`socket`、`subprocess` 等）；前端继续保持零构建、零外链单文件模板（`src/knowtree/viz.py`）。
2. **严守 `AGENTS.md`（Zero Parallel Paths）**：
   - 将 URL 构造、校验与 Token 检查逻辑从 `scripts/configure_briefing.py` 抽取到 `src/knowtree/briefing_sources.py` 后，**必须删除** `scripts/configure_briefing.py` 中被替代的重复函数，改为直接导入；
   - `scripts/open_dashboard.py` 改为默认启动/复用后台本地 HTTP 服务并打开 `http://127.0.0.1:<port>/`，**禁止保留 `file://` 静态打开双路径**（纯静态离线导出仍由 `knowtree export-viz` 承担）；
   - 同步更新绑定旧 `open_dashboard.py` 静态导出行为的单元测试（`tests/test_scripts.py`），绝不为哄旧测试变绿保留兼容壳；
   - 最终汇报必须附一行**“本次已删除的旧路径/死代码”**。
3. **严禁自动修改知识树**：所有订阅管理、连通性探测、Codex 模糊发现与简报拉取精炼严格隔离在 `<data_dir>/briefings/`，绝不写入 `data/trees/`、`changelog.jsonl` 或 `config.json`。
4. **纯整数不变量（Zero Floats）**：`#knowtree-data` 与简报存储 JSON 严禁出现任何 `float`。
5. **保护既有看板锚点与离线静态模式**：
   - 完整保留 `src/knowtree/viz.py` 所有既有非简报 DOM ID 与 `_js_section` 切片锚点（`  function esc(val)` → `  // ---- View 1:`、`  // ---- View 5: Frontier Briefings ----` → `  // Initial render`，以及 View 1~4 全部现有锚点）；
   - `render_dashboard_html(data)` 在未传 `server_config`（静态导出）时注入 `window.__KNOWTREE_SERVER__ = null`，离线以 `file://` 打开时自动隐藏「管理订阅源」与「立即拉取并精炼」按钮，零报错。
6. **禁止改动无关文件与泄露密钥**：
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/` 内任何源码或 `.env`，严禁自动执行 `git commit`；
   - 严禁在任何 API 响应、前端模板或日志中回显 `GITHUB_ACCESS_TOKEN`、`TWITTER_AUTH_TOKEN` 或 `session_token` 明文。

---

## 1. 模块架构与文件变更总览

### 1.1 新增模块
| 文件 | 职责 |
| :--- | :--- |
| `src/knowtree/briefing_sources.py` | 五大类精确源构造与校验（迁移并统一 `configure_briefing.py` 现有逻辑，补齐 `github discussions`、`blog` + HTML `<link rel="alternate">` RSS 嗅探、`telegram`）；SSRF 安全校验；单源实时探测 `probe_feed`；本地 `RSSHub/lib/routes/` 一级命名空间索引；`has_github_access_token` / `has_twitter_auth_token`。 |
| `src/knowtree/briefing_discovery.py` | Codex 联网模糊源发现三段式流水线：`Propose (codex --search exec) → Deduplicate & Concurrent Probe → Return Candidates`（不落盘）；预留 `DISCOVERY_PROTOCOL_VERSION` 与独立 `build_discovery_prompt(...)` 便于后续抽成独立 Skill。 |
| `src/knowtree/dashboard_server.py` | 零依赖本地 `ThreadingHTTPServer`（仅绑定 `127.0.0.1`）；一次性内存 `session_token` 鉴权；内存 `JobManager`（异步执行 `discover` / `refresh` 任务并记录进度）；后台 daemon 生命周期管理（`<data_dir>/.dashboard_server.json` + `/healthz` 检查与进程复用/停止）；支持 `python -m knowtree.dashboard_server`。 |

### 1.2 修改文件
| 文件 | 改动摘要 |
| :--- | :--- |
| `src/knowtree/curriculum_agent.py` | `run_agent_prompt` 新增 `enable_search: bool = False`。当 `backend == "codex"` 且 `enable_search=True` 时，**必须将 `"--search"` 放在 `"exec"` 之前**：`[binary, "--search", "exec", "--model", model, ...]`（已在本地 Codex CLI 实测确认：`--search` 为顶层参数，放在 `exec` 后会报未知参数）。 |
| `src/knowtree/viz.py` | `render_dashboard_html(data, *, server_config: dict[str, Any] \| None = None)` 注入 `window.__KNOWTREE_SERVER__`；在 View 5 工具栏新增「管理订阅源」与「立即拉取并精炼」按钮（仅本地服务模式可见）；新增 `#feed-manager-drawer` 抽屉与全部交互 JS；抽取/扩展 `open_url_in_browser(url)`（与 `open_in_browser` 复用同一套 macOS/Linux/`webbrowser` 启动逻辑）。 |
| `scripts/configure_briefing.py` | **删除**重复的 URL 构造、规范化、Token 检测函数，统一从 `knowtree.briefing_sources` 导入；顺手支持 `github` 的 `discussions` 以及 `--add-blog` / `--add-telegram`（保证 CLI 与前端能力一致）。 |
| `scripts/open_dashboard.py` | 默认启动或复用后台本地 HTTP 服务并打开 `http://127.0.0.1:<port>/`；支持 `--port`（默认 `8765`）、`--data-dir`、`--date`、`--rsshub-dir`、`--no-open`、`--status`、`--stop`；数据目录未初始化时返回退出码 `1` 并提示运行 `scripts/init_skills.py`。 |

### 1.3 新增与更新测试
- 新增：`tests/test_briefing_sources.py`、`tests/test_briefing_discovery.py`、`tests/test_dashboard_server.py`
- 更新：`tests/test_briefing_curator.py`（验证 `enable_search=True` 时构造 `[binary, "--search", "exec", ...]`）、`tests/test_viz.py`（`jsc` 实测静态模式隐藏按钮 + 本地服务模式下 5 大类 Tab、精确添加预览/入库、模糊发现勾选、刷新轮询、XSS 转义）、`tests/test_scripts.py`（同步更新 `open_dashboard.py` 与 `configure_briefing.py` 测试）。

---

## 2. 后端核心设计与精确契约

### 2.1 五大类精确源构造、嗅探与探测（`src/knowtree/briefing_sources.py`）

- 常量：`SUPPORTED_CHANNELS = ("github", "arxiv", "x", "blog", "telegram")`。
- 统一构造入口 `build_feed_from_spec(channel: str, spec: Mapping[str, Any], *, rsshub_base_url: str = DEFAULT_RSSHUB_URL, existing_ids: Sequence[str] = ()) -> FeedConfig`：
  1. **`github`**：
     - 输入：`repo`（`owner/repo` 或 `https://github.com/owner/repo`）、`kind`（`releases` / `issues` / `pulls` / `discussions`，默认 `releases`）、可选 `state`（`open` / `closed` / `all` / `answered` 等）、可选 `labels`、可选 `category`（discussion 分类）、`limit`（默认 `10`）、可选 `name` / `tags`。
     - 映射：`releases` → `https://github.com/<owner>/<repo>/releases.atom`；`issues` → `<base>/github/issue/<owner>/<repo>/<state>[/<labels>]`；`pulls` → `<base>/github/pull/<owner>/<repo>/<state>[/<labels>]`；`discussions` → `<base>/github/discussion/<owner>/<repo>/<state>[/<category>]`。
  2. **`arxiv`**：
     - 输入：`name`（显示名，可中文）、`keywords`（英文 OR 词列表）、可选 `must_match`（英文 AND 词列表）、可选 `categories`（如 `cs.AI`）、或 `raw_query`、`limit`（默认 `10`）、可选 `tags`。
     - 映射：沿用现有 `build_arxiv_url` 构造逻辑，生成标准英文布尔检索式。
  3. **`x`**：
     - 输入：`target`（`@handle` / 主页 URL / `https://x.com/i/lists/<id>` / `list:<id>`）、`limit`（默认 `10`；List 可设 `80`）、可选 `name` / `tags`。
     - 映射：自动识别 user 路由 `/twitter/user/<handle>` 或 list 路由 `/twitter/list/<id>`。
  4. **`blog`**：
     - 输入：`url_or_route`（接受完整 `https://...` RSS/Atom 链接、以 `/` 开头的本地 RSSHub 路由如 `/cursor/blog`、或普通博客首页 `https://...`）、可选 `name`、`limit`（默认 `10`）、可选 `tags`。
     - 自动嗅探：若传入的是公网 `https://` 普通网页（在 `probe_feed` 或 `resolve_blog_feed` 阶段探测发现返回 HTML 而非 RSS/Atom），调用 `discover_rss_url_from_html(html: str, page_url: str) -> str | None`（使用标准库 `html.parser` 提取 `<link rel="alternate" type="application/rss+xml|application/atom+xml" href="...">` 并 `urljoin` 转为绝对 URL），再次校验安全后探测；若嗅探成功则在预览响应中回填解析后的真实 RSS URL。
  5. **`telegram`**：
     - 输入：`target`（`@username` / `username` / `https://t.me/<username>` / `https://t.me/s/<username>`）、`limit`（默认 `20`）、可选 `name` / `tags`。
     - 校验用户名格式 `^[A-Za-z0-9_]{5,32}$`（或兼容现有频道名规则，允许至少 4 位字母数字下划线），映射为 `<base>/telegram/channel/<username>`。
- **SSRF 防护 `validate_probe_url(url: str, *, rsshub_base_url: str = DEFAULT_RSSHUB_URL) -> str`**：
  - 允许与 `rsshub_base_url` 相同 `(scheme, host, port)` 的本地 RSSHub URL（如 `http://localhost:1200/...`）；
  - 其他外部 URL 仅允许 `https://`，拒绝内嵌账号密码（`user:pass@`），并经 `socket.getaddrinfo` 解析验证全部 IP 满足 `ipaddress.ip_address(addr).is_global`（拒绝 loopback、private、link-local `169.254.0.0/16`、reserved、multicast）；
  - 自定义 `HTTPRedirectHandler` 在每一跳重定向前重新调用 `validate_probe_url`，防止 `302` 跳转到内网或 `file://`；
  - 单元测试可通过注入 `resolver_fn` / `fetch_fn` 保持完全离线。
- **单源实时探测 `probe_feed(feed: FeedConfig, *, rsshub_base_url: str = DEFAULT_RSSHUB_URL, timeout: int = 15, fetch_fn: Callable[..., bytes] | None = None, rsshub_dir: Path | None = None) -> dict[str, Any]`**：
  - 执行安全校验 → 拉取字节（若 `blog` 且为 HTML 则尝试一次 RSS 嗅探再拉取）→ `parse_feed`；
  - 返回严格纯整数/字符串/布尔字典（无 `float`）：
    ```json
    {
      "ok": true,
      "resolved_url": "https://...",
      "item_count": 10,
      "sample_titles": ["标题1", "标题2", "标题3"],
      "latest_published_at": "2026-12-21 14:00",
      "error": "",
      "needs_token": ""
    }
    ```
  - `needs_token` 仅取 `""` / `"GITHUB_ACCESS_TOKEN"` / `"TWITTER_AUTH_TOKEN"`（按报错或未配置状态推断，绝不返回 token 值）。
- **本地 RSSHub 命名空间索引 `list_rsshub_namespaces(rsshub_dir: Path) -> list[str]`**：
  - 扫描 `rsshub_dir / "lib" / "routes"` 一级子目录名并排序；目录不存在时返回 `[]`，不报错。
- **Token 状态检测**：迁移 `has_twitter_auth_token`、`has_github_access_token`（只返回布尔值）。

### 2.2 Codex 联网模糊源发现流水线（`src/knowtree/briefing_discovery.py`）

- 常量：`DISCOVERY_PROTOCOL_VERSION = 1`。
- 三阶段流水线 `discover_briefing_feeds(query: str, channels: Sequence[str], briefings_dir: Path, *, data_dir: Path, rsshub_dir: Path = DEFAULT_RSSHUB_DIR, rsshub_base_url: str = DEFAULT_RSSHUB_URL, model: str | None = None, reasoning_effort: str = "medium", agent_timeout: str = "3m", max_workers: int = 6, runner_fn=None, fetch_fn=None, progress_fn: Callable[[str], None] | None = None) -> dict[str, Any]`：
  1. **Propose（Codex 联网检索）**：
     - `build_discovery_prompt(...)` 注入：
       - 用户自然语言需求 `query` 与所选渠道列表（仅允许 `SUPPORTED_CHANNELS` 子集，默认全选）；
       - 现有 `feeds.json` 精简列表（`channel`, `id`, `name`, `url`），明确要求避免重复推荐；
       - 本地 `RSSHub/lib/routes/` 命名空间索引（关键词相关项优先 + 完整可用列表或按长度安全截取），明确要求：**构造本地 RSSHub 路由时只能使用真实存在的命名空间与已知路径模式；找不到对应路由时优先使用联网核实存在的原生 `https://` RSS/Atom 链接**；
       - 联网指令：允许并鼓励使用 `web_search` 搜索最新、小众但高质量的技术博客、开源仓库、评测 Issue、arXiv 关键词或公开 Telegram 频道；**arXiv 务必将中文需求翻译为精准英文布尔检索式**；
       - 严格 JSON 输出契约（每渠道建议 1~3 个，总计最多 12 个）：
         ```json
         {
           "summary": "1~2 句中文发现策略与渠道覆盖说明",
           "candidates": [
             {
               "channel": "blog",
               "name": "展示名称",
               "reason": "1 句中文推荐理由（为什么符合需求）",
               "limit": 10,
               "tags": ["标签1", "标签2"],
               "spec": { "url_or_route": "https://example.com/feed.xml" }
             }
           ]
         }
         ```
       - 各渠道 `spec` 结构与 `build_feed_from_spec` 一一对应，由 Python 确定性构造 `FeedConfig`，降低 LLM 拼错 URL 概率；
     - 调用 `run_agent_prompt(prompt, model=resolved_model, data_dir=data_dir, backend="codex", reasoning_effort=reasoning_effort, enable_search=True, print_timeout=agent_timeout, task_name="订阅源发现", heartbeat_label="Codex 正在联网检索候选源…")`；
     - 校验 JSON（解析失败或无合法 `candidates` 时重试 1 次并附错误原因）。
  2. **Deduplicate（确定性构造与去重）**：
     - 逐条调用 `build_feed_from_spec`；非法 `spec` 或渠道不在请求范围内时跳过（记录 `invalid_count` 或在摘要中说明，不让单条幻觉拖垮整批）；
     - 标准化 URL 去重（去尾斜杠与小写 host），并标记是否已在现有 `feeds.json` 中存在（`already_subscribed: bool`）。
  3. **Concurrent Probe（真实连通性防幻觉闸门）**：
     - 若存在指向 `rsshub_base_url` 的候选且 `ensure_rsshub_fn` 可用，先按需确保本地 RSSHub 运行（离线单测注入 mock，不触发真实进程）；
     - 使用 `concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)` 并发调用 `probe_feed`（单条超时 15s）；
     - 返回结构（**绝不落盘 `feeds.json`**）：
       ```json
       {
         "ok": true,
         "protocol_version": 1,
         "query": "...",
         "summary": "...",
         "candidates": [
           {
             "feed": { "id": "...", "name": "...", "channel": "blog", "url": "...", "enabled": true, "limit": 10, "tags": [] },
             "reason": "...",
             "already_subscribed": false,
             "probe": { "ok": true, "resolved_url": "...", "item_count": 10, "sample_titles": ["..."], "latest_published_at": "...", "error": "", "needs_token": "" }
           }
         ]
       }
       ```
     - 若某 `blog` 探测返回了嗅探后的 `resolved_url`，同步更新返回对象的 `feed.url` 为 `resolved_url`，确保后续批量入库直接写入真实 RSS 地址。

### 2.3 本地 HTTP 服务与异步任务（`src/knowtree/dashboard_server.py`）

- **绑定地址与状态文件**：
  - 仅绑定 `127.0.0.1:<port>`（默认端口 `8765`）；
  - 元信息文件 `<data_dir>/.dashboard_server.json` 仅写入 `{"pid": int, "port": int, "data_dir": str}`（**严禁将 `session_token` 写入磁盘**）；
  - 日志文件 `<data_dir>/.dashboard_server.log`。
- **安全校验中间件**：
  - `Host` 头仅允许 `127.0.0.1:<port>` 或 `localhost:<port>`（防 DNS Rebinding）；
  - 若请求包含 `Origin` 头，必须严格等于 `http://127.0.0.1:<port>` 或 `http://localhost:<port>`（防跨站请求）；
  - 除 `GET /healthz` 与 `GET /` 外，**全部 API 接口**必须校验 `X-KnowTree-Token` 与内存 `session_token`（使用 `hmac.compare_digest`）；
  - 请求体大小上限 `256 KiB`，非合法 UTF-8 JSON 返回 `400`；所有响应带 `Cache-Control: no-store`。
- **内存任务管理器 `JobManager`**：
  - 维护最近 `20` 个异步任务（防内存无限增长），每个任务含 `id`、`kind`（`"discover"` / `"refresh"`）、`status`（`"running"` / `"succeeded"` / `"failed"`）、`progress`（中文阶段说明）、`result`、`error`；
  - 同一时间仅允许 **1 个 `refresh` 任务**运行（并发触发返回 `409 Conflict`）。
- **HTTP API 契约**：

| 方法与路径 | 鉴权 | 说明 |
| :--- | :--- | :--- |
| `GET /healthz` | 无 | 返回 `{"ok": true, "pid": int, "port": int, "data_dir": str}`，供 `open_dashboard.py` 探测与复用。 |
| `GET /` | Host | 实时构建 `build_dashboard_data(store, today=...)` 并返回 `render_dashboard_html(data, server_config={"token": session_token, "apiBase": ""})`。 |
| `GET /api/dashboard` | Token | 返回最新完整 `build_dashboard_data` JSON，供刷新完成后无刷新重绘看板。 |
| `GET /api/feeds` | Token | 返回 `{"ok": true, "feeds": [...], "rsshub_base_url": "...", "tokens": {"has_github_token": bool, "has_twitter_token": bool}}`。 |
| `POST /api/feeds/preview` | Token | 接收 `{channel, ...}` 精确源表单，构造 `FeedConfig` 并执行 `probe_feed`（不落盘），返回 `{"ok": true, "feed": {...}, "already_subscribed": bool, "probe": {...}}`。 |
| `POST /api/feeds` | Token | 接收 `{feeds: [...]}`（支持单条精确源或模糊源多条勾选），加锁校验、去重（冲突返回 `409` 或按选项跳过重复并回报 `added`/`skipped`）并 `save_feeds_config` 原子落盘。 |
| `PATCH /api/feeds/<feed_id>` | Token | 支持更新 `enabled` / `name` / `limit` / `tags`（禁止借此修改 `channel` / `url` / `id` 绕过校验），加锁原子落盘。 |
| `DELETE /api/feeds/<feed_id>` | Token | 删除指定订阅源（不存在返回 `404`），加锁原子落盘。 |
| `POST /api/feeds/discover` | Token | 接收 `{query, channels}`，校验非空后创建 `discover` 异步任务，返回 `202 {"ok": true, "job_id": "..."}`。 |
| `POST /api/briefings/refresh` | Token | 接收可选 `{feed_id, since_hours (默认 24), raw (默认 false), include_seen (默认 false)}`，创建 `refresh` 异步任务，返回 `202 {"ok": true, "job_id": "..."}`；后台线程按需确保本地 RSSHub 运行 → `fetch_briefings` → `curate_briefing` → `save_curated_briefing(..., merge_existing=not include_seen)`（保留现有同日防清空语义）→ 若配置了 `static_output_path` 则顺手刷新静态 `dashboard.html`。 |
| `GET /api/jobs/<job_id>` | Token | 返回 `{"ok": true, "job": {...}}`（不存在返回 `404`）。 |

- **并发锁**：所有 `feeds.json` 写操作通过服务级 `threading.Lock` 串行化，配合既有 `atomic_write_json` 保证不丢更新。

---

## 3. 前端交互与视觉契约（`src/knowtree/viz.py`）

### 3.1 入口按钮与静态模式降级
- 在 `render_dashboard_html(data, *, server_config: dict[str, Any] | None = None)` 中，将 `window.__KNOWTREE_SERVER__ = __KNOWTREE_SERVER_JSON__;` 注入页面（静态导出为 `null`）。
- 在 View 5「前沿简报」顶部工具栏附近新增两个克制按钮（容器 `#briefing-server-actions`，默认 `hidden`，仅在 `window.__KNOWTREE_SERVER__` 非空时显示）：
  - **`管理订阅源`**（实时显示当前总数，如 `管理订阅源 (28)`）
  - **`立即拉取并精炼`**（点击后触发 `POST /api/briefings/refresh`，运行中置灰并渲染紧凑进度条 `#briefing-job-banner`，每秒轮询 `/api/jobs/<id>`；成功后自动拉取 `GET /api/dashboard` 更新 `DATA` 并调用 `renderBriefings()` 无刷新显示最新简报；失败则展示清晰错误文案）。

### 3.2 订阅源管理抽屉（`#feed-manager-drawer`）
复用现有学习详情抽屉的克制视觉风格（白底、细边框、轻阴影、ESC / 点击遮罩关闭，兼容移动端宽度）：
1. **五大类 Tab 栏**：`GitHub` / `arXiv` / `X` / `Blog` / `Telegram`，每个 Tab 显示 `启用数/总数`（如 `Blog (13/13)`）。
2. **上方双模式切换**：`精确添加` ｜ `AI 模糊发现（Codex 联网）`
   - **精确添加面板**：随当前选中渠道 Tab 渲染对应最小表单：
     - `GitHub`：`owner/repo` 或仓库 URL、类型下拉（`releases` / `issues` / `pulls` / `discussions`）、可选 `state`、可选 `labels` / `category`、`limit`；
     - `arXiv`：中文显示名、英文关键词（OR）、可选必含词（AND）、可选分类（如 `cs.AI,cs.CL`）、`limit`；
     - `X`：`@handle` / 主页链接 / `x.com/i/lists/<id>`、`limit`；
     - `Blog`：RSS URL / 本地 RSSHub 路由（如 `/cursor/blog`） / 博客首页（提示支持自动嗅探 RSS）、可选显示名、`limit`；
     - `Telegram`：`@username` 或 `t.me/<username>`、可选显示名、`limit`。
     - 操作按钮：**「测通预览」**（调 `/api/feeds/preview`，展示状态徽标、抓到条数、最新 3 条真实标题样本、解析后的真实 RSS URL 及缺 Token 提示）与**「确认添加」**（调 `/api/feeds` 落盘并刷新列表）。
   - **AI 模糊发现面板**：
     - 关键词/自然语言主题输入框（如“GPU 算子优化与 Triton”、“强化学习后训练 RLVR”）；
     - 五大类渠道复选框（默认全选）；
     - **「Codex 联网发现并实测」**按钮 → 轮询 job 进度（展示当前阶段文字）；
     - 结果区：先展示 1~2 句 `summary`，再按五大类分组渲染候选卡片，每张卡片含：复选框、可编辑显示名、URL、可编辑 `limit`、推荐理由、状态徽标（`可用 · N 条` / `需 Token` / `不可用` / `已订阅`）、最新 2~3 条真实标题样本；
     - **默认仅勾选「实测可用且未订阅」的候选**；底部提供**「加入选中源」**按钮批量提交入库。
3. **下方当前渠道订阅列表**：
   - 仅展示当前选中 Tab 的订阅项，每行含：启用/停用开关（调 `PATCH`）、名称、URL、`limit`、**「测通」**（调 `/api/feeds/preview` 或复用探测结果在行内展开样本标题）、**「删除」**（二次确认后调 `DELETE`）；
   - 若对应渠道存在 `tokens.has_github_token === false` 或 `tokens.has_twitter_token === false`，在 Tab 内显示一行温和的 Token 提示条。
4. **安全与 XSS 约束**：
   - 所有后端返回的 `name`、`url`、`reason`、`sample_titles`、`error`、`progress` 必须经 `esc()` 转义；所有可点击链接必须经 `safeSourceHref()` 过滤。
   - 仅允许向 `window.__KNOWTREE_SERVER__.apiBase` 同源发送请求并携带 `X-KnowTree-Token` 头。

---

## 4. `scripts/open_dashboard.py` 生命周期设计

- 参数：
  - `--data-dir`（覆盖 KnowTree 数据目录）
  - `--port`（默认 `8765`）
  - `--date`（可选覆盖展示日期）
  - `--rsshub-dir`（默认 `<repo>/RSSHub`）
  - `--no-open`（启动/确认服务后不拉起浏览器）
  - `--status`（查看后台服务运行状态与地址）
  - `--stop`（停止后台看板服务并清理 `.dashboard_server.json`）
- 启动/复用逻辑：
  1. 若 `--status` / `--stop`：读取 `<data_dir>/.dashboard_server.json`，直连（`ProxyHandler({})` 绕过系统代理）探测 `/healthz`；`--stop` 发送 `SIGTERM` 并等待退出清理状态文件。
  2. 正常启动：检查 `store.is_initialized()`，未初始化则返回退出码 `1` 并提示运行 `python3 scripts/init_skills.py`。
  3. 检查 `.dashboard_server.json` 指向的服务是否健康且 `data_dir` 匹配：
     - 若匹配且健康：直接复用，打印服务地址并在未传 `--no-open` 时打开 `http://127.0.0.1:<port>/`；
     - 否则：后台拉起 `[sys.executable, "-m", "knowtree.dashboard_server", ...]`（`start_new_session=True`，日志重定向到 `<data_dir>/.dashboard_server.log`），轮询 `/healthz`（最多 10 秒）就绪后打开浏览器。
  4. **不再在 `open_dashboard.py` 中生成并打开 `file://` 静态 HTML**；静态离线导出统一使用 `knowtree export-viz`。

---

## 5. 实施顺序与离线验收清单

### 实施顺序
1. **`src/knowtree/curriculum_agent.py`**：新增 `enable_search: bool = False`，确保 `codex --search exec ...` 参数顺序正确。
2. **`src/knowtree/briefing_sources.py` + 清理 `scripts/configure_briefing.py`**：迁移复用全部源构造/校验/Token 检测函数，补齐 `github discussions`、`blog` + RSS 嗅探、`telegram`、`validate_probe_url`（含重定向 SSRF 校验）、`probe_feed`、`list_rsshub_namespaces`。
3. **`src/knowtree/briefing_discovery.py`**：实现 `build_discovery_prompt`、`validate_discovery_payload` 与并发实测 `discover_briefing_feeds`。
4. **`src/knowtree/dashboard_server.py` + `scripts/open_dashboard.py`**：实现 `ThreadingHTTPServer`、安全中间件、`JobManager`、全部 API 与 daemon 生命周期管理。
5. **`src/knowtree/viz.py`**：实现静态模式降级、View 5 入口按钮、`#feed-manager-drawer` 五大类管理抽屉、精确添加、Codex 模糊发现候选勾选与异步进度轮询。
6. **测试与验证**：补齐并同步全部离线单测与 `jsc` 交互测试。

### 离线验收清单（无需联网、无需真实启动 Codex/RSSHub）
- [ ] `uv run --offline pytest -q` → 全部通过（0 失败）
- [ ] `uv run --offline pytest -v tests/test_viz.py -k jsc` → 全部通过（覆盖静态模式隐藏 + 本地服务模式 5 大类 Tab / 精确添加 / 模糊发现勾选 / 刷新轮询 / XSS）
- [ ] `tests/test_briefing_curator.py` 断言 `enable_search=True` 时命令形如 `[binary, "--search", "exec", ...]`，`enable_search=False` 时不含 `"--search"`
- [ ] `tests/test_briefing_sources.py` 覆盖 5 大类构造、Blog HTML `<link rel="alternate">` 嗅探、SSRF 拦截（私网/`169.254.169.254`/`file://`/重定向跳内网）、本地 RSSHub URL 放行、Token 状态布尔检测（无明文泄露）
- [ ] `tests/test_briefing_discovery.py` 覆盖 Prompt 结构、非法 `spec` 容错、已有源去重、并发探测结果合并与 `resolved_url` 回填、不写 `feeds.json`
- [ ] `tests/test_dashboard_server.py` 覆盖 `Host`/`Origin`/`X-KnowTree-Token` 鉴权、`.dashboard_server.json` 不含 token、`GET /api/feeds`、`preview`/`POST`/`PATCH`/`DELETE` 原子落盘、`discover`/`refresh` 异步任务与并发 `409` 防护
- [ ] `pyproject.toml` 未被修改；`git status` 无无关文件改动；`scripts/configure_briefing.py` 无与 `briefing_sources.py` 重复的函数实现；未执行 `git commit`
