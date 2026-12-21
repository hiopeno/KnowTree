# OpenHands 一手源接入与 Harness/RSI AI 简报精炼开发计划

> **目标定位**：聚焦 **Harness**（Agent 运行时底座、工具调用、上下文压缩/Condenser、沙箱隔离与评测闭环）与 **RSI**（递归自我改进、自主演化与自我修正闭环），将 `OpenHands` 核心仓库一手工程动态接入现有 `data/briefings/` 收件箱，并构建适配 **GitHub / arXiv / X** 三路信源、融合“三区解剖视角”与 KnowTree 模块感知的 **AI 简报精炼流水线**。

---

## 0. 范围边界与硬性红线（必须 100% 遵守）

1. **明确不做**：
   - **不实现**“从 `data/chat_file_source/*/links.md` 追踪已读 arXiv 论文 `v1 -> v2` 修订”的扩展功能；
   - **不自动修改知识树**：前沿简报（含 AI 精炼结果）严格隔离在 `<data_dir>/briefings/`，绝对禁止创建或写入 `data/trees/` 与 `changelog.jsonl`。
2. **零新增第三方依赖（纯 Python 3.11+ 标准库 & 离线看板）**：
   - 严禁修改 `pyproject.toml` 新增外部依赖；`src/knowtree/viz.py` 保持零外链单文件。
3. **纯整数不变量（Zero Floats）**：
   - `#knowtree-data` 与所有 CLI JSON 输出严禁出现任何 `float`；所有计数字段严格为 `int`，时间格式为 `YYYY-MM-DD HH:MM` 或 `YYYY-MM-DD`。
4. **严守 `AGENTS.md`（Zero Parallel Paths）**：
   - **严禁在 `briefing_curator.py` 中复制粘贴第二套子进程/JSON 提取代码**：必须直接复用并参数化扩展 `src/knowtree/curriculum_agent.py` 现有的 `find_agy_binary`、`resolve_default_model`、`_parse_timeout_seconds`、`_run_subprocess_streaming` 与 `extract_json_object_from_text`（保持现有测试调用签名向后兼容，不留死代码或未使用的重复实现；最终汇报附一行清理说明）。
5. **保护既有契约与无关文件**：
   - 保留 `src/knowtree/viz.py` 全部既有 DOM ID 与 `tests/test_viz.py` `_js_section` 切片边界；
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/` 内任何文件，也不要自动执行 `git commit`。

---

## 1. OpenHands 接入规划与三源默认订阅升级

### 1.1 为什么按子仓库拆分接入 OpenHands
OpenHands 官方已将核心 Agent Harness 与评测体系拆分为独立仓库，比只订阅主仓库的噪音低得多、保质期更长：
1. **`OpenHands/software-agent-sdk`（核心 Harness 底座）**
   - 承载 Agent Loop、工具执行、Workspace/Sandbox、事件流与 Condenser（上下文压缩器）；
   - **接入两路**：
     - 原生 Releases Atom（零 RSSHub、零 API 限流）：`https://github.com/OpenHands/software-agent-sdk/releases.atom`（`id: "github-openhands-sdk-releases"`，`channel: "github"`）
     - 本地 RSSHub Closed PRs（捕捉系统设计取舍与带回归测试的 Bugfix）：`http://localhost:1200/github/pull/OpenHands/software-agent-sdk/closed`（`id: "github-openhands-sdk-pulls"`，`channel: "github"`）
2. **`OpenHands/benchmarks`（评测与基准 Harness）**
   - 承载 SWE-bench、SWE-bench Pro、GAIA、Commit0 等评测 Harness、错误归因与基准勘误；
   - **接入一路**：
     - 本地 RSSHub Open Issues：`http://localhost:1200/github/issue/OpenHands/benchmarks/open`（`id: "github-openhands-benchmarks-issues"`，`channel: "github"`）
3. **`OpenHands/OpenHands`（主平台仓库）**
   - 包含大量前端与业务 Issue/PR，不放入默认强推；可通过下方 `configure_briefing.py --add-github OpenHands/OpenHands:releases` 按需自助添加。

### 1.2 升级 `DEFAULT_FEEDS` 与 `feeds.json` 焦点字段（`src/knowtree/briefings.py`）
1. **默认 6 路订阅（聚焦 Harness + RSI，保留现有 arXiv 与 X 源）**：
   - `github-openhands-sdk-releases`：`https://github.com/OpenHands/software-agent-sdk/releases.atom`（`channel="github"`）
   - `github-openhands-sdk-pulls`：`http://localhost:1200/github/pull/OpenHands/software-agent-sdk/closed`（`channel="github"`）
   - `github-openhands-benchmarks-issues`：`http://localhost:1200/github/issue/OpenHands/benchmarks/open`（`channel="github"`）
   - `arxiv-agent-context-compression`：保留原 ID、名称与 URL（Harness 上下文压缩）
   - `arxiv-rsi`：`arXiv · 递归自我改进 (RSI)` → `http://localhost:1200/arxiv/search_query=all:(%22recursive+self-improvement%22+OR+%22self-improving+agent%22+OR+%22self-evolving+agent%22+OR+%22self-play+agent%22)&sortBy=submittedDate&sortOrder=descending&max_results=10`（`channel="arxiv"`）
   - `x-elonmusk`：保留原 ID、名称与 URL（`channel="x"`）
2. **`feeds.json` 新增顶层可选字段 `focus_topics`**：
   - 默认值 `DEFAULT_FOCUS_TOPICS = ("Harness", "RSI")`；
   - 读取时向下兼容（旧 `feeds.json` 不含 `focus_topics` 时回退到 `list(DEFAULT_FOCUS_TOPICS)`）；新增 `load_briefing_focus_topics(briefings_dir) -> list[str]` 与 `save_feeds_config(briefings_dir, feeds, *, focus_topics=...)`；
   - 调用 `init_feeds(briefings_dir)` 保持既有返回 `list[FeedConfig]` 的签名不变。
3. **摘要截断长度参数化（供 AI 精炼获取完整上下文）**：
   - `parse_feed(data, feed, *, max_summary_chars: int = 280)` 与 `fetch_briefings(..., max_summary_chars: int = 280)` 默认保持 `280` 字符（现有 `raw` 模式与测试行为 100% 不变）；
   - AI 精炼拉取时传入 `max_summary_chars=1600`，保留 GitHub PR/Release 的改动要点、arXiv 完整 Abstract 与 X 长推文内容，避免摘要半句截断影响 AI 筛选质量。
4. **GitHub 限流诊断与候选去重扩展**：
   - `_diagnose_error(text, feed)` 及 `HTTPError` 处理补充 GitHub 判定：当 `feed.channel == "github"` 且触发 HTTP 403/429 或响应含 `"rate limit"` 时，返回清晰提示：“GitHub API 匿名请求限流（可在 RSSHub/.env 配置可选的 GITHUB_ACCESS_TOKEN 将限额从 60 次/小时提升至 5000 次/小时）”；
   - `save_curated_briefing(briefings_dir, payload, *, date=None, extra_seen_items=())` 支持传入 `extra_seen_items`（原始抓到的全部候选条目），使得**被 AI 过滤掉的噪音条目也同步登记入 `seen.json`**，防止次日重复抓取和浪费精炼 Token。

### 1.3 扩展配置脚本（`scripts/configure_briefing.py`）
- 新增 `normalize_github_repo(raw: str) -> tuple[str, str]`：兼容 `OpenHands/software-agent-sdk` 与 `https://github.com/OpenHands/software-agent-sdk(.git)`，严格校验合法性。
- 新增 `build_github_feed(repo: str, kind: str = "releases", *, state: str = "", labels: Sequence[str] = (), limit: int = 10, base_url: str = DEFAULT_RSSHUB_URL) -> FeedConfig`：
  - `kind == "releases"`：生成原生 `https://github.com/{owner}/{repo}/releases.atom`（`id = f"github-{slug}-releases"`）；
  - `kind == "issues"`：生成 `{base}/github/issue/{owner}/{repo}/{state or 'open'}`（可选追加 `/{','.join(labels)}`）；
  - `kind == "pulls"`：生成 `{base}/github/pull/{owner}/{repo}/{state or 'closed'}`（可选追加 `/{','.join(labels)}`）。
- 新增 CLI 参数：`--add-github`（格式 `owner/repo[:releases|issues|pulls]`，可重复）、`--github-state`、`--github-labels`、`--set-focus`（逗号分隔聚焦主题），并在交互菜单中新增对应选项（保存时保留/更新 `focus_topics`）。

---

## 2. AI 简报精炼引擎（`src/knowtree/briefing_curator.py`）

### 2.1 复用既有 Agent Runner 原语（不另起炉灶）
在 `src/knowtree/curriculum_agent.py` 中对已有内部能力做最小参数化扩展（保持已有测试调用兼容）：
- `extract_json_object_from_text(text, *, required_key: str | None = "modules")`：默认仍校验 `"modules"`（兼容课程大纲），传入 `"items"` 时可供简报精炼直接复用；
- `_run_subprocess_streaming(..., task_name: str = ..., heartbeat_label: str = "正在整理课程大纲…")`：支持定制进度提示文案；
- 新增公共轻跑器函数（或复用 `make_agy_runner` / `make_custom_cmd_runner` 同套构造逻辑）：给定 `prompt: str`、`model: str`、`agent_cmd: str | None`、`print_timeout: str`、`data_dir: Path`、`cwd: Path`，返回 `(rc, stdout, stderr)`。
- **支持 3 种执行路径（覆盖手动 CLI、`agy` 后台运行与 `/schedule` 定时对话）**：
  1. 默认通过 `find_agy_binary()` 调用本机 `~/.gemini/bin/agy`；
  2. 指定 `agent_cmd` 模板（支持 `{model}`、`{prompt_file}`、`{data_dir}`）；
  3. `--prompt-only` 模式：直接输出结构化精炼 Prompt，供 `/schedule` 会话中的当前 Agent 直接完成推理并喂给 `knowtree briefing save --input -`（零嵌套子进程）。

### 2.2 跨三源（GitHub / arXiv / X）+ 三区解剖视角 Prompt（`build_briefing_curation_prompt`）
Prompt 包含以下固定信息块（绝不塞入无关全量文件）：
1. **关注焦点**：`focus_topics`（默认 `Harness, RSI`）。
2. **KnowTree 真实模块目录**：调用 `build_summary_payload(store)` 提取所有课程的 `课程名/模块名`（含先验与实测进度），严格限制 AI **只能**从这份真实目录中挑选 `related_modules`（0~2 个）。
3. **分渠道筛选与提炼标准（适配 GitHub / arXiv / X）**：
   - **`github`（OpenHands 等仓库动态）**：过滤依赖升级、版本号微调、文档错字与纯样式 PR；精选 Harness 运行时架构改动、Condenser/上下文压缩、工具沙箱、评测基准修正及带回归测试的 Bugfix。
   - **`arxiv`（论文动态）**：过滤泛化空谈与仅小幅换壳论文；聚焦 Harness（上下文管理、Agent 工具与环境、评测）与 RSI（递归自我改进、自主优化），抽取方法本质、隐含前提与关键实验边界。
   - **`x`（社交媒体动态）**：严格降噪，过滤日常寒暄、转发抽奖、纯观点情绪；仅保留与模型/Agent 工程能力、基础设施踩坑或技术判断直接相关的硬核信息——若本渠道全为噪音，允许入选 **0 条**并在 `overview` 中简短说明已过滤。
4. **“三区解剖”输出格式要求**：
   - `overview`：2~3 句中文总体导语（概括本期围绕 Harness / RSI 最核心的工程与研究动向，并如实点出未入选或抓取异常的渠道情况）；
   - `items`（精选最多 `max_items` 条，默认 `8`，按与当前主攻方向增量价值排序）：
     - `id`：必须**逐字原样复制**候选条目中的 `id`（禁止自造或修改）；
     - `title`：中文精炼标题（可保留关键英文专有名词，≤ 60 字）；
     - `summary`：≤ 2 句高密度中文摘要（说清改动/方法与结果）；
     - `takeaway`：标注所属一手视角标签之一，直接提炼保质期最长的原理：
       - `【草稿纸·设计取舍】...`（架构权衡、为什么选 A 不选 B、必须守住的不变量）
       - `【伤疤区·工程约束】...`（真实 Bug、并发/内存/精度边界、不可忽视的系统限制）
       - `【卸妆区·边界反例】...`（方法失效条件、基准缺陷、消融揭露的真实贡献）
     - `tags`：2~4 个简短中文/技术标签；
     - `related_modules`：0~2 个精确匹配上述真实目录的 `课程名/模块名`。
5. **待筛选候选原始 JSON 列表**：包含每条的 `id`、`channel`、`feed_name`、`title`、`author`、`published_at`、`url`、`summary`。

### 2.3 确定性防幻觉校验与回填（`validate_and_merge_curated_report`）
AI 输出的 JSON 必须经过严格的确定性后处理才能入库：
1. **白名单 ID 校验**：建立 `raw_by_id = {item.id: item for item in raw_report.items}`；仅保留 `item["id"] in raw_by_id` 的条目（未知 ID 直接丢弃；若返回条目全部被丢弃且 `raw_report.items` 非空，视为校验失败触发重试或报错）。
2. **不可变元数据锁死**：对每条通过校验的条目，强制使用原始 `raw_item` 的 `id`、`feed_id`、`feed_name`、`channel`、`url`、`author`、`published_at`，绝不允许 AI 篡改链接、作者或来源渠道。
3. **`related_modules` 白名单过滤**：仅保留存在于 `allowed_modules`（真实 `课程/模块` 集合）中的模块名，自动剔除 AI 编造的路径。
4. **`sources_status` 原样继承**：强制使用 `raw_report.sources_status`，确保异常信源状态在看板与 CLI 中如实可见。
5. **纯整数校验与失败重试**：通过 `BriefingReport.from_dict` 校验零浮点与字段类型；当 `raw_report.items` 为空时直接跳过 LLM 返回空精炼报告；当调用外部模型解析/校验失败时最多自动重试 `1` 次（附带错误说明），再失败则返回明确错误码，绝不静默丢弃数据。

---

## 3. CLI、脚本与看板增量设计

### 3.1 `src/knowtree/cli.py`：新增 `knowtree briefing curate`
在 `briefing` 现有 `init` / `fetch` / `save` / `list` 基础上新增第 5 个子动作 `curate`：
- 参数：
  - `--input <path-or-dash>`（可选：复用已抓取的 raw 简报 JSON；省略时自动执行 `fetch_briefings(..., save=False, max_summary_chars=1600)`）
  - `--feed <id>`、`--include-seen`、`--timeout <int>`
  - `--max-items <int>`（默认 `8`）、`--focus <csv>`
  - `--model <name>`、`--agent-cmd <tpl>`、`--agent-timeout <dur>`
  - `--prompt-only`（仅输出结构化精炼 Prompt，供当前会话或 `/schedule` Agent 直接推理）
  - `--dry-run`（执行精炼但**不落盘**也不更新 `seen.json`）
  - `--date <YYYY-MM-DD>`、`--export-viz <path>`、`--json`
- 落盘逻辑：非 `--prompt-only` 且非 `--dry-run` 时，调用 `save_curated_briefing(directory, curated_dict, date=..., extra_seen_items=raw_report.items)`，并在传入 `--export-viz` 时调用 `export_dashboard(store, args.export_viz, today=args.date)`。

### 3.2 `scripts/run_briefing.py`：新增 `--curate` 一键精炼流程
- 新增参数：`--curate`、`--max-items`（默认 8）、`--focus`、`--model`、`--agent-cmd`、`--agent-timeout`、`--fallback-raw`（精炼失败时降级落盘原始抓取结果）；
- 未传 `--curate` 时行为 100% 保持原样；
- 传 `--curate` 时流程：
  `检测/自启本地 RSSHub -> 富上下文抓取 (max_summary_chars=1600) -> AI 精炼与防幻觉校验 -> 落盘 curated 快照并把全量候选登记 seen.json -> 导出刷新 dashboard.html -> 可选 --open 打开浏览器`；
- 全部目标源抓取失败时返回退出码 `1`；精炼失败且未指定 `--fallback-raw` 时返回退出码 `1`。

### 3.3 `src/knowtree/viz.py`：极简渠道标签补充
- 仅在 `channelLabel` 函数中补充 `github -> "GitHub"` 映射；不改变任何既有 DOM ID、`class` 布局或 `_js_section` 边界。

---

## 4. `/schedule` 定时精炼用法范式

落地后，用户可在 `/schedule` 中任选其一作为每日/每周自动化指令：
- **方式 A（全自动脚本模式）**：
  `uv run --offline python scripts/run_briefing.py --curate --json`
- **方式 B（当前定时对话 Agent 直接充当精炼器，无需额外拉起 `agy` 子进程）**：
  1. 执行 `uv run --offline knowtree briefing curate --prompt-only --json` 获取最新原始候选与结构化 Prompt（本地 RSSHub 未启动时先运行 `python3 scripts/rsshub_start.py -d`）；
  2. 当前对话 Agent 直接按 Prompt 中的三区视角规则筛选并生成精炼 JSON；
  3. 通过 `uv run --offline knowtree briefing save --input - --export-viz /Users/hiopeno/Desktop/KnowTree/dashboard.html --json` 落盘并刷新看板，同时把简报摘要发送给用户（依然绝不自动修改知识树）。

---

## 5. 实施步骤与全离线验收清单

### 实施顺序
1. 扩展 `src/knowtree/curriculum_agent.py` 的通用参数化支持（保留所有既有签名兼容）；
2. 更新 `src/knowtree/briefings.py`（OpenHands + RSI 默认订阅、`focus_topics`、`max_summary_chars`、GitHub 限流诊断、`extra_seen_items`）；
3. 新增 `src/knowtree/briefing_curator.py`（Prompt 构造、防幻觉校验合并、`agy`/自定义命令调用与重试、空条目快速路径）；
4. 更新 `src/knowtree/cli.py`（`knowtree briefing curate`）、`scripts/configure_briefing.py`（GitHub 源与焦点配置）、`scripts/run_briefing.py`（`--curate` 与 `--fallback-raw`）与 `src/knowtree/viz.py`（`github -> "GitHub"`）；
5. 编写 `tests/test_briefing_curator.py`，更新 `tests/test_briefings.py`、`tests/test_scripts.py` 与 `tests/test_viz.py`（全部全离线 mock，严禁发真实网络请求或真实运行 `agy`）；
6. 执行完整验收命令（禁止跳过或放宽任何断言）。

### 验收命令
1. `uv run --offline pytest -q`
2. `uv run --offline pytest -v tests/test_viz.py -k jsc`
3. `uv run --offline knowtree briefing curate --help`
4. `uv run --offline knowtree export-viz --output /Users/hiopeno/Desktop/KnowTree/dashboard.html`
