# KnowTree 深度减法重构计划（Codex 执行指南）

> **目标定位**：在不削弱任何核心用户能力的前提下，彻底清理 KnowTree 两代演进积累的过度设计、历史残留、死代码、重复实现与隐藏 Bug，将代码总规模从约 **12,500 行**精简至 **~6,500–7,500 行**（净减 **~40%**），使每个模块职责单一、契约一致、易于长期演进。
>
> **向后兼容政策**：**不保留任何向后兼容壳或废弃别名**（用户已明确授权彻底重构干净，并在完成后自行重置 `~/.knowtree`）。所有变更需同步更新对应测试、Skill 与文档。

---

## 0. 执行红线（Codex 必须严格遵守）

1. **零第三方运行时依赖**：`pyproject.toml` 保持 `dependencies = []`，仅使用 Python 3.11+ 标准库。
2. **核心领域语义不可破坏**：
   - 全链路 `0 ~ 100` 纯整数百分制，零浮点数、零贝叶斯平滑；
   - 6 档掌握度语义（`0` / `1~29` / `30~59` / `60~89` / `90~99` / `100`）与 5 档课程级初始化自评（`0 / 10 / 30 / 60 / 90`）；
   - 3 类信号（`misconception` / `unfamiliar` / `applied`，未暴露 `0` 分节点误解自动降级为 `unfamiliar` 并保留 `note`）；
   - 单日每节点 `+10` 防刷；`full` 冷启动置顶与 `ebbinghaus` 遗忘曲线冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]` 单调上限（负向回落不降上限）；
   - 逐层等权纯整数均值聚合（四舍五入 `round_half_up_div`）；
   - L3 官方模块防漂移、L4→L5 子概念生长、`基础概念` 仅允许作为 L4+ 终端叶子（禁止直接挂 L3 下、禁止嵌套成为中间父路径）、`其他知识` 空兜底树动态扩 L3；
   - 原子落盘（`os.replace`）+ 跨进程 `flock` 写锁；
   - 本地 stdio MCP 服务（`knowtree-mcp`）与客户端 Sticky Rules；
   - `scripts/init_skills.py` 保留联网检索最新课程建树、实时进度输出与中断后重跑自动续传体验（但去掉过度复杂的实现）。
3. **禁止触碰用户真实目录**：不得修改或清理 `~/.knowtree/`、`~/.agents/`、`~/.codex/`、`~/.gemini/`、`~/.claude/`；所有测试必须使用 `tmp_path` 隔离。
4. **不要修改或删除**仓库根目录的 `我的信息.md` 及 `docs/KNOWTREE_*_SKILL_ZH.md`。
5. **验收标准**：全部阶段完成后，`uv run --offline pytest -q` 必须 **100% 通过**，零 skipped/xfail 掩盖失败，且 `git diff` 中不得残留注释掉的旧代码或无调用死函数。

---

## 1. 模块瘦身与职责重划总览

| 模块 | 当前行数 | 目标行数（约） | 核心改造 |
| :--- | ---: | ---: | :--- |
| `src/knowtree/__init__.py` | 210 | ~5 | 仅留 `__version__`，删除 94 个无人使用的急切重导出 |
| `src/knowtree/models.py` | 669 | ~450 | 去除 `stage` 持久化双态（改为只读属性）、移除 `ScoringConfig` 与死代码、补全校验 |
| `src/knowtree/scoring.py` | 474 | ~300 | 合并 3 处冷却逻辑与 2 处负向分支、修复 `apply_manual_set` 模式不一致 |
| `src/knowtree/utils.py` | 168 | ~210 | 承接 `iter_course_leaves`/`slugify_id`/`make_unique_id`，消除 `summarize_changelog` 双倍计算 |
| `src/knowtree/storage.py` | 1,729 | ~950 | 迁出 `reset_interactions`（→ `maintenance.py`）与 `search_nodes`（→ `queries.py`），去重写流程与死分支 |
| `src/knowtree/maintenance.py` | 0 | ~220 | **新增**：承接 `reset_interactions`（专职交互重置）并修复 L3/L5 树还原 Bug |
| `src/knowtree/review.py` | 256 | ~85 | 删除死代码与恒定残留字段，只保留遗忘曲线到期解锁报告 |
| `src/knowtree/queries.py` | 457 | ~280 | 统一单一紧凑 Schema（取消 dual `compact` 分叉）、消除批量 `get` N+1 读盘、承接 `search` |
| `src/knowtree/cli.py` | 1,041 | ~450 | 移除 `init`/`add-course`/`--no-modules`/`--format`，精简参数与渲染，新增 `export-viz --open` |
| `src/knowtree/mcp_server.py` | 215 | ~165 | 取消 `structuredContent` 2× 重复载荷、统一 `paths`、修复非 dict `params` 崩溃 |
| `src/knowtree/integrations.py` | 536 | ~260 | 单一 `CLIENT_SPECS` 注册表、移除 `argparse` 耦合、共享伴随协议文案源、不删用户配置文件 |
| `src/knowtree/templates.py` + `builtin_curricula/*.json` | 1,071 | ~240 (+JSON) | 645 行硬编码课程迁为标准 Spec JSON 数据文件，统一单一校验与构建入口 |
| `src/knowtree/curriculum_agent.py` | 748 | ~220 | 通用 NDJSON 摘要 + 简洁单读流心跳、自包含非交互提示词、修复 `--agent-cmd` 引号与超时 |
| `src/knowtree/onboarding.py` | 1,977 | ~550 | 删除旧 `knowtree init`、以磁盘产物幂等替代 `.init_state.json` 状态机、拆解 495 行巨型函数 |
| `src/knowtree/viz.py` | 1,639 | ~1,600 | 修复空 `其他知识` 拉低均分与隐身不一致、清理 `reason` 与 `knowtree init` 残留 |
| `scripts/*.py` | 965 | ~450 | 精简 `clean_local_data.py` / `open_dashboard.py` / `remove_skills.py` |

---

## 2. 分阶段详细改造清单

### Phase 1：核心数据模型、评分与工具层瘦身

#### 1.1 `src/knowtree/__init__.py`
- 删除全部 94 个子模块重导出，仅保留：
  ```python
  """KnowTree: personal dynamic knowledge graph and companion learning tool."""

  __version__ = "0.1.0"
  __all__ = ["__version__"]
  ```
- 检查并确保全仓与 `tests/` 均直接从具体子模块导入（如 `from knowtree.models import ...`）。

#### 1.2 `src/knowtree/models.py`
1. **消除 `stage` 持久化双态，闭合 `IndexError` 漏洞**：
   - `LeafNode` 字段中**移除**持久化字段 `stage: int`，只保留 `ceiling: int`；
   - `validate_ceiling(value, name)` 强制要求 `isinstance(value, int) and not isinstance(value, bool) and 10 <= value <= 100 and value % 10 == 0`；
   - 在 `LeafNode` 上提供只读属性：
     ```python
     @property
     def stage(self) -> int:
         return self.ceiling // 10
     ```
   - `LeafNode.to_dict()`：**不再写入 `"stage"`**，且**不再写入无意义的 `"children": []`**；
   - `LeafNode.from_dict()`：忽略可能存在的旧 `"stage"` 字段，仅按 `ceiling` 构造（若历史数据传入非 10 倍数则严格报错）。
   - 在 `LeafNode` 上新增明确区分的两个只读语义属性（供全仓复用，消灭 3 套不一致判定）：
     - `is_measured -> bool`: `return self.evidence_count > 0`（统计/聚合/展示口径）；
     - `has_history -> bool`: `return self.evidence_count > 0 or bool(self.notes) or self.last_seen_at is not None or self.last_applied_date is not None`（L4 升格保护口径）。
2. **清理 `TransitionResult` 与 `ChangelogEntry` 死字段/死方法**：
   - 删除 `TransitionResult.to_dict()`（全仓 0 调用）；
   - 删除 `TransitionResult.ceiling_before`、`stage_before`、`stage_after`；
   - 删除 `ChangelogEntry.stage_before`、`stage_after`（`from_dict` 忽略旧键即可，不强求保留字段）；
   - 补齐 `ChangelogEntry.__post_init__` 校验：
     - `signal` 类型收紧为 `Signal | None`（`from_dict` 通过 `Signal(raw)` 校验）；
     - 校验 `delta == after - before`；
     - 用 `_require_non_empty_str` 校验 `timestamp`、`course_id`、`discipline`、`requested_path`、`resolved_path`；
     - `from_dict` 对 `created_node` 严格校验 `isinstance(raw, bool)`（拒绝静默 `bool("false") == True`）。
3. **删除 3 个生产零调用的 `is_leaf` 属性**：
   - 移除 `LeafNode.is_leaf`、`GroupNode.is_leaf`、`ModuleNode.is_leaf`（统一用 `isinstance(node, LeafNode)`）。
4. **移除 `ScoringConfig` 单字段包装**：
   - 删除 `ScoringConfig` dataclass 及 `KnowTreeConfig.scoring` 字段；
   - `KnowTreeConfig.to_dict()` 不再输出 `"scoring"`，`KnowTreeConfig.from_dict()` 静默忽略旧 `"scoring"` 字段（若存在）。
5. **合并常量与错误码**：
   - 从单一 5 档表派生 `INITIAL_RATING_VALUES` 与 `INITIAL_RATING_MAP`，避免 4 处手写重复；
   - 将 `FALLBACK_LEAF_ID = "basic_concepts"` 从 `storage.py` 移到 `models.py`，与 `FALLBACK_LEAF_NAME = "基础概念"` 成对定义；
   - 所有错误码常量（`ERR_KNOWTREE`、`ERR_CONFIG_NOT_FOUND`、`ERR_ALREADY_INITIALIZED`、`ERR_COURSE_NOT_FOUND`、`ERR_COURSE_ALREADY_EXISTS`、`ERR_INVALID_PATH`、`ERR_PATH_NOT_FOUND`、`ERR_MODULE_NOT_FOUND`、`ERR_NON_LEAF_TARGET`、`ERR_INVALID_ARGUMENT`）统一在 `models.py` 定义，全仓（含 `storage.py`、`cli.py`、`mcp_server.py`）引用同一套常量。

#### 1.3 `src/knowtree/scoring.py`
1. **将 `initial_ceiling_and_stage` 简化为 `initial_ceiling(prior: int, mode: CeilingMode | str) -> int`**：
   - `FULL` → 固定 `100`；
   - `EBBINGHAUS` → `max(10, min(100, ((prior + 9) // 10) * 10))`（对 5 档初值 `0→10, 10→10, 30→30, 60→60, 90→90` 保持完全一致，且对任意 `0..100` 均严格保证 `ceiling % 10 == 0` 且 `prior <= ceiling`）。
2. **统一冷却计算函数**：
   - 新增单一核心函数 `_next_eligible_date_obj(node: LeafNode, mode: CeilingMode, cooldown_days: Sequence[int]) -> date | None`；
   - `apply_signal`、`get_next_eligible_date`、`is_ebbinghaus_cooldown_ready` 全部复用该函数，消除 3 处重复冷却逻辑；
   - 函数签名中的 `config: ScoringConfig | None = None` 改为 `cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS`。
3. **简化 `apply_signal` 并消除重复**：
   - 合并 `MISCONCEPTION` 与 `UNFAMILIAR` 的负向回落公共处理（回落计算仅公式不同，冷却起点重置/笔记追加/`FULL` 归一化共享一份逻辑）；
   - 移除 `L268-L269` 不可达 `else` 分支。
4. **修复 `apply_manual_set` 模式不一致 Bug**：
   - 无论 `FULL` 还是 `EBBINGHAUS` 模式，人工 `set` 均统一清空 `node.last_applied_date = None`，确保手动纠偏后当天不受旧的防刷状态干扰。
5. **修复 `resolve_initial_rating` 边界**：
   - 数字判断使用 `cleaned.isascii() and cleaned.isdigit()`，拒绝 Unicode 上标数字（如 `"²"`）抛裸异常；
   - 字符串 `"MASTERED"` 与 `MasteryTier.MASTERED` 返回一致的禁止自评提示。
6. **聚合函数收口**：
   - `recompute_course_mastery` 为对外聚合入口；内部 `_recompute_group_mastery` / `_recompute_module_mastery` 保持简洁，不再重复二次校验已通过 `LeafNode`/`GroupNode` 校验的子分数。

#### 1.4 `src/knowtree/utils.py`
1. **承接通用树遍历与 ID 辅助**：
   - 从 `review.py` 迁入 `LeafRecord` 和 `iter_course_leaves(course)`；
   - 从 `templates.py` 迁入 `slugify_id(name, prefix="node")` 和 `make_unique_id(base, used)`；
   - 提供统一 `split_csv_tokens(raw: str | Sequence[str]) -> list[str]`（支持中英文逗号 `,` / `，`），替代全仓 6 处手写 CSV 拆分。
2. **修复日期解析与时间戳校验**：
   - `resolve_date(today)` 避免重复调用 `date.fromisoformat`；
   - `resolve_date_and_timestamp(today, now_iso)` 仅在需要默认时间时才调用 `datetime.now().astimezone()`，并在显式传入 `now_iso` 时校验 ISO 时间戳合法性。
3. **消除 `summarize_changelog` 双倍计算**：
   - 每个日期桶仅聚合一次（`_aggregate_changelog_bucket`），每条 `ChangelogEntry` 仅调用一次 `to_dict()`，生成 `summary`、`daily`、`timeline` 三者共享同一份结果，删除冗余的顶层 `entries` 二次序列化（或仅在需要时复用已序列化的 dict 引用）。
   - 删除未被外部引用的 `SUMMARY_WEAK_MAX_MASTERY` / `WEAK_NOTE_MAX_MASTERY` 冗余公开导出（改为模块内私有常量 `_SUMMARY_WEAK_MAX_MASTERY` / `_WEAK_NOTE_MAX_MASTERY`）。

---

### Phase 2：存储层瘦身与维护逻辑解耦

#### 2.1 新建 `src/knowtree/maintenance.py`（迁出 `reset_interactions` 并修 Bug）
- 将 `storage.py:L1439-L1729`（291 行）的 `reset_interactions` 及其辅助函数迁至 `src/knowtree/maintenance.py`，对外暴露：
  ```python
  def reset_interactions(
      store: KnowTreeStore,
      *,
      spec_dirs: Sequence[Path | str] = (),
      dry_run: bool = False,
  ) -> dict[str, Any]: ...
  ```
- **必须修复的 3 个缺陷**：
  1. 删除 `else:` 分支里残留的恒真判断 `entry.source != ChangeSource.INIT`；
  2. 修复无归档 spec 走 `_reset_course_from_tree` 的还原 Bug：
     - 收集交互新增路径时，同时记录新增的 L3 模块（2-tuple 以外的模块创建特征）和任意深度新增路径集合 `created_paths`；
     - 递归裁剪树节点：如果某 L4/L5 节点本身在 `created_paths` 中或所有子节点均由交互创建且原节点无初始化存在依据，则完整剔除该节点（不再将直接新建的 L5 分组压扁为永久 `LeafNode`）；空置的交互新增 L3 模块同样清除；
     - 保留初始化原有 L4 骨架并重置回 `make_leaf(..., prior=module.prior, mode=course.ceiling_mode)`。
  3. 清理双份上报：`other_knowledge` 重置结果只通过 `reset_other_knowledge` 字段汇报，**不再同时塞进 `courses_reset`**（消除 `clean_local_data.py` 手动 `if item["course_id"] == "other_knowledge": continue` 的补丁）。

#### 2.2 精简 `src/knowtree/storage.py`
1. **消除内部 120+ 行重复代码**：
   - `initialize_cold_start` 与 `_persist_new_course` 全部复用 `_course_init_entry` 与 `_prepare_config_for_course_write`；
   - 合并 `update_node` 与 `set_node` 的重复写事务代码到统一内部方法 `_commit_single_mutation(...)`；
   - 删除 `update_node` 与 `_mutate_course_in_memory` 上无人传非默认值的 `source` 参数；
   - `read_changelog` 直接调用 `utils.resolve_date` 替代内部手写的 `_parse_filter_date`；
   - `UpdateOutcome.to_dict()` 基于 `self.changelog_entry.to_dict()` 派生（替换/补充 `next_eligible_date` 等差异字段，去掉 17 行键拷贝）。
2. **清理 `_resolve_fallback_leaf_under` 历史残留**：
   - 仅接受 `container: GroupNode`（L3 2 段路径已硬禁止，永不传入 `ModuleNode`）；
   - 删除 `while True:` 嵌套下钻循环（`基础概念` 已被硬禁止成为 `GroupNode`），直接查找当前 `GroupNode.children` 中匹配的 `基础概念` `LeafNode` 或返回空槽位（若意外遇到脏数据中的 `基础概念` `GroupNode`，直接抛出 `InvalidPathError`）。
3. **修复 `update_batch` 死分支与别名冗余**：
   - 消除 `L1327`/`L1339` 恒假 `if is_new_other and new_other_init is None:`；
   - `course_alias_map` 改为按 canonical `course_id` 索引已加载/待新建课程，避免同一批次混用 `"其他知识/..."` 和 `"其他/..."` 时重复构造并丢弃临时 `Course`。
4. **异常体系与文案去 CLI 耦合**：
   - 异常文案中**禁止出现具体 CLI 命令或参数名**（如 `knowtree init`、`knowtree get ... --json`、`--allow-new-module`、`--non-leaf-policy fallback`、`--force`），改用领域中立描述（例如“请先完成初始化”、“模块不存在，可从候选列表中选择或显式允许新建模块”、“目标为分组节点，请指定具体子概念或启用基础概念回落”），让 CLI 与 MCP 共用干净错误信息；
   - 删除未被外部读取的异常属性 `NonLeafTargetError.target_path` / `.children` 和 `CourseModuleNotFoundError.course_name`（统一通过 `exc.details` 读取）。
5. **迁出 `search_nodes` 并清理内部方法**：
   - 将 `search_nodes` 与 `SearchHit` 迁至 `queries.py`（见 Phase 3.1）；
   - 将仅内部使用的 `append_jsonl_line`、`_load_scoring_config`（已删除）、`save_config` / `save_course` / `append_changelog` 统一私有化或确保所有写入口均经 `_write_lock()`；
   - `find_course` 中匹配 `other_knowledge` 别名时直接复用已加载的 `courses` 列表，不再二次读盘；
   - 修复 `_generate_node_id` 用于新 L3 模块时若模块名为 `"基础概念"` 被赋成 `FALLBACK_LEAF_ID` 的边角问题（`FALLBACK_LEAF_ID` 仅用于 L4+ 的 `基础概念` 叶子）。

---

### Phase 3：统一查询 Schema、瘦身 `review.py` / `cli.py` / `mcp_server.py`

#### 3.1 `src/knowtree/review.py`（256 → ~85 行）
- 只保留遗忘曲线到期解锁报告职责：`ReviewItem`、`ReviewReport`、`build_review_report`、`build_store_review_report`；
- 删除 `_days_since_seen`、`ReviewItem.days_since_seen`、恒定值 `ReviewItem.reason` 与 `ReviewItem.ceiling_mode`；
- `ReviewItem` 仅保留被实际使用的字段：`course_id`、`course_name`、`discipline`、`path`、`name`、`mastery`、`tier`、`label`、`ceiling`、`unlock_target_mastery`、`last_applied_date`、`next_eligible_date`、`notes`；
- `LeafRecord` / `iter_course_leaves` 迁入 `utils.py`；`select_recent_weak_nodes` 迁入 `queries.py`；`format_review_markdown` 迁入 `cli.py`。

#### 3.2 `src/knowtree/queries.py`（单一规范紧凑 Schema + 零 N+1 读盘）
1. **统一单一规范 Schema（彻底删除 `compact=True/False` 双套结构）**：
   - `build_summary_payload(store, *, today=None)`：
     - 始终包含全局 L2+L3 目录（删除 `compact` 与 `include_modules` 参数）；
     - 规范返回结构：
       ```json
       {
         "as_of_date": "2026-12-13",
         "user": {"education": "...", "major": "...", "focus_topics": ["..."]},
         "disciplines": {"计算机系统": 60},
         "courses": [
           {
             "course_id": "cs336_llm_scratch",
             "name": "CS336",
             "discipline": "大模型与系统前沿",
             "ceiling_mode": "ebbinghaus",
             "mastery": 10,
             "measured": 3,
             "total": 109,
             "modules": [
               {"name": "基础与分词（Tokenization）", "mastery": 10, "measured": 1, "total": 6}
             ]
           }
         ],
         "weak_nodes": [{"path": "...", "mastery": 10, "note": "..."}],
         "review_due": [{"path": "...", "mastery": 20, "unlock_target_mastery": 30}]
       }
       ```
   - `build_get_payload(store, paths: Sequence[str], *, depth: int | None = None, full: bool = False, today=None)`：
     - **单一入口支持 1..N 个路径**（删除单独的 `build_batch_get_payload` 双函数分叉）；
     - **消除 N+1 磁盘读**：函数开头只执行一次 `courses = store.list_courses()` 与一次 `anchor_date = resolve_date(today)`，所有路径在内存 `courses` 上解析（在 `storage.py` 提供基于已加载 `courses` 的路径解析辅助 `resolve_path_in_courses(courses, path)`）；
     - 每个节点**始终带 `node_kind`**（`"course"` / `"module"` / `"group"` / `"leaf"`）；
     - 叶子节点保持自然紧凑：必含 `node_kind`, `name`, `path`, `mastery`, `tier`, `label`, `is_measured`；仅当 `is_measured` 或非默认时附带 `ceiling`, `stage`, `evidence_count`, `last_applied_date`, `last_seen_at`, `next_eligible_date`, `cooldown_ready`, `notes`；
     - 返回结构统一为：`{"items": [...], "errors": [...], "count": len(items)}`（单路径调用也用统一结构，或按需读取 `items[0]`，彻底消除单/多路径两套分支！）。
2. **承接并优化 `search`**：
   - 将 `SearchHit` 与 `search_nodes` 从 `storage.py` 迁入 `queries.py`；
   - 每个节点的 `name` / `path` / `notes` 仅做一次 `normalize_key`，不再按关键词数量重复归一化；
   - `build_search_payload` 删除 v1 遗留 `"keyword"` 字段和重复赋值 `item["match_count"]`。
3. **优化 `build_history_payload`**：
   - 直接复用 `utils.summarize_changelog`，保留 `timeline` 字段供 `cli.py` 直接渲染，不再丢弃后重新扫描。

#### 3.3 `src/knowtree/cli.py`（1,041 → ~450 行）
1. **收口为 9 个职责正交的子命令**：
   - `summary`、`get`、`search`、`update`、`set`、`import-course`、`review`、`history`、`export-viz`；
   - **删除**冗余子命令 `knowtree init`（初始化统一使用 `scripts/init_skills.py`）和 `knowtree add-course`（新增课程统一使用 `knowtree import-course`）；
   - 给 `import-course` 增加轻量离线快捷方式：`--spec <path>` 与 `--builtin <模板名/ID>` 二选一（配合 `--rating <0|10|30|60|90>`、`--force`、`--origin`），10 行即可覆盖原 `add-course` 的内置加课能力，零重复子命令。
2. **统一参数规范**：
   - 删除 `summary --compact` / `--no-modules`；
   - 删除 `get --compact`（`get` 仅保留 `paths`（`nargs="+"`）、`--depth`、`--full`、`--date`、`--json`）；
   - 删除 `review --format md|json`（默认输出 Markdown 清单，传 `--json` 输出 JSON）；
   - 统一 `history` 日期参数：`--date` 统一表示统计基准日（与其他命令一致），`--filter-date` 用于精确过滤某天日志（删除 `--today` 特例）；
   - 给 `export-viz` 增加 `--open` 标志，生成后直接调用 `open_in_browser` 打开。
3. **工程结构清理**：
   - 用小型注册 helper 消除 `build_parser` 262 行重复定义与 `shared` parent parser hack；
   - 用 `parser.set_defaults(handler=...)` 替换 `main()` 中的 24 行 `if cmd ==` 阶梯；
   - 合并 `main()` 重复异常处理块，将输入参数类异常的错误码统一为 `ERR_INVALID_ARGUMENT`（与 MCP 对齐）；
   - 修复 `_load_batch_events` 单 JSON 对象绕过 `path`/`signal` 校验的 Bug；
   - 精简文本格式化代码（配合 `queries.py` 单一 Schema，删除双分支渲染；`_cmd_history` 直接遍历 `payload["timeline"]`，消除 O(N×M) 扫描）。

#### 3.4 `src/knowtree/mcp_server.py`（215 → ~165 行）
1. **消除 2× JSON 载荷**：
   - `_tool_result` 仅返回紧凑单份 `content: [{"type": "text", "text": json.dumps(result, ensure_ascii=False, separators=(",", ":"))}]`，移除重复的 `structuredContent`。
2. **统一工具参数**：
   - `knowtree_summary`：仅保留可选 `date`（删除 `compact` / `include_modules`）；
   - `knowtree_get`：统一为必填 `paths: string[]`，可选 `depth`、`full`、`date`（删除 `path` 单数参数与 `compact`）；
   - `knowtree_history`：同步支持 `days`、`filter_date`、`date`、`limit`；
   - 补齐 `knowtree_set` 对 `allow_new_module` 的 `_opt_bool` 校验与 `knowtree_update` 每条事件的 `path`/`signal` 校验。
3. **加固 JSON-RPC `params` 校验**：
   - `dispatch` 中校验 `params is None or isinstance(params, dict)`，非 dict 返回 JSON-RPC `-32602 Invalid params`，绝不抛出未捕获 `AttributeError` 导致进程退出。
4. **共享协议文案**：
   - `initialize.result.instructions` 引用 `integrations.py` 中导出的单一核心协议文案常量，不再手写维护两份。

---

### Phase 4：客户端集成收口与内置大纲数据化

#### 4.1 `src/knowtree/integrations.py`（536 → ~260 行）
1. **单一客户端注册表 `CLIENT_SPECS`**：
   - 用一个只读 `ClientSpec` dataclass 映射统一定义 `codex`（alias `"agents"`）、`antigravity`、`claude`：
     - `canonical_name`、`aliases`、`skills_rel_dir`、`rule_rel_file`、`mcp_rel_file`（`claude` 为 `None`）、`mcp_format`（`"toml"` / `"json"` / `None`）；
   - 删除 `SKILL_TARGET_TO_CLIENT`、`ALL_RULE_CLIENTS`、`MCP_CLIENTS` 等分散映射表与三套分裂词汇。
2. **解耦 `argparse` 与简化 MCP 注册**：
   - 将 `requested_mcp_clients(args: argparse.Namespace)` 改为显式关键字参数函数 `resolve_mcp_clients(*, skip_mcp, skip_skills, install_mcp, targets, dirs)`，移除 `import argparse`；
   - `install_mcp_config` 将 `codex_path`/`antigravity_path` 合并为单一 `mcp_command: str | None = None`；
   - `find_knowtree_mcp_binary` 依次检查项目 `.venv/bin/knowtree-mcp`、`~/.local/bin/knowtree-mcp` 与 `shutil.which("knowtree-mcp")`，删除冗余的 `Path(candidate).name == "knowtree-mcp"` 判断。
3. **保护用户全局配置文件，绝不误删**：
   - `remove_sticky_rule` 移除标记块后若文件为空，保留空文件或提示，**不 `unlink()`** 用户 `AGENTS.md`/`GEMINI.md`/`CLAUDE.md`（若仅在测试中需要干净检测，检查文本中是否含标记块即可）；
   - `remove_mcp_config` 同理：移除 `knowtree` 节后写回剩余 TOML/JSON，**不 `unlink()`** `~/.codex/config.toml` 或 `~/.gemini/config/mcp_config.json`；
   - `_replace_marked_block` 循环清理可能存在的重复标记块；TOML 删除同样先做 `tomllib.loads` 语法校验，并正确清理 `[mcp_servers.knowtree]` 及可能存在的 `[mcp_servers.knowtree.*]` 子表。
4. **真正成为单一事实源**：
   - 导出 `inspect_integration_status(home_dir, skills_root)` 返回 Skills、Sticky Rules、MCP 注册与二进制状态，供 `onboarding._render_status` 直接消费（彻底删除 `onboarding.py` 中对 `~/.codex/config.toml`、`~/.gemini/config/mcp_config.json` 和 Skill 软链的二次硬编码）；
   - 抽取共用 dry-run 状态判定小函数，消除 6 处重复三元式；
   - 修复 `inspect_candidate` 将普通文件误标为 `kind="other_dir"` 的小瑕疵；
   - 导出单一 `COMPANION_PROTOCOL_INSTRUCTIONS` 文本常量供 `STICKY_RULE` 与 `mcp_server.py` 共享。

#### 4.2 `src/knowtree/templates.py` + `src/knowtree/builtin_curricula/*.json`
1. **将 4 门默认课程迁为随包发行的 Spec JSON**：
   - 在 `src/knowtree/builtin_curricula/` 下创建 4 个标准 Spec JSON 文件（直接采用当前仓库 `data/curriculum/*.json` 已验证的忠实官方目录结构，并将 `initial_rating` 设为默认基准 `0`，`线性代数` 为 `origin="cold_start", ceiling_mode="full"`，其余 3 门为 `origin="added", ceiling_mode="ebbinghaus"`，保留 `sources` 与可选 `aliases` 字段）：
     - `math_linear_algebra.json`（`线性代数`，10 模块 / 60 概念）
     - `cs336_llm_scratch.json`（`CS336`，17 模块 / 109 概念）
     - `learn_claude_code.json`（`Learn Claude Code`，17 模块 / 98 概念）
     - `cmu_11768_ai_agents.json`（`CMU 11-768`，23 模块 / 138 概念）
   - 确认 `hatchling`（`packages = ["src/knowtree"]`）会将 `src/knowtree/builtin_curricula/*.json` 一并打入包内，并通过 `Path(__file__).resolve().parent / "builtin_curricula"` 加载（使用 `@functools.lru_cache` 惰性加载，避免 import 时解析 JSON）。
2. **精简 `src/knowtree/templates.py`（1,071 → ~240 行）**：
   - 删除 645 行硬编码 Python 课程字面量；
   - 保留 `OTHER_KNOWLEDGE_TEMPLATE`（空兜底树）、`CourseTemplate` / `ModuleTemplate`（或直接以标准 Spec dict + 轻量元数据对象表示）、`list_builtin_templates()`、`find_template(name_or_id)`、`build_course_from_template(template, initial_rating, *, origin=None, ceiling_mode=None)`、`build_custom_course(...)`、`validate_and_build_course_spec(spec, *, require_sources=False)`；
   - 抽取单一 `default_ceiling_mode(origin: CourseOrigin) -> CeilingMode` 辅助函数（`FULL if origin == COLD_START else EBBINGHAUS`），修复 `build_course_from_template` 在 `origin="added"` 下对 `线性代数` 仍保留 `FULL` 的不一致 Bug；
   - 删除 `build_custom_course` 仅测试用的 `tuple[str, str]` 分支（统一用 `str` 或 `Mapping`）；
   - 将 `slugify_id` / `make_unique_id` 移至 `utils.py`。

---

### Phase 5：初始化引擎、联网建树与脚本极简化

#### 5.1 `src/knowtree/curriculum_agent.py`（748 → ~220 行）
1. **去掉过重私有流式引擎，保留清晰的实时进度体验**：
   - 保留 `find_agy_binary`（简化为显式参数 / `ANTIGRAVITY_AGENTAPI_EXE` / `PATH` / `~/.gemini/bin/agy`）、`make_agy_runner`、`make_custom_cmd_runner`、`build_curriculum_prompt`、`extract_json_object_from_text`；
   - 用 **~25 行通用 NDJSON 事件摘要提取器** 替代 185 行硬编码 `agy` 私有工具名 switchboard（统一提取 `type`、`tool`/`tool_name`、`message`/`text` 关键摘要，不再维护私有工具名与参数大小写变体列表）；
   - 用 **~50 行简洁单读流 + 15 秒周期心跳** 替代 147 行双线程 + `queue.Queue` + ANSI `\r\x1b[2K` 盲文转圈引擎：所有进度行统一通过 `output_fn` 输出（绝不绕过 `output_fn` 直接写 `sys.stdout`），既清晰又不破坏测试/非 TTY 终端。
2. **自包含非交互提示词**：
   - 删除脆弱的 `_load_skill_rules` Markdown 标题切片解析器；
   - `build_curriculum_prompt` 直接使用精炼、自包含的非交互大纲构建指令模板，直接引用 `templates.py` 中的预算常量（`MAX_SPEC_MODULES`、`MAX_CONCEPTS_PER_MODULE`、`MAX_TOTAL_CONCEPTS`、`MAX_CONCEPT_NAME_LEN`），彻底消除标题改动导致的规则失效风险。
3. **修复 3 个具体缺陷**：
   - 删除冗余包装 `validate_agent_spec_file`（直接调用 `templates.validate_and_build_course_spec(raw, require_sources=True)`）；
   - `make_custom_cmd_runner` 对 `{course_name}` / `{course_id}` / `{spec_path}` 等占位符统一先做 `shlex.quote` 再格式化，修复含空格课程名断参 Bug；
   - `_parse_timeout_seconds` 遇到非法格式（如 `"abc"`、`"0"`、`"-5s"`）直接抛 `ValueError`，不再静默返回 `None`（无限超时）。

#### 5.2 `src/knowtree/onboarding.py`（1,977 → ~550 行）
1. **彻底移除第二套旧初始化系统**：
   - 删除 `build_courses_from_init_config`（含死分支 `course_ratings` / `default_rating`）和 `run_builtin_init_wizard`（-218 行）；
   - 删除重复的 `_ascii_course_id`（复用 `utils.slugify_id`）、`_now_iso`（复用 `utils.resolve_date_and_timestamp`）、`_split_csv`（复用 `utils.split_csv_tokens`）。
2. **用「磁盘产物幂等」彻底取代 `.init_state.json` 状态机与 `SIGTERM` 捕获**：
   - 删除 `CHECKPOINT_FILENAME`、`CHECKPOINT_SCHEMA_VERSION`、`checkpoint_path`、`load_checkpoint`、`save_checkpoint`、`clear_checkpoint`、`reconcile_checkpoint_state`、`format_checkpoint_summary` 及 `SIGTERM` 信号处理器；
   - 删除 `--resume` / `--restart` 参数，改为清晰正交的幂等续传规则（中断后直接重跑 `python3 scripts/init_skills.py` 即可无缝继续）：
     - Step 1（Skills / Sticky Rules / MCP）：已安装自动跳过；
     - Step 2（`config.json`）：已存在且未传 `--force-data` 时复用已有用户画像；
     - Step 3（每门计划课程 `<cid>`）：
       1. 若 `courses/<cid>.json` 已存在且未传 `--force-data` → `[已导入，跳过]`；
       2. 否则若 `data/curriculum/<cid>.json` 已存在、校验通过且未传 `--refresh-curriculum` → 直接复用归档导入（无需重跑 Agent）；
       3. 否则在 Agent 模式下调用 Agent 检索并归档至 `data/curriculum/<cid>.json` 后导入，或在 `--use-builtin` 模式下从 `builtin_curricula/*.json` 导入；
     - 始终确保 `其他知识` 兜底树存在（包括 `--config` 模式，修复原 `--config` 漏建 `其他知识` 的不一致）。
3. **拆解 495 行巨型函数 `run_onboarding` 并修 Bug**：
   - 拆分为 4 个清晰函数：`_apply_integrations(...)`（只写 1 份 Skill 安装循环，消除 3× 复制粘贴）、`_collect_plan(...)`、`_execute_imports(...)`（单一校验路径，消除 3 重校验与 3× 重复完成态块）、`_render_status(...)`（调用 `integrations.inspect_integration_status`）；
   - **修复 `--dry-run` 违规落盘 Bug**：规划阶段绝对只读，绝不在 `--dry-run` 前往 `curriculum_dir` 写任何 JSON 文件；
   - 消除不可达死分支（原 `L1158`、`L1597`）和 3 次重复 `resolve_target_dirs` 调用；
   - 精简 CLI 参数表至清晰核心集合（保留 `--target`、`--dir`、`--copy`、`--skip-skills`、`--install-sticky-rule`、`--rule-target`、`--skip-mcp`、`--install-mcp`、`--skip-data`、`--data-dir`、`--curriculum-dir`、`--force-data`、`--refresh-curriculum`、`--use-builtin`、`--non-interactive`、`--config`、`--education`、`--major`、`--focus`、`--course`、`--skip-course`、`--extra-spec`、`--model`、`--agy-bin`、`--agent-cmd`、`--agent-timeout`、`--max-retries`、`--export-viz`、`--status`、`--dry-run` 等真实必要项，去掉 `--resume`/`--restart`）。

#### 5.3 `scripts/` 与 `pyproject.toml`
- `scripts/clean_local_data.py`（513 → ~240 行）：
  - 删除与 `--mode interactions` 重复的 `--reset-interactions` 标志；
  - 调用 `knowtree.maintenance.reset_interactions`，删除手动过滤 `other_knowledge` 的补丁代码；
  - `KNOWN_DATA_FILES` 保留 `.init_state.json` 以便顺手清理老版本残留文件，但代码不再依赖它。
- `scripts/open_dashboard.py`（168 → ~45 行）：
  - 复用 `knowtree.viz.open_in_browser`（或 `knowtree.cli` 的 `export-viz --open`），消除重复逻辑；报错提示改为引导运行 `python3 scripts/init_skills.py`。
- `scripts/remove_skills.py`（245 → ~140 行）：
  - 直接复用 Phase 4 的统一 `integrations` 接口，删除手写 CSV 拆分与冗余分支。
- `pyproject.toml`：
  - 删除 `[project.optional-dependencies]` 与 `[dependency-groups]` 中重复的 `dev = ["pytest>=8.0"]`（保留 `[dependency-groups]` 即可，与 `uv sync` 保持一致）。

---

### Phase 6：看板修复（`viz.py`）与 Skill / 文档同步

#### 6.1 `src/knowtree/viz.py`
1. **修复空 `其他知识` 均分与树视图不一致 Bug**：
   - `average_mastery` 计算时仅统计 `bool(c.modules)` 的有效课程（排除空 `其他知识`，避免 `0` 分把 4 门专业课均值从 `15` 拉低到 `12`；当全部课程均为空时返回 `0`）；
   - 树视图 `renderTree()` 中：当课程为 `modules: []` 且满足当前筛选条件（非 `onlyMeasured` 且 `tier === "ALL"` 且无搜索或名称命中）时，渲染该课程的精简空态卡片（如“暂无归入的零散知识点”），使顶部 KPI 的学科数/课程数与树视图 100% 一致。
2. **清理残留**：
   - 删除 `renderReviewQueue` 中无用的 `reason: "misconception_weak"` 赋值；
   - 空态文案中 `knowtree init` 改为 `scripts/init_skills.py`；
   - 提供 `open_in_browser(path: Path) -> bool` 供 `cli.py`（`export-viz --open`）与 `scripts/open_dashboard.py` 共享；
   - 复用 `utils.iter_course_leaves` 与优化后的 `utils.summarize_changelog`。

#### 6.2 Skill 与文档同步
- **`skill/knowtree-learning/SKILL.md`**：
  - `knowtree_summary()` / `knowtree summary --json`（移除 `--compact`）；
  - `knowtree_get(paths=[...])` / `knowtree get "<p1>" "<p2>" --json`（移除 `--compact`）；
  - `knowtree review`（移除 `--format md`）；
  - `ERR_CONFIG_NOT_FOUND` 引导改为 `python3 scripts/init_skills.py`；
  - 新课添加统一引导至 `knowtree-curriculum` + `knowtree import-course`（移除 `knowtree add-course`）；
  - 明确说明 `--non-leaf-policy fallback` 仅作用于 L4+ 分组节点（重定向至 `<L4>/基础概念`），L3 2 段路径直接报错。
- **`skill/knowtree-curriculum/SKILL.md`**：
  - 统一顶部原则与 Step 3 措辞（官方目录优先，无明确目录时按概念领域组织）；
  - 移除 `knowtree add-course` 与 `knowtree init` 旧提示，改为 `knowtree import-course --builtin` / `scripts/init_skills.py`。
- **`README.md` 与 `docs/PROJECT_DEV_PLAN.md`**：
  - 同步更新 9 个 CLI 子命令清单、无 `.init_state.json` 的幂等续传说明、`builtin_curricula/*.json` 目录结构与 `maintenance.py` 模块说明。

---

## 3. 测试改造与回归覆盖清单

重构后必须同步更新并补全 `tests/` 下全部测试文件（`test_scoring.py`, `test_storage.py`, `test_cli.py`, `test_mcp.py`, `test_viz.py`, `test_scripts.py`, `test_skill.py`），**重点新增/确认以下回归用例**：

1. **模型与评分**：
   - `LeafNode(..., mastery=50, ceiling=50)` 校验 `node.stage == 5`，`to_dict()` 不含 `"stage"` 与 `"children"`；
   - `LeafNode(..., mastery=25, ceiling=25)`（非 10 倍数）直接抛 `ValueError`，彻底阻断 `IndexError`；
   - `apply_manual_set` 在 `full` 与 `ebbinghaus` 模式下均清空 `last_applied_date`，同日 `applied` → `set` → 再 `applied` 行为一致；
   - `resolve_initial_rating("²")` 与 `resolve_initial_rating("MASTERED")` 返回规范 `ValueError`；
   - `ChangelogEntry` 校验 `delta == after - before` 与严格 `bool` `created_node`。
2. **存储与维护**：
   - `maintenance.reset_interactions` 无归档 spec 走树还原时：正确剔除交互新增的 L5 分组（不压扁成永久叶子）和 `--allow-new-module` 新增的 L3 模块；`other_knowledge` 仅在 `reset_other_knowledge` 中汇报、不重复出现在 `courses_reset`；
   - `update_batch` 混用 `"其他知识/A/X"` 与 `"其他/B/Y"` 正常原子落盘且只初始化一次兜底树；
   - `_resolve_fallback_leaf_under` 正常重定向 L4 GroupNode 到 `<L4>/基础概念`，遇非法嵌套直接报 `InvalidPathError`。
3. **查询、CLI 与 MCP**：
   - `queries.build_get_payload` 批量拉取 3 个路径时，验证 `store.list_courses` 仅被调用 **1 次**（无 N+1 读盘）；
   - `queries` 单一 Schema 中所有节点均带 `node_kind`，`summary` 始终含 `modules`；
   - `cli` 验证 9 个子命令全部工作、`init`/`add-course` 已移除、`import-course --builtin` 可离线建课、`export-viz --open` 正常、单 JSON 对象 `--batch-json` 经字段校验、错误码与 MCP 统一为 `ERR_INVALID_ARGUMENT`；
   - `mcp_server` 收到非 dict `params`（如 `[]` / `"bad"` / `123`）返回 JSON-RPC `-32602` 且不崩溃；响应不再包含重复 `structuredContent`；`knowtree_get` 统一接受 `paths: [...]`。
4. **集成、模板、初始化与看板**：
   - `integrations` 卸载 Sticky Rule / MCP 后**不删除**用户 `AGENTS.md`/`GEMINI.md`/`config.toml`/`mcp_config.json` 文件，仅清理 KnowTree 区块；
   - `templates` 从 `builtin_curricula/*.json` 惰性加载 4 门忠实官方课程；`build_course_from_template(linear_algebra, 0, origin="added")` 正确使用 `ebbinghaus`；
   - `onboarding` `--dry-run`（含 `--config` 内联模块）验证绝对零磁盘写入；中断后重跑自动跳过已导入课程并复用已归档 `data/curriculum/<cid>.json`（无 `.init_state.json` 文件产生）；`--config` 自动包含 `其他知识`；
   - `curriculum_agent` `--agent-cmd` 传入 `"Learn Claude Code"` 含空格课程名时参数正确引号包裹不断裂；非法 `--agent-timeout "abc"` 抛 `ValueError`；
   - `viz` 空 `其他知识` 不拉低 `average_mastery`，且树视图渲染其空态卡片使 KPI 课程数与树视图一致。

---

## 4. 建议执行顺序与验收命令

请严格按 **Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 6 → Phase 7** 顺序推进，每个 Phase 完成后运行一次定向 `pytest` 防止错误滚雪球。全部完成后执行以下最终验收：

```bash
# 1. 全量单元测试（离线零网络）
uv run --offline pytest -q

# 2. 检查包结构与入口启动（确认无循环导入、无 __init__.py 急切重导出）
uv run --offline python -c "import knowtree, sys; assert 'knowtree.viz' not in sys.modules; print('OK:', knowtree.__version__)"

# 3. 检查内建大纲包数据全部通过权威校验
uv run --offline python -c "from knowtree.templates import list_builtin_templates; t = list_builtin_templates(); assert len(t) == 4; print([(x.course_id, len(x.modules)) for x in t])"

# 4. 检查 CLI 与 MCP 帮助/工具列表正常
uv run --offline knowtree --help
uv run --offline python -c "from knowtree.mcp_server import TOOLS; print([t['name'] for t in TOOLS])"

# 5. 统计重构后代码行数变化
wc -l src/knowtree/*.py scripts/*.py skill/*/SKILL.md
```

完成后汇报：各模块行数前后对比、已删除的冗余设计与已修复的 6 个 Bug 摘要，以及 `pytest` 全量通过结果。
