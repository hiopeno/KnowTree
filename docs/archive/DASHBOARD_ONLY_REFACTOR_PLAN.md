# 极简纯看板整合重构计划（给 Codex 执行）

## 0. 目标、范围与硬约束

**目标**：落地「极简纯看板」架构——彻底删除 `scripts/rsshub_start.py` 和 `scripts/run_briefing.py`，让 `scripts/open_dashboard.py` 成为日常唯一服务入口；RSSHub 由看板服务按需懒唤醒、并随看板停止自动退出（零孤儿进程、零误杀外部手动 RSSHub）；同时清理由此产生的连锁死代码。

**硬约束**：
1. **严守 `AGENTS.md`（Zero Parallel Paths & 顺手清干净连锁残留）**：直接删除废弃脚本、旧参数、兼容壳和孤立 CLI 入口，不保留向后兼容转发层。
2. **严守 `tests/test_architecture.py` 的全部单向依赖规则**与「禁止 `src/knowtree/` 引用 `scripts/`」规则。
3. **零新增第三方依赖**；禁止修改 `pyproject.toml`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/`、`data/`。
4. **测试安全红线**：任何测试不得误杀开发者本机真实 `RSSHub/` 进程（必须通过 `.dashboard_server.json` 记录 `rsshub_dir` + 测试传入 `tmp_path` 或注入 `stop_rsshub_fn` 彻底隔离）。
5. **不要执行 `git commit`**。

---

## 1. 最终 `scripts/` 极简布局（4 个统一薄入口）

| 脚本路径 | 职责边界 | 核心逻辑所在模块 | 目标规模 |
| --- | --- | --- | --- |
| `scripts/init_skills.py` | 一体化初始化入口 | `knowtree.setup.onboarding` | 39 行（不变） |
| `scripts/remove_skills.py` | 卸载 Skills / Sticky Rules / MCP | `knowtree.setup.integrations` | 32 行（不变） |
| `scripts/clean_local_data.py` | 安全清理本地数据（`interactions` / `briefings` / `all`） | `knowtree.core.maintenance` | 35 行（不变） |
| `scripts/open_dashboard.py` | **日常唯一入口**：启动 / 查状态 / 停止本地看板（联动托管 RSSHub） | `knowtree.dashboard.server` | ~30–35 行 |
| ~~`scripts/rsshub_start.py`~~ | **删除**（RSSHub 随看板按需启停） | — | 已删除 |
| ~~`scripts/run_briefing.py`~~ | **删除**（简报整理仅在看板中执行；底层 `knowtree briefing` CLI 保留） | — | 已删除 |

---

## 2. 精确实施任务

### 任务 1：删除 `scripts/rsshub_start.py` 与 `scripts/run_briefing.py`

1. 直接删除 `scripts/rsshub_start.py`。
2. 直接删除 `scripts/run_briefing.py`。

### 任务 2：精简 `src/knowtree/briefing/rsshub.py`

1. 删除仅服务于 `rsshub_start.py` 的死代码：
   - `build_parser()`
   - `run_rsshub_cli()`
   - 随之不再使用的 `argparse` 与 `Sequence` 导入
   - `ensure_rsshub_running()` 中不再使用的 `daemon` 参数与前台 `not daemon` 分支（始终以后台托管模式启动并写入 `.rsshub.pid`）。
2. 改进 `stop_rsshub(rsshub_dir: Path, *, output_fn: Callable[[str], None] | None = None) -> bool`：
   - **仅**停止由 `<rsshub_dir>/.rsshub.pid` 记录的托管进程；无 PID 文件时静默返回 `False`（绝不按端口/进程名误杀外部手动启动的 RSSHub）；
   - PID 已退出时清理过期 `.rsshub.pid` 并返回 `False`；
   - 成功向存活 PID 发送 `SIGTERM` 并清理 `.rsshub.pid` 后返回 `True`；
   - 若传入 `output_fn`，按需输出中文提示。
3. 新增 `get_rsshub_status(rsshub_dir: Path, override_port: int | None = None) -> dict[str, Any]`：
   - 返回 `{"running": bool, "port": int, "pid": int | None, "managed": bool}`；
   - `managed` 为 `True` 当且仅当存在 `.rsshub.pid` 且对应 PID 当前存活；`running` 表示本地 `/healthz` 健康检查结果。

### 任务 3：在 `src/knowtree/dashboard/server.py` 绑定 RSSHub 全生命周期并下沉 `open_dashboard.py` CLI

1. 导入：
   - `from knowtree.briefing.rsshub import ensure_rsshub_running, get_rsshub_status, stop_rsshub`
   - 从 `knowtree.dashboard.render` 补导入 `open_url_in_browser`。
   *(均完全符合 `tests/test_architecture.py` 中 `dashboard` 的允许依赖。)*
2. **记录 `rsshub_dir` 到状态文件**：
   - `DashboardService.write_state()` 写入：
     `{"pid": os.getpid(), "port": self.port, "data_dir": str(self.data_dir.resolve()), "rsshub_dir": str(self.rsshub_dir.resolve())}`
   - 继续严禁将 `session_token` 写入磁盘。
3. **保持按需懒唤醒**：
   - `_ensure_rsshub(rsshub_dir: Path) -> None` 调用 `ensure_rsshub_running(rsshub_dir, output_fn=lambda _line: None)`，非 `0` 抛出 `RuntimeError("无法启动本地 RSSHub，请检查 RSSHub 安装与运行状态")`。
   - 启动看板时不主动拉起 RSSHub；仅在「立即拉取并精炼」、订阅源探测/添加、模糊搜索命中 RSSHub 路由时懒唤醒。
4. **绑定退出生命周期（双保险 + 防误杀）**：
   - `serve(...)` 新增可选参数 `stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub`：
     - 在主线程中同时注册 `SIGTERM` 与 `SIGINT` 触发优雅关闭（结束时恢复原信号处理器）；
     - 在 `finally:` 中先尽力调用 `stop_rsshub_fn(service.rsshub_dir)`（捕获 `(OSError, ValueError)` 防止清理异常阻断关服），再执行 `server.server_close()` 和 `service.state_path.unlink(missing_ok=True)`。
   - 拆分内部 helper：
     ```python
     def _stop_dashboard_and_rsshub(
         store: KnowTreeStore,
         *,
         rsshub_dir: Path | None = None,
         health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
         kill_fn: Callable[[int, int], None] | None = None,
         sleep_fn: Callable[[float], None] = time.sleep,
         stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub,
     ) -> tuple[bool, bool]:
     ```
     逻辑：
     - 读取 `state = read_server_state(store)`，计算 `target_rsshub = rsshub_dir or (Path(state["rsshub_dir"]) if state and isinstance(state.get("rsshub_dir"), str) else None)`；
     - 若看板健康且匹配 `state`，发送 `SIGTERM` 并等待健康检查下线、删除 `.dashboard_server.json`，记 `dashboard_stopped = True`；否则清理过期 `.dashboard_server.json` 记 `dashboard_stopped = False`；
     - 仅当 `target_rsshub is not None` 时兜底调用 `rsshub_stopped = bool(stop_rsshub_fn(target_rsshub))`（若 `serve()` 已停掉并删除 PID 文件则幂等返回 `False`；若看板曾异常崩溃遗留孤儿 RSSHub 则一并清理；当 `clean_local_data.py` 对无 `.dashboard_server.json` 的目录调用 `stop_dashboard_server(store)` 时 `target_rsshub` 为 `None`，绝不会误触真实仓库 `RSSHub/`）；
     - 返回 `(dashboard_stopped, rsshub_stopped)`。
   - `stop_dashboard_server(...)` 转发 `_stop_dashboard_and_rsshub(...)` 并返回 `dashboard_stopped or rsshub_stopped`（保持与 `clean_local_data.py` 注入回调契约无缝兼容）。
5. **下沉 `open_dashboard.py` CLI**：
   - 在 `src/knowtree/dashboard/server.py` 新增 `build_open_dashboard_parser()` 与 `run_open_dashboard_cli(argv=None, *, output_fn=print, open_fn=open_url_in_browser, popen_fn=subprocess.Popen, health_fn=check_server_health, sleep_fn=time.sleep, rsshub_status_fn=get_rsshub_status, stop_rsshub_fn=stop_rsshub) -> int`：
     - `--status`：同时输出看板状态与 RSSHub 状态：
       - 看板：`看板服务：运行中 http://127.0.0.1:<port>/` 或 `看板服务：未运行`
       - RSSHub：`RSSHub：运行中 http://localhost:<port>（托管 PID <pid>）` / `RSSHub：运行中 http://localhost:<port>（外部实例）` / `RSSHub：未运行（按需自动启动）`
       - 退出码：看板运行中返回 `0`，未运行返回 `1`。
     - `--stop`：调用 `_stop_dashboard_and_rsshub(store, rsshub_dir=Path(args.rsshub_dir).expanduser(), ...)`，根据 `(dashboard_stopped, rsshub_stopped)` 输出清晰反馈（两者都停、仅停看板、仅清理残留 RSSHub 均返回 `0`；两者均未运行返回 `1`）。
     - 默认启动：调用 `ensure_dashboard_server(...)`，输出 URL 并按需通过 `open_fn` 打开浏览器（`--no-open` 跳过）。
   - 瘦身 `scripts/open_dashboard.py`（约 30–35 行）：仅保留 `_bootstrap()` 和 `main(...)` 转发 `run_open_dashboard_cli(...)`（风格对齐 `init_skills.py` / `remove_skills.py` / `clean_local_data.py`）。

### 任务 4：清理 `src/knowtree/briefing/curator.py` 连锁死代码

1. 检查确认 `fallback_raw` 和 `BriefingRunResult.curation_error` 在仓库内仅被已删除的 `scripts/run_briefing.py` 使用后，从 `src/knowtree/briefing/curator.py` 删除：
   - `BriefingRunResult.curation_error` 字段
   - `run_briefing_pipeline(..., fallback_raw=...)` 参数与对应回退分支
2. 完整保留 `raw=True` 路径供看板和 `knowtree briefing` CLI 使用。

### 任务 5：同步更新测试与文档

1. **新增 `tests/test_rsshub.py`**（承接原 `scripts/rsshub_start.py` 的核心能力单测）：
   - 覆盖 `read_rsshub_port`、`find_node26_bin`、`ensure_rsshub_running`（幂等跳过、缺 `tsx` 报错、后台启动写 `.rsshub.pid` 且 `PATH` 置顶 Node 26）、`stop_rsshub`（无 PID 文件不误杀外部进程返回 `False`、过期 PID 清理返回 `False`、存活 PID 发送 `SIGTERM` 清理 PID 文件返回 `True`）、`get_rsshub_status`（托管运行 / 外部实例 / 未运行）。
   - 确保测试仅操作 `tmp_path` 与 monkeypatch，绝不接触真实 `RSSHub/`。
2. **更新 `tests/test_dashboard_server.py`**：
   - `test_host_origin_token_security_body_limit_and_no_token_on_disk`：状态 JSON 键集合断言更新为 `{"pid", "port", "data_dir", "rsshub_dir"}`。
   - 新增测试覆盖：
     - `serve()` 优雅退出时自动调用 `stop_rsshub_fn(service.rsshub_dir)`；
     - `stop_dashboard_server` 在看板已退出但 `rsshub_dir` 有托管残留时兜底停止并返回 `True`；
     - `stop_dashboard_server(store)` 在 `rsshub_dir=None` 且无状态文件时绝不调用 `stop_rsshub_fn`。
3. **更新 `tests/test_scripts.py`**：
   - 删除原 `rsshub_start.py`（1 个）和 `run_briefing.py`（6 个）的脚本测试。
   - 升级 `test_open_dashboard_script_starts_reuses_statuses_and_stops_http_service`：传入 `--rsshub-dir <tmp_path/RSSHub>` 并注入 `rsshub_status_fn` / `stop_rsshub_fn`（注意 `scripts/open_dashboard.py` 若不再导入 `os`，使用 `monkeypatch.setattr(dashboard_server.os, "kill", ...)`），验证：
     - `--status` 同时输出看板与 RSSHub 状态；
     - `--stop` 联动停止看板与托管 RSSHub；
     - 看板未运行但仍有托管 RSSHub 残留时，`--stop` 仍会清理并返回 `0`。
   - 核对 `tests/test_briefing_curator.py` 与 `tests/test_briefings.py` 是否已覆盖 `since_hours` 为 `0` 与负数的边界断言；如缺失则补 1 条轻量测试到 `tests/test_briefing_curator.py`。
4. **更新 `README.md` 与 `docs/PROJECT_DEV_PLAN.md`**：
   - 更新 `open_dashboard.py` 说明为「启动/查看状态/停止本地交互看板（按需自动拉起并随停托管 RSSHub）」。

---

## 3. 验收命令与完成标准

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
   test ! -e scripts/rsshub_start.py && test ! -e scripts/run_briefing.py
   ```
   预期：退出码 `0`。
4. 残留引用零匹配检查：
   ```bash
   grep -rn "rsshub_start\|run_briefing\.py\|run_rsshub_cli\|fallback_raw\|curation_error" src scripts tests --exclude-dir=__pycache__
   ```
   预期：0 匹配（无输出）。
5. 脚本数量与瘦身检查：
   ```bash
   wc -l scripts/*.py
   ```
   预期：共 4 个脚本文件，全部 ~30–40 行薄壳，总计约 135–155 行。
6. `src/` 与 `scripts/` AST 零未使用导入检查。
7. `git status -s`：确认无多余临时文件，且未执行 `git commit`。
8. 遵守 `AGENTS.md` 第 4 条：在最终汇报中简短附一行「本次已删除的旧路径/死代码」。
