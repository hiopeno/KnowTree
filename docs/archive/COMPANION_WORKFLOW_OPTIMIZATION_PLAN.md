# KnowTree 伴随式学习工作流深度优化计划

> **文档定位**：针对真实使用 `knowtree-learning` Skill 与 Codex（含主对话与 Side Chat）交互时暴露的 4 类核心痛点，给出一套**零第三方运行时依赖、无补丁冗余、端到端可验证**的工程优化方案。
> **关联规范**：[PROJECT_DEV_PLAN.md](./PROJECT_DEV_PLAN.md)

---

## 1. 痛点回顾与优化目标

| 编号 | 真实使用暴露的问题 | 选定优化策略 | 预期终态 |
| :--- | :--- | :--- | :--- |
| **P1** | 语境共现的独立概念（如讨论“上下文压缩”时追问“REPL”）被硬挂为无关 L4 的 L5 子节点，污染专业课程树 | **严格 IS-A / PART-OF 校验 + 策略 B（通识收件箱）** | 真子机制才挂 L5；同模块平行概念落为同级 L4；跨学科零散通用名词进入独立通识收件箱 `通用工程基础`，绝不污染专业课 |
| **P2** | 多门课程存在交叉内容（如 `CMU 11-768` 与 `Learn Claude Code` 均有上下文压缩），当前只更新一棵树 | **多关键词 OR 跨课程检索 + 同批原子同步更新** | 一次检索中英文双语捞出所有跨课程等价已有节点，通过单次原子 `update_batch` 同步演化多棵树 |
| **P3** | 开头显式引入 Skill 后，多轮对话或压缩后模型容易遗忘，需要重复手动引用 | **软约束（Skill 会话粘性）+ 硬约束（常驻 Rules）** | 对话开头触发一次（或直接提问技术问题），后续每轮自动延续伴随学习协议，无需反复点名 |
| **P4** | 习惯在 Side Chat 追问回答中出现的新名词，但 Side Chat 默认只读不改文件，无法落盘知识树 | **零依赖本地 MCP Server（`knowtree-mcp`）+ 只读兜底** | 通过受限范围的本地 stdio MCP 工具直接安全读写 `~/.knowtree/`（不触碰项目代码），彻底打通 Side Chat 无感记录闭环 |

---

## 2. 架构约束（坚守“减法优先、零补丁”）

本次改造严格遵守以下 4 条工程红线，避免重演“逻辑复制 + 兼容壳”的债：

1. **零新增第三方依赖**：`pyproject.toml` 保持 `dependencies = []`，`knowtree-mcp` 直接基于 Python 3.11+ 标准库实现标准 MCP JSON-RPC 2.0 over stdio，启动时间 `< 30ms`，离线零环境风险。
2. **CLI 与 MCP 共享同一业务查询层**：将目前留在 `cli.py` 中的 `summary` / `get` 序列化组装逻辑抽取到共享查询模块（如 `src/knowtree/queries.py`），`cli.py` 与 `mcp_server.py` 均为薄适配层，**严禁在两处各写一套 JSON 组装逻辑**。
3. **写入权限硬隔离**：MCP Server 仅暴露受控的 KnowTree 领域工具，所有文件读写被 `KnowTreeStore` 硬锁定在 `data_dir`（默认 `~/.knowtree/`），绝不提供任意文件路径读写或 shell 执行能力。
4. **Skill 保持精炼预算**：`skill/knowtree-learning/SKILL.md` 继续严格控制在 `80 ~ 120` 行内，确保每次加载清晰高信噪比。

---

## 3. 四大模块详细设计

### 模块 A：防污染分类协议 + 策略 B「通识收件箱」

#### A.1 概念落位四路决策树（写入 `knowtree-learning/SKILL.md`）

AI 在确定目标路径前，必须严格通过 **IS-A / PART-OF 从属校验**：

1. **校验是否真从属（允许 L5）**：仅当概念 B 严格属于已有 L4 概念 A 的**内部子机制、推导步骤、边界情形或工程实现细节**（离开 A 后 B 在该模块无独立归属，如 `FlashAttention / 在线 Softmax 数值重标定`），才写入 `<课程>/<模块>/<现有L4>/<L5>`。
2. **横向平行但属同一模块（同级 L4）**：若 B 属于当前 L3 模块主题，但与现有 L4 平行独立，写为 `<课程>/<模块>/<新L4>`，严禁挂在无关 L4 下面。
3. **跨课程归属（先查全库）**：若 B 不属于当前讨论的课程/模块，必须先执行多关键词跨课程 `search`，命中其他课程/模块则落到其真实所属课程。
4. **无专业课归属的独立通用名词（通识收件箱）**：若全库检索无合适专业课归属（如 `REPL`、`幂等性`、`背压`、`POSIX 信号`等通用工程/编程概念），**严禁硬塞进当前正在聊的专业课**，而是归入专属通识收件箱课程 `通用工程基础`（`course_id="general_foundations"`）。

#### A.2 「通识收件箱」课程数据设计

- **课程定位**：
  - `course_id`: `"general_foundations"`
  - `discipline`: `"通用基础"`
  - `name`: `"通用工程基础"`
  - `origin`: `"added"`，`ceiling_mode`: `"ebbinghaus"`，`initial_rating`: `0`
- **固定 L3 轻分类模块（4 个正交桶，保持 L3 防漂移保护）**：
  1. `programming_and_runtime` — `编程语言与运行时`（如 `REPL`、闭包、协程、GC、AST）
  2. `systems_and_networking` — `系统、终端与网络基础`（如 POSIX 信号、环境变量、stdio/管道、HTTP/TLS、文件锁）
  3. `engineering_and_tooling` — `软件工程与开发工具`（如 Git Rebase、幂等性、语义化版本、依赖解析、沙箱隔离）
  4. `general_concepts` — `跨领域通用概念`（兜底桶：无法归入以上三类的零散独立名词）
- **低噪声按需懒创建（Lazy Provisioning）**：
  - 不在冷启动时强行灌入一堆预设 L4 噪音叶子（初始 4 个 L3 模块均为空 `children: []`，所以未触发前不会凭空冒出几百个未实测节点）；
  - 在 `KnowTreeStore` 新增 `ensure_general_inbox(today=...) -> Course`（或当 `update` 目标为 `通用工程基础/...` 且该课程尚未存在时自动按上述 4 模块创建），也可以在内置模板中提供 `GENERAL_FOUNDATIONS_TEMPLATE` 供初始化可选开启；
  - **看板与总览防干扰**：因为初始 4 模块无预设叶子且按需生长，只在真正记录了通用概念后才出现实测叶子，彻底避免稀释专业课进度。

---

### 模块 B：多关键词 OR 跨课程检索 + 等价节点原子同步

#### B.1 升级 `KnowTreeStore.search_nodes` 与 `knowtree search`

**现状缺陷**：
- `knowtree search` 只接受单个 `keyword`；当中英文混排（一门课叫 `s08 Context Compact`，另一门课叫 `上下文压缩（Compaction）`）时，单关键词极易漏掉另一棵树；
- 结果按 `(kind_rank, len(path), path)` 截断 `limit=10`，若某门课命中条目较多，可能挤掉其他课程的等价节点。

**改进设计**：
1. **函数签名升级**（[storage.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/storage.py)）：
   - `search_nodes(self, keywords: str | Sequence[str], *, limit: int = 10) -> list[SearchHit]`
   - 将传入的 1~N 个关键词分别 `normalize_key` 去重后执行 **OR 匹配**；
   - 新增排序维度 `match_count`（同时命中越多关键词排名越靠前）+ **跨课程轮询保底**（当多门课程均有命中时，确保每门命中课程至少有最佳匹配进入前 `limit` 结果，避免单课霸榜）。
2. **CLI 参数升级**（[cli.py](file:///Users/hiopeno/Desktop/KnowTree/src/knowtree/cli.py)）：
   - `knowtree search <kw1> [kw2 ...] [--limit N] [--json]`（`nargs="+"`），完全兼容单关键词用法，同时支持一次中英文联合查：
     ```bash
     knowtree search "上下文压缩" "compaction" "context compact" --json
     ```

#### B.2 Skill 跨课程等价同步协议

在 `skill/knowtree-learning/SKILL.md` 中明确写入：
- 凡涉及可能跨课程交叉的核心机制（如上下文压缩、Tool Use、MCP、Subagent、KV Cache、RoPE、RLHF/GRPO 等），写入前**必须先用多关键词（中文 + 英文缩写/术语）调用 `search`**；
- 若多门课程均命中**语义等价的已有节点**（例如 `CMU 11-768/.../上下文压缩（Compaction）与历史轨迹摘要` 与 `Learn Claude Code/s08 Context Compact：.../上下文压缩`），在**同一次批量更新**（`knowtree_update` / `knowtree update --batch-json`）中将这几个等价路径以相同 `signal` 与 `note` 原子同步提交；
- **防污染护栏**：
  1. **只同步已存在的语义等价节点**，严禁为了“同步”去另一门课里凭空造新节点；
  2. 同一概念在多门课的等价节点同步更新，**合并计为本轮 1 个概念**（不影响每轮 1–3 个核心概念的预算），并在回显中清晰展示所有被同步更新的路径。

---

### 模块 C：软约束 + 硬约束双层会话粘性

#### C.1 软约束（Skill 内置会话粘性）

在 `skill/knowtree-learning/SKILL.md` 最顶部增加简洁的 **Session Sticky 声明**：
- 一旦本会话激活 `knowtree-learning`（无论通过显式 `$knowtree-learning` 引入还是自动触发），**本会话后续所有技术、科研、课程学习问答轮次必须默认持续遵循本协议**（按需查询、深度自适应、确定性更新与末尾回显），无需用户重复引用；仅当用户显式说“暂停/关闭 KnowTree”或任务完全属于噪声防火墙（翻译、纯排版、粘贴报错堆栈）时跳过更新。

#### C.2 硬约束（客户端常驻 Rules 幂等管理）

由于 Skill 属于按需加载机制，经过多轮长对话或上下文压缩后容易淡出注意力，因此配套一份**极简 4 行常驻规则片段**（~90 tokens，几乎零开销），用定界注释块包裹以保证**绝对幂等、可精准更新、可一键干净卸载**：

```markdown
<!-- KNOWTREE:STICKY:START -->
## KnowTree Companion Rule
- When `knowtree-learning` is activated in a session—or during technical, research, or course Q&A (including follow-up side chats)—keep following the `knowtree-learning` skill on every subsequent relevant turn without asking the user to re-invoke it.
- Prefer `knowtree_*` MCP tools when available (especially in read-only / side-chat environments); otherwise use the local `knowtree` CLI. Never fabricate mastery scores or edit `~/.knowtree/*.json` directly.
- Never force unrelated co-occurring concepts into parent-child L5 paths; sync semantically equivalent existing nodes across courses in one batch update.
<!-- KNOWTREE:STICKY:END -->
```

**支持的客户端常驻规则目标路径**：
| 客户端 | 全局常驻规则文件 | 挂载策略 |
| :--- | :--- | :--- |
| **Codex** | `~/.codex/AGENTS.md` | 在文件末尾幂等追加/更新定界块（不覆盖用户已有内容） |
| **Antigravity** | `~/.gemini/config/GEMINI.md` | 与 Codex/Claude 相同的定界规则块 |
| **Claude Code** | `~/.claude/CLAUDE.md` | 在文件末尾幂等追加/更新定界块 |

**脚本集成**：
- 在 `src/knowtree/onboarding.py` 新增统一函数：`install_sticky_rule(target_files, ...)` 与 `remove_sticky_rule(target_files, ...)`；
- `scripts/init_skills.py` 支持 `--install-sticky-rule`（以及 `--rule-target codex|antigravity|claude|all`，交互模式询问是否安装，默认建议开启）；
- `scripts/remove_skills.py` 同步支持 `--remove-sticky-rule`（默认卸载时一并检测并精准剔除定界块，若文件原本仅包含此块则删除文件，绝不误伤用户原有规则）。

---

### 模块 D：零依赖极轻量本地 MCP Server（`knowtree-mcp`）

#### D.1 为什么 MCP 是 Side Chat 的最优解

1. **权限最小化**：Side Chat 禁用 `shell` / `edit_file` 是为保护当前工作区代码不被误改；本地 `knowtree-mcp` 的全部工具在 Python 层硬绑定至 `KnowTreeStore(data_dir)`（仅操作 `~/.knowtree/`），与代码仓库完全物理隔离。
2. **免终端弹窗 & 低延迟**：直接进程内调用 Python 函数（复用 `KnowTreeStore` 的 `flock` 并发锁与原子落盘），无 shell 启动开销、无引号转义出错风险。
3. **零外部依赖**：纯 Python 3.11+ 标准库实现 MCP stdio JSON-RPC 2.0 协议，保持 `pyproject.toml` 零 runtime 依赖。

#### D.2 共享查询层抽取（避免 CLI 与 MCP 代码重复）

新增 `src/knowtree/queries.py`（约 150 行），把目前嵌在 `cli.py` 内的纯数据查询/序列化逻辑上移为单一事实来源：
- `build_summary_payload(store, *, compact=True, today=None) -> dict`
- `build_get_payload(store, path, *, depth=None, full=False, today=None) -> dict`
- `build_search_payload(store, keywords, *, limit=10) -> dict`
- `build_history_payload(store, *, days=7, date=None, today=None, course=None) -> dict`

`cli.py` 和 `mcp_server.py` 都直接调用 `queries.py` + `storage.py` + `review.py`，保证 **CLI 输出 JSON 与 MCP 返回 JSON 100% 同构**。

#### D.3 MCP Server 协议与工具契约（`src/knowtree/mcp_server.py`）

- **入口注册**（`pyproject.toml`）：
  ```toml
  [project.scripts]
  knowtree = "knowtree.cli:main"
  knowtree-mcp = "knowtree.mcp_server:main"
  ```
  同时支持 `knowtree-mcp [--data-dir <path>]`，与环境变量 `$KNOWTREE_HOME` 保持一致。
- **JSON-RPC 2.0 over stdio 传输层**：
  - 逐行读取 `sys.stdin` UTF-8 JSON-RPC 请求，响应逐行写入 `sys.stdout` 并 `flush()`；所有诊断日志仅输出到 `sys.stderr`；
  - 实现标准 MCP 握手与方法：`initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`；
  - 兼容协议版本 `2025-03-26` / `2024-11-05`（协商回显客户端 `protocolVersion`）。
- **暴露的 7 个精简工具**：

| MCP 工具名 | 对应能力 | Annotations | 核心参数 |
| :--- | :--- | :--- | :--- |
| `knowtree_summary` | L0 课程级精简概览 | `readOnlyHint: true` | `compact?: bool (default true)`, `date?: str` |
| `knowtree_get` | L1 课程目录 / L2 模块子树 | `readOnlyHint: true` | `path: str`, `depth?: int`, `full?: bool`, `date?: str` |
| `knowtree_search` | 多关键词 OR 跨课程检索 | `readOnlyHint: true` | `keywords: string[]`, `limit?: int (default 10)` |
| `knowtree_update` | 原子批量写入认知信号（支持跨多门课同步、自动懒建通识收件箱） | `readOnlyHint: false, destructiveHint: false` | `events: [{path, signal, note?, non_leaf_policy?, allow_new_module?, date?}]`, `date?: str` |
| `knowtree_set` | 人工纠偏（`0~100` 整十） | `readOnlyHint: false, destructiveHint: false` | `path: str`, `value: int`, `note?: str`, `allow_new_module?: bool`, `date?: str` |
| `knowtree_review` | 遗忘曲线冷却到期解锁清单 | `readOnlyHint: true` | `course?: str`, `date?: str` |
| `knowtree_history` | 近期变更统计与时间线 | `readOnlyHint: true` | `days?: int (default 7)`, `course?: str`, `date?: str` |

- **错误处理契约**：捕获 `KnowTreeError` / `ValueError` / `KeyError` / `TypeError` 返回规范 MCP tool error（`isError: true`，内容含 `{ok: false, error: {code, message, details}}`），确保 `ERR_MODULE_NOT_FOUND` 返回 `available_modules` 供模型立即自纠，绝不崩溃退出 server 进程。

#### D.4 客户端配置与一键注册

1. **Codex（`~/.codex/config.toml`）**：
   ```toml
   [mcp_servers.knowtree]
   command = "knowtree-mcp"
   args = []
   ```
   *(若 PATH 中找不到全局 `knowtree-mcp`，自动写入其绝对路径如 `/Users/hiopeno/.local/bin/knowtree-mcp`。)*
2. **Antigravity（`~/.gemini/config/mcp_config.json`）**：
   ```json
   {
     "mcpServers": {
       "knowtree": {
         "command": "knowtree-mcp",
         "args": []
       }
     }
   }
   ```
3. **只读环境终极兜底（`SKILL.md`）**：
   - 工具优先级：**`knowtree_*` MCP 工具优先 → `knowtree` CLI 回退 → 只读待同步块兜底**。
   - 万一在某个严格锁定连 MCP 也禁用的纯文本 Side Chat 中无法写入，AI 仍在回复末尾输出精简的 `待同步至知识树` 指令块（附现成 `knowtree update --batch-json '...'`），切回主对话即可一键补录。

---

## 4. 分阶段实施路线图与文件改动清单

### Phase A：共享查询层 + 多关键词搜索 + 通识收件箱（核心层）
- **新增** `src/knowtree/queries.py`：抽取 `build_summary_payload`、`build_get_payload`、`build_search_payload`、`build_history_payload`；
- **更新** `src/knowtree/templates.py`：新增 `GENERAL_FOUNDATIONS_TEMPLATE`（4 个空模块通识收件箱，不改变默认 4 门课程模板列表）；
- **更新** `src/knowtree/storage.py`：
  - `search_nodes` 支持 `keywords: str | Sequence[str]` 多关键词 OR 匹配 + 多词命中加权 + 跨课程覆盖排序；
  - `ensure_general_inbox(today=...)` + 在 `update_node` / `update_batch` / `set_node` 目标指向 `通用工程基础`（`general_foundations`）时自动懒创建该通识课程；
- **更新** `src/knowtree/cli.py`：改为调用 `queries.py`，`search` 支持多位置参数 `nargs="+"`。

### Phase B：零依赖本地 MCP Server（`knowtree-mcp`）
- **新增** `src/knowtree/mcp_server.py`：纯 stdlib JSON-RPC 2.0 over stdio 服务器 + 7 个工具 + schema 与 annotations 定义；
- **更新** `pyproject.toml`：注册 `knowtree-mcp = "knowtree.mcp_server:main"`，并重新可编辑安装以在 `~/.local/bin/` 生成 `knowtree-mcp` 命令；
- **更新** `src/knowtree/__init__.py`：按需导出新增公共符号。

### Phase C：双层会话粘性 + Skill 协议升级 + 运维脚本
- **更新** `skill/knowtree-learning/SKILL.md`（严格控制在 `80 ~ 120` 行）：
  - 加入 **Session Sticky** 软约束；
  - 加入 **IS-A / PART-OF 从属校验** 与 **四路落位规则（含 `通用工程基础` 通识收件箱）**；
  - 加入 **多关键词 `search` + 跨课程等价节点同批同步更新** 规则；
  - 加入 **MCP 优先 → CLI 回退 → 只读待同步块兜底** 协议。
- **更新** `src/knowtree/onboarding.py` & `scripts/remove_skills.py`：
  - 新增幂等定界块管理 `install_sticky_rule` / `remove_sticky_rule`（默认支持 `codex` / `antigravity` / `claude` / `all` 全部配置）；
  - 新增幂等 MCP 注册管理 `install_mcp_config` / `remove_mcp_config`（支持 Codex `~/.codex/config.toml` 与 Antigravity `~/.gemini/config/mcp_config.json`），并在 `init_skills.py --status` 中统一展示 Skills、Sticky Rules 与 MCP 注册状态。
- **更新** `README.md` 与 `docs/PROJECT_DEV_PLAN.md`：同步 MCP、Sticky Rule、多关键词搜索与通识收件箱文档。

### Phase D：测试覆盖与本地一键接入联调
- **新增** `tests/test_mcp.py`：覆盖 MCP stdio 握手（`initialize` / `ping` / `tools/list`）、全部 7 个工具真实读写、跨课程批量同步、通识收件箱懒创建、`ERR_MODULE_NOT_FOUND` 结构化错误返回、多进程子进程 stdio 端到端测试；
- **扩展** `tests/test_storage.py` & `tests/test_cli.py`：覆盖多关键词 OR 搜索、跨课程防霸榜排序、通识收件箱懒创建与 L3 防漂移；
- **扩展** `tests/test_skill.py` & `tests/test_scripts.py`：校验新版 `SKILL.md` 行数预算与新护栏词条、Sticky Rule 与 MCP 配置幂等注入/卸载不破坏用户原有配置；
- **本地一键接入与端到端核验**：
  1. 执行 `uv tool install --force --editable . --python 3.12`，验证全局 `knowtree` 与 `knowtree-mcp` 命令可用；
  2. 为 **Codex（`~/.codex/AGENTS.md`）**、**Antigravity（`~/.gemini/config/GEMINI.md`）** 与 **Claude Code（`~/.claude/CLAUDE.md`）** 全部写入同一带定界标记的 Sticky Rule；
  3. 自动将 `knowtree-mcp` 注册到 **`~/.codex/config.toml`** 与 **`~/.gemini/config/mcp_config.json`**；
  4. 实测 `knowtree-mcp` 子进程 stdio 握手与真实 `~/.knowtree` 查询，确认开箱即可在 Codex 主对话与 Side Chat 直接联调。

---

## 5. 验收清单（Definition of Done）

1. **防污染验收**：在讨论 `上下文压缩` 时追问 `什么是 REPL？`，AI 不会创建 `上下文压缩/REPL`，而是懒创建并写入 `通用工程基础/编程语言与运行时/REPL`；原有专业课目录零污染。
2. **跨课程同步验收**：调用 `knowtree search "上下文压缩" "compaction" "context compact" --json` 能同时命中 `CMU 11-768` 与 `Learn Claude Code` 的对应节点，单次 `knowtree_update` 原子更新两棵树。
3. **会话粘性验收**：写入 `~/.codex/AGENTS.md` 定界块后，在 Codex 新对话首轮引入 Skill 或直接问技术问题，连续 5+ 轮追问均自动执行查询与更新，无需再次手动 `@`/`$` 引用。
4. **Side Chat MCP 验收**：`knowtree-mcp` 在子进程 stdio 模式下毫秒级响应全部 7 个工具，Codex Side Chat 无需开启工作区文件修改权限即可通过 `knowtree_update` 实时落盘 `~/.knowtree/`；全量 `uv run --offline pytest` 100% 通过。

---

## 6. 已锁定实施决策（已确认，可直接执行）

1. **通识收件箱展示规则（已确认）**：`通用工程基础`（`general_foundations`）归入独立学科 `通用基础`，采用按需懒创建（初始 4 模块无预设叶子），未被触发前不出现在 `summary` 中，绝不拉低 `数学基础` / `大模型与系统前沿` 等专业学科均分。
2. **硬约束 Sticky Rule 配置范围（已确认：全客户端配齐）**：脚本完整支持 `--rule-target codex|antigravity|claude|all`，本次本地落地时同步为 **Codex（`~/.codex/AGENTS.md`）**、**Antigravity（`~/.gemini/config/GEMINI.md`）** 与 **Claude Code（`~/.claude/CLAUDE.md`）** 全部配好相同带定界标记的规则，且 `remove_skills.py` 同步支持无损卸载。
3. **本地一键接入交付（已确认）**：全量代码实现并跑通 `pytest` 后，直接执行全球可编辑重装生成 `knowtree-mcp`，并自动完成 `~/.codex/config.toml`、`~/.gemini/config/mcp_config.json` 的 MCP 注册与全客户端 Sticky Rule 写入，确保交付后即可在 Codex 主对话与 Side Chat 直接实测。

---

## 7. 实施记录（2026-12-13）

- **Phase A 完成**：CLI 与 MCP 共用 `queries.py`；搜索支持多关键词 OR、命中数优先和课程轮询；`通用工程基础` 按首次写入懒创建，四个 L3 桶没有预设叶子。
- **Phase B 完成**：新增纯标准库 stdio MCP 与七个领域工具；实测当前本机 MCP `initialize`、`tools/list`、真实 `~/.knowtree` `knowtree_summary`；8 次冷启动握手的中位耗时为 28.0 ms。查询和写入均复用同一查询层与存储层。
- **Phase C 完成**：Skill 为 111 行；加入会话粘性、概念四路落位、跨课程同步、MCP/CLI/只读兜底；初始化按 `--target` 注册 MCP，`--skip-skills` 时须显式启用，Sticky Rule 与 MCP 配置安装、状态显示和按客户端精准卸载均实现幂等处理。Antigravity 规则统一写入 `~/.gemini/config/GEMINI.md`。
- **Phase D 完成**：`uv run --offline pytest -q` 通过 181 项；本机已通过 `uv tool install --force --editable . --python 3.12` 安装 `knowtree` / `knowtree-mcp`，并注册 Codex、Antigravity MCP 与 Codex/Antigravity/Claude Sticky Rules。Antigravity 原 MCP JSON 文件是空文件，按空配置处理后写入有效 JSON；旧错误规则文件已迁移至 `GEMINI.md`。
- **人工交互验收边界**：自动化确认了 MCP 子进程读写、协议、客户端配置内容与真实数据读取；本次没有模拟 Codex/Side Chat 连续 5 轮实际对话。客户端需要重新加载 MCP 配置后才能看到新工具。
