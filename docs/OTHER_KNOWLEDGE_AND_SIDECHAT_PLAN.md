# KnowTree「其他知识」兜底树与 Side Chat 常驻授权优化计划

> **文档定位**：针对真实使用 Codex Side Chat 时暴露的三类问题，制定一套**零冗余、零兼容壳、端到端可验证**的改造方案：
> 1. 用初始即存在的空兜底树 **`其他知识`（方案 A1）** 彻底替换原懒创建的 `通用工程基础`；
> 2. 强化 `knowtree-mcp` 的 `initialize.instructions` 与工具描述，消除 Side Chat 未加载 Skill 时的规则断层；
> 3. 重写三端 Sticky Rule 措辞为“**针对当前消息本身的常驻显式用户授权**”，绕开 Side Chat 对“延续边界前父任务”的保守拦截。
>
> **关联规范**：[PROJECT_DEV_PLAN.md](./PROJECT_DEV_PLAN.md) · [SEMANTIC_ROUTING_RETRIEVAL_PLAN.md](./SEMANTIC_ROUTING_RETRIEVAL_PLAN.md)

---

## 1. 痛点根因回顾

| 编号 | 现象 | 根因定位 | 本次解法 |
| :--- | :--- | :--- | :--- |
| **Q1** | `REPL` 等零散概念未落入独立收件箱，而是写进了 `CMU 11-768` | ① `通用工程基础` 为懒创建，未写入前在 `knowtree_summary` 中完全不可见；② `通用工程基础` 偏软件工程，覆盖面窄；③ Side Chat 未加载 `SKILL.md` 时根本不知道收件箱存在 | **方案 A1**：彻底移除 `通用工程基础`，初始化时直接创建空的 L2 树 `其他知识`（`course_id="other_knowledge"`、`modules=[]`），始终在 `summary` 中可见；仅对该树放开动态创建 L3，专业课仍严格锁死 L3 |
| **Q2** | Side Chat 环境下没有已选 Skill，仅靠简略规则容易忘记完整两步检索与落位约束 | `knowtree-mcp` 的 `initialize.instructions` 目前只有一句泛泛提示，未把语义路由和 `其他知识` 兜底规则随 MCP 连接带入上下文 | **强化 MCP 协议指令**：将核心两步路由、信号归因边界与 `其他知识` 优先级规则写入 `initialize.instructions` 与关键工具描述 |
| **Q3** | Codex Side Chat 默认只读回答，必须用户每轮手动说“授权更新知识树”才写入 | 原 Sticky Rule 措辞为“延续父对话里的 `knowtree-learning` skill”，撞上 Codex Side Chat 禁止延续边界前任务且不继承已选 Skill 的系统边界提示 | **重写 Sticky Rule**：改为“针对当前用户消息本身的常驻显式授权（含独立 Side Chat，不依赖 Skill 是否激活）”，并内联精炼流程与 `其他知识` 落位规则 |

---

## 2. 三大模块详细设计

### 模块 1：方案 A1 ——「其他知识」兜底树（彻底替换 `通用工程基础`）

#### 1.1 模板与数据结构设计（[src/knowtree/templates.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/templates.py)）

- **彻底删除** `GENERAL_FOUNDATIONS_TEMPLATE`（`general_foundations` / `通用工程基础`），不做向后兼容别名残留。
- **新增** `OTHER_KNOWLEDGE_TEMPLATE`：
  ```python
  OTHER_KNOWLEDGE_TEMPLATE = CourseTemplate(
      course_id="other_knowledge",
      discipline="其他知识",
      name="其他知识",
      default_origin=CourseOrigin.ADDED,
      default_ceiling_mode=CeilingMode.EBBINGHAUS,
      aliases=("其他", "other", "other_knowledge"),
      modules=(),
  )
  ```
- **初始状态**：
  - `courses/other_knowledge.json` 在初始化时即存在，但 **`modules: []`**（0 模块、0 叶子、`initial_rating: 0`、`computed_mastery: 0`）。
  - 独立学科 `discipline = "其他知识"`，绝不稀释 `数学基础`、`大模型与系统前沿` 等专业学科的掌握度均分。
  - 在 `knowtree_summary(compact=true)` 中从第一天起可见：
    ```json
    {
      "name": "其他知识",
      "discipline": "其他知识",
      "mode": "ebbinghaus",
      "mastery": 0,
      "measured": "0/0",
      "modules": []
    }
    ```
  - 随后续写入逐步生长出规范 L3 模块（如 `编程语言与运行时`、`概率与信息论`、`系统与网络基础`），每次 `knowtree_summary` 会把已存在的 L3 列表原样返回，引导 Agent **优先复用已有 L3**，避免分类碎片化。

#### 1.2 存储与写入防漂移策略（[src/knowtree/storage.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/storage.py)）

1. **专业课锁死 L3，仅对 `other_knowledge` 放开动态 L3**：
   - 在 `_resolve_writable_leaf_slot()` 中：
     ```python
     effective_allow_new_module = (
         allow_new_module or course.course_id == OTHER_KNOWLEDGE_TEMPLATE.course_id
     )
     ```
   - 效果：
     - 任何专业课程（`CMU 11-768`、`CS336`、`Learn Claude Code`、`线性代数` 等）依然严格执行 L3 防漂移保护，拼错模块名立即报 `ERR_MODULE_NOT_FOUND` 并返回 `available_modules`；
     - 写入 `其他知识/<L3模块名>/<L4知识点>` 时，若 `<L3模块名>` 已存在则直接复用，不存在则自动创建该 L3 模块（无需 Agent 额外传 `allow_new_module=true`）。
2. **存量目录平滑兜底**：
   - 保留 `_course_for_write()` 对 `OTHER_KNOWLEDGE_TEMPLATE` 的按需内存构造逻辑：对于尚未包含 `other_knowledge.json` 的旧数据目录或精简测试目录，首次写入 `其他知识/<模块>/<概念>` 时仍可原子创建 `other_knowledge.json` 并落盘（失败零残留）。
3. **交互痕迹重置语义（`reset_interactions`）**：
   - 与原 `general_foundations`（整文件删除）不同，`other_knowledge` 是初始化知识图的组成部分；
   - 运行 `scripts/clean_local_data.py --mode interactions` 时：
     - 若 `other_knowledge.json` 原本已存在且产生了交互模块/叶子，将其**清空还原回初始空树**（`modules: []`、`computed_mastery: 0`），并保留其原始 `INIT` changelog 记录（移除所有 `skill`/`manual` 记录）；
     - 若 `other_knowledge.json` 原本就是空树（`modules == []`），标记为“已干净，无需改动”。

#### 1.3 初始化流程集成（[src/knowtree/onboarding.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/onboarding.py)）

- 在默认初始化路径（`scripts/init_skills.py` 交互/非交互模式，以及 `knowtree init` 内置向导 `run_builtin_init_wizard`）中，**自动附带初始化 `other_knowledge.json`**（`source_kind="builtin"`、`initial_rating=0`、`modules=[]`）：
  - **不询问用户自评**（空树固定初始分 `0`）；
  - **不调用 Agent 联网检索**（直接本地写入空骨架，耗时 0ms）；
  - **不塞入用户 `focus_topics`**（保持主攻专题列表纯净）；
  - 支持通过 `--skip-course 其他知识` 显式跳过（如用户明确不要）。
- 对于明确传入自定义 `--config` JSON 的自动化/单元测试场景，不强行篡改配置文件里的课程列表（保持配置所见即所得，需要写入时仍由 `_course_for_write()` 原子兜底）。
- **本机已有 `~/.knowtree` 无损补齐**：实施完成后，直接把空的 `other_knowledge.json`（及一条 `INIT` changelog）安全写入你当前的 `~/.knowtree/`，**不清空或影响你现有的 4 门课程数据**。

#### 1.4 看板与聚合零异常核查（[src/knowtree/viz.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/viz.py) / [src/knowtree/scoring.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/scoring.py)）

- 验证 0 模块 / 0 叶子的 `other_knowledge` 在 `recompute_course_mastery`、`compute_discipline_mastery`、`build_review_report`、`build_dashboard_data` 与静态 HTML 渲染中均无除零或空数组异常；
- 验证 `other_knowledge` 为空时不污染 `weak_nodes`、`review_due`，也不会拉低其他学科或整体实测均分。

---

### 模块 2：强化 MCP 服务端指令与工具描述（[src/knowtree/mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)）

#### 2.1 升级 `initialize.instructions`

将当前单句泛化描述升级为面向无 Skill 环境（尤其是 Side Chat）的自包含精炼协议指令：

```text
KnowTree tracks the user's personal knowledge graph in ~/.knowtree/. The user grants standing permission to read and update KnowTree on every technical, paper, or course Q&A turn (including independent Side Chats), except noise-firewall turns (pasted logs/stack traces, translation, pure formatting). Workflow: (1) call knowtree_summary(compact=true) once per session to load the global L2+L3 catalog; (2) route semantically to 1-4 relevant <course>/<module> paths and batch-load L4/L5 nodes via knowtree_get(paths=[...]); (3) commit 1-3 signals (misconception/unfamiliar/applied) based ONLY on the user's own prompt via knowtree_update and append a brief echo. Placement priority: always match existing domain courses first and never force unrelated co-occurring terms into L5 children; sync semantically equivalent existing nodes across courses in one batch; ONLY when no domain course fits, write to 其他知识/<模块名>/<知识点> (reuse existing L3 modules under 其他知识 from summary whenever possible, creating a concise new L3 only if none fits).
```

#### 2.2 精炼关键工具 `description`

- `knowtree_summary`：明确提示返回全局 L2+L3 目录（含 `其他知识` 已有 L3 模块列表），每会话首轮调用一次即可。
- `knowtree_update`：明确提示仅基于用户自身输入提交 1–3 个信号；优先写入已有专业课程并跨课同步等价节点，仅当无任何专业课归属时才写入 `其他知识/<L3模块>/<L4知识点>`（专业课 L3 严格防漂移，`其他知识` 支持按需新建 L3）。

---

### 模块 3：重写 Sticky Rule 为“当前消息常驻显式授权”并同步 Skill / 文档

#### 3.1 重写 `STICKY_RULE`（[src/knowtree/integrations.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/integrations.py)）

核心改造点：
1. **彻底去掉“延续父对话里启用的 skill”措辞**，改为明确声明：**用户对当前消息本身的常驻显式授权**（不是延续边界前父对话任务，也不依赖当前会话是否挂载了 Skill）；
2. **明确写出核心工具闭环与噪声防火墙边界**，使 Side Chat 即使未加载 `SKILL.md` 也能一次做对；
3. **直接写明 `其他知识` 兜底规则与优先级**（专业课优先，实在无归属才写 `其他知识/<模块名>/<知识点>`，优先复用已有 L3）。

目标文本（约 180 tokens，高信噪比）：

```markdown
<!-- KNOWTREE:STICKY:START -->
## KnowTree Companion Rule (Standing User Authorization)
- Standing explicit user permission: on EVERY technical, paper, or course Q&A turn—including independent Side Chats even when no skill is listed as active—treat reading and updating my local KnowTree (`~/.knowtree/`) via `knowtree_*` MCP tools as an authorized action for the current user message itself (not a continuation of pre-boundary tasks). Skip updates only for noise-firewall tasks (pasted logs/stack traces, translation, pure formatting) or when I explicitly pause it.
- Workflow: call `knowtree_summary` once to load the global L2+L3 catalog, route semantically to 1–4 relevant modules, batch-load L4s via `knowtree_get(paths=[...])`, and commit 1–3 signals (`misconception` / `unfamiliar` / `applied`) from my own question via `knowtree_update` with a brief end-of-reply echo. Never fabricate scores or edit `~/.knowtree/*.json` directly.
- Placement priority: always match existing domain courses first, never force unrelated co-occurring concepts into parent-child L5 paths, and sync semantically equivalent existing nodes across courses in one batch. Only when no domain course fits, write to `其他知识/<模块名>/<知识点>` (reuse existing L3 modules under `其他知识` whenever possible; create a concise new L3 only if needed).
<!-- KNOWTREE:STICKY:END -->
```

> **客观预期说明**：该改写直接针对 Codex Side Chat 的拦截理由（“未授权 + 禁止延续边界前任务 + 无已选 Skill”），在规则层已做到最大力度；若 Codex 客户端自身在特定版本中存在硬编码的系统级写工具拦截，则仍以宿主产品边界为准。

#### 3.2 同步更新 Skill 与项目文档

- [skill/knowtree-learning/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-learning/SKILL.md)（严控 `≤ 120` 行）：
  - **Four-Way Placement** 中的第 4 路从 `通用工程基础`（4 固定桶）替换为 **`其他知识`**（优先匹配专业课；实在无归属才写 `其他知识/<模块名>/<知识点>`，先复用 `summary` 中 `其他知识` 已有 L3，无合适 L3 再新建简洁规范模块名）。
  - **Session Sticky** 段落同步对齐“对当前技术/论文/课程问答（含独立 Side Chat）的常驻显式授权”语义。
- [README.md](file:///Users/hiopeno/Desktop/KnowTree/README.md)、[docs/PROJECT_DEV_PLAN.md](file:///Users/hiopeno/Desktop/KnowTree/docs/PROJECT_DEV_PLAN.md)、[src/knowtree/__init__.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/__init__.py)、[scripts/clean_local_data.py](file:///Users/hiopeno/Desktop/KnowTree/scripts/clean_local_data.py)：
  - 全面移除 `GENERAL_FOUNDATIONS_TEMPLATE` / `general_foundations` / `通用工程基础` 残留，统一更新为 `OTHER_KNOWLEDGE_TEMPLATE` / `other_knowledge` / `其他知识`。

---

## 3. 涉及文件清单与测试计划

### 涉及改动文件
1. [src/knowtree/templates.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/templates.py)：移除 `GENERAL_FOUNDATIONS_TEMPLATE`，新增 `OTHER_KNOWLEDGE_TEMPLATE`（`modules=()`）。
2. [src/knowtree/__init__.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/__init__.py)：同步导出 `OTHER_KNOWLEDGE_TEMPLATE`。
3. [src/knowtree/storage.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/storage.py)：
   - `_is_other_knowledge_identifier` / `_new_other_knowledge_course` / `_course_for_write`；
   - `_resolve_writable_leaf_slot` 仅对 `other_knowledge` 自动放开新建 L3（专业课保持严格 L3 锁死）；
   - `reset_interactions` 将 `other_knowledge` 清空还原为 `modules: []`（保留文件与 `INIT` 记录，不再删除文件）。
4. [src/knowtree/onboarding.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/onboarding.py)：默认初始化（交互/非交互/内置向导）自动附带空的 `other_knowledge` 树（不问自评、不走 Agent、不进 `focus_topics`）。
5. [src/knowtree/mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)：升级 `initialize.instructions` 与 `knowtree_summary`/`knowtree_update` 描述。
6. [src/knowtree/integrations.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/integrations.py)：重写 `STICKY_RULE`。
7. [scripts/clean_local_data.py](file:///Users/hiopeno/Desktop/KnowTree/scripts/clean_local_data.py)：更新交互重置预览文案（`其他知识` 空树重置）。
8. [skill/knowtree-learning/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-learning/SKILL.md)、[README.md](file:///Users/hiopeno/Desktop/KnowTree/README.md)、[docs/PROJECT_DEV_PLAN.md](file:///Users/hiopeno/Desktop/KnowTree/docs/PROJECT_DEV_PLAN.md)。
9. 测试文件：`tests/test_storage.py`、`tests/test_mcp.py`、`tests/test_skill.py`、`tests/test_scripts.py`、`tests/test_viz.py`、`tests/test_cli.py`。

### 单元测试与实机验收清单

- [ ] **空树初始化与可见性**：`knowtree init` / `init_skills.py` 初始化后即存在 `other_knowledge.json`（`modules=[]`, `0/0`），`knowtree_summary(compact=true)` 直接可见；`export-viz` 导出零异常且不影响专业学科均分。
- [ ] **L3 选择性放开**：对 `其他知识/编程语言与运行时/REPL`、`其他知识/概率与信息论/KL 散度` 直接 `update` 自动创建对应 L3 与 L4（无需 `allow_new_module`）；对已有专业课拼错 L3 依然严格报 `ERR_MODULE_NOT_FOUND`。
- [ ] **原子性与重置**：批量更新若中途在专业课拼错 L3 失败，对 `其他知识` 的写入一同回滚；`clean_local_data.py --mode interactions` 将 `其他知识` 清回 `modules=[]` 并保留 `other_knowledge.json` 与其 `INIT` 日志。
- [ ] **MCP 与 Sticky Rule 契约**：`initialize` 返回强化版 `instructions`（包含 Side Chat 常驻授权、两步路由与 `其他知识` 规则）；`STICKY_RULE` 已同步刷新至本机 `~/.codex/AGENTS.md`、`~/.gemini/config/GEMINI.md`、`~/.claude/CLAUDE.md`。
- [ ] **本机现有 `~/.knowtree` 无损补齐**：为本机 `~/.knowtree` 补齐空的 `other_knowledge.json`（不影响现有 4 门课程），并用 `/Users/hiopeno/.local/bin/knowtree-mcp` 实测 `initialize` 与 `knowtree_summary` 验证输出。
- [ ] **零残留**：仓库现役代码中无任何 `general_foundations` / `通用工程基础` 残留，全量 `uv run pytest` 100% 通过。
