# 前沿简报抓取并发与前后端实时进度优化计划（给 Codex 执行）

## 0. 目标与硬约束

**目标**：
1. 将前沿简报抓取升级为「**5 大渠道之间并发 + 同渠道最多 2 并发**（`per_channel_concurrency=2`）」，且最终 `BriefingReport` 的 `sources_status` 与 `items` 严格保持与 `feeds.json` 一致的确定性顺序。
2. 建立从 `fetch_briefings` → `run_briefing_pipeline` → `DashboardService.refresh` / `JobManager` 的**结构化进度事件流**。
3. 分别优化终端与前端体验：
   - **终端（排障视角）**：逐路 `[i/N] OK/FAIL` 单行流水（含新增/抓取数、耗时、错误原因）、5 秒慢源等待心跳、阶段汇总。
   - **前端（阅读视角）**：两行式紧凑进度卡片、实时进度条、正常/异常/新增计数、当前在抓信源、完成后保留可关闭的结果摘要（不再闪消失）。

**硬约束**：
1. **严守 `AGENTS.md`**（Zero Parallel Paths，无多余兼容壳）。
2. **严守 `tests/test_architecture.py`** 的全部单向依赖边界与「禁止 `src/knowtree/` 引用 `scripts/`」规则。
3. **JSON 严格无浮点数（No Floats）**：`/api/jobs/<id>` 返回的 `job` 及 `job.meta` 内所有时间/计数一律使用 `int`（`elapsed_sec`、`duration_ms`、`completed`、`total`、`ok_count`、`fail_count`、`new_count`），严禁出现 `float`。
4. **前端 XSS 安全**：`briefing-job-banner` 渲染的任何动态字段必须经过 `esc(...)` 转义，且保持 `feed-discovery-results` 与主进度横幅完全隔离。
5. **零新增第三方依赖**；禁止修改 `pyproject.toml`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/`、`data/`；**不要执行 `git commit`**。

---

## 1. 精确实施任务

### 任务 1：按渠道限流并发抓取与结构化进度事件（`src/knowtree/briefing/feeds.py`）

1. 新增常量：`DEFAULT_PER_CHANNEL_CONCURRENCY = 2`。
2. 为 `fetch_briefings(...)` 新增两个可选关键字参数：
   - `per_channel_concurrency: int = DEFAULT_PER_CHANNEL_CONCURRENCY`（用 `_integer(per_channel_concurrency, "per_channel_concurrency", minimum=1)` 严格校验）。
   - `progress_fn: Callable[[dict[str, Any]], None] | None = None`。
3. **并发调度与线程安全**：
   - 先按原顺序筛出目标 `target_feeds: list[FeedConfig]`；若 `feed_id` 不存在仍按原逻辑先抛 `ValueError`。
   - 读取 `seen_ids = frozenset(seen["items"])` 供工作线程只读访问（禁止工作线程写共享字典）。
   - 为 `target_feeds` 中涉及的每个 `channel` 创建一个 `threading.Semaphore(per_channel_concurrency)`。
   - 若 `len(target_feeds) > 1` 且 `max_workers > 1`，使用 `concurrent.futures.ThreadPoolExecutor(max_workers=min(len(target_feeds), max(1, len(channel_sems) * per_channel_concurrency)))` 并发提交；单源直接在当前线程执行。
   - **关键时序**：工作线程必须**先进入 `with channel_sems[feed.channel]:` 拿到信号量**，再记录 `t0 = time.monotonic()`、发射 `feed_start` 事件、执行 `fetch` 与 `parse_feed`、计算 `duration_ms = int((time.monotonic() - t0) * 1000)`、释放信号量并发射 `feed_done` 事件。这样 `in_flight` 永远只包含真正正在请求上游的信源（同渠道严格不超过 `per_channel_concurrency` 个）。
   - 用 `progress_lock = threading.Lock()` 保护 `completed` 计数器与 `progress_fn(...)` 调用，保证 `completed` 单调递增。
   - 按原下标 `results[idx] = (status, kept_items)` 收集结果；全部完成后严格按 `0..len(target_feeds)-1` 顺序组装 `statuses` 与 `items`（用 `items.setdefault(item.id, item)` 去重），确保并发完成顺序不影响最终报告顺序。
4. **4 类无浮点事件字典**（仅含 `str`、`int`、`bool`、`None`、`list[str]`）：
   - `fetch_start`: `{"event": "fetch_start", "total": int, "channels": list[str], "since_hours": int | None}`
   - `feed_start`: `{"event": "feed_start", "feed_id": str, "feed_name": str, "channel": str, "index": int, "total": int}`
   - `feed_done`: `{"event": "feed_done", "feed_id": str, "feed_name": str, "channel": str, "index": int, "completed": int, "total": int, "ok": bool, "fetched_count": int, "new_count": int, "error": str, "duration_ms": int}`
   - `fetch_done`: `{"event": "fetch_done", "total": int, "ok_count": int, "fail_count": int, "fetched_total": int, "new_total": int, "duration_ms": int}`

### 任务 2：透传抓取进度回调与并发参数（`src/knowtree/briefing/curator.py`）

1. 导入 `DEFAULT_PER_CHANNEL_CONCURRENCY`。
2. 在 `run_briefing_pipeline(...)` 中新增两个可选关键字参数：
   - `fetch_progress_fn: Callable[[dict[str, Any]], None] | None = None`
   - `per_channel_concurrency: int = DEFAULT_PER_CHANNEL_CONCURRENCY`
3. 调用 `fetch_briefings(...)` 时原样透传 `progress_fn=fetch_progress_fn` 与 `per_channel_concurrency=per_channel_concurrency`（不改变 `cli.py` 现有行为）。

### 任务 3：扩展 `JobManager` 与 `DashboardService.refresh`（`src/knowtree/dashboard/server.py`）

1. **`JobManager`**：
   - 每个 job 字典新增 `"meta": None`。
   - 新增 `log(self, job_id: str, message: str) -> None`：若任务存在则调用 `self._log_fn(f"[{kind}] {message}")` 输出单行终端流水。
   - `update(self, job_id: str, *, silent: bool = False, **changes: Any) -> None`：支持写入 `meta`，并在 `silent=True` 时仅更新内存状态不打印终端日志（避免高频进度摘要刷屏）。
2. **`DashboardService.refresh` worker 流程**：
   - **阶段 1（`stage="rsshub"`）**：若目标启用源包含本地 RSSHub 路由，先更新 `progress="正在检查并唤醒本地 RSSHub…"`、`meta={"stage": "rsshub", "elapsed_sec": 0}`，再调用 `self.ensure_rsshub_fn(self.rsshub_dir)`。
   - **阶段 2（`stage="fetch"`）**：
     - 维护受 `state_lock = threading.Lock()` 保护的聚合状态：`in_flight: OrderedDict[str, str]`（`feed_id -> feed_name`）、`completed`、`ok_count`、`fail_count`、`new_count`、`last_done: str`、`total`、`started_at = time.monotonic()`。
     - `fetch_start`：终端 `log` 输出 `开始抓取 {total} 路订阅源（{len(channels)} 类渠道并发，单渠道上限 2，窗口：{window_label}）`（`window_label` 为 `不限时间` 或 `过去 {since_hours}h`），并 `silent=True` 更新 `progress = f"正在抓取订阅源 0/{total}"` 与完整 `meta`。
     - `feed_start`：写入 `in_flight[feed_id] = feed_name`，`silent=True` 更新 `meta`（前端实时可见当前在抓信源，终端不刷屏）。
     - `feed_done`：移除 `in_flight[feed_id]`，累加 `completed` / `ok_count` / `fail_count` / `new_count`，更新 `last_done`；
       - 终端 `log` 打印单行流水：
         - 成功：`[{completed}/{total}] OK   {feed_name}（新增 {new_count} / 抓取 {fetched_count}，{duration_ms / 1000:.1f}s）`
         - 失败：`[{completed}/{total}] FAIL {feed_name}（{duration_ms / 1000:.1f}s）：{error}`
       - `silent=True` 更新 `progress = f"正在抓取订阅源 {completed}/{total}"` 及完整 `meta`（`stage="fetch"`, `completed`, `total`, `ok_count`, `fail_count`, `new_count`, `in_flight=list(in_flight.values())[:3]`, `last_done`, `elapsed_sec=int(time.monotonic() - started_at)`）。
     - **慢源等待心跳**：在抓取期间启动轻量守护线程（`stop_heartbeat = threading.Event()`，`stop_heartbeat.wait(5.0)`，在 `try ... finally: stop_heartbeat.set(); heartbeat.join(timeout=1)` 中确保干净退出）。若仍有 `in_flight` 且未结束，静默更新 `meta["elapsed_sec"]` 并在终端打印一行：
       `等待慢源（已完成 {completed}/{total}，当前：{'、'.join(list(in_flight.values())[:3])}，已耗时 {elapsed_sec}s）`。
     - `fetch_done`：停止心跳线程；终端输出汇总：
       - 若 `raw` 为 `True` 或 `new_total == 0`：`抓取完成：{ok_count}/{total} 成功，{fail_count} 路异常，新增 {new_total} 条`；
       - 否则：`抓取完成：{ok_count}/{total} 成功，{fail_count} 路异常，新增 {new_total} 条未读 → 开始 Codex 精炼`，并 `silent=True` 更新 `progress = f"Codex 精炼中（{new_total} 条未读候选）…"`、`meta={"stage": "curate", "total": total, "ok_count": ok_count, "fail_count": fail_count, "new_count": new_total, "elapsed_sec": elapsed_sec, "detail": "正在调用 Codex…"}`。
   - **阶段 3（`stage="curate"`）**：`run_briefing_pipeline` 的 `output_fn` 同时写入终端 `log`（不重复刷屏）并静默更新前端 `meta["detail"]` 与 `meta["elapsed_sec"]`。
   - **完成（`stage="done"`）**：
     - 计算总耗时 `total_elapsed = int(time.monotonic() - started_at)`（毫秒日志仅用于终端格式化 `{...:.1f}s`）；
     - 静默写入最终 `meta`：`{"stage": "done", "total": total, "ok_count": ok_count, "fail_count": fail_count, "new_count": new_count, "curated_count": len(result.report.items), "retained_existing": bool(result.retained_existing), "mode": result.report.mode, "elapsed_sec": total_elapsed}`；
     - 终端输出最终摘要：
       - `retained_existing` 为 `True`：`本期无新增未读，已保留当日既有简报（共 {len(result.report.items)} 条，总耗时 {total_elapsed}s）`
       - `raw` 为 `True`：`抓取完成：{len(result.report.items)} 条原始条目（总耗时 {total_elapsed}s）`
       - 其余：`精炼完成：入选 {len(result.report.items)} 条（总耗时 {total_elapsed}s）`
     - 若任务抛出异常，终端由 `JobManager` 输出 `[refresh] 任务失败：<error>`，前端由 `pollBriefingJob` 展示可关闭错误摘要。

*(注意：所有传给 `JobManager.update(..., meta=...)` 的字典绝对不能含 `float`；确保 `total` / `ok_count` / `fail_count` / `new_count` 即使在 `fetch_start` 未触发的极端 mock 场景下也有合理整数默认值。)*

### 任务 4：升级前端两行式紧凑进度卡片（`src/knowtree/dashboard/assets/dashboard.css` & `dashboard.js`）

1. **`dashboard.css`**：
   - 将 `.briefing-job-banner` 升级为结构化紧凑卡片，新增样式：
     - `.briefing-job-head`（flex 两端对齐）
     - `.briefing-job-title`（加粗阶段标题）
     - `.briefing-job-stats`（右侧紧凑统计胶囊）
     - `.briefing-job-close`（关闭按钮 `×`）
     - `.briefing-job-bar` 与 `.briefing-job-bar-fill`（4px 细进度条，支持 `.is-indeterminate` 流动动画、`.is-done` 成功色、`.is-error` 错误色）
     - `.briefing-job-sub`（副行小字，超出省略或柔和换行）
   - 仅复用现有 CSS 变量，自动适配明暗主题。
2. **`dashboard.js`**：
   - 新增 `renderRefreshJobBanner(job, isError)`：
     - 若传入 `isError`（或 `job.status === "failed"`）：渲染带关闭按钮的错误卡片，全部动态内容 `esc(...)` 转义；
     - 若 `!job || !job.meta`（兼容简单 mock）：回退渲染单行 `esc((job && (job.progress || job.status)) || "")`；
     - 若有 `job.meta`：
       - **主行**：
         - `rsshub`：`正在唤醒本地 RSSHub…`
         - `fetch`：`正在抓取订阅源 ${completed} / ${total}`
         - `curate`：`Codex 精炼中（${new_count} 条未读候选）…`
         - `done`：`已完成`（或 `本期无新增未读`）
         - 右侧统计：`正常 ${ok_count} · 异常 ${fail_count} · 新增 ${new_count} 条 · ${elapsed_sec}s`
         - 完成/失败时渲染 `<button type="button" class="briefing-job-close" data-job-banner-close aria-label="关闭">&times;</button>`
       - **进度条**：`fetch` 阶段按 `total > 0 ? Math.min(100, Math.round(completed * 100 / total)) : 0`% 渲染确定宽度；`rsshub` / `curate` 渲染 `.is-indeterminate`；`done` 渲染 `100%` + `.is-done`。
       - **副行**：
         - `fetch`：显示 `当前：...`（取 `in_flight` 前 3 项，全部 `esc`）+ 可选 `最近：${last_done}`；
         - `curate`：显示 `meta.detail || "正在分析候选并生成精炼摘要…"`；
         - `done`：显示结果摘要（如 `26/28 路正常 · 新增 12 条候选 → 精炼入选 6 条（耗时 38s）` 或 `本期无新增未读，已保留当日既有简报（共 8 条）`）。
   - 更新 `pollBriefingJob(jobId, discover)`：
     - 轮询间隔从 `1000` 改为 `400`（毫秒）；
     - `discover === true` 时只更新 `feed-discovery-results`，绝不触碰 `briefing-job-banner`；
     - `discover === false` 且 `job.status === "succeeded"` 时：请求 `/api/dashboard`、更新 `DATA` 并调用 `renderBriefings()`，同时在 `briefing-job-banner` **保留**可关闭的结果摘要（不再立刻 `banner.hidden = true`）。
   - 为 `briefing-job-banner` 绑定点击事件委托：点击 `[data-job-banner-close]` 时设 `banner.hidden = true` 并清空 `innerHTML`。
   - 同步更新 `briefing-refresh` 的 `catch` 分支，也使用可关闭错误卡片。

---

## 2. 同步更新与新增测试

1. **`tests/test_briefings.py`**：
   - 新增 `test_fetch_briefings_concurrent_per_channel_limit_order_and_progress_events`：
     - 构造覆盖 5 大渠道的订阅配置（其中某渠道 4 个源），通过活跃计数器与短暂等待验证：
       1. 跨渠道确实发生并发（全局最大并发 > 2）；
       2. 单渠道内同时活跃请求数严格 `<= 2`（`per_channel_concurrency=2`）；
       3. 故意让后排源先返回，最终 `report.sources_status` 与 `report.items` 仍严格按 `feeds.json` 原顺序排列；
       4. `progress_fn` 收到完整 `fetch_start` / `feed_start` / `feed_done` / `fetch_done` 事件，`completed` 单调递增至 `total`，且全部事件不含 `float`。
2. **`tests/test_dashboard_server.py`**：
   - 新增 `test_refresh_job_reports_structured_meta_and_terminal_logs`：
     - 验证 `/api/briefings/refresh` 过程中 `job["meta"]` 包含 `stage`/`total`/`ok_count`/`fail_count`/`new_count`/`elapsed_sec` 且全局无 `float`；
     - 验证终端 `log_fn` 收到 `[1/2] OK` / `[2/2] FAIL` 流水与阶段汇总；
     - 验证完成后不再残留慢源心跳线程（可通过传入短超时或 `job` 状态完成检查）。
3. **`tests/test_viz.py`**：
   - 更新 `test_static_and_server_dashboard_modes_with_interactive_feed_manager_in_jsc`：
     - 模拟 refresh job 先返回 `stage: "fetch"`（含带 `<script>` 的 `in_flight` 源名），再返回 `stage: "done"`；
     - 验证进度条 HTML 渲染正确、XSS 字符串被转义、`in_flight` 可见、完成后结果摘要**保持显示**、点击关闭按钮 `[data-job-banner-close]` 后隐藏并清空；
     - 保持原有断言：discovery 进度绝不污染 `briefing-job-banner`。

---

## 3. 验收命令与完成标准

全部改动完成后依次运行并贴出结果：

1. 全量离线测试（含回环 HTTP 用例，需允许本地回环访问）：
   ```bash
   uv run --offline pytest -q
   ```
   预期：全部通过，0 failed。
2. 前端 JS 语法与交互检查：
   ```bash
   uv run --offline pytest -v tests/test_viz.py -k jsc
   ```
   预期：4 passed。
3. AST 零未使用导入检查（覆盖 `src/` 与 `scripts/`）。
4. `git status -s`：确认无多余临时文件，且未执行 `git commit`。
5. 若删除了任何旧路径或死代码，按 `AGENTS.md` 第 4 条在汇报中附一行说明。
