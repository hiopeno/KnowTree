# KnowTree 语义路由检索重构计划（全局 L2+L3 目录 → Agent 路由 → 批量 L4 加载）

> **文档定位**：将 KnowTree 伴随式学习工作流的主匹配路径，从「L0 仅课程名 + 子串硬搜索 `search`」重构为「**会话首轮一次拉取全量 L2+L3 目录 → Agent 语义路由多选模块 → 一次批量加载目标 L4 节点**」，彻底解决同义改写漏召回、跨课程联动不充分与多轮串行探路开销问题。
> **关联规范**：[PROJECT_DEV_PLAN.md](./PROJECT_DEV_PLAN.md) · [COMPANION_WORKFLOW_OPTIMIZATION_PLAN.md](./COMPANION_WORKFLOW_OPTIMIZATION_PLAN.md)

---

## 1. 背景问题与实测规模依据

### 1.1 当前检索链路的三类缺陷

1. **字面子串搜索容易漏召回**：现有主路径高度依赖 `knowtree search` 做关键词子串匹配。当用户以自然语言描述机制（例如“对话太长了怎么裁剪历史消息不丢关键状态”），正文未必出现 `压缩` / `compaction` 字面词，子串搜索直接 0 命中；但 LLM 一眼扫过全局 L3 模块名即可语义命中 `长上下文与上下文管理` 与 `s08 Context Compact：四步上下文压缩管线`。
2. **跨课程同步存在视野盲区**：当前 `summary --compact` 仅暴露 L2 课程名字符串（如 `CMU 11-768*:0(3/139)`），Agent 看不到各门课包含哪些 L3 模块，容易先入为主只展开当前讨论的那 1 门课，漏掉其他课程的交叉模块。
3. **工具调用轮次多且单次 `get` 负载冗长**：
   - 原流程需 `summary` → 逐课 `get <course>` 看 L3 → 逐模块 `get <course>/<L3>` 看 L4 → `search` 补漏，往返 3~5 次；
   - `knowtree_get` / `knowtree get` 一次仅支持单个 `path`，跨课拉 3 个 L3 模块需要发 3 次调用，且每个未实测 L4 叶子都返回 17 个冗余字段（约 360 字符/叶子）。

### 1.2 真实知识树规模测算（可行性验证）

实测当前本机 `data/curriculum/*.json` 全部 4 门课程：

| 课程 | L3 模块数 | 紧凑 L2+L3 字符数 |
| :--- | :---: | :---: |
| `CMU 11-768` | 23 | 831 |
| `CS336` | 17 | 649 |
| `Learn Claude Code` | 17 | 514 |
| `线性代数` | 10 | 384 |
| **合计** | **67** | **2,378 字符（≈ 1,300 ~ 1,500 tokens）** |

- 即使后续扩展至 **10 门课程（~150 个 L3 模块）**，紧凑 L2+L3 目录也仅约 **3,000 tokens**，在会话首轮加载并常驻上下文完全可控；
- 配合批量 `get` 的**紧凑节点视图**，未实测 L4 叶子可从 ~360 字符压缩至 **~95 字符（约 4 倍压缩）**，一次跨课拉取 2~4 个 L3 模块（20~35 个 L4 节点）仅消耗 ~1,200 ~ 1,800 tokens。

---

## 2. 目标架构与设计原则

### 2.1 新检索链路（两步语义路由）

```text
[会话首轮 / 加载 Skill]
  Step 1A: 调 1 次 knowtree_summary(compact=true)
           → 一次性获取：用户画像 + 全部课程(L2)概述 + 全部课程模块目录(L3) + 近期薄弱/到期项
           → 会话内复用，除非新增课程否则无需每轮重拉

[每轮技术 / 科研 / 课程问答]
  Step 1B: Agent 对照内存中的全局 L2+L3 目录做语义路由
           → 自主判断与哪些课程(L2)的哪些模块(L3)相关（支持跨课多选，建议 1~4 个 L3）
           → 调 1 次批量 knowtree_get(paths=[...], compact=true) 拉取目标 L4/L5 节点
           → 若单看 L3 标题仍不确定某个具体缩写/历史 note 归属，再用 knowtree_search 辅助反查

[确定性更新]
  Step 2~5: 仅依据用户自身提问/误区/应用（而非 Agent 回答中顺带科普的名词）
           → 四路落位（复用 L4 / 合法 L5 / 同级 L4 / 通用工程基础）
           → 跨课等价已有节点同批原子 knowtree_update
```

### 2.2 四条设计铁律

1. **零新增依赖、零重复逻辑**：仍基于 Python 3.11+ 标准库，所有查询组装统一集中在 [queries.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/queries.py)，CLI 与 MCP 仅做薄参数适配。
2. **路径名保持纯净可直用**：`summary` 返回的课程名 `name` 与 L3 `modules` 数组元素必须是**未加任何计数/星号装饰的原始规范名**，保证 Agent 直接拼接 `<name>/<module>` 传入 `knowtree_get` / `knowtree_update` 零漂移、零拼错。
3. **检索匹配与更新归因解耦**：
   - **读取 L4（校准讲解深度）**可以覆盖问答涉及的全部相关模块；
   - **写入更新（`knowtree_update`）**仍严格遵循噪声防火墙——**只记录用户自己暴露出的理解、困惑、误区或主动应用**，严禁把 Agent 回答里顺嘴带出的新名词自动写入用户知识树。
4. **保留 `search` 为辅助反查工具，不删除**：主路径切到「全局 L2+L3 语义路由 + 批量 `get`」，`knowtree_search` 保留用于生僻缩写、论文名或历史 `notes` 关键词的兜底反查。

---

## 3. 分模块详细改造方案

### 模块 1：升级 `summary` 返回全量紧凑 L2 + L3 目录

**涉及文件**：[src/knowtree/queries.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/queries.py)、[src/knowtree/cli.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/cli.py)、[src/knowtree/mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)

#### 1.1 `build_summary_payload` 接口升级

```python
def build_summary_payload(
    store: KnowTreeStore,
    *,
    compact: bool = True,
    include_modules: bool = True,
    today: str | None = None,
) -> dict[str, Any]:
```

#### 1.2 `compact=True, include_modules=True`（默认会话首轮负载）JSON 契约

```json
{
  "user": {"edu": "研究生一年级", "major": "计算机科学与技术", "topics": ["CS336", "Learn Claude Code", "CMU 11-768"]},
  "disciplines": {"大模型与系统前沿": 0, "数学基础": 60},
  "courses": [
    {
      "name": "CMU 11-768",
      "discipline": "大模型与系统前沿",
      "mode": "ebbinghaus",
      "mastery": 0,
      "measured": "3/139",
      "modules": [
        "长上下文与上下文管理（Context Management）",
        "工具使用（Tool Use）与函数调用"
      ]
    },
    {
      "name": "线性代数",
      "discipline": "数学基础",
      "mode": "full",
      "mastery": 60,
      "measured": "0/60",
      "modules": [
        "线性方程组与矩阵运算",
        "向量空间与基本子空间"
      ]
    }
  ],
  "weak_nodes": [...],
  "review_due": [...]
}
```

**关键细节**：
- 每门课对象**不包含** `course_id`、`sources`、`initial_rating`、`module_count` 或每个模块的 `id/prior/tier/label`，把 token 全部留给语义路由必需字段（`name`、`discipline`、`mode`、`mastery`、`measured`、`modules`）。
- `modules` 内每一项均为**精确原始 `module.name`**，无 `(3/6)` 或 `*` 等装饰后缀。
- 当 `include_modules=False` 时，省略 `"modules"` 字段（CLI 提供 `--no-modules`，MCP `knowtree_summary` 提供可选参数 `include_modules: bool`，默认 `true`）。
- 当 `compact=False`（详细模式）时，每门课保留 `id`、`name`、`discipline`、`mastery`、`mode`、`module_count`、`measured_leaf_count`、`total_leaf_count`，在 `include_modules=True` 时同样附带 `"modules": [m.name for m in course.modules]`。
- CLI 文本渲染 `_cmd_summary` 同步适配新的 `courses` 对象结构：每门课显示一行概要，并在缩进下一行紧凑列出其 L3 模块目录（`include_modules=True` 时）。

---

### 模块 2：升级 `get` / `knowtree_get` 支持批量路径与紧凑 L4 视图

**涉及文件**：[src/knowtree/queries.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/queries.py)、[src/knowtree/cli.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/cli.py)、[src/knowtree/mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)

#### 2.1 紧凑节点序列化（`compact=True`）

在 `queries.py` 中为 `_serialize_node` / `_serialize_module` 增加 `compact: bool = False` 开关：

- **紧凑 `LeafNode`**：仅输出必需键，省略默认空值：
  ```json
  {
    "path": "CMU 11-768/长上下文与上下文管理（Context Management）/上下文压缩状态估计、多轮压缩漂移与续写评测",
    "mastery": 10,
    "ceiling": 10,
    "measured": true,
    "notes": ["已理解 REPL 变量用于在交互环境中持久保存长输入并按需读取"],
    "next_eligible": "2026-12-14"
  }
  ```
  - 未实测且无备注的预设 L4 叶子仅 3 个键：`{"path": "...", "mastery": 0, "ceiling": 10}`；
  - 仅在 `is_measured` 为 `True` 时输出 `"measured": true`；
  - 仅在 `notes` 非空时输出 `"notes"`；
  - 仅在 `cooldown_ready` 为 `True` 时输出 `"cooldown_ready": true`；
  - 仅在 `next_eligible_date` 非空且 `not cooldown_ready` 时输出 `"next_eligible"`。
- **紧凑 `GroupNode`**：
  ```json
  {
    "path": "CMU 11-768/.../上下文压缩状态估计、多轮压缩漂移与续写评测",
    "kind": "group",
    "mastery": 10,
    "children": [ ... ]
  }
  ```
- **紧凑 `ModuleNode`**：
  ```json
  {
    "path": "CMU 11-768/长上下文与上下文管理（Context Management）",
    "kind": "module",
    "mastery": 2,
    "mode": "ebbinghaus",
    "measured": "3/6",
    "children": [ ... ]
  }
  ```

#### 2.2 新增批量查询函数 `build_batch_get_payload`

```python
def build_batch_get_payload(
    store: KnowTreeStore,
    paths: Sequence[str],
    *,
    depth: int | None = None,
    full: bool = False,
    compact: bool = True,
    today: str | None = None,
) -> dict[str, Any]:
```

**行为规范**：
1. **入参校验**：`paths` 必须为非空字符串序列（空列表或含空白项时抛出 `ValueError`）；按 `normalize_key` 去重重复路径，保持请求顺序。
2. **部分容错语义**：逐条调用 `build_get_payload(..., compact=compact)`：
   - 成功的条目放入 `"items": [...]`；
   - 失败的条目（如单个模块名拼写误差触发 `CourseModuleNotFoundError` / `PathNotFoundError`）捕获 `KnowTreeError`，记录到 `"errors": [{"path": raw_path, "code": exc.code, "message": str(exc), "details": exc.details}]`，**不丢弃同一批中已成功拉取的其他模块**；
   - 若**全部路径均失败**（`ok_count == 0`），直接抛出首个异常（或返回错误状态），以便调用方明确感知整体失败。
3. **返回结构**：
   ```json
   {
     "count": 2,
     "ok_count": 2,
     "error_count": 0,
     "items": [ ... ],
     "errors": []
   }
   ```
   *(若 `errors` 为空，保留 `"errors": []` 或省略均可，建议统一保留 `"errors": []` 保持 schema 稳定。)*

#### 2.3 MCP `knowtree_get` 与 CLI `knowtree get` 适配

- **MCP `knowtree_get` Schema**（[mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)）：
  - 参数：`path: str`（可选，单路径）、`paths: list[str]`（可选，批量路径）、`compact: bool`（可选）、`depth: int`（可选）、`full: bool`（可选）、`date: str`（可选）。
  - 校验：`path` 与 `paths` 必须二选一（同时传或都不传均返回 `ERR_INVALID_ARGUMENT`）。
  - 默认值：传 `paths` 时默认 `compact=True`（除非显式 `compact=False` 或 `full=True`）；传单个 `path` 时默认 `compact=False`（保持已有单路径调用字段完整，显式传 `compact=True` 时走紧凑视图）。
  - 更新工具描述：`knowtree_summary` 描述明确写出返回“课程概述与全量 L3 模块目录（用于语义路由）”；`knowtree_get` 描述明确写出“支持单路径或批量 `paths` 一次拉取多个模块下的 L4/L5 知识点”。
- **CLI `knowtree get`**（[cli.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/cli.py)）：
  - `path` 改为 `paths`（`nargs="+"`），新增 `--compact` 参数：
    - 单路径 `knowtree get "CS336/..." --json`：走 `build_get_payload(..., compact=args.compact)`；
    - 多路径 `knowtree get "CMU 11-768/..." "Learn Claude Code/..." --json`：走 `build_batch_get_payload(..., compact=(args.compact or not args.full))`。
  - 文本模式渲染 `_render_get_text` 同步支持 `compact` 键名与批量 `items` / `errors` 输出。

---

### 模块 3：升级 Skill 协议（`knowtree-learning` 与 `knowtree-curriculum`）

#### 3.1 [skill/knowtree-learning/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-learning/SKILL.md)

将 **Step 1** 从旧的 3 层逐级展开重构为 **2 步语义路由加载**（整份文档继续严控在 `≤ 120` 行）：

1. **Step 1A — 会话首轮一次加载全局 L2+L3 目录**：
   - 调用 `knowtree_summary(compact=true)`（或 CLI `knowtree summary --json --compact`），一次性获得全部课程概述（L2）和所有官方模块目录（L3）。
   - 该目录在当前会话中持续复用（除非本会话新增了课程，否则无需每轮重拉）。
2. **Step 1B — Agent 语义路由 → 批量按需加载 L4**：
   - 每轮遇到技术、科研或课程问题时，先对照已缓存的全局 L2+L3 目录，**由 Agent 自主判断**该话题可能匹配哪几门课程（L2）的哪几个模块（L3）（可跨课程多选，通常 **1~4 个 L3 模块**，禁止无差别全库拉取）。
   - 一次批量调用 `knowtree_get(paths=["<课程A>/<模块1>", "<课程B>/<模块2>"], compact=true)` 拉取对应 L4/L5 节点与历史掌握度。
   - **兜底反查**：仅当单看 L3 模块名难以定位某个具体术语/缩写，或需反查历史 `notes` 时，再调用 `knowtree_search`。
3. **跨课程同步（Cross-Course Sync）改写**：
   - 不再依赖“猜中英文关键词去 `search`”，改为直接从全局 L2+L3 目录同时选中各相关课程的对应 L3，一次批量 `knowtree_get` 对比各课已有 L4，对语义等价的**已有节点**用同一 `signal` 与 `note` 原子 `knowtree_update`（合并计为本轮 1 个概念，禁止为同步而跨课凭空造新节点）。
4. **明确“检索”与“更新”边界**：
   - 明确写清：加载 L4 用于校准讲解深度可覆盖问答相关模块，但**写入 `knowtree_update` 仅基于用户自身输入暴露出的陌生、误区或准确应用**，不因 Agent 自己回答中顺带提及的概念而写入更新。

#### 3.2 [skill/knowtree-curriculum/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-curriculum/SKILL.md)

在 Step 3 补入 1 条语义路由可读性要求：
- 忠实保留官方章节编号与目录边界的同时，若官方目录仅含纯编号（如 `s08`、`Part 2`）而无主题词，必须补全官方对应主题名（如 `s08 Context Compact：四步上下文压缩管线`），确保 L3 名称具备自解释语义，便于伴随学习阶段直接语义路由。

#### 3.3 常驻 Sticky Rule（[src/knowtree/onboarding.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/onboarding.py)）

检查 `STICKY_RULE`（当前 3 条精炼规则），无需大幅加长，可保持 ~90 tokens 精炼预算（或微调第二条明确“先看 `knowtree_summary` 全局 L2+L3 目录再批量 `knowtree_get` 目标 L4”）。若修改了 `STICKY_RULE` 文本，需同步运行 `scripts/init_skills.py --skip-data --skip-skills --install-sticky-rule --skip-mcp` 刷新本机三端规则块。

---

### 模块 4：文档与全量测试更新

**涉及文件**：
- [tests/test_cli.py](file:///Users/hiopeno/Desktop/KnowTree/tests/test_cli.py)
  - 更新 `summary --json` 与 `summary --json --compact` 断言（验证返回 `courses[].modules` 且名称纯净无装饰；验证 `--no-modules` 可隐藏 L3 列表；更新 16 门课的合理字节上限断言）；
  - 新增多路径 `knowtree get <path1> <path2> --json` 批量拉取、紧凑格式字段精简与部分路径不存在时的局部报错测试。
- [tests/test_mcp.py](file:///Users/hiopeno/Desktop/KnowTree/tests/test_mcp.py)
  - 验证 `knowtree_summary` 默认包含全量 L2+L3 目录，支持 `include_modules=false`；
  - 验证 `knowtree_get` 支持 `paths=[...]` 批量紧凑拉取、去重、单条错误容错（`ok_count` + `errors`）、全失败报错、以及 `path` 与 `paths` 同时传/均不传/空 `paths: []` 返回 `ERR_INVALID_ARGUMENT`。
- [tests/test_skill.py](file:///Users/hiopeno/Desktop/KnowTree/tests/test_skill.py)
  - 校验 [SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-learning/SKILL.md) 包含新两步语义路由契约、批量 `knowtree_get(paths=...)`、兜底 `search` 定位，且总行数 `≤ 120`。
- [README.md](file:///Users/hiopeno/Desktop/KnowTree/README.md) 与 [docs/PROJECT_DEV_PLAN.md](file:///Users/hiopeno/Desktop/KnowTree/docs/PROJECT_DEV_PLAN.md)
  - 同步更新检索架构说明与常用 CLI 命令示例。

---

## 4. 实施顺序与验收清单

### 实施顺序（建议 4 步一次完成）

1. **查询层**：改造 [src/knowtree/queries.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/queries.py)（`build_summary_payload` 纳入纯净 L3 列表 + 紧凑节点序列化 + `build_batch_get_payload`）。
2. **接口适配层**：改造 [src/knowtree/cli.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/cli.py) 与 [src/knowtree/mcp_server.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/mcp_server.py)（支持 `include_modules`、`paths` 批量获取与 `--compact`）。
3. **Skill 与文档层**：更新 [skill/knowtree-learning/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-learning/SKILL.md)、[skill/knowtree-curriculum/SKILL.md](file:///Users/hiopeno/Desktop/KnowTree/skill/knowtree-curriculum/SKILL.md)、[README.md](file:///Users/hiopeno/Desktop/KnowTree/README.md) 与 [docs/PROJECT_DEV_PLAN.md](file:///Users/hiopeno/Desktop/KnowTree/docs/PROJECT_DEV_PLAN.md)。
4. **测试与本机生效验证**：
   - 更新并补齐 `tests/test_cli.py`、`tests/test_mcp.py`、`tests/test_skill.py`，执行 `uv run pytest` 全部通过；
   - 重装/更新本机全局工具（`uv tool install --reinstall .` 或确认 `~/.local/bin/knowtree-mcp` 指向最新源码）并执行 stdio 冒烟测试，验证 `knowtree_summary` 返回真实 4 门课的 67 个 L3 模块，且 `knowtree_get(paths=[...])` 可一次跨课拉取 `CMU 11-768` 与 `Learn Claude Code` 的对应 L4 节点。

### 验收标准

- [ ] `knowtree_summary(compact=true)` 一次返回全部课程概述（L2）和全部规范 L3 模块名，4 门课实测总负载 `< 3,500` 字符，且名称无任何 `*` / `(3/6)` 装饰后缀。
- [ ] `knowtree_get(paths=[...])` 可一次跨课程拉取多个 L3 模块下的 L4/L5 节点，紧凑模式省略冗余/默认空字段，单条路径拼错时仍保留其余成功模块并返回结构化 `errors`。
- [ ] `knowtree_search` 保留正常工作，在 `SKILL.md` 中明确降级为“L3 标题无法判断归属或反查历史 notes 时的辅助兜底”。
- [ ] `skill/knowtree-learning/SKILL.md` 总行数 `≤ 120`，清晰区分“读取匹配”与“用户信号更新归因”。
- [ ] `uv run pytest` 100% 通过，且无新增第三方运行时依赖。
