# KnowTree：AI 时代个人动态知识图谱与伴随式学习 Skill 开发计划

> **文档用途**：本规范用于指导 Coding Agent（如 agent‘）端到端实现个人知识图谱辅助学习工具 `KnowTree`。文档包含完整的数据模型、确定性状态机、CLI 接口契约、Skill 协议、可视化方案以及分阶段开发与测试验收标准。
> **制定日期**：2026-12-11

---

## 1. 项目定位与核心设计原则

### 1.1 要解决的核心痛点
1. **知识杂乱难成体系**：日常与 AI 的问答按“时间流”分散在各个会话中，缺乏一张长期演化的拓扑知识骨架。
2. **瞬时记忆与虚假掌握感**：AI 给出完美回答后“看懂了”不等于“掌握了”，缺乏跨时间间隔的验证与强化机制。
3. **AI 回答粒度失配**：AI 不知道用户的知识盲区与熟练区，导致对陌生概念跳过前置解释，对熟悉内容又冗长说教。

### 1.2 核心工作流闭环
1. **冷启动初始化**：输入学历、专业与可选的当前主攻专题 $\rightarrow$ 生成对应课程骨架 $\rightarrow$ **仅对课程级**逐门进行 5 档自评（`0 / 10 / 30 / 60 / 90`，不对具体知识点提问）$\rightarrow$ 课程内所有骨架节点统一赋该初始分且掌握度上限直接置顶为 `100`。
2. **对话伴随式注入（Skill）**：日常与 AI 对话时，通过轻量级 `SKILL.md` 按需读取对应领域的知识图谱状态。
3. **自适应讲解**：针对用户陌生知识穿插精炼解释，针对用户熟悉知识适当简略直奔重点；遇到期薄弱点顺路轻量抽查。
4. **对话后确定性更新**：AI 对本轮暴露的认知信号做极简分类 $\rightarrow$ 调用本地 Python CLI 确定性更新分数、重算父节点均值、追加按天变更日志 $\rightarrow$ 末尾 1～2 行回显变更。
5. **可视化与每日复盘**：本地静态 HTML 看板展示知识树热力图、每日变更时间轴与待巩固薄弱点。

### 1.3 五条最高架构铁律（agent‘ 必须严格遵守）
1. **语义与计算严格解耦（LLM Classifies, Python Computes）**：
   - LLM（Skill 层）**只负责**识别本轮核心知识点及 3 选 1 事件标签（`misconception` / `unfamiliar` / `applied`）。
   - **禁止**让 LLM 自行做分数加减、均值计算、遗忘周期判断或直接编辑 JSON 文件；所有数值运算与持久化必须通过本地 Python CLI 确定性执行。
2. **预设骨架 + 动态长叶子（Lazy Skeleton + Dynamic Leaf Growth）**：
   - 初始化仅生成 **L1（学科）→ L2（课程/专题）→ L3（核心模块）** 骨架；
   - **L4+（具体知识点，如 `锁 -> lost wakeup`）** 在日常对话中按需动态生长，避免冷启动时生成数千冗余节点。
3. **两级按需加载（Progressive Disclosure）**：
   - 常驻注入仅包含课程/模块级精简概览（控制 `< 300 tokens`）与最近薄弱点；
   - 仅当对话涉及特定领域时，通过 CLI 按需查询对应子树明细，避免上下文污染与 Token 浪费。
4. **全链路纯整数 `0 ~ 100` 百分制建模**：
   - 彻底放弃小数：所有存储字段、状态转移、CLI 入参出参及可视化展示统一使用 `0 ~ 100` 整数（父节点聚合四舍五入取整），天然杜绝浮点误差并极大降低心智负担。
5. **纯文本 + Git 友好存储**：
   - 零数据库依赖，采用按课程拆分的本地 JSON 文件 + 追加式 `changelog.jsonl`，方便版本回溯与人工编辑。

---

## 2. 仓库目录结构与数据 Schema

### 2.1 目标仓库目录结构
```text
knowtree/
├── pyproject.toml                  # Python 3.11+ 项目配置，注册 CLI 入口 `knowtree`
├── README.md
├── src/
│   └── knowtree/
│       ├── __init__.py
│       ├── cli.py                  # CLI 命令入口（argparse / typer）
│       ├── models.py               # 数据结构定义（dataclass / pydantic）
│       ├── scoring.py              # 6 档语义、3 信号转移、A2 遗忘曲线上限、平滑聚合核心算法
│       ├── storage.py              # 课程 JSON 与 changelog.jsonl 的原子读写
│       ├── templates.py            # 按学历/专业内置的课程与 L3 模块骨架模板
│       ├── review.py               # 到期复习/待巩固节点检索与每日复盘导出
│       └── viz.py                  # 静态单页可视化 dashboard.html 生成器
├── skill/
│   └── knowtree-learning/
│       └── SKILL.md                # 可直接挂载到 agent‘ / Claude Code 等客户端的 Skill 文件
├── data/                           # 运行时生成（建议独立 Git 追踪或默认位于 ~/.knowtree/）
│   ├── config.json                 # 用户画像、聚合权重 w0、A2 遗忘间隔等配置
│   ├── courses/
│   │   ├── cs_os.json              # 每门课程/专题一个独立树状 JSON 文件
│   │   ├── cs_ds.json
│   │   ├── math_linear_algebra.json
│   │   └── topic_llm_agents.json
│   └── changelog.jsonl             # 按时间追加的不可变变更日志
└── tests/
    ├── test_scoring.py             # 状态机、A2 遗忘曲线上限、防刷、聚合数学单测
    ├── test_storage.py             # 动态建路径、原子写入、回显日志单测
    └── test_cli.py                 # CLI 端到端集成测试
```

> **数据目录约定**：支持通过环境变量 `KNOWTREE_HOME`（默认 `~/.knowtree`）或命令行参数 `--data-dir` 指定数据目录，确保测试隔离且多项目全局共享同一份个人知识图谱。

### 2.2 配置文件 Schema（`config.json`）
```json
{
  "schema_version": "1.0",
  "user": {
    "education": "研究生一年级",
    "major": "计算机科学与技术",
    "focus_topics": ["大模型架构", "Agent Harness"]
  },
  "scoring": {
    "prior_weight": 3,
    "daily_applied_cap": 1,
    "a2_cooldown_days": [1, 1, 2, 3, 8, 15, 30, 30, 90]
  },
  "created_at": "2026-12-11T12:00:00+08:00",
  "updated_at": "2026-12-11T12:00:00+08:00"
}
```

### 2.3 课程知识树 Schema（`courses/<course_id>.json`）
严格树状层级结构：`L1 学科`（存为顶层字段）$\rightarrow$ `L2 课程`（文件根节点）$\rightarrow$ `L3 核心模块`（带 `prior`）$\rightarrow$ `L4+ 知识点/叶子`（按需生长）。所有掌握度与上限字段均为 `0 ~ 100` 整数。

```json
{
  "course_id": "cs_os",
  "discipline": "计算机科学",
  "name": "操作系统",
  "origin": "cold_start",
  "ceiling_mode": "full",
  "initial_rating": 60,
  "computed_mastery": 58,
  "modules": [
    {
      "id": "concurrency",
      "name": "并发与同步",
      "prior": 60,
      "computed_mastery": 50,
      "children": [
        {
          "id": "lock",
          "name": "锁",
          "computed_mastery": 20,
          "children": [
            {
              "id": "lost_wakeup",
              "name": "lost wakeup",
              "mastery": 20,
              "ceiling": 100,
              "stage": 10,
              "last_applied_date": null,
              "last_seen_at": "2026-12-11T20:15:00+08:00",
              "evidence_count": 1,
              "notes": ["曾混淆条件变量虚假唤醒与丢失唤醒"],
              "related_ids": [],
              "children": []
            }
          ]
        }
      ]
    }
  ]
}
```

> **字段与路径约定**：
> - `origin`：`"cold_start"`（冷启动初始化加入的课程）或 `"added"`（后续通过 `add-course` 新增的课程/专题）。
> - `ceiling_mode`：`"full"`（掌握度上限直接置顶为 `100`，**所有冷启动课程默认采用此模式**）或 `"a2"`（第一天开放上限 `10`，后续按 A2 遗忘曲线依次开放 `+10` 至 `100`，**后续新增课程默认采用此模式**）。课程下动态生长的新叶子默认继承所属课程的上限策略。
> - `stage`：表示当前已解锁的上限阶数（`1 ~ 10`，对应 `ceiling = stage * 10`，即 `10 ~ 100`）。
> - **节点路径寻址（Path Addressing）**：统一用 `/` 分隔的规范路径寻址，例如 `操作系统/并发与同步/锁/lost wakeup`（支持中文名或 `id` 匹配，自动做 trim 与大小写规范化）。如果 L4+ 中间节点（如 `锁`）不存在，写入时自动递归创建。

### 2.4 变更日志 Schema（`changelog.jsonl`）
每条记录占一行 JSON（Append-Only）：
```json
{
  "timestamp": "2026-12-11T20:15:00+08:00",
  "date": "2026-12-11",
  "course_id": "cs_os",
  "discipline": "计算机科学",
  "requested_path": "操作系统/并发与同步/锁",
  "resolved_path": "操作系统/并发与同步/锁/基础概念",
  "redirected_from": "操作系统/并发与同步/锁",
  "signal": "unfamiliar",
  "source": "skill",
  "created_node": true,
  "before": 60,
  "after": 20,
  "delta": -40,
  "ceiling_after": 100,
  "stage_before": 10,
  "stage_after": 10,
  "status": "applied",
  "skip_reason": null,
  "note": "询问条件变量为何会丢失唤醒",
  "course_mastery_after": 58
}
```
- `source` 枚举：`"skill"`（对话自动触发） / `"manual"`（用户手动 `set` 纠偏） / `"init"`（初始化）。
- `status` 枚举：`"applied"`（分数实际变化或新建节点） / `"skipped"`（触发单日上限或冷却未到，但刷新 `last_seen_at`）。
- `redirected_from`：仅当目标路径指向已有非叶子节点且 `--non-leaf-policy=fallback` 自动落到 `<node>/基础概念` 时非空，否则为 `null`。

---

## 3. 核心评分模型与确定性状态机（Exact Spec）

### 3.1 六档掌握度语义区间（整数 `0 ~ 100`）

| 整数掌握度 `x` | 区间定义 | 中文语义标签 | 英文枚举 |
| :---: | :---: | :---: | :---: |
| `0` | `x = 0` | 没有印象 | `NONE` |
| `1 ~ 29` | `0 < x < 30` | 略有印象 | `VAGUE` |
| `30 ~ 59` | `30 <= x < 60` | 比较熟悉 | `MODERATE` |
| `60 ~ 89` | `60 <= x < 90` | 熟悉 | `FAMILIAR` |
| `90 ~ 99` | `90 <= x < 100` | 非常熟悉 | `PROFICIENT` |
| `100` | `x = 100` | 精通 | `MASTERED` |

### 3.2 初始化冷启动规则与 5 档自评映射
冷启动初始化必须严格遵守以下 **3 条硬规则**：
1. **只询问课程级，绝不询问具体知识点**：`knowtree init` 仅采集学历、专业与课程列表（含可选自定义专题），随后**仅针对每门课程（L2）做一次自评**，不对课程内部的任何模块或具体知识点逐项提问；该课程预设骨架中的所有模块/知识点统一赋值为该门课程的自评分。
2. **5 档自评映射表**（仅 `精通 100` 不开放自评）：

| 自评档位 | 初始分 `prior` |
| :--- | :---: |
| 没有印象 | `0` |
| 略有印象 | `10` |
| 比较熟悉 | `30` |
| 熟悉 | `60` |
| 非常熟悉 | `90` |

3. **冷启动课程的掌握度上限直接置顶为 `100`**：
   - 所有在冷启动阶段加入的课程（`origin = "cold_start"`），课程设置 `ceiling_mode = "full"`，其课程内所有节点（包含初始骨架及后续在该课程下动态生长的叶子节点）的**掌握度上限直接置顶为 `100`（`ceiling = 100, stage = 10`）**，不受遗忘曲线冷却限制（仍严格遵守规则 3.1 单日每节点最多加分 1 次，每次步长统一为 `+10`）。
   - 冷启动结束后、后续日常通过 `knowtree add-course` 新增的课程/新学专题，默认设置 `ceiling_mode = "a2"`（第一天开放上限 `10`，后续按 A2 遗忘曲线依次开放 `+10` 至 `100`）。

### 3.3 三大更新信号转移规则（唯一真相源）
假设当前本地自然日为 `today`（格式 `YYYY-MM-DD`，按本地时区计算）。**全局采用 `0 ~ 100` 整数，不再区分 `90` 之前与之后，所有提分步长统一为 `+10`。**

#### 通用前置：目标节点定位与非叶子节点保护策略
- 若路径指向**已有叶子节点**：取其 `curr = node.mastery`, `ceiling = node.ceiling`, `stage = node.stage`。
- 若路径指向**尚不存在的新叶子节点**：自动创建缺失的 L4+ 中间节点与该叶子，记其所属 L3 模块先验 `prior = l3.prior`（若新增了未预设的 L3 模块，继承所属 L2 课程的 `initial_rating`）；新建叶子的上限继承所属课程策略：
  - `ceiling_mode == "full"`（冷启动课程）：`ceiling = 100, stage = 10`；
  - `ceiling_mode == "a2"`（后续新增课程）：第一天开放 `10`，若所属模块先验更高则不低于先验，即 `ceiling = max(10, prior)`, `stage = ceiling // 10`。
- 若路径指向一个**已有非叶子节点 `<node>`**（例如用户只提到了大概念 `锁`，下面已有细分子节点）：**禁止破坏已有子树结构**，具体处理方式由 CLI 参数 **`--non-leaf-policy <fallback|reject>`** 控制，**默认值为 `fallback`**：
  - **`fallback`（默认）**：自动重定向落到 `<node>/基础概念` 叶子节点（若不存在则按新建叶子规则自动创建），严格保证“只有叶子节点保存独立掌握度、非叶子节点严格由子节点聚合”的**树叶子不变量（Leaf Invariant）**；同时在返回 JSON 与 `changelog.jsonl` 中显式记录 `requested_path`、`resolved_path` 与 `redirected_from`。
  - **`reject`**：拒绝写入并返回非零退出码与错误码 `ERR_NON_LEAF_TARGET`（在报错信息中列出该节点下已有子节点列表，提示调用方指定更细粒度路径）。

#### 信号 1：`misconception`（用户 Prompt 暴露明确的概念/原理误解）
- **已有叶子节点**：`new_score = max(10, curr - 20)`（即 `-20`，最低降至 `10`）。
- **新建叶子节点**：直接初始化为 `new_score = 10`。
- **上限与阶段处理**：
  - 若节点所属课程为 `ceiling_mode == "a2"`：上限随实际掌握度同步回落，`ceiling = new_score`、`stage = new_score // 10`（需重新按 A2 遗忘曲线巩固回升）。
  - 若节点所属课程为 `ceiling_mode == "full"`（冷启动课程）：`ceiling` 保持 `100`、`stage` 保持 `10` 不变。
- **备注记录**：若传入 `note`，追加至 `node.notes`（去重，最多保留最近 5 条）。
- **不受单日加分上限限制**（同日内即使先加分后暴露误解，误解扣分依然立即生效）。

#### 信号 2：`unfamiliar`（用户主动提问暴露对某知识的陌生）
- 取基线 `base = curr`（已有节点）或 `base = prior`（新建叶子节点）。
- **分档重置**：
  - 若 `base > 30`：`new_score = 20`（直接变为 `20`）。
  - 若 `base <= 30`：`new_score = 10`（直接变为 `10`）。
- **上限与阶段处理**：同信号 1（`a2` 模式同步回落 `ceiling = new_score, stage = new_score // 10`；`full` 模式保持 `ceiling = 100, stage = 10`）。
- **不受单日加分上限限制**。

#### 信号 3：`applied`（唯一提分信号：准确运用 / 提出切中机制的深度追问）
- 取基线 `base = curr`（已有节点）或 `base = prior`（新建叶子节点）。
- **规则 3.1：单日防刷上限（所有节点统一适用）**
  - 检查 `node.last_applied_date == today`：若为真，**不加分**，返回 `status="skipped", skip_reason="daily_cap_reached"`（仅刷新 `last_seen_at`）。
- **规则 3.2：统一 `+10` 提分与上限解锁逻辑**
  - **情形 A：上限已置顶或当前尚未触顶（`ceiling_mode == "full"`，或 `base < ceiling`）**：
    - 无需等待冷却（例如冷启动课程节点，或 `a2` 模式下第一天新建 `0` 分节点且 `ceiling = 10`），直接执行：
      - `new_score = min(ceiling, base + 10)`（每次严格 `+10`）；
      - `node.last_applied_date = today`。
  - **情形 B：已触达当前弹性上限（`ceiling_mode == "a2"` 且 `base == ceiling < 100`）**：
    - 采用 **A2 经典艾宾浩斯累计复习表**（第一天开放 `10`，后续按累计第 `1, 2, 4, 7, 15, 30, 60, 90, 180` 天依次开放 `+10` 直至 `100` 精通），对应的 9 阶相邻冷却天数数组为：
      ```python
      A2_COOLDOWN_DAYS = [1, 1, 2, 3, 8, 15, 30, 30, 90]
      ```
    - 完整 10 阶解锁对照表（`stage = ceiling // 10`）：
      | 阶段 `stage` | 当前分数 / 上限 | 解锁下一档所需冷却天数（距上次 `last_applied_date`） | 累计经过天数 | 解锁后分数 / 新上限 | 解锁后 `stage` |
      | :---: | :---: | :---: | :---: | :---: | :---: |
      | `1`（第一天开放） | `10` | `1 天` | 第 `1` 天 | `20` | `2` |
      | `2` | `20` | `1 天` | 第 `2` 天 | `30` | `3` |
      | `3` | `30` | `2 天` | 第 `4` 天 | `40` | `4` |
      | `4` | `40` | `3 天` | 第 `7` 天 | `50` | `5` |
      | `5` | `50` | `8 天` | 第 `15` 天 | `60` | `6` |
      | `6` | `60` | `15 天` | 第 `30` 天 | `70` | `7` |
      | `7` | `70` | `30 天` | 第 `60` 天 | `80` | `8` |
      | `8` | `80` | `30 天` | 第 `90` 天 | `90` | `9` |
      | `9` | `90` | `90 天` | 第 `180` 天（6个月） | `100`（精通） | `10` |
    - 校验逻辑：
      - 若 `node.last_applied_date is None`（例如用户手动 `set` 或新增课程初始自评 `>= 10` 且尚未在对话中巩固过）：置 `last_applied_date = today`，保持原分不变，返回 `status="skipped", skip_reason="cooldown_anchored"`。
      - 否则计算 `elapsed_days = (today - node.last_applied_date).days`，取 `required = A2_COOLDOWN_DAYS[stage - 1]`：
        - 若 `elapsed_days >= required`：`new_stage = stage + 1`，`new_ceiling = min(100, new_stage * 10)`，`new_score = min(new_ceiling, base + 10)`（每次严格 `+10`，**绝不跳级**），`node.last_applied_date = today`。
        - 否则：冷却未满，保持原分不变，返回 `status="skipped", skip_reason="cooldown_active"`，附带 `next_eligible_date = last_applied_date + timedelta(days=required)`。
- **规则 3.3：已精通区（`base == 100`）**
  - 保持 `100` 不变，刷新 `last_seen_at`，返回 `status="skipped", skip_reason="already_mastered"`。

#### 信号 4（忽略 / 噪声过滤，在 Skill 层拦截）
以下场景**禁止调用更新**：
- 用户复制粘贴的报错堆栈、论文原文或第三方文档中偶然出现的专业术语；
- 纯工具性/搬砖指令（格式转换、翻译、润色、写样板脚本）；
- AI 自己在回答中顺带提及、但用户未表达理解或困惑的衍生概念。

### 3.4 非叶子节点掌握度聚合规则
所有非叶子节点的 `computed_mastery` 在每次写入后自动重算并落盘（四舍五入为 `0 ~ 100` 整数）：
1. **L4+ 中间分组节点**（有子节点的 L4+ 节点）：取其子树下所有实际叶子节点 `mastery` 的算术平均。
2. **L3 核心模块节点**：
   - 若该模块下**尚无**任何 L4+ 叶子节点：`computed_mastery = prior`（前端可视化标记为“仅先验估算”）。
   - 若该模块下有 $n \ge 1$ 个实际叶子节点 $\{s_1, \dots, s_n\}$，使用贝叶斯平滑公式（默认 $w_0 = 3$，在 `config.json` 中设为 `0` 即严格退化为纯叶子算术平均）：
     $$\text{score}(L3) = \text{round}\left(\frac{w_0 \cdot \text{prior} + \sum_{i=1}^{n} s_i}{w_0 + n}\right)$$
3. **L2 课程节点**：取其所有 L3 模块 `computed_mastery` 的算术平均（避免单个高频聊天的模块长出大量叶子后淹没其余模块）。
4. **L1 学科汇总**（查询/可视化时实时聚合）：取该学科下所有 L2 课程 `computed_mastery` 的算术平均。

---

## 4. CLI 接口契约（`knowtree`）

所有面向 AI Skill 调用的命令均支持 `--json` 输出结构化 JSON，确保输出紧凑、稳定、低 Token 消耗。所有掌握度数值参数与返回值均为 `0 ~ 100` 整数。

| 命令 | 用途与行为 | 关键参数 |
| :--- | :--- | :--- |
| `knowtree init` | 交互式冷启动向导：输入学历、专业、追加自定义专题 $\rightarrow$ 展示对应课程清单（可增删）$\rightarrow$ **仅对每门课程（L2）进行 5 档自评（`0 / 10 / 30 / 60 / 90`，不对具体知识点提问）** $\rightarrow$ 生成 `config.json` 与课程骨架 JSON，课程内所有节点统一赋该初始分且 `ceiling_mode="full"`（上限置顶 `100`）。支持 `--non-interactive --config <file>` 方便测试与脚本化。 | `--non-interactive`, `--force` |
| `knowtree summary` | **常驻轻量注入接口**（输出严格精简 `< 300 tokens`）：返回用户背景、各学科/课程掌握度总览、各课程 L3 模块概览、最近 5 个薄弱/误区节点（`mastery <= 20` 或带 `notes`）以及 3 个待复习到期节点。 | `--json`, `--compact` |
| `knowtree get <path>` | **按需子树查询接口**：按课程名或节点路径（如 `操作系统` 或 `操作系统/并发与同步`）返回该子树的完整叶子状态、当前上限与上限策略、历史误区 `notes` 与下次可提分冷却日期。 | `--json`, `--depth N` |
| `knowtree search <keyword>` | 跨课程模糊检索匹配知识点名称或 `notes` 的节点路径与当前掌握度，防止重复建同义节点。 | `--json`, `--limit 10` |
| `knowtree update` | **核心写入接口**：接收 1～3 条更新事件（支持单条参数或 `--batch-json` 批量提交），执行第 3 章确定性状态机、自动建缺失路径、按 `--non-leaf-policy` 处理非叶子目标（默认 `fallback` 自动落到 `<node>/基础概念`）、重算聚合分、原子写入文件并追加 `changelog.jsonl`，返回简明变更摘要供 AI 末尾回显。 | `--path`, `--signal`, `--note`, `--batch-json`, `--non-leaf-policy <fallback\|reject>` (默认 `fallback`), `--date YYYY-MM-DD`, `--json` |
| `knowtree set` | **人工纠偏接口**：用户直接覆盖指定节点的掌握度（如 `--value 60`，接受 `0 ~ 100` 中 `10` 的整数倍），同样受 `--non-leaf-policy` 保护（默认 `fallback`），在 `a2` 模式下同步 `ceiling = max(10, value)` 与 `stage = ceiling // 10`，记录 `source="manual"` 日志。 | `--path`, `--value`, `--note`, `--non-leaf-policy <fallback\|reject>` |
| `knowtree add-course` | 日常随时新增一门新课程或新科研专题（含自定义 L3 模块列表与 5 档初始评分 `0 / 10 / 30 / 60 / 90`，默认 `ceiling_mode="a2"`）。 | `--discipline`, `--name`, `--rating`, `--modules`, `--ceiling-mode <a2\|full>` |
| `knowtree review` | **复习与复盘助手**：筛选两类高价值节点：(1) 停留在 `10 ~ 30` 且超过 5 天未见面的薄弱点；(2) `ceiling_mode="a2"` 下当前冷却已到期、今天巩固即可解锁下一档 `+10` 的待复习节点。支持输出 Markdown 复盘清单（可直接贴入 GitBook）。 | `--days 5`, `--format md\|json` |
| `knowtree history` | 按天查看知识图谱变更统计与明细（今日新增、暴露误区、提分记录、每日净变化曲线数据）。 | `--days 7`, `--date YYYY-MM-DD`, `--json` |
| `knowtree export-viz` | 将本地全部课程 JSON 与 `changelog.jsonl` 打包渲染为一个**纯静态单页 HTML 文件**（`dashboard.html`），双击浏览器直接打开查看，无需启动后端服务。 | `--output dashboard.html` |

---

## 5. AI Skill 协议规范（`skill/knowtree-learning/SKILL.md`）

agent‘ 需在 `skill/knowtree-learning/SKILL.md` 中落地一份精炼、高执行力的 Skill 文档（含标准 YAML frontmatter：`name: knowtree-learning` 与清晰的 `description`），完整覆盖以下 5 步行为准则：

### Step 1：按需读取上下文（绝不盲猜）
- 会话开始或首次涉及专业知识问答时，运行 `knowtree summary --json` 获取用户全局知识概览。
- 当用户当前 Prompt 明显涉及某个具体课程或技术领域时：
  1. 运行 `knowtree get "<课程或模块路径>" --json` 拉取该分支的细粒度掌握度与历史误区 `notes`；
  2. 若不确定某个概念是否已建档，先运行 `knowtree search "<关键词>" --json` 避免创建重复同义节点。

### Step 2：监测用户 Prompt（3 选 1 判定 + 噪声防火墙）
- 检查用户本轮 Prompt，仅提取 **1～3 个最核心的知识点** 判定事件类型：
  - `misconception`：用户明确说错了原理、机制、前提假设或因果关系（同时起草一句简短 `note` 描述误区）；
  - `unfamiliar`：用户直接发问或明确表达不懂某概念/机制；
  - `applied`：用户在 Prompt 中正确运用了某概念分析问题，或提出了切中核心机制的进阶追问。
- **严防误判（必须忽略的场景）**：
  - 用户直接粘贴的报错堆栈、终端日志、代码片段或论文原文里自带的术语 $\rightarrow$ **不视为熟悉，不触发 `applied`**；
  - 纯格式转换、翻译、润色等搬砖任务 $\rightarrow$ **不触发任何更新**；
  - AI 自己在回答里顺带扩展科普、用户未表态的概念 $\rightarrow$ **不主动新建/提分**。

### Step 3：自适应回答策略（控制讲解篇幅，不喧宾夺主）
在回答用户主问题时，根据相关知识点的掌握度分档调节深度：
- **陌生 / 略有印象（`0 <= x < 30`）**：用 **1～2 句直觉类比 + 核心定义** 点透前置概念（科普篇幅控制在整体回答的 20% 以内，不喧宾夺主）；若节点 `notes` 存在历史误区，温和提醒避坑；结尾可附一句轻量钩子（如“需要我展开推一下 X 的细节吗？”）。
- **比较熟悉（`30 <= x < 60`）**：**跳过基础定义**，直接点出该知识在当前问题中的关键机制、边界条件或易错点。
- **熟悉 / 非常熟悉 / 精通（`60 <= x <= 100`）**：**完全省略基础科普**，直接使用专业术语切入结论、底层原理与核心 Trade-off。

### Step 4：顺路轻量复习（零打扰抽查）
- 如果本轮涉及的领域下存在 **待巩固节点**（`10 <= x <= 30` 且 `>= 5` 天未见，或 `ceiling_mode="a2"` 下当前 A2 冷却已到期、巩固即可解锁下一档 `+10` 的节点），**且与当前话题高度相关**，在主回答末尾最多附带 **1 句**极简验证提问；用户若答对，下一轮自然触发 `applied` 提分。严禁在用户赶时间做工具任务时强行出题打断。

### Step 5：提交更新与透明回显
- 回答结束前，若有有效更新事件（1～3 个），调用 `knowtree update --batch-json '...' --json` 提交修改（默认采用 `--non-leaf-policy fallback`，若路径恰好落在已有非叶子节点上会自动落到 `<node>/基础概念`）。
- 在回复最末尾用 **1～2 行极简引用块** 展示本次变动（若无更新或全部因冷却/防刷跳过且无需打扰，可省略或极简提示）：
  ```markdown
  > 📊 **知识图谱更新**：`操作系统/并发与同步/锁/lost wakeup` `60 → 20`（陌生提问，记录误区）｜`大模型架构/注意力机制/KV Cache` `60 → 70`（准确运用）
  ```
- 若用户随后反驳 AI 的判断（如“这个我其实很熟，调回 60”），立即调用 `knowtree set` 纠偏。

---

## 6. 本地可视化看板规范（`knowtree export-viz`）

由 Python 将数据直接内嵌到一个**零外部运行时依赖（或仅引用稳定 CDN / 内联 SVG+Canvas）的纯静态单页 `dashboard.html`** 中，包含 4 个核心视图：
1. **顶部总览指标卡**：覆盖学科数、已触达实测叶子数、平均掌握度（`0 ~ 100`）、今日变更数、待复习/可解锁下一档节点数。
2. **交互式可折叠知识树热力图（主视图）**：
   - 支持按 `L1 学科 → L2 课程 → L3 模块 → L4+ 知识点` 逐级展开/折叠与搜索高亮；
   - **6 档视觉色阶**明确区分掌握程度（灰 `0` / 红橙 `1~29` / 琥珀 `30~59` / 浅蓝 `60~89` / 翠绿 `90~99` / 金色 `100 精通`）；
   - **虚实样式区分**：仅有初始化先验的 L3 节点显示为虚线/浅标（`估算`），有真实对话叶子的节点显示为实心（`已实测`）；
   - 点击任意叶子节点弹出侧边详情抽屉：当前分数（`0 ~ 100`）、6 档标签、上限模式标识（`冷启动置顶 100` 或 `A2 上限解锁进度条 10→100 + 下次冷却倒计时`）、历史误区 `notes`、该节点专属变更轨迹。
3. **每日演化趋势图 & 变更日志时间轴**：
   - 折线/柱状图展示按天的知识点新增、误区暴露与提分活跃度；
   - 按天分组的变更流，一眼看清每天学了什么、哪块变强了、哪块暴露了短板。
4. **待巩固与到期解锁清单**：
   - 一键过滤“历史误区薄弱点”与“A2 冷却到期可解锁下一档 `+10` 的节点”。

---

## 7. 内置冷启动课程模板（优先覆盖计算机研究生）

在 `src/knowtree/templates.py` 中至少内置以下预设模板（并支持其他专业通过通用结构快速自定义）：
- **计算机科学与技术（本科 + 研究生基础课）**：
  1. `数学基础`：高中数学、高等数学、线性代数、概率论与数理统计、离散数学
  2. `语言与通识`：高中英语 / 学术英语阅读与写作
  3. `计算机核心专业课`：数据结构与算法、计算机组成原理、操作系统、计算机网络、数据库系统、编译原理
  4. `AI 与科学智能基础`：机器学习基础、深度学习基础、最优化方法
- **前沿科研专题模板（供用户按需勾选或自由新建）**：
  - `大模型架构（LLM Architecture）`：Transformer 变体、位置编码、注意力优化与 KV Cache、反向传播与数值稳定性、分布式训练与显存优化、后训练与对齐
  - `AI Agents 与 Agent Harness`：规划与推理（ReAct/CoT）、工具调用与协议（MCP/Skills）、记忆与状态管理、多轮交互与容错、评估与 Benchmark、沙箱与安全控制
  - `Python 与深度学习工程`：PyTorch 底层与 Autograd、CUDA/性能剖析、异步与并发、测试与可复现工程

*(每个课程模板预先内置 6～10 个高质量 L3 核心模块名称；冷启动时**仅针对课程本身进行 5 档询问**，不逐个询问模块或知识点，选定课程分数后统一赋给其内部所有预设节点，确保冷启动 2 分钟完成即可投入使用。)*

---

## 8. 分阶段开发里程碑与 agent‘ 验收标准

建议严格按以下 **5 个 Phase** 指挥 agent‘ 顺序推进，每个 Phase 完成后必须跑通对应 `pytest` 验收再进入下一阶段：

### Phase 1：项目脚手架与核心确定性评分引擎
- **目标文件**：`pyproject.toml`, `src/knowtree/models.py`, `src/knowtree/scoring.py`, `tests/test_scoring.py`
- **交付内容**：
  - 定义所有数据模型与 6 档语义映射函数、5 档初始化评分映射（`0 / 10 / 30 / 60 / 90`）；
  - 实现 3 大信号（`misconception` / `unfamiliar` / `applied`）的纯整数 `0 ~ 100` 状态机（全局统一 `+10` 步长）；
  - 实现单日防刷校验、`ceiling_mode="full"`（冷启动课程上限直达 `100`）与 `ceiling_mode="a2"`（第一天开放 `10`，按 A2 遗忘曲线 9 阶冷却数组 `[1, 1, 2, 3, 8, 15, 30, 30, 90]` 依次开放 `+10` 至 `100`，降分时上限同步回落）双模式；
  - 实现 L4+ $\rightarrow$ L3（贝叶斯平滑 $w_0=3$，支持 `w0=0` 退化纯均值）$\rightarrow$ L2 $\rightarrow$ L1 的聚合重算。
- **验收标准（必须覆盖的单元测试）**：
  1. 新建节点与已有节点分别触发 3 类信号的精确分数断言；
  2. 同日多次 `applied` 仅第一次生效，其余返回 `daily_cap_reached`；
  3. **冷启动课程节点（`ceiling_mode="full"`）**：从 `60` 连续 4 个不同自然日触发 `applied`，不受冷却限制、精确按 `70 → 80 → 90 → 100` 递增；
  4. **新增课程节点（`ceiling_mode="a2"`）**：新节点第 0 天触发 `applied` 由 `0 → 10`，随后严格按第 `1, 2, 4, 7, 15, 30, 60, 90, 180` 天连续巩固精确依次升至 `20 → ... → 100`；提前 1 天触发必被 `cooldown_active` 拦截，且跨越 365 天触发一次也只解锁 `+10`、绝不跳级；
  5. `a2` 模式下 `50` 分节点触发 `misconception` 降为 `30` 且 `ceiling=30, stage=3`；触发 `unfamiliar` 降为 `20` 且 `ceiling=20, stage=2`；`full` 模式下同样扣分但 `ceiling` 保持 `100`、`stage` 保持 `10`；
  6. 聚合分数在“无叶子 / 1 个叶子 / 10 个叶子 / `w0=0`”四种情形下精确无误。

### Phase 2：存储层、模板库与冷启动初始化
- **目标文件**：`src/knowtree/storage.py`, `src/knowtree/templates.py`, `tests/test_storage.py`
- **交付内容**：
  - 原子文件写入（先写临时文件再 `os.replace`，防中断损坏 JSON）；
  - 规范路径解析、动态创建 L4+ 中间节点与叶子节点；
  - 实现非叶子节点保护策略（支持 `non_leaf_policy="fallback"` 默认重定向至 `<node>/基础概念` 与 `non_leaf_policy="reject"` 显式拒绝报 `ERR_NON_LEAF_TARGET`）；
  - `changelog.jsonl` 追加（含 `requested_path / resolved_path / redirected_from`）与按日期范围读取；
  - 内置计算机专业 + 研究生专题课程与 L3 模块模板，冷启动生成课程时统一设 `origin="cold_start", ceiling_mode="full"` 并将课程自评分批量赋给该课程下所有预设节点。
- **验收标准**：
  - `pytest tests/test_storage.py` 通过：覆盖冷启动批量赋分与 `ceiling=100` 继承、动态 6 层路径生长、`fallback` 自动落到 `<node>/基础概念`（不破坏原有子节点）与 `reject` 报错两种非叶子策略、中文路径匹配、日志解析与聚合回写一致性。

### Phase 3：完整 CLI 工具与复习复盘命令
- **目标文件**：`src/knowtree/cli.py`, `src/knowtree/review.py`, `tests/test_cli.py`
- **交付内容**：
  - 实现第 4 章列出的全部 9 个核心子命令（`init` / `summary` / `get` / `search` / `update` / `set` / `add-course` / `review` / `history`）；
  - `init` 交互流严格**仅询问课程级 5 档自评（`0 / 10 / 30 / 60 / 90`）**，不出现逐知识点提问；
  - `update` 与 `set` 暴露 `--non-leaf-policy <fallback|reject>` 参数（默认 `fallback`）；
  - `summary --json` 严格控制输出体积（常规 15 门课场景下输出字符数精简，适合常驻注入）；
  - `review --format md` 生成可直接粘贴进每日学习日志的 Markdown 复盘清单。
- **验收标准**：
  - `pytest tests/test_cli.py` 通过：完整端到端测试 `init --non-interactive`（验证冷启动课程全为 `ceiling_mode="full"` 且仅按课程赋分）$\rightarrow$ `add-course`（验证默认 `ceiling_mode="a2"`）$\rightarrow$ `summary` $\rightarrow$ `update --batch-json`（覆盖默认 `fallback` 重定向与 `--non-leaf-policy reject` 报错，以及跨多日 `--date` 模拟）$\rightarrow$ `get` $\rightarrow$ `set` $\rightarrow$ `review` $\rightarrow$ `history`。

### Phase 4：AI Skill 文件与真实对话联调
- **目标文件**：`skill/knowtree-learning/SKILL.md`
- **交付内容**：
  - 编写简洁、无歧义、指令遵循度高的 `SKILL.md`（控制在 80～120 行以内，含调用示例、3 选 1 判定速查表、噪声防火墙清单、三档回答篇幅控制、末尾回显格式）；
  - 在 `README.md` 中补充如何将该 Skill 挂载到 agent‘ / Claude Code / 其他支持 Skill 的 Agent 客户端的安装说明。
- **验收标准**：
  - 人工用 5 个典型对话场景做 Smoke Test：(1) 暴露概念误解；(2) 零基础陌生提问；(3) 准确运用并进阶追问；(4) 粘贴含大量专业名词的报错日志（验证不误加分）；(5) 纠正 AI 误判并调用 `knowtree set`。

### Phase 5：本地静态可视化看板（`export-viz`）
- **目标文件**：`src/knowtree/viz.py`, `tests/test_viz.py`
- **交付内容**：
  - 实现 `knowtree export-viz --output dashboard.html`，生成自包含单页 HTML；
  - 实现第 6 章的 4 大视图（顶部概览卡、6 档热力可折叠知识树、按天演化趋势与日志时间轴、待复习/到期解锁清单），支持离线直接用浏览器打开、搜索过滤和节点详情抽屉。
- **验收标准**：
  - 生成的 HTML 无语法错误、空数据与大数据集（15 门课 + 100 叶子 + 200 条日志）下均正常渲染，单元测试验证数据结构注入正确。

---

## 9. 指挥 agent‘ 开发的参考发令模板

你可以直接按 Phase 复制以下指令指挥 agent‘ 逐步实现与验收：

### 启动指令（Phase 1）
> 请先完整阅读 `PROJECT_DEV_PLAN.md`。现在我们开始执行 **Phase 1**：初始化 `knowtree` Python 项目脚手架，并严格按照第 2、3 章规范实现 `models.py` 和 `scoring.py`（全链路采用 `0 ~ 100` 整数百分制，严格实现 6 档语义、5 档冷启动初值 `0 / 10 / 30 / 60 / 90`、3 类信号、全局统一 `+10` 步长、单日防刷、冷启动课程置顶上限 `ceiling_mode="full"` 与新增课程 A2 遗忘曲线 `10 → 100` 冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]` 双模式，以及贝叶斯平滑聚合）。完成后编写 `tests/test_scoring.py` 覆盖第 8 章列出的全部边界用例，运行 `pytest` 确保 100% 通过后再向我汇报。

### 续作指令（Phase 2 ~ 5）
> Phase 1 验收通过。现在继续按 `PROJECT_DEV_PLAN.md` 执行 **Phase 2**（或 Phase 3 / 4 / 5），保持所有接口字段与文档契约完全一致，补齐对应单元测试并运行全量 `pytest`，确保已有测试全部通过且无回归。

### 关键 Code Review 检查点（给你的自查清单）
1. **纯整数一致性**：所有存储字段、CLI 参数与返回 JSON 中的掌握度/上限是否全部统一为 `0 ~ 100` 整数（无小数残留）？
2. **冷启动边界**：`knowtree init` 是否只询问课程级（绝不询问单个知识点）、5 档初值是否为 `0 / 10 / 30 / 60 / 90`、冷启动课程内所有节点是否均赋该初始分且上限直接置顶为 `100`？
3. **A2 不跳级**：对 `ceiling_mode="a2"` 的节点，把 `--date` 直接往后跳 365 天，测试 `10` 分节点触发一次 `applied` 后是否只解锁并升到 `20`（严禁一步跳到 `100`）？
4. **非叶子防破坏与 CLI 策略**：向已有子节点的非叶子节点 `<node>` 执行 `update` 时，默认 `--non-leaf-policy fallback` 是否自动安全落到 `<node>/基础概念` 且不丢失原有子节点；传入 `--non-leaf-policy reject` 是否正确拒绝并返回 `ERR_NON_LEAF_TARGET`？
5. **Skill 精简度**：`knowtree summary --json` 的输出是否真的够短，不会拖垮日常对话的上下文窗口？
