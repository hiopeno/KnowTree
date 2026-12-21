# KnowTree 代码清理与去冗余优化计划

> **目标定位**：基于全仓代码审查，一次性清理历史残留（孤立过期 HTML、6 处死导入、12 份已完结历史施工计划），统一仓库路径常量，收束 3 份重复的简报拉取/精炼/保存流水线，删除 `briefing/sources.py` 的新旧并行构造器，并让 `scripts/run_briefing.py --open` 与本地 HTTP 看板服务行为保持一致。

---

## 0. 硬性红线与范围约束

1. **严守 `AGENTS.md`（Zero Parallel Paths）**：
   - 替换即删除，**严禁**为被替代的旧函数、旧常量或旧测试保留兼容壳、废弃别名或 `__getattr__` 转发；
   - 最终汇报必须附一行**“本次已删除的旧路径/死代码”**。
2. **零新增第三方依赖 & 严守架构边界**：
   - 严禁修改 `pyproject.toml`；
   - 持续通过 `tests/test_architecture.py` 的全部 5 条单向依赖规则与顶层目录整洁度断言。
3. **保护无关文件与用户数据**：
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md` 内容、`RSSHub/`、`data/` 内任何用户数据；
   - 严禁自动执行 `git commit`。
4. **保持克制**：不强拆内聚度高的长函数（如 `build_dashboard_data()`、`_resolve_writable_leaf_slot()`、`validate_and_build_course_spec()`、`setup/onboarding.py`）；`scripts/configure_briefing.py` 保留作为轻量 CLI 入口，仅移除其中重复的旧辅助依赖。

---

## 1. 任务 1：清理孤立文件、死导入与归档历史计划文档

### 1.1 删除孤立过期文件
- 删除 `scripts/dashboard.html`（12 月 17 日误导出在 `scripts/` 目录下的 678 KB 旧快照）。

### 1.2 删除 6 处未使用导入
- `src/knowtree/core/attachments.py`：移除 `Sequence`
- `src/knowtree/core/queries.py`：移除 `EBBINGHAUS_COOLDOWN_DAYS`
- `src/knowtree/core/review.py`：移除 `LeafNode`
- `src/knowtree/core/storage.py`：移除 `collect_leaves`
- `src/knowtree/core/utils.py`：移除 `ModuleNode`
- `src/knowtree/setup/onboarding.py`：移除 `Mapping`

### 1.3 归档 12 份已完结的历史施工计划到 `docs/archive/`
保留根目录 `docs/` 仅存放长期有效的核心文档（`PROJECT_DEV_PLAN.md`、`KNOWTREE_CURRICULUM_SKILL_ZH.md`、`KNOWTREE_LEARNING_SKILL_ZH.md`、`AI 时代高保质期一手知识点挖掘指南.md`、`blog.md`、`ai_agent_discord.md` 及本次 `CODEBASE_CLEANUP_PLAN.md`），将以下 12 份已落地计划移动至 `docs/archive/`：
- `CHAT_SOURCE_ARCHIVE_PLAN.md`
- `COMPANION_WORKFLOW_OPTIMIZATION_PLAN.md`
- `DASHBOARD_BEAUTIFICATION_PLAN.md`
- `DEEP_SIMPLIFICATION_REFACTOR_PLAN.md`
- `FRONTIER_BRIEFING_PLAN.md`
- `HARNESS_SOURCES_AND_BRIEFING_UI_PLAN.md`
- `INTERACTIVE_FEED_MANAGER_PLAN.md`
- `LEAF_SCHEMA_AND_TIMELINE_PLAN.md`
- `OPENHANDS_AND_AI_BRIEFING_PLAN.md`
- `OTHER_KNOWLEDGE_AND_SIDECHAT_PLAN.md`
- `PACKAGE_MODULARIZATION_PLAN.md`
- `SEMANTIC_ROUTING_RETRIEVAL_PLAN.md`

---

## 2. 任务 2：统一仓库级路径常量（单一真相源）

1. 在 `src/knowtree/__init__.py` 新增：
   ```python
   DEFAULT_RSSHUB_DIR: Path = REPO_ROOT / "RSSHub"
   __all__ = ["__version__", "REPO_ROOT", "DEFAULT_RSSHUB_DIR"]
   ```
2. 将以下位置重复定义的 `DEFAULT_RSSHUB_DIR` / `REPO_ROOT / "RSSHub"` 统一改为 `from knowtree import DEFAULT_RSSHUB_DIR`：
   - `src/knowtree/briefing/discovery.py`
   - `src/knowtree/dashboard/server.py`
   - `scripts/configure_briefing.py`
   - `scripts/open_dashboard.py`
   - *(保持 `scripts/rsshub_start.py` 独立零 `knowtree` 依赖不变。)*
3. 将 `src/knowtree/agent_runner.py` 与 `src/knowtree/setup/integrations.py` 中重复定义的 `DEFAULT_REPO_ROOT` 删除，内部统一直接使用 `from knowtree import REPO_ROOT`（同步更新所有引用处，不留别名）。

---

## 3. 任务 3：收束 3 份重复的简报「拉取 → 全失败拦截 → 精炼 → 保存」流水线

在 `src/knowtree/briefing/curator.py` 新增统一编排入口（单一真相源）：

```python
@dataclass
class BriefingRunResult:
    report: BriefingReport
    raw_report: BriefingReport
    curation_error: str = ""
    all_failed: bool = False
    retained_existing: bool = False
```

实现 `run_briefing_pipeline(...)`：
- **参数**：
  - `store: KnowTreeStore`
  - `raw_report: BriefingReport | None = None`
  - `feed_id: str | None = None`
  - `date: str | None = None`
  - `timeout: int = DEFAULT_FETCH_TIMEOUT`
  - `include_seen: bool = False`
  - `since_hours: int | None = None`（`0` 归一化为 `None`）
  - `raw: bool = False`
  - `fallback_raw: bool = False`
  - `dry_run: bool = False`
  - `max_items: int = 8`
  - `model: str | None = None`
  - `agent_cmd: str | None = None`
  - `agent_timeout: str = agent.DEFAULT_PRINT_TIMEOUT`
  - `fetch_fn: Callable[..., Any] | None = None`
  - `curate_fn: Callable[..., BriefingReport] | None = None`
  - `output_fn: Callable[[str], None] | None = None`
- **精确执行语义**：
  1. **拉取**：若 `raw_report is None`，调用 `fetch_briefings(store.briefings_dir, feed_id=feed_id, save=not dry_run and raw, include_seen=include_seen, timeout=timeout, date=date, fetch_fn=fetch_fn, max_summary_chars=280 if raw else 1600, since_hours=None if since_hours == 0 else since_hours)`；
  2. **全失败拦截**：`all_failed = bool(raw_report.sources_status) and all(not s.ok for s in raw_report.sources_status)`；若 `not raw` 且 `all_failed`，直接抛出带 `raw_report` 上下文的异常（或返回 `BriefingRunResult` 让 CLI 决定退出码——推荐定义轻量 `BriefingFetchAllFailedError(ValueError)` 持有 `.report = raw_report` 属性，既能直接被 `except ValueError` 捕获，又让 `run_briefing.py --json` 能完整输出 `sources_status`）；
  3. **`raw=True` 分支**：若 `raw_report` 由调用方传入（非 `fetch_briefings` 现场落盘）且 `not dry_run`，调用 `save_raw_briefing(store.briefings_dir, raw_report)`；返回 `BriefingRunResult(report=saved_or_raw, raw_report=raw_report, all_failed=all_failed)`；
  4. **精炼分支（`raw=False`）**：调用 `(curate_fn or curate_briefing)(store, raw_report, max_items=max_items, model=model, agent_cmd=agent_cmd, agent_timeout=agent_timeout, output_fn=output_fn)`；
     - 若抛出 `(ValueError, TypeError, OSError, TimeoutError)` 且 `fallback_raw=True`：记录 `curation_error`，回退 `raw_report`，`not dry_run` 时调 `save_raw_briefing`；否则向上抛出；
     - 若精炼成功且 `not dry_run`：调用 `save_curated_briefing(store.briefings_dir, curated.to_dict(), date=date, extra_seen_items=raw_report.items, merge_existing=from_live_fetch and not include_seen)`，并计算 `retained_existing = not raw_report.items and bool(saved.items)`。
- **迁移 3 个调用方，删除各自手写的重复编排代码**：
  1. `src/knowtree/cli.py`（`_curate_briefing_command`）
  2. `scripts/run_briefing.py`（`main`）
  3. `src/knowtree/dashboard/server.py`（`DashboardService.refresh`）
- 同步调整 `tests/test_dashboard_server.py` / `tests/test_scripts.py` / `tests/test_briefing_curator.py` 中必要的 `monkeypatch` 目标，确保既有全部测试契约完整通过。

---

## 4. 任务 4：消除 `briefing/sources.py` 的新旧并行构造器与重复切词工具

1. 增强 `src/knowtree/core/utils.py` 的 `split_csv_tokens(raw)`：
   - 统一兼容 `,`、`，`、`;`、`；` 四种分隔符；
   - 折叠每项内部多余空白（`" ".join(part.strip().split())`）并保序去重。
2. **彻底删除** `src/knowtree/briefing/sources.py` 中的：
   - `split_terms`（全部改用 `from knowtree.core.utils import split_csv_tokens`）
   - `build_arxiv_url`
   - `build_arxiv_feed`
   - `build_x_feed`
3. 确保 `build_feed_from_spec` 完整覆盖等价能力：
   - `channel == "arxiv"`：支持可选 `spec["id"]` 覆盖更新、`keywords` / `must_match` / `categories` 传字符串或列表、去引号清洗与空名校验；默认 `tags` 保持合理去重。
   - `channel == "x"`：统一处理 `@handle`、主页 URL 与 `list:<id>`。
4. 同步更新 `scripts/configure_briefing.py`、`tests/test_briefing_sources.py`、`tests/test_scripts.py` 直接调用 `build_feed_from_spec` 与 `split_csv_tokens`。

---

## 5. 任务 5：抽取看板服务生命周期函数并统一 `run_briefing.py --open`

1. 将 `scripts/open_dashboard.py` 中可复用的后台服务管理逻辑抽取到 `src/knowtree/dashboard/server.py`：
   - `read_server_state(store: KnowTreeStore) -> dict[str, Any] | None`
   - `check_server_health(port: int, *, timeout: float = 0.5) -> dict[str, Any] | None`
   - `ensure_dashboard_server(store: KnowTreeStore, *, port: int = DEFAULT_PORT, date: str | None = None, rsshub_dir: Path = DEFAULT_RSSHUB_DIR, ...) -> int`（返回就绪端口号，复用健康且 `data_dir` 匹配的既有实例，否则后台拉起并等待 `/healthz` 就绪）
   - `stop_dashboard_server(store: KnowTreeStore, ...) -> bool`
2. `scripts/open_dashboard.py` 精简为薄 CLI 入口，直接调用上述函数，删除脚本内重复实现。
3. 更新 `scripts/run_briefing.py`：
   - 当用户传入 `--open` 且**未显式指定 `-o/--output`**且 `store.is_initialized()` 时：
     - 调用 `ensure_dashboard_server(store, date=args.date, rsshub_dir=rsshub_dir)` 获取 `port`，并通过 `open_url_in_browser(f"http://127.0.0.1:{port}/")` 打开本地交互看板（不再打开隐藏管理按钮的 `file://dashboard.html`）；
     - 保持 `export_dashboard` 在未传 `--no-export` 时按需刷新静态 `dashboard.html`（或显式 `-o <path>` 时导出并打开指定文件）。
   - 同步更新 `tests/test_scripts.py` 中的相关测试（覆盖“默认 `--open` 启动/复用本地 HTTP 服务打开 `http://127.0.0.1:<port>/`”与“显式 `-o <path> --open` 打开静态文件”两种行为）。

---

## 6. 验收清单

- [ ] `uv run --offline pytest -q` → 全部通过（0 失败，含 `test_dashboard_server.py` 与 `test_architecture.py`）
- [ ] `uv run --offline pytest -v tests/test_viz.py -k jsc` → **4 passed**
- [ ] `test ! -e scripts/dashboard.html` → 通过
- [ ] `grep -rnE "\b(split_terms|build_arxiv_url|build_arxiv_feed|build_x_feed|DEFAULT_REPO_ROOT)\b" src scripts tests --exclude-dir=__pycache__ || true` → **0 匹配**
- [ ] Python AST 检查确认 `src/knowtree/` 与 `scripts/` **零未使用导入**
- [ ] `ls docs/` 仅保留长期有效文档与 `archive/`，`docs/archive/` 含 12 份历史施工计划
- [ ] `pyproject.toml`、`RSSHub/`、`data/`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md` 未被改动；未执行 `git commit`
