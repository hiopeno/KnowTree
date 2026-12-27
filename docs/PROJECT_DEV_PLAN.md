# OneTree：个人动态知识树与伴随式学习系统架构规范

> **文档说明**：本文档已与当前代码库完全对齐，作为 OneTree 的唯一架构与接口契约规范（取代早期 Phase 1~5 开发草稿）。

---

## 1. 项目定位与核心设计原则

### 1.1 要解决的核心痛点
- **高密度技术/科研交流中的隐性盲区**：日常高频使用 AI 进行论文研读、架构讨论与代码调试时，暴露出的“一知半解”或“概念误区”极易随对话窗口关闭而流失。
- **传统笔记与刷题工具过重**：独立维护知识树或手写闪卡心智负担大，难以长期坚持。
- **AI 回答深度失配**：缺少个人长期掌握度画像，AI 对熟悉概念过度科普、对薄弱前提一笔带过。

### 1.2 五条最高架构铁律
1. **职责硬分离（LLM 只定性，Python 做定量）**：AI 只负责识别“涉及哪 1~3 个核心概念”和“属于 3 类信号中的哪一种”；所有分数更新、遗忘曲线冷却、单日防刷、层级均值聚合均由本地确定性 Python CLI 完成。
2. **全链路纯整数百分制（`0 ~ 100`）**：零浮点数、零贝叶斯平滑；所有展示、存储、计算与回显均为 `0 ~ 100` 整数。
3. **初始化建骨架，对话中长血肉（L4 → L5）**：课程初始化按**忠于官方目录优先**构建 L3 模块 + 预设 L4 粗粒度叶子（`evidence_count = 0`，不污染复习清单）；真实对话中按需将细粒度机制插入为 L5 子知识点。
4. **基础概念节点专职服务于历史掌握度**：当 L4 节点升格为分组节点（`GroupNode`）时，仅当原 L4 已有真实实测记录（`evidence_count > 0` / 有笔记 / 有时间戳）才无损迁入 `<L4>/基础概念`；未实测的初始化预设 L4 直接干净升格，不制造幽灵子节点。
5. **纯文本 Git 友好与语义路由按需加载**：用户数据存储为本地 JSON + JSONL（默认仓库 `data/`），Skill 层采用两步语义路由（会话首轮一次拉取全局 L2+L3 目录，每轮由 Agent 路由后批量 `get` 目标 L4，`search` 保留为辅助兜底）。

---

## 2. 仓库目录结构与数据 Schema

### 2.1 仓库与数据目录结构
```text
OneTree/
├── pyproject.toml                       # Python 3.11+ 项目配置，注册 `onetree` CLI
├── README.md                            # 使用说明与常用命令
├── docs/
│   └── PROJECT_DEV_PLAN.md              # 本架构与接口规范文档
├── skill/
│   └── onetree/
│       ├── SKILL.md                    # 唯一对外暴露的伴随式学习协议 Skill
│       └── references/curriculum.md    # 按需读取的联网建树参考规则（不暴露为独立 Skill）
├── scripts/
│   ├── init_skills.py                   # 一体化初始化薄包装入口（调用 onboarding / curriculum_agent）
│   ├── remove_skills.py                 # 独立安全卸载各客户端 OneTree Skills
│   ├── clean_local_data.py              # 本地课程、curriculum、知识树、锁文件与看板清理脚本
│   └── open_dashboard.py                # 前台运行本地交互看板（实时日志、Ctrl+C 联动停止 RSSHub）
├── data/                                # 默认本地学习数据目录（支持 $ONETREE_HOME / --data-dir 覆盖，已 gitignore）
│   ├── config.json                      # 用户画像与基础元数据
│   ├── .onetree.lock                   # 跨进程并发写入文件锁（fcntl.flock）
│   ├── trees/<course_id>.json           # 每门课程独立知识树文件
│   ├── specs/<course_id>.json           # 联网检索归档的结构化课程大纲 Spec
│   ├── chat_file_source/                # 对话附件按月归档（YYYY-MM/）与 links.md
│   └── changelog.jsonl                  # 追加式变更日志
├── src/onetree/
│   ├── models.py                        # 数据模型、枚举、校验器与 JSON 序列化
│   ├── utils.py                         # 单一事实来源：日期解析、标点容错归一化、薄弱判定与变更汇总
│   ├── scoring.py                       # 6 档语义、3 信号转移、单调遗忘曲线上限、逐层等权整数均值聚合
│   ├── storage.py                       # 原子 JSON/JSONL 读写、flock 写锁、原子批量更新、L3 防漂移与 L4→L5 升格
│   ├── templates.py                     # 懒加载内置课程 JSON 与防漂移课程 Spec 校验构建器
│   ├── review.py                        # 遗忘曲线冷却到期解锁报告
│   ├── curriculum_agent.py              # `agy` 调用、stream-json 实时进度流、自包含课程构建 Prompt 与实时进度输出
│   ├── integrations.py                  # 客户端集成统一管理（Skill 挂载/卸载、Sticky Rule、MCP 配置与客户端映射）
│   ├── onboarding.py                    # 统一初始化与引导引擎（数据驱动课程规划、按磁盘产物幂等续跑）
│   ├── builtin_curricula/*.json        # 随包发行的 4 份标准课程 Spec
│   ├── maintenance.py                   # 交互重置与知识树骨架还原
│   ├── cli.py                           # 9 个核心子命令 CLI（两步语义路由检索 + 确定性更新）
│   ├── queries.py                       # CLI 与 MCP 共用的 summary/get/search/history payload
│   ├── mcp_server.py                    # stdlib MCP JSON-RPC 2.0 stdio 适配器
│   └── viz.py                           # 零依赖纯静态单页 HTML 看板生成器
└── tests/
    ├── test_scoring.py
    ├── test_storage.py
    ├── test_cli.py
    ├── test_mcp.py
    ├── test_skill.py
    ├── test_viz.py
    └── test_scripts.py
```

### 2.5 伴随工作流接入层
- `onetree search <kw1> [kw2 ...]` 支持多关键词 OR 检索、关键词命中数排序和跨课程轮询。
- L1 `其他知识` 下初始化即存在 13 门固定 L2 大类空课（`数学`、`英语`、`语文`、`化学`、`物理`、`地理`、`生物`、`历史`、`政治`、`计算机`、`电子`、`经济`、`哲学`，对应 `other_*`）；这 13 门课程允许写入时按 `<大类>/<模块>/<概念>` 动态创建 L3 模块，且空大类不稀释其他专业课与本学科有效均分。
- `onetree-mcp` 通过标准库实现 stdio MCP，暴露 `summary`/`get`/`search`/`update`/`set`/`review`/`history`/`briefing` 八个领域工具；所有持久化仍由 `OneTreeStore` 完成，`onetree_briefing` 为纯本地只读查询（默认返回最新 1 期，并附带固定排版的无损 `markdown` 字段供 Agent 原样汇报）。
- 初始化按 `--target` 注册对应 MCP（默认 `agents` 对应 Codex，`all` 包含 Codex 与 Antigravity）；`--skip-skills` 时需显式 `--install-mcp`。Skill 挂载卸载、Sticky Rule 与 MCP 配置统一由 `integrations.py` 幂等管理，卸载脚本按目标客户端移除对应项并保留其他用户配置。

### 2.2 `config.json` Schema
```json
{
  "schema_version": "1.0",
  "user": {
    "education": "研究生一年级",
    "major": "计算机科学与技术",
    "focus_topics": ["CS336", "Learn Claude Code", "CMU 11-768"]
  },
  "created_at": "2026-12-12T10:00:00+08:00",
  "updated_at": "2026-12-12T20:00:00+08:00",
  "source_dir": "/path/to/OneTree/data/chat_file_source"
}
```

### 2.3 课程知识树 Schema（`trees/<course_id>.json`）
```json
{
  "course_id": "cs336_llm_scratch",
  "discipline": "大模型与系统前沿",
  "name": "CS336",
  "origin": "added",
  "ceiling_mode": "ebbinghaus",
  "initial_rating": 0,
  "computed_mastery": 10,
  "sources": ["https://cs336.stanford.edu/", "https://stanford-cs336.github.io/spring2026/"],
  "modules": [
    {
      "id": "hardware_and_kernel_optimization",
      "name": "加速器硬件体系与底层算子优化",
      "prior": 0,
      "computed_mastery": 10,
      "children": [
        {
          "id": "flashattention_online_softmax",
          "name": "FlashAttention 显存高效前向与反向算法",
          "computed_mastery": 10,
          "children": [
            {
              "id": "online_softmax_rescaling",
              "name": "在线 Softmax 数值重标定",
              "mastery": 10,
              "ceiling": 10,
              "last_applied_date": "2026-12-12",
              "last_seen_at": "2026-12-12T20:00:00+08:00",
              "evidence_count": 1,
              "misconceptions": [
                {"at": "2026-12-16 19:40", "content": "误以为必须保存完整注意力矩阵才能反向传播"}
              ],
              "insights": [
                {"at": "2026-12-16 19:50", "content": "在线 Softmax 本质上把全局归一化改写为流式状态更新"}
              ],
              "learned_points": [
                {"at": "2026-12-16 19:50", "content": "在线 Softmax 通过动态重标定累积块的归一化统计量避免物化完整注意力矩阵"}
              ],
              "contexts": [
                {
                  "at": "2026-12-16 19:50",
                  "context": "论文第 1 节导读",
                  "sources": [
                    {"kind": "file", "label": "paper.pdf", "ref": "2026-12/paper.pdf", "sha256": "a1b2c3d4e5f6"},
                    {"kind": "url", "label": "arXiv paper", "ref": "https://arxiv.org/abs/2609.3725"}
                  ]
                }
              ]
            }
          ]
        }
      ]
    }
  ]
}
```

### 2.4 `changelog.jsonl` Schema
每行记录单次事件：`timestamp`、`date`、`course_id`、`discipline`、`requested_path`、`resolved_path`、`redirected_from`、`signal`、`source`（`skill|manual|init`）、`created_node`、`created_module`、`created_paths`、`before`、`after`、`delta`、`ceiling_after`、`status`（`applied|skipped`）、`skip_reason`、`note`、`insight`、`learned`、`context`、`sources`、`course_mastery_after`。`sources` 是本次关联文件/URL 的 `SourceRef` 列表；`stage` 从 `ceiling` 推导，不持久化；叶子无 `children` 字段，变更记录不存 `stage_before` / `stage_after`。

对话来源集中归档在 `data/chat_file_source/`：附件按月保存并在 `.index.json` 中仅存文件 SHA-256 跨月去重索引，`YYYY-MM/links.md` 按月幂等列出关联 URL。`OneTreeConfig.source_dir` 可覆盖归档根目录。

---

## 3. 核心评分模型与确定性状态机

### 3.1 六档掌握度语义区间（整数 `0 ~ 100`）
| 分数区间 | 枚举 | 中文语义 | 回答自适应三档 |
| :--- | :--- | :--- | :--- |
| `x == 0` | `NONE` | **没有印象** | `0 <= x < 30`：保留标准专有名词；主线仅对核心陌生词给简明行内直觉锚点，次要/前置术语留给 Side Chat 按需深挖 |
| `1 <= x < 30` | `VAGUE` | **略有印象** | `0 <= x < 30`：保留术语与轻量主线锚点，提示历史误区并衔接已学背景；被直接追问时展开定义与直观例子 |
| `30 <= x < 60` | `MODERATE` | **较为了解** | `30 <= x < 60`：跳过基础定义，直击关键机制与边界条件 |
| `60 <= x < 90` | `FAMILIAR` | **熟悉** | `60 <= x <= 100`：零科普，直入核心结论与底层权衡 |
| `90 <= x < 100` | `PROFICIENT` | **掌握** | `60 <= x <= 100`：直接展开高阶分析 |
| `x == 100` | `MASTERED` | **精通** | `60 <= x <= 100`：仅由持续实战巩固达成，不开放自评 |

### 3.2 课程级 5 档初始化自评映射
仅在课程级别询问一次 5 档自评（**不开放 `100 / 精通`**）：`0` 没有印象、`10` 略有印象、`30` 较为了解、`60` 熟悉、`90` 掌握。

- **已学冷启动基础课**（`origin="cold_start"`）：`ceiling_mode = "full"`，所有节点上限直接置顶 `100`（`stage = 10`），仅受单日防刷约束。
- **新学/前沿自选课**（`origin="added"`）：默认 `ceiling_mode = "ebbinghaus"`（遗忘曲线渐进上限），第一天开放上限 `max(10, initial_rating)`，随后按 9 阶艾宾浩斯冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]`（对应累计第 `1, 2, 4, 7, 15, 30, 60, 90, 180` 天）每次巩固解锁 `+10` 直至 `100`（严禁跨天跳级）。

### 3.3 四大认知信号转移规则
1. **`misconception`（概念误解，必填 `note`）**：
   - 若节点当前分 `base == 0`，自动降级为 `unfamiliar` 落于 `10`（`略有印象`），并完整保留误区诊断 `note`（杜绝 `misconception` 出现 `0 → 10` 悖论）；
   - 已有掌握基础（`base > 0`）的节点统一扣减为 `max(10, base - 20)`（无论预设节点还是新建子点）；
   - **`ebbinghaus` 单调上限**：仅降低 `mastery`，**保留已解锁的历史 `ceiling` / `stage`**（高分回落后通过每日巩固 `+10` 快速恢复至既有上限，继续突破历史新高时再走遗忘曲线冷却）。
2. **`unfamiliar`（陌生提问）**：仅在用户明确对具体概念表示不懂或主动提问时触发；`base > 30` 时回落至 `20`，否则设为 `10`；`ebbinghaus` 模式下保留已解锁的历史 `ceiling` / `stage`，若落点恰好位于当前上限（如 `0 → 10` 或 `10/10` 重新暴露）则以当天作为冷却起点，否则清理过期日期进入每日 `+10` 恢复。
3. **`exposed`（导读涉猎）**：用于用户要求导读/介绍论文片段、章节或新主题的非惩罚性学习接触；`base == 0` 时升至 `10`（从“没有印象”进入“略有印象”），`base >= 10` 时保持原分不变（不扣高分也不刷分）；在 `ebbinghaus` 模式下，仅当节点处于当前上限且尚无冷却起点（`last_applied_date is None`）时自动锚定为当天，绝不重置已在进行中的冷却倒计时。
4. **`applied`（准确运用 / 深度追问，唯一常规提分信号）**：
   - `base == 100` → 跳过（`already_mastered`）；
   - `last_applied_date == today` → 跳过（`daily_cap_reached`，固定规则：单日每节点最多 `+10`）；
   - `ceiling_mode == "full"` 或 `base < ceiling` → `min(ceiling, base + 10)`；
   - `ceiling_mode == "ebbinghaus"` 且 `base == ceiling < 100`：若 `last_applied_date` 为空（如未实测的高分预设节点首次直接 `applied`）则锚定冷却起点（`cooldown_anchored`）；否则检查 `(today - last_applied_date).days >= ebbinghaus_cooldown_days[stage - 1]`，达标则 `stage + 1, ceiling + 10, mastery + 10`，未达标返回 `cooldown_active` 与 `next_eligible_date`。
   - *(人工 `set` 在 `ebbinghaus` 模式下设为 `10 ~ 90` 时同步以当天作为冷却起点，设为 `0` 或 `100` 以及 `full` 模式下置空 `last_applied_date`。)*

### 3.4 逐层等权纯整数算术均值聚合（四舍五入）
- **L4+ 分组节点**：**直接子节点**分数（`LeafNode.mastery` 或 `GroupNode.computed_mastery`）的纯整数四舍五入算术均值。
- **L3 模块节点**：**直接子节点**分数的纯整数四舍五入算术均值（无子节点时回退 `prior`），彻底杜绝深层 L5 细分稀释/拉高同级 L4 权重。
- **L2 课程 / L1 学科**：各自直接子节点 `computed_mastery` 的纯整数四舍五入算术均值。

---

## 4. CLI 接口契约（9 个子命令）

| 命令 | 职责 | 关键参数 |
| :--- | :--- | :--- |
| `onetree summary` | 首轮全局 L2+L3 目录概览 | `--json`, `--date` |
| `onetree get <path...>` | 单次批量拉取多路径节点 | `--json`, `--depth N`, `--full`, `--date` |
| `onetree search <kw...>` | 多关键词 OR 辅助反查 | `--limit N`, `--json` |
| `onetree update` | 确定性单条/批量更新，可选记录个人感悟、新学内容与背景 | `--path`, `--signal`, `--note`, `--insight`, `--learned`, `--context`, `--batch-json`, `--non-leaf-policy`, `--allow-new-module`, `--date`, `--json` |
| `onetree set` | 用户人工纠偏覆盖 | `--path`, `--value`, `--note`, `--non-leaf-policy`, `--allow-new-module`, `--date`, `--json` |
| `onetree import-course` | 从 Spec 或内置模板导入课程 | `--spec` / `--builtin`, `--rating`, `--origin`, `--ceiling-mode`, `--force`, `--json` |
| `onetree review` | 今日可巩固涨分清单（按最近变更倒序，含出题素材） | `--course`, `--date`, `--limit`, `--exclude-path`, `--json` |
| `onetree history` | 查看变更流与日趋势 | `--days`, `--course`, `--date`, `--filter-date`, `--json` |
| `onetree export-viz` | 导出零依赖静态 HTML 看板 | `--output`, `--date`, `--open` |

初始化统一由 `python3 scripts/init_skills.py` 负责。中断后重跑会跳过已导入课程，并复用校验通过的归档 Spec；流程不依赖 `.init_state.json`。内置大纲作为 `src/onetree/builtin_curricula/*.json` 随包发布，交互重置逻辑位于 `maintenance.py`。
---

## 5. 课程大纲构建与默认课程体系

- **内置默认课程（4 门）**：
  - 冷启动基础课（`cold_start / full`）：**`线性代数`**（10 模块 / 60 知识点）
  - 自选前沿课（`added / ebbinghaus`）：**`CS336`**（17 模块 / 109 知识点）、**`Learn Claude Code`**（忠实映射 `s01`–`s17` 共 17 模块 / 98 知识点）、**`CMU 11-768`**（忠实映射 Fall 2026 官方大纲 23 模块 / 138 知识点）
- **忠于课程官方目录优先（`skill/onetree/references/curriculum.md` + `validate_and_build_course_spec`）**：
  - 优先联网检索最新一期/最新年份官方课程主页、GitHub 仓库或经典教材目录；
  - 有明确官方分节/章目录时 1:1 忠实保留官方分层与顺序（上限 `30` 个 L3 模块、`12` 个 L4 概念/模块、`200` 个总概念/课程），仅剔除纯行政日程噪声；
  - 仅在实在找不到明确官方目录时才由 Agent 自行归纳 5~10 个概念模块；
  - 所有联网检索生成的结构化大纲统一归档至 `data/specs/<course_id>.json`。
