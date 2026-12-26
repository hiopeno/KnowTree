# KnowTree 优化计划：Codex 精炼加固、`seen.json` 滚动清理与健康感知、前端 JS 模块化与测试日期锚定

> **目标**：一次性解决当前仓库中最影响稳定性与可维护性的三类问题：
> 1. Codex 精炼/发现调用方式脆弱（大 Prompt 走 `argv`、污染仓库上下文、缺 Strict Schema 与失败现场留痕）；
> 2. `seen.json` 无界膨胀 & 连续失败源拖慢整轮抓取且缺乏界面提示；
> 3. `dashboard.js` 单文件过胖（1,366 行）& 个别测试隐式依赖系统日期。
>
> **强约束**：严格遵守仓库根目录 `AGENTS.md`（**替换即删除、零并行兼容壳、不为旧测试留过渡代码、顺手清干净死代码、交卷附一行清理说明**）。不要自动执行 `git commit`。

---

## 受保护范围（禁止改动）

- `pyproject.toml`（无必要不改）
- `我的信息.md`
- `docs/KNOWTREE_LEARNING_SKILL_ZH.md`、`docs/KNOWTREE_CURRICULUM_SKILL_ZH.md`
- `RSSHub/` 及其 `.env`
- 本机用户数据：`data/briefings/feeds.json`、`data/trees/*.json`、`data/briefings/seen.json`、`data/briefings/2026-*.json`

---

## 工作项 A：加固 Codex 精炼与发现调用

### 涉及文件
- `src/knowtree/agent_runner.py`
- `src/knowtree/briefing/curator.py`
- `src/knowtree/briefing/discovery.py`
- `src/knowtree/core/maintenance.py`（核查 `briefings` 清理模式是否会一并移除 `.debug/` 目录）
- `tests/test_briefing_curator.py`
- `tests/test_briefing_discovery.py`

### 已核实的本机 `codex exec` CLI 能力
本机 `/Users/hiopeno/.vscode/extensions/openai.chatgpt-*/bin/macos-aarch64/codex exec --help` 已确认原生支持：
- `-`（位置参数）：从 `stdin` 读取 Prompt，消除 macOS `ARG_MAX` 风险
- `--no-read-memories`：跳过读取保存的 memories
- `--no-subagents`：禁用子智能体工具
- `--web-search <disabled|cached|indexed|live>`：替代顶层旧 `--search` 参数
- `--output-schema <FILE>`：强制最终响应符合 JSON Schema
- `-C <DIR>` / `--ephemeral` / `--skip-git-repo-check` / `-s read-only` / `-o <FILE>`

### 具体改造要求

#### A1. `src/knowtree/agent_runner.py`
1. **Prompt 改走 `stdin`（防管道死锁）**：
   - 在 `_run_subprocess_streaming` 增加可选参数 `stdin_text: str | None = None`。
   - 当 `stdin_text is not None` 时，以 `stdin=subprocess.PIPE` 启动 `subprocess.Popen`。
   - 使用守护线程 `threading.Thread(..., daemon=True)` 将 `stdin_text.encode("utf-8")` 写入 `proc.stdin` 并关闭 `proc.stdin`（捕获 `BrokenPipeError` / `OSError`）。
   - 主线程继续用 `selectors.DefaultSelector` 非阻塞读取 `proc.stdout`；子进程结束后在 `finally` 中安全 `join` 写线程（带短超时），避免大 Prompt 堵塞管道缓冲区。
2. **空临时目录隔离 + 精简能力 + Native Web Search + Output Schema**：
   - 在 `run_agent_prompt(...)` 新增两个关键字参数：
     - `isolate_cwd: bool = False`
     - `output_schema: Mapping[str, Any] | None = None`
   - 当 `agent_cmd is None and backend == "codex"` 时：
     - 不再把 `prompt` 放进命令行位置参数，改为传 `"-"` 并传入 `stdin_text=prompt`。
     - 若 `isolate_cwd` 为 `True`，在 `TemporaryDirectory(prefix="knowtree-codex-")` 下新建空子目录 `work_dir = Path(temp_dir) / "work"`（`work_dir.mkdir()`），将其同时传给 `codex exec -C <work_dir>` 和 `_run_subprocess_streaming(..., cwd=work_dir)`，避免自动加载 KnowTree 仓库的 `AGENTS.md` 与源码上下文。
     - 统一使用 `codex exec` 原生参数：
       - `["--web-search", "live" if enable_search else "disabled"]`（**删除旧的顶层 `--search` 分支，零并行路径**）
       - `"--no-read-memories"`
       - `"--no-subagents"`
     - 若 `output_schema is not None`，将 `json.dumps(output_schema, ensure_ascii=False)` 写入 `Path(temp_dir) / "output_schema.json"`，并追加 `["--output-schema", str(schema_file)]`。
     - 保留 `--model`、`-c model_reasoning_effort=...`、`-c approval_policy="never"`、`-s read-only`、`--ephemeral`、`--skip-git-repo-check`、`-o <output_file>`。

#### A2. `src/knowtree/briefing/curator.py`
1. **Strict JSON Schema**：
   - 定义 `BRIEFING_CURATION_OUTPUT_SCHEMA`（满足 OpenAI/Codex strict JSON Schema 要求：所有 `type: "object"` 设置 `additionalProperties: false` 且所有属性列入 `required`）：
     - 顶层 `properties`:
       - `overview`: `{"type": "string"}`
       - `items`: `{"type": "array", "items": {...}}`
     - 每条 `item` 的 `properties`（全量列入 `required`）：
       - `id`: `{"type": "string"}`
       - `title`: `{"type": "string"}`
       - `summary`: `{"type": "string"}`
       - `takeaway`: `{"type": "string"}`
       - `tags`: `{"type": "array", "items": {"type": "string"}}`
       - `related_modules`: `{"type": "array", "items": {"type": "string"}}`
   - 在 `curate_briefing` 调用 `run(...)` 时传入 `isolate_cwd=True` 与 `output_schema=BRIEFING_CURATION_OUTPUT_SCHEMA`。
2. **覆盖式调试快照（严守直接调用不落盘契约）**：
   - 为 `curate_briefing` 增加可选参数 `debug_dir: Path | None = None`。
   - **默认 `None`**：直接调用 `curate_briefing(...)` 必须继续保持绝不写盘、不创建 `store.briefings_dir`（`tests/test_briefing_curator.py` 有硬断言）。
   - 由 `run_briefing_pipeline` 在 `not dry_run` 时传入 `debug_dir=store.briefings_dir / ".debug"`（`data/briefings/.debug/` 已被 `.gitignore` 中 `data/briefings/*` 自动忽略）。
   - 仅维护两个覆盖式文件（不按日期累积）：
     - `last_raw.json`：本轮送入精炼的 `raw_report.to_dict()`
     - `last_curation.json`：最近一次精炼尝试记录（含 `at`、`model`、`attempt`、`ok`、`error`、`selected_count`、`raw_output`（UTF-8 字符/字节截断 ≤ 200KB）），无论成功或失败均使用 `atomic_write_json` 覆盖写入。
   - **注意**：调试快照写入失败不应掩盖主流程精炼结果或原始异常（或仅在 `debug_dir` 非空且写入成功时落盘，异常可安全吞掉并记入 `progress` 提示）。
3. **核查清理脚本**：
   - 检查 `src/knowtree/core/maintenance.py` 中 `briefings` 清理模式是否会移除 `data/briefings/` 下除 `feeds.json` 之外的所有文件和目录（包括 `.debug/`）。如仅 `unlink` 文件未删子目录，一并修复为对子目录执行 `shutil.rmtree`。

#### A3. `src/knowtree/briefing/discovery.py`
- 调用 `run(...)` 时传入 `isolate_cwd=True`（保持 `enable_search=True`，即走 `--web-search live`）。

---

## 工作项 B：`seen.json` 滚动窗口清理 & 连续失败源健康感知

### 涉及文件
- `src/knowtree/briefing/feeds.py`
- `src/knowtree/dashboard/server.py`
- `src/knowtree/dashboard/assets/js/40_briefing.js`（见工作项 C 拆分后文件）
- `src/knowtree/dashboard/assets/js/50_feed_manager.js`（见工作项 C 拆分后文件）
- `src/knowtree/dashboard/assets/dashboard.css`
- `tests/test_briefings.py`
- `tests/test_dashboard_server.py`
- `tests/test_viz.py`

### 具体改造要求

#### B1. `seen.json` 滚动窗口清理（`src/knowtree/briefing/feeds.py`）
- 新增常量 `SEEN_RETENTION_DAYS = 90`。
- 新增纯函数：
  ```python
  def prune_seen(
      seen: dict[str, Any],
      *,
      anchor_date: str | date,
      retention_days: int = SEEN_RETENTION_DAYS,
  ) -> int:
  ```
  - 校验 `retention_days` 为正整数（`_integer(retention_days, "retention_days", minimum=1)`）。
  - 计算 `cutoff = anchor - timedelta(days=retention_days)`。
  - 遍历 `seen["items"]`，解析合法 ISO `first_seen_date`（`date.fromisoformat`）；若严格 `< cutoff` 则移除（无法解析日期的旧脏数据保留，避免误删），原地更新 `seen["items"]` 并返回删除条数。
- 在 `save_raw_briefing` 与 `save_curated_briefing` 调用 `save_seen(briefings_dir, seen)` **之前**自动调用 `prune_seen(seen, anchor_date=report.date)`。

#### B2. 连续失败源健康统计（纯派生，零新增持久化文件）
- 在 `src/knowtree/briefing/feeds.py` 新增：
  ```python
  def compute_feed_health(reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
  ```
  - 输入为按日期倒序排列的简报 dict 列表（直接对接 `load_recent_briefings(..., limit=14)`）。
  - 对每个出现在 `sources_status` 中的 `feed_id` 统计：
    - `consecutive_failures: int`（从最近一期起连续 `ok is False` 的次数，一旦遇到 `ok is True` 即停止累加）
    - `last_error: str`（最近一次失败的错误信息，无失败为空串）
    - `last_error_date: str`（最近一次失败日期，无失败为空串）
    - `last_ok_date: str`（最近一次成功日期，无成功为空串）
  - 所有数值必须为整数（禁止浮点）。
- 在 `src/knowtree/dashboard/server.py` 的 `feeds_payload()` 返回体中新增 `"health": compute_feed_health(load_recent_briefings(self.store.briefings_dir, limit=14))`。
- 在 `src/knowtree/dashboard/data.py`（若简报主页面健康栏需要跨期连续失败信息，可直接基于 `briefings = load_recent_briefings(store.briefings_dir, limit=30)` 在前端 `40_briefing.js` 或后端 `data.py` 派生；优先直接在前端基于 `DATA.briefings` 复用同一语义统计，避免双套口径并兼容纯静态导出）。
- 前端展示：
  1. **订阅管理抽屉（`50_feed_manager.js`）**：
     - 对 `feed.enabled && (health.consecutive_failures >= 3)` 的源显示温和警告徽章：`连续失败 N 次`（`title` 属性展示 `health.last_error`）。
     - 该行提供便捷「暂停」按钮（复用既有 `PATCH /api/feeds/<id>` 发送 `{"enabled": false}`，暂停后刷新列表）。
     - 渠道 Tab 名称旁：若该渠道存在至少 1 路 `enabled && consecutive_failures >= 3` 的源，渲染轻量警告圆点（带 `title` 提示）。
  2. **简报主页面健康栏（`40_briefing.js`）**：
     - 若当期异常源中存在连续失败 `>= 3` 次的订阅源，追加一句温和提示：`（含 N 路连续异常源，可在「管理订阅源」中暂停）`。

---

## 工作项 C：前端 `dashboard.js` 按职责模块化拆分 & 清除测试隐式系统日期依赖

### 涉及文件
- **删除**：`src/knowtree/dashboard/assets/dashboard.js`
- **新增**：`src/knowtree/dashboard/assets/js/` 下 7 个模块文件
- `src/knowtree/dashboard/render.py`
- `tests/test_viz.py`
- `tests/test_mcp.py`
- `tests/test_cli.py`（排查并锚定隐式系统日期依赖）

### 具体改造要求

#### C1. 前端 `dashboard.js` 零构建工具模块化拆分（替换即删除）
1. **删除旧单文件 `src/knowtree/dashboard/assets/dashboard.js`**。
2. 按职责拆分为 `src/knowtree/dashboard/assets/js/` 下 7 个文件（注意：文件内部**不要**各自包裹 IIFE，由 `render.py` 统一包裹进同一个 `(function () {\n  "use strict";\n...\n})();` 作用域，避免破坏函数互调与保持零构建工具）：
   - `00_core.js`：全局常量/数据初始化（`DATA`、`SERVER`、`TIER_META`、`TIER_COLOR`、`leafIndex`、`indexLeavesFromNodes`）与基础工具函数（`esc`、`safeSourceHref`、`formatDateTimeMinute`、`formatTimeMinute`、`highlightText`、`tierPill`、`scoreBar`）。
   - `10_overview_tree.js`：View 1 总览与 KPI（`renderOverview`）+ View 2 知识树检索/筛选/渲染（`treeState`、`leafMatches`、`filterKnowledgeNodes`、`renderKnowledgeNodesHtml`、`renderTree`、`renderTierChips`）。
   - `20_leaf_drawer.js`：知识节点详情抽屉（`renderCollapsibleNotes`、`openLeafDrawer`、`closeLeafDrawer`）。
   - `30_timeline_review.js`：View 3 趋势图与时间轴（`renderTrendChart`、`renderTimeline`）+ View 4 待复习队列（`renderReviewQueue`）。
   - `40_briefing.js`：View 5 前沿简报（渠道/分类/视角解析、`renderBriefingHealth`、`renderBriefingCard`、`renderBriefings`、跨期连续失败辅助统计）。
   - `50_feed_manager.js`：本地服务请求封装（`serverRequest`）、订阅源管理抽屉（含连续失败徽章、渠道警告点与一键暂停）、精确表单/探测预览、Codex 发现与刷新任务轮询进度条。
   - `90_bootstrap.js`：统一事件绑定与初始化渲染启动。
3. 更新 `src/knowtree/dashboard/render.py`：
   - 定义：
     ```python
     DASHBOARD_JS_MODULES = (
         "00_core.js",
         "10_overview_tree.js",
         "20_leaf_drawer.js",
         "30_timeline_review.js",
         "40_briefing.js",
         "50_feed_manager.js",
         "90_bootstrap.js",
     )
     ```
   - 新增 `load_dashboard_js_module(name: str) -> str`（校验 `name in DASHBOARD_JS_MODULES`）与 `assemble_dashboard_js() -> str`（拼接 7 个模块并统一包裹 `(function () {\n  "use strict";\n...\n})();`）。
   - `load_dashboard_assets()` 保持返回 `(html, css, assembled_js)`，确保 `render_dashboard_html`、静态单页导出与本地 HTTP 服务 100% 行为一致。
4. 核查 `.gitignore` 与 `pyproject.toml`：确保 `src/knowtree/dashboard/assets/js/*.js` 可被 Git 追踪且随 hatchling wheel 打包（`packages = ["src/knowtree"]` 默认包含子目录文件）。
5. 同步更新 `tests/test_viz.py`：
   - **删除脆弱的 `_js_section(...)` 源码字符串切片辅助函数**（如有单测局部仍需隔离函数，改为直接按模块名读取 `load_dashboard_js_module(...)` 组装 `jsc` 脚本）。
   - 新增结构断言：
     - 确认旧文件 `src/knowtree/dashboard/assets/dashboard.js` 不存在；
     - 确认 `src/knowtree/dashboard/assets/js/` 下恰好只有 `DASHBOARD_JS_MODULES` 列出的 7 个文件；
     - 确认所有模块拼接后的完整 `DASHBOARD_JS` 可被 `jsc` 无语法错误加载。
   - 保留并确保既有全部 `jsc` 交互断言（学习抽屉折叠/解耦、搜索、时间轴、前沿简报筛选、订阅管理抽屉）继续通过，并补充连续失败源徽章与「暂停」按钮的 `jsc` 断言。

#### C2. 清除测试中的隐式系统日期依赖
1. 修复 `tests/test_mcp.py::test_mcp_history_limit_and_search_review_tools`：
   - `call_tool(store, "knowtree_history", {"days": 10, "limit": 1, "date": "2026-12-13"})`
   - `call_tool(store, "knowtree_review", {"date": "2026-12-14"})`
2. 全面审计 `tests/` 目录（重点排查 `tests/test_cli.py`、`tests/test_mcp.py`、`tests/test_viz.py`、`tests/test_briefings.py`），凡是使用硬编码历史日期（如 `2026-12-xx`）写数据却调用默认系统日期的 `review` / `history` / `summary` / `briefing` 断言，全部补齐显式 `date` / `today` 参数，确保在任意未来日期运行 `pytest` 均 100% 稳定通过。

---

## 验收标准与验证步骤

执行完毕后请逐项验证并汇报真实输出：

1. **旧路径已删除检查**：
   - `test ! -e src/knowtree/dashboard/assets/dashboard.js`
   - `grep -rn '"\-\-search"' src/ tests/` 无旧 Codex 顶层 `--search` 残留
   - `grep -rn "_js_section" tests/` 无残留（若已全部改为 `load_dashboard_js_module`）
2. **全量测试全绿**：
   - `.venv/bin/pytest`（沙盒内若 `tests/test_dashboard_server.py` 因 loopback 权限失败，单独提权补跑确认 9/9 通过）
   - 明确确认 `tests/test_mcp.py::test_mcp_history_limit_and_search_review_tools` 与 `tests/test_viz.py` 全部 `jsc` 测试通过
3. **清理模式检查**：
   - `.venv/bin/python -c '...` 验证 `maintenance.py` 的 `briefings` 清理模式能正确删除 `tmp_path/data/briefings/.debug/`（保留 `feeds.json`），**不要真实清理用户本机 `data/briefings/`**。
4. **交卷附清理说明**（`AGENTS.md` 第 4 条）：
   - 简要列出“本次已删除的旧路径/死代码”，并保持 `git status` 干净清晰（未提交状态，等待用户确认）。
