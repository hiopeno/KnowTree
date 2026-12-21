# `scripts/` 目录重构计划（给 Codex 执行）

## 0. 目标、范围与硬约束

**目标**：彻底消除 `scripts/` 中的职责重叠、反向依赖与历史残留，把可复用核心逻辑下沉回 `src/knowtree/` 对应子包，使 `scripts/` 收敛为 **6 个职责清晰、仅含引导与参数转发的薄入口脚本**，同时删除已被本地看板取代的 `scripts/configure_briefing.py`。

**硬约束**：
1. **严守 `AGENTS.md`（Zero Parallel Paths）**：直接删除被替代脚本、参数、辅助函数与旧测试；禁止在 `scripts/` 中保留 re-export 兼容壳、废弃别名或并行路径。
2. **严守 `tests/test_architecture.py` 的 5 条单向依赖边界**：
   - `core` 禁止导入：`knowtree.briefing`、`knowtree.dashboard`、`knowtree.setup`、`knowtree.agent_runner`、`knowtree.cli`、`knowtree.mcp_server`。
   - `agent_runner` 禁止导入：`knowtree.briefing`、`knowtree.dashboard`、`knowtree.setup`、`knowtree.cli`、`knowtree.mcp_server`。
   - `briefing` 仅允许导入：`knowtree`、`knowtree.core`、`knowtree.agent_runner`、`knowtree.briefing`。
   - `setup` 仅允许导入：`knowtree`、`knowtree.core`、`knowtree.agent_runner`、`knowtree.dashboard.render`、`knowtree.setup`。
   - `dashboard` 仅允许导入：`knowtree`、`knowtree.core`、`knowtree.briefing`、`knowtree.dashboard`。
   - `src/knowtree/` 顶层集合保持不变（`__init__.py`、`cli.py`、`mcp_server.py`、`agent_runner.py`、`core`、`briefing`、`dashboard`、`setup`）。
   - 新增静态检查，禁止 `src/knowtree/` 的代码逻辑引用 `scripts/`。
3. **零新增第三方依赖**；禁止修改 `pyproject.toml`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/`、`data/`。
4. **不要执行 `git commit`**。

---

## 1. 重构后 `scripts/` 最终布局（6 个薄入口）

| 脚本路径 | 职责边界 | 核心逻辑所在模块 | 目标规模 |
| --- | --- | --- | --- |
| `scripts/init_skills.py` | 一体化初始化入口（保持现状） | `knowtree.setup.onboarding` | 39 行（不变） |
| `scripts/remove_skills.py` | 卸载 Skills / Sticky Rules / MCP | `knowtree.setup.integrations`（下沉） | ~30–35 行 |
| `scripts/clean_local_data.py` | 安全清理本地数据（支持 `interactions` / `briefings` / `all`） | `knowtree.core.maintenance`（下沉） | ~35–45 行 |
| `scripts/open_dashboard.py` | 启动、查询、停止或打开本地看板服务 | `knowtree.dashboard.server`（仅去 `SCRIPTS_DIR`） | ~75–80 行 |
| `scripts/run_briefing.py` | 拉取前沿简报（默认精炼；仅显式 `-o` 才导出静态 HTML） | `knowtree.briefing.curator` / `rsshub` | ~140–160 行 |
| `scripts/rsshub_start.py` | 启动、查询、停止本地 RSSHub | `knowtree.briefing.rsshub`（新建） | ~25–35 行 |
| ~~`scripts/configure_briefing.py`~~ | **直接删除**（已被看板 5 通道「管理订阅源」抽屉完全替代） | — | 已删除 |

---

## 2. 精确实施任务

### 任务 1：删除 `scripts/configure_briefing.py` 并迁移残留单测

1. 删除 `scripts/configure_briefing.py`。
2. 审计 `tests/test_scripts.py` 中的 5 个 `configure_briefing` 测试：
   - `test_configure_briefing_cli_and_interactive_flows`
   - `test_configure_github_routes_and_validation`
   - `test_github_token_detection_and_api_only_hints_in_cli_and_menu`
   - `test_configure_briefing_supports_x_list_urls_and_rejects_invalid_ids`
   - `test_configure_briefing_add_blog_telegram_and_github_discussions`
3. 先对比 `tests/test_briefing_sources.py`：
   - 将尚未被 `tests/test_briefing_sources.py` 覆盖的纯 `knowtree.briefing.sources` 断言（例如 `normalize_x_handle`、`normalize_github_repo` 边界、`extract_x_list_id`、`has_twitter_auth_token`、`has_github_access_token`、`build_feed_from_spec` 各通道边界）迁移到 `tests/test_briefing_sources.py`。
   - 从 `tests/test_scripts.py` 彻底删除上述 5 个已废弃脚本测试。

### 任务 2：新建 `src/knowtree/briefing/rsshub.py`，消除 `src/` → `scripts/` 反向调用

1. 新建 `src/knowtree/briefing/rsshub.py`（仅使用标准库 + `from knowtree import DEFAULT_RSSHUB_DIR`），从 `scripts/rsshub_start.py` 迁入以下符号：
   - 常量：`DEFAULT_PORT`、`MIN_NODE_MAJOR`、`PID_FILENAME`、`LOG_REL_PATH`
   - 私有辅助：`_parse_strict_port`、`_parse_node_major`、`_read_pid`、`_is_pid_running`
   - 公共函数：
     - `read_rsshub_port(rsshub_dir: Path, override_port: int | None = None) -> int`
     - `find_node26_bin(explicit_node_bin: str | None = None) -> Path`
     - `is_rsshub_healthy(port: int, *, host: str = "localhost", timeout: int = 2) -> bool`
     - `stop_rsshub(rsshub_dir: Path, *, output_fn: Callable[[str], None] = print) -> int`
     - `ensure_rsshub_running(rsshub_dir: Path = DEFAULT_RSSHUB_DIR, *, port: int | None = None, node_bin: str | None = None, daemon: bool = False, wait_seconds: int = 15, output_fn: Callable[[str], None] = print) -> int`
     - `build_rsshub_parser() -> argparse.ArgumentParser`
     - `run_rsshub_cli(argv: Sequence[str] | None = None, *, output_fn: Callable[[str], None] = print) -> int`
2. 修改 `src/knowtree/dashboard/server.py`：
   - 顶部导入：`from knowtree.briefing.rsshub import ensure_rsshub_running`。
   - 改写 `_ensure_rsshub(rsshub_dir: Path) -> None`：
     - 直接进程内调用 `ensure_rsshub_running(rsshub_dir, daemon=True, output_fn=lambda _line: None)`；
     - 若返回非 `0`，抛出 `RuntimeError("无法启动本地 RSSHub，请检查 RSSHub 安装与运行状态")`；
     - 彻底删除 `REPO_ROOT / "scripts" / "rsshub_start.py"` 与 `subprocess.run` 反向调用。
3. 瘦身 `scripts/rsshub_start.py`（约 25–35 行）：
   - 仅保留 `_bootstrap()`（Python `<3.11` 自动 `os.execv` 到 `.venv/bin/python`，并将 `SRC_DIR` 插入 `sys.path`）和 `main(argv=None, *, output_fn=print) -> int` 直接调用 `run_rsshub_cli(argv, output_fn=output_fn)`。
   - **禁止**在 `scripts/rsshub_start.py` 中 re-export `read_rsshub_port`、`find_node26_bin`、`is_rsshub_healthy`、`ensure_rsshub_running`、`stop_rsshub` 等旧符号。

### 任务 3：下沉 `scripts/clean_local_data.py` 至 `src/knowtree/core/maintenance.py` 并补齐两项缺口

1. 在 `src/knowtree/core/maintenance.py` 中新增：
   - 常量：
     - `KNOWN_DATA_FILES`（补齐 `".dashboard_server.json"` 与 `".dashboard_server.log"`）：
       `("config.json", "changelog.jsonl", "dashboard.html", ".init_state.json", ".knowtree.lock", ".dashboard_server.json", ".dashboard_server.log")`
     - `KNOWN_DATA_DIRS = ("trees", "specs", "chat_file_source", "briefings")`
     - `MODE_ALL = "all"`、`MODE_INTERACTIONS = "interactions"`、`MODE_BRIEFINGS = "briefings"`
   - 公共/内部函数：
     - `collect_targets(*, home_data_dir, workspace_root, keep_config=False, source_dirs=()) -> list[Path]`
     - `collect_briefing_cache_targets(*, home_data_dir, workspace_root) -> list[Path]`：收集各目标数据目录下 `briefings/` 内除 `feeds.json` 外的所有文件与子目录（例如 `YYYY-MM-DD.json`、`seen.json` 等），去重并按路径排序；遇到危险根目录抛出 `ValueError`。
     - `collect_interaction_scope(*, home_data_dir, workspace_root) -> tuple[list[Path], list[Path]]`
     - `remove_targets(targets: Sequence[Path]) -> list[Path]`
     - `build_clean_parser() -> argparse.ArgumentParser`（`--mode` 选项为 `(MODE_ALL, MODE_INTERACTIONS, MODE_BRIEFINGS)`）
     - `run_clean_local_data(argv=None, *, workspace_root=REPO_ROOT, stop_server_fn: Callable[[KnowTreeStore], bool] | None = None, input_fn=input, output_fn=print) -> int`
   - **依赖注入规避架构红线**：
     - `src/knowtree/core/maintenance.py` **绝不能导入** `knowtree.dashboard`；
     - 仅在 `MODE_ALL` 且 `not dry_run` 且已确认（或 `--yes`）之后、执行 `remove_targets(targets)` 之前，对各待清理的数据目录调用 `stop_server_fn(KnowTreeStore(data_dir))` 优雅停止后台看板服务；
     - 返回 `True` 时输出提示（如 `已停止后台看板服务：<data_dir>`）；捕获 `(OSError, ValueError)` 防止过期/损坏的 `.dashboard_server.json` 阻断清理；
     - `--dry-run` 或用户取消时 **不得** 调用 `stop_server_fn`。
   - **交互菜单与参数校验**：
     - 交互菜单升级为 3 选项：
       - `[1] 仅清理用户与 Agent 交互痕迹和记录（保留初始化知识图、大纲归档与用户配置）`
       - `[2] 仅清理前沿简报缓存（删除历史简报快照与去重索引 seen.json，保留订阅配置 feeds.json 与知识树）`
       - `[3] 清理全部本地数据（停止看板服务并彻底删除课程知识树、大纲归档、简报、日志、配置与看板）`
       - `[0] 取消`
     - 输入 `"1"` / `"interactions"` / `"reset"` → `MODE_INTERACTIONS`；`"2"` / `"briefings"` → `MODE_BRIEFINGS`；`"3"` / `"all"` → `MODE_ALL`；其余 → 取消并返回 `0`。
     - `--keep-config` 仅允许用于 `MODE_ALL`；与 `MODE_INTERACTIONS` 或 `MODE_BRIEFINGS` 同用时输出明确中文错误并返回 `1`。
     - 注意 `MODE_BRIEFINGS` 清理范围判断：即使 `collect_targets` 为空，只要交互菜单检测有可清理目标（`targets` 或 `briefing_targets`）即可正常进入菜单；显式传 `--mode briefings` 时若无缓存文件则输出未发现提示并返回 `0`。
2. 瘦身 `scripts/clean_local_data.py`（约 35–45 行）：
   - 保留 `_bootstrap()`。
   - 在 `main(argv=None, *, workspace_root=REPO_ROOT, stop_server_fn=stop_dashboard_server, input_fn=input, output_fn=print) -> int` 中从 `knowtree.dashboard.server` 导入 `stop_dashboard_server` 作为默认回调注入，并直接转发 `run_clean_local_data(...)`。
   - 不保留旧函数/常量的 re-export 壳。

### 任务 4：下沉 `scripts/remove_skills.py` 编排逻辑至 `src/knowtree/setup/integrations.py`

1. 在 `src/knowtree/setup/integrations.py` 中新增：
   - `build_remove_skills_parser() -> argparse.ArgumentParser`
   - `run_remove_skills(argv: Sequence[str] | None = None, *, skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR, home_dir: Path | None = None, input_fn: Callable[[str], str] = input, output_fn: Callable[[str], None] = print) -> int`
   - 完整保持原有行为、参数、退出码与中文输出文案（`--target`、`--dir`、`--skill`、`--force`、`--dry-run`、`-y/--yes`、`--keep-sticky-rules`、`--keep-mcp-config`）。
   - 注意同步更新文件顶部 docstring（若提及脚本调用方式可保持准确）。
2. 瘦身 `scripts/remove_skills.py`（约 30–35 行），风格对齐 `scripts/init_skills.py`：
   - 保留 `_bootstrap()` 与 `main(...)`（直接转发 `run_remove_skills(...)`）。

### 任务 5：清理 `scripts/run_briefing.py` 默认静态导出残留与 `scripts/open_dashboard.py` 路径冗余

1. 修改 `scripts/run_briefing.py`：
   - 移除 `SCRIPTS_DIR` 及其加入 `sys.path` 的逻辑（仅保留 `SRC_DIR`）。
   - 改从 `knowtree.briefing.rsshub` 导入 `ensure_rsshub_running`。
   - 删除 `DEFAULT_OUTPUT_PATH` 与 `--no-export` 参数；将 `-o` / `--output` 默认值改为 `None`（help 更新为“仅在指定时导出静态 dashboard.html”）。
   - 删除手动扫描 `argv_values` 的 `explicit_output` 逻辑：
     - `not args.dry_run` 时，若 `args.output is not None`，调用 `export_dashboard(store, Path(args.output).expanduser(), today=args.date)`；
     - 若 `args.open` 且 `args.output is not None`，使用 `open_fn(exported_path)` 打开导出的静态 HTML；
     - 若 `args.open` 且 `args.output is None`，调用 `ensure_server_fn(store, date=args.date, rsshub_dir=Path(args.rsshub_dir).expanduser())` 并用 `open_url_fn(f"http://127.0.0.1:{port}/")` 打开本地交互看板（沿用 `ValueError`/`OSError`/`RuntimeError` 报错返回 `1`）。
   - 更新无启用订阅源时的提示文案：改为指向 `python3 scripts/open_dashboard.py`（在「管理订阅源」中添加或启用），彻底删除对 `configure_briefing.py` 的引用。
2. 清理 `scripts/open_dashboard.py`：
   - 移除多余的 `SCRIPTS_DIR` 常量与循环（仅保留 `SRC_DIR` 加入 `sys.path`）。

---

## 3. 测试、架构守卫与文档同步

1. **`tests/test_architecture.py`**：
   - 新增 `test_package_never_references_scripts_directory()`：使用 AST 扫描 `src/knowtree/**/*.py` 的**非 docstring** 字符串常量与 `Path` 拼接节点，确保源码中没有任何位置引用 `scripts/` 路径片段（如 `scripts/rsshub_start.py`、`scripts/configure_briefing.py`）或拼接 `"scripts"` 目录（避免误伤模块/函数 docstring 中面向用户的 CLI 说明）。
2. **`tests/test_briefing_sources.py`**：
   - 承接任务 1 从 `tests/test_scripts.py` 迁出的独特 `knowtree.briefing.sources` 断言（先查重再补充，不重复写）。
3. **`tests/test_scripts.py`**：
   - 删除 5 个 `configure_briefing` 测试。
   - 更新 `test_start_rsshub_port_node_probe_status_daemon_and_stop`：改为直接导入并 `monkeypatch` `knowtree.briefing.rsshub`（同时保留对 `scripts/rsshub_start.py` `main(...)` 的 CLI 透传断言）。
   - 更新 `test_clean_local_data_interactions_mode_and_interactive_choice`：交互菜单中 `all` 选项从 `"2"` 更新为 `"3"`。
   - 新增 `clean_local_data` 测试用例覆盖：
     1. `--mode briefings`（含 `--dry-run`、交互菜单选 `"2"`、`--keep-config` 冲突返回 `1`、保留 `feeds.json` 与课程树、删除 `YYYY-MM-DD.json` 与 `seen.json`）；
     2. `all` 模式在执行删除前调用注入的 `stop_server_fn` 并清理 `.dashboard_server.json` 与 `.dashboard_server.log`；`--dry-run` 与用户取消时 **不得** 调用 `stop_server_fn`。
   - 更新 `test_run_briefing_*` 测试：
     - 移除所有已删除的 `--no-export` 传参；
     - 补充断言：默认运行（不传 `-o`）不生成 `dashboard.html`；显式传 `-o` 才导出静态 HTML；传入 `--no-export` 触发 `SystemExit`。
4. **`README.md`**（最小改动）：
   - 在 `clean_local_data.py` 使用示例处补一行 `python3 scripts/clean_local_data.py --mode briefings --dry-run`。

---

## 4. 验收命令与完成标准

全部改动完成后依次运行并贴出结果：

1. 全量离线测试（含回环 HTTP 用例，需允许本地回环访问）：
   ```bash
   uv run --offline pytest -q
   ```
   预期：全部通过，0 failed。
2. 前端 JS 语法检查：
   ```bash
   uv run --offline pytest -v tests/test_viz.py -k jsc
   ```
   预期：4 passed。
3. 旧脚本已删除检查：
   ```bash
   test ! -e scripts/configure_briefing.py
   ```
   预期：退出码 `0`。
4. 残留引用零匹配检查：
   ```bash
   grep -rn "scripts/rsshub_start\|configure_briefing\|--no-export\|SCRIPTS_DIR" src scripts tests --exclude-dir=__pycache__
   ```
   预期：0 匹配（无输出）。
5. 脚本数量与瘦身检查：
   ```bash
   wc -l scripts/*.py
   ```
   预期：共 6 个脚本文件，总行数显著下降，`remove_skills.py` / `clean_local_data.py` / `rsshub_start.py` / `init_skills.py` 均为 ~25–45 行薄壳。
6. `src/` 与 `scripts/` AST 零未使用导入检查（Python 一次性检查脚本，仅输出未使用导入，预期为空）。
7. `git status -s`：确认无多余临时文件，且未执行 `git commit`。
8. 遵守 `AGENTS.md` 第 4 条：在最终汇报中简短附一行「本次已删除的旧路径/死代码」。
