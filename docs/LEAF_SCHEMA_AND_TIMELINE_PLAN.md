# KnowTree 节点字段语义重构与变更轨迹精度升级计划（Codex 执行指南）

> **目标定位**：重构知识树叶节点（`LeafNode`）、变更日志（`ChangelogEntry`）、查询/搜索、CLI/MCP、可视化看板与伴随学习协议，解决“历史误区与普通备注混杂、缺少新学内容与学习背景记录、节点变更轨迹仅精确到天”四大体验痛点。
>
> **向后兼容政策**：**零向后兼容**（用户已明确表示后续会自行重置整棵知识树，且仓库 `AGENTS.md` 规定替换即删除 / Zero Parallel Paths）。彻底删除旧 `LeafNode.notes`、`ReviewItem.notes`、`SearchHit.notes` 及“历史误区与备注”展示，严禁保留任何兼容别名或 `from_dict` 回退分支。

---

## 0. 执行红线（Codex 必须严格遵守）

1. **严格遵守仓库根目录 `AGENTS.md`**：
   - 替换即删除，禁止保留 `notes` 兼容壳或双套字段；
   - 不为旧测试保留过渡层，直接同步更新全部测试；
   - 清理由此产生的全部死代码、未用导入、孤立常量与过时说明；
   - 最终汇报中必须附一行“本次已删除的旧路径/死代码”。
2. **零第三方运行时依赖**：`pyproject.toml` 保持 `dependencies = []`。
3. **严禁触碰真实用户目录与外部文档**：不修改 `~/.knowtree/`、`~/.codex/`、`~/.gemini/`、`~/.claude/`、仓库根目录 `我的信息.md` 与 `docs/KNOWTREE_*_SKILL_ZH.md`。
4. **验收标准**：全部阶段完成后 `uv run --offline pytest -q` 必须 **100% 通过**（零 skipped / xfail 掩盖失败），暂不自动 `git commit`。

---

## 1. 核心数据语义契约（新 Schema 规范）

### 1.1 `LearningEntry`（成对存储“新学内容”与“知识点背景”）
在 `src/knowtree/models.py` 新增冻结数据类：
```python
@dataclass(frozen=True)
class LearningEntry:
    at: str                    # 精确到分钟："YYYY-MM-DD HH:MM"
    content: str | None = None # 新学内容（可选，简短 <= 1 句，概括本次具体学到的机制/要点）
    context: str | None = None # 知识点背景（可选，短标签，如 "CLM 论文"、"ContextBench"）
```
- **校验不变量**：
  - `at` 必须是非空字符串，严格匹配 `YYYY-MM-DD HH:MM` 且能通过 `datetime.strptime(at, "%Y-%m-%d %H:%M")` 校验；
  - `content`、`context` 若为非 `None` 则校验为 `str` 并 `strip()`，纯空白归一化为 `None`；
  - **`content` 与 `context` 至少一个非空**（否则抛 `ValueError`）。
- **序列化**：`to_dict()` 固定返回 `{"at": self.at, "content": self.content, "context": self.context}`；`from_dict(data)` 严格还原。

### 1.2 `LeafNode`（彻底替换 `notes`）
- **删除** `notes: list[str]`；
- **新增**两个高信噪比语义字段：
  - `misconceptions: list[str] = field(default_factory=list)` —— **历史误区**（仅当原始认知信号为 `misconception` 时写入）；
  - `learned_entries: list[LearningEntry] = field(default_factory=list)` —— **新学内容与背景**（成对保存，供看板展示与 AI `knowtree_get` 跨背景类比讲解）。
- **`has_history` 属性**：
  ```python
  return (
      self.evidence_count > 0
      or bool(self.misconceptions)
      or bool(self.learned_entries)
      or self.last_seen_at is not None
      or self.last_applied_date is not None
  )
  ```
- **`to_dict()` / `from_dict()`**：
  - 仅输出/读取 `misconceptions` 与 `learned_entries`（列表元素经 `LearningEntry.to_dict()` / `LearningEntry.from_dict()` 序列化）；
  - **不输出也不兼容读取旧 `"notes"` 字段**。

### 1.3 `TransitionResult` & `ChangelogEntry`
- 两者均新增可选字段：
  - `learned: str | None = None`（本次新学内容）
  - `context: str | None = None`（本次知识点背景）
- `ChangelogEntry.note` 保留作为事件附注（`misconception` 必填误区说明；手动 `set` 可填纠偏理由；`unfamiliar`/`applied` 可选），**但普通 `unfamiliar`/`applied` 的 `note` 只停留在变更轨迹 `ChangelogEntry.note`，不再污染节点字段**。
- `ChangelogEntry.__post_init__`：对非 `None` 的 `learned` / `context` 校验为 `str` 并做空白归一化（纯空白转为 `None`）；`to_dict()` / `from_dict()` 完整持久化 `learned`、`context`。

---

## 2. 分阶段详细改造清单

### Phase 1：模型、评分与工具层（`models.py` / `scoring.py` / `utils.py`）

1. **`src/knowtree/utils.py`**：
   - 新增时间格式化辅助 `format_timestamp_minute(timestamp: str | None, fallback_date: str = "") -> str`：
     - 解析 ISO 时间戳（`datetime.fromisoformat(timestamp)`）并返回 `dt.strftime("%Y-%m-%d %H:%M")`；若 `timestamp` 为空或非法则回退 `fallback_date`。
   - 将 `_WEAK_NOTE_MAX_MASTERY` 重命名为 `_WEAK_MISCONCEPTION_MAX_MASTERY: int = 60`。
   - 更新 `is_weak_leaf(leaf: LeafNode) -> bool`：
     ```python
     return leaf.is_measured and (
         leaf.mastery <= _SUMMARY_WEAK_MAX_MASTERY
         or (leaf.mastery < _WEAK_MISCONCEPTION_MAX_MASTERY and bool(leaf.misconceptions))
     )
     ```
2. **`src/knowtree/models.py`**：
   - 按第 1 节实现 `LearningEntry`，重构 `LeafNode`、`TransitionResult`、`ChangelogEntry`；
   - 清理旧 `LeafNode.notes` 的全部定义与校验代码。
3. **`src/knowtree/scoring.py`**：
   - 删除 `_append_note`，改为 `_append_unique_text(items, text)` 与 `_append_learning_entry(entries, entry)`（按 `(entry.content, entry.context)` 精确去重，避免同内容同背景重复刷屏）；
   - `apply_signal(...)` 新增可选关键字参数 `learned: str | None = None`、`context: str | None = None`：
     - 对 `note`、`learned`、`context` 统一清洗（非 `None` 非字符串抛 `TypeError`，去首尾空白，空串转 `None`）；
     - **历史误区写入精确条件**：
       - **仅检查原始信号 `resolved_signal == Signal.MISCONCEPTION`**（**不要**用降级后的 `effective_signal`！确保 0 分节点首次暴露误区时，虽评分信号降级为 `unfamiliar` 落于 `10` 分，但该误区仍准确写入 `node.misconceptions`）；
       - 若 `resolved_signal == Signal.MISCONCEPTION and cleaned_note is not None`，调用 `_append_unique_text(node.misconceptions, cleaned_note)`；
       - 原始信号为 `UNFAMILIAR` 或 `APPLIED` 时，**绝不写入** `node.misconceptions`。
     - **新学内容与背景写入精确条件**：
       - 只要 `cleaned_learned is not None or cleaned_context is not None`，就构造 `LearningEntry(at=format_timestamp_minute(timestamp_str, today_str), content=cleaned_learned, context=cleaned_context)` 并调用 `_append_learning_entry(node.learned_entries, entry)`；
       - 即使当次触发 `DAILY_CAP_REACHED` / `COOLDOWN_ACTIVE` / `COOLDOWN_ANCHORED`（分数未变），只要用户在本次对话确实有实质新学内容，也保留记录不静默丢失。
     - `TransitionResult` 透传 `learned=cleaned_learned`、`context=cleaned_context`。

---

### Phase 2：存储、维护、复习与查询层（`storage.py` / `maintenance.py` / `review.py` / `queries.py`）

1. **`src/knowtree/storage.py`**：
   - L4 叶子升格为 `GroupNode` 时（`_resolve_writable_leaf_slot` 中构造 `<L4>/基础概念`）：同步迁移 `misconceptions=list(found_child.misconceptions)` 与 `learned_entries=list(found_child.learned_entries)`（替换原 `notes=...`）；
   - `update_node(...)` 新增可选参数 `learned: str | None = None`、`context: str | None = None` 并透传给 `apply_signal`；
   - `update_batch(...)` 从每条 event 读取 `event.get("learned")`、`event.get("context")` 并透传给 `apply_signal`；
   - `_mutate_course_in_memory(...)` 将 `transition.learned`、`transition.context` 写入 `ChangelogEntry`（`UpdateOutcome.to_dict()` 自动继承）。
2. **`src/knowtree/maintenance.py`**：
   - 核查 `_leaf_has_interaction`（已通过 `leaf.has_history` 覆盖 `misconceptions` 与 `learned_entries`）及树还原逻辑（新建 `make_leaf(...)` 默认 `misconceptions=[]`、`learned_entries=[]`），确保交互重置完整清空这两项。
3. **`src/knowtree/review.py`**：
   - `ReviewItem.notes` 替换为 `misconceptions: list[str]`；`to_dict()` 输出 `"misconceptions"`，`build_review_report` 从 `leaf.misconceptions` 取值。
4. **`src/knowtree/queries.py`**：
   - **`SearchHit` 与 `search_nodes`**：
     - 将 `SearchHit.notes` 替换为 `misconceptions: list[str]` 与 `learned_entries: list[dict[str, Any]]`；
     - `matched_in` 类型更新为 `Literal["name", "id", "misconception", "learned", "context"]`；
     - `visit()` 对叶子节点构造搜索字段：`name`、`id`、每条 `misconception`、每条 `learned_entry.content`（`"learned"`）与 `learned_entry.context`（`"context"`）——使得搜索 `"CLM"` 背景标签或新学要点都能直接命中！
   - **`_select_recent_weak_nodes`**：将 `"note"` 替换为 `"misconception": rec.leaf.misconceptions[-1]`（仅当 `rec.leaf.misconceptions` 非空）。
   - **`_serialize_node`（`knowtree_get`）**：
     - 将 `"notes": list(node.notes)` 替换为：
       ```python
       "misconceptions": list(node.misconceptions),
       "learned_entries": [entry.to_dict() for entry in node.learned_entries],
       ```
     - 同时确保当 `node.has_history` 为 True 时（例如某叶子有 `learned_entries` 或 `misconceptions`）也能输出这些字段。

---

### Phase 3：CLI 与 MCP 适配（`cli.py` / `mcp_server.py`）

1. **`src/knowtree/cli.py`**：
   - `update` 子命令新增 `--learned` 与 `--context` 可选参数，并透传给 `store.update_node(...)`；
   - `_load_batch_events` 校验：若单条事件提供 `note` / `learned` / `context` 且非 `None`，必须为 `str`；
   - `_render_get_text`：
     - 展示 `misconceptions`（`误区: ...`）与 `learned_entries`（`新学 [背景] (YYYY-MM-DD HH:MM): 内容`，无背景时省略 `[背景]`）；删除旧 `data.get("notes", [])`；
   - `_cmd_search`：优先展示最新 `misconceptions` 或最新 `learned_entries` 提示（删除旧 `item["notes"]`）；
   - `_cmd_review`：Markdown 清单改为展示 ` — 历史误区：{item.misconceptions[-1]}`（删除旧 `备注：`）；
   - `_cmd_history`：每条记录展示精确到分钟的时间（如 `13:18`），并依次附带 `[背景]`、`新学：...`、`note`（如有）。
2. **`src/knowtree/mcp_server.py`**：
   - `knowtree_update` 的 `events[].properties` 新增 `"learned": _STRING` 与 `"context": _STRING`（保持 `additionalProperties: False`）；
   - `call_tool` 对 `knowtree_update` 中每条事件的 `note`、`learned`、`context` 校验：非 `None` 时必须为 `str`（否则抛 `TypeError` 返回 `ERR_INVALID_ARGUMENT`）。

---

### Phase 4：可视化看板升级（`src/knowtree/viz.py`）

1. **Python 数据组装**：
   - `_serialize_tree_node` 与 `weak_leaves` 中删除 `"notes"`，改为：
     - `"misconceptions": list(node.misconceptions)`
     - `"learned_entries": [entry.to_dict() for entry in node.learned_entries]`
   - 更新文件顶部模块 docstring（移除过时的“备注”措辞）。
2. **内联 CSS / JS 渲染升级**：
   - **时间精度到小时分钟（需求 4）**：
     - 新增纯 JS 辅助函数：
       - `formatDateTimeMinute(ts, fallbackDate)`：从 ISO 字符串（如 `"2026-12-14T13:18:12+08:00"`）提取 `YYYY-MM-DD HH:MM`（正则 `/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/`），无匹配时回退 `fallbackDate`；
       - `formatTimeMinute(ts)`：提取 `HH:MM`（无匹配返回 `""`）。
     - **节点专属变更轨迹（`openLeafDrawer`）**：头部时间由 `esc(h.date)` 改为 `esc(formatDateTimeMinute(h.timestamp, h.date))`（精确展示 `YYYY-MM-DD HH:MM`）；每条轨迹若含 `h.context` 渲染紧凑背景标签，若含 `h.learned` 渲染 `新学：...`，若含 `h.note` 渲染附注/误区说明。
     - **View 3 按天变更日志时间轴（`renderTimeline`）**：每条日志同步显示 `HH:MM`（若有），并渲染 `e.context` / `e.learned` / `e.note`。
   - **抽屉详情重构（需求 1、2、3）**：
     - 将原 `<h3>历史误区与备注</h3>` 替换为两个独立清晰区块：
       1. **`<h3>历史误区</h3>`**：仅渲染 `leaf.misconceptions`；为空时显示 `"暂无历史误区记录。"`；
       2. **`<h3>新学内容与背景</h3>`**：倒序渲染 `leaf.learned_entries`，每条清晰呈现 `context` 背景标签（轻量胶囊样式，如 `.context-tag`）、`content` 新学内容与 `at`（`YYYY-MM-DD HH:MM`）；为空时显示 `"暂无新学内容记录。"`。
   - **树视图卡片与实时搜索**：
     - 搜索框 placeholder 更新为 `"搜索学科、课程、模块、知识点、历史误区、新学内容或学习背景..."`；
     - `leafMatches` 同步匹配 `leaf.misconceptions` 以及每条 `leaf.learned_entries` 的 `content` 与 `context`；
     - `.leaf-row` 副标题预览：有 `misconceptions` 时展示 `误区：<最新误区>`，否则若有 `learned_entries` 展示 `新学：[<背景>] <内容>`；
     - View 4 `renderReviewQueue` 副标题改为展示 `item.misconceptions`（`误区：...`）。

---

### Phase 5：Skill、Sticky Rule、MCP 指令与文档同步

1. **`skill/knowtree-learning/SKILL.md`**（保持 `80..120` 行预算）：
   - **Step 2 信号表与字段约定**：
     - `note`：`misconception` **必填**（1 句简述误区，自动写入节点「历史误区」）；`unfamiliar` / `applied` 可选（仅记变更轨迹，绝不写入节点历史误区）；
     - `learned`（**可选，极简 ≤ 1 句**）：仅当本轮对话中用户对当前知识点有**实质新学内容**时填写，概括具体学到的机制/要点（如 `"将对话上下文镜像为可编辑文件并跨轮同步"`）；纯巩固或无新增要点时省略，禁止强凑废话；
     - `context`（**可选，极短背景标签**）：仅在有明确学习背景/载体时填写（如 `"CLM 论文"`、`"ContextBench"`、`"KnowTree 调试"`）。
   - **Step 3 自适应讲解**：补充引导 AI 结合 `misconceptions`（温和提示历史踩坑）与 `learned_entries`（复用用户熟悉的 `context` 做类比，跳过已学 `content` 直讲新机制）。
   - **Step 5 `--batch-json` 示例**：补充展示 `learned` 与 `context` 字段（确保 `tests/test_skill.py` 执行该示例 100% 通过）。
2. **`src/knowtree/integrations.py`**：
   - 更新 `COMPANION_PROTOCOL_INSTRUCTIONS`（同时服务 Sticky Rules 与 MCP `initialize.instructions`）：简明加入“仅 `misconception` 写入历史误区；有实质新学内容时可选附带简短 `learned`（≤ 1 句）与 `context`（短背景标签）”。
3. **`src/knowtree/mcp_server.py`**：
   - `knowtree_update` 工具 `description` 简短提及可选 `learned` / `context`。
4. **`README.md` & `docs/PROJECT_DEV_PLAN.md`**：
   - 更新 `courses/<course_id>.json` Schema（`misconceptions`、`learned_entries` 替代 `notes`）、`changelog.jsonl` Schema（增加 `learned`、`context`）、CLI/MCP 参数及看板描述。

---

## 3. 测试改造与回归覆盖清单

同步更新全部 7 份测试文件，删除所有旧 `.notes` / `"notes"` 依赖，并重点补齐以下回归测试：

1. **`tests/test_scoring.py`**：
   - `LearningEntry` 校验：`at` 格式非法抛 `ValueError`；`content` 与 `context` 同时为空抛 `ValueError`；空白自动 strip 为 `None`；
   - `unfamiliar` 带 `note` 时 **不写入** `node.misconceptions`，只保留在 `TransitionResult.note`；
   - `misconception` 在 `base > 0` 与 **`base == 0`（评分降级为 `unfamiliar`）** 下均正确写入 `node.misconceptions` 并去重；
   - `learned` / `context` 均可选：都为 `None` 时 `node.learned_entries == []`；仅填其一或全填时正确写入精确到分钟的 `LearningEntry`；相同 `(content, context)` 去重不重复追加；同日防刷 `DAILY_CAP_REACHED` 但带新 `learned` 时仍记录到 `node.learned_entries`；
   - `LeafNode.to_dict()` 不含 `"notes"`，仅含 `"misconceptions"` 与 `"learned_entries"`；
   - `is_weak_leaf`：仅有 `unfamiliar` 变更（无 `misconceptions`）的 `30` 分节点返回 `False`，有 `misconceptions` 的 `40` 分节点返回 `True`。
2. **`tests/test_storage.py`**：
   - L4 叶子升格为 `GroupNode` 时，`<L4>/基础概念` 完整保留原有 `misconceptions` 与 `learned_entries`；
   - `update_node` 与 `update_batch` 正确持久化并回读 `learned` / `context`；
   - `maintenance.reset_interactions` 将已交互叶子的 `misconceptions` 与 `learned_entries` 全部清空还原。
3. **`tests/test_cli.py` & `tests/test_mcp.py`**：
   - CLI `knowtree update --learned ... --context ...` 及 `--batch-json` 带 `learned`/`context` 正常写入与校验（非法非字符串抛 `ERR_INVALID_ARGUMENT`）；
   - `knowtree get` 返回 `misconceptions` 与 `learned_entries`，文本模式正常渲染；
   - `knowtree search` 能分别命中 `misconception`、`learned`、`context`（如搜索 `"CLM"`），并返回准确 `matched_in`；
   - `knowtree history` 文本模式包含 `HH:MM` 时间以及 `context` / `learned`；
   - MCP `knowtree_update` 正常处理 `learned`/`context`，拒绝非字符串 `learned`/`context`。
4. **`tests/test_viz.py`**：
   - 用系统 `jsc`（若存在）实际执行导出 HTML 中的内联 JS，覆盖：
     - `openLeafDrawer`：产出 `<h3>历史误区</h3>`、`<h3>新学内容与背景</h3>`（含背景标签 + 新学内容 + `YYYY-MM-DD HH:MM`）和 `<h3>节点专属变更轨迹</h3>`（时间精确到 `YYYY-MM-DD HH:MM`），且**不含**旧标题 `"历史误区与备注"`；
     - `renderTree`：搜索 `"CLM"`（背景标签）和搜索新学内容关键词均可命中节点，搜索不存在词显示 `empty-state`；
     - `renderTimeline`：包含精确到分钟的时间 `HH:MM` 与 `context`/`learned`；
     - XSS 载荷放在 `misconceptions`、`learned`、`context` 中均被安全转义。
5. **`tests/test_skill.py`**：
   - `SKILL.md` 仍满足 `80..120` 行预算，包含 `misconceptions` / `learned` / `context` 契约，且内置 `--batch-json` 示例执行通过。

---

## 4. 最终验收命令

全部 Phase 完成后运行：
```bash
# 1. 全量单元测试
uv run --offline pytest -q

# 2. 确认全仓无旧 LeafNode/ReviewItem/SearchHit `.notes` 残留
grep -rn "\.notes\b\|\"notes\"\|'notes'\|历史误区与备注" src/ scripts/ skill/ tests/ README.md docs/PROJECT_DEV_PLAN.md || true

# 3. 冒烟验证 CLI 参数与 MCP Schema
uv run --offline knowtree update --help
uv run --offline python -c "from knowtree.mcp_server import TOOLS; upd = next(t for t in TOOLS if t['name']=='knowtree_update'); props = upd['inputSchema']['properties']['events']['items']['properties']; assert 'learned' in props and 'context' in props; print('MCP OK:', sorted(props))"
```

完成后汇报：改动摘要、测试结果，以及按 `AGENTS.md` 要求的“本次已删除的旧路径/死代码”（暂不自动 `git commit`，待用户验收）。
