# KnowTree 课程大纲构建 Skill 中文译解

本文是 [`knowtree-curriculum` Skill](../skill/knowtree-curriculum/SKILL.md) 的中文译文与阅读说明。原 Skill 是新增或扩展课程时使用的执行协议；本文用于帮助维护和理解该协议。若译文与源文件不一致，以源文件为准。

## 这份 Skill 负责什么

它负责把一门课程或学科整理成适合 KnowTree 的知识树：先检查本地已有课程，再从权威资料查证课程结构，按课程自己的知识单元建立 L3 模块和 L4 概念，给用户预览并询问课程级自评，最后由 `knowtree import-course` 校验并导入。

核心分工是：**LLM 负责查资料与组织结构，Python 负责验证和落盘**。课程必须依据可追溯来源；有明确章节或官方目录时要保留原有边界，不可为了简短而重组；只有来源没有明确目录时才允许自行归纳模块。

## 关键术语

- **L1 学科 / L2 课程 / L3 模块 / L4 概念**：大纲的归属分类、课程、课程内模块和模块下的原子知识点。
- **官方目录忠实原则**：保留官方单元名称、编号、边界和顺序；只去掉周次、作业等日程或行政噪声。
- **课程级自评**：整门课只询问一次五档初始评分，不对模块或概念分别评分，也不允许自评为 100。
- **Spec**：待校验导入的结构化 JSON，包含课程元数据、来源和 L3/L4 列表。

## 全文中文译文

### KnowTree 课程大纲构建器（防漂移子 Skill）

> **核心原则（LLM 研究和组织，Python 验证和持久化）**：使用网络搜索，以权威来源为每门课程提供依据；按**概念知识领域**组织课程（绝不按周次或讲次组织）；只询问一次课程级五档自评；严格通过 `knowtree import-course` 保存（绝不手工编辑 `~/.knowtree/courses/*.json`）。

### 步骤 1：先检查现有课程与学科

1. 运行 `knowtree summary --json --compact` 查看已有课程和 L1 `disciplines`：
   - 如果课程已经存在，先向用户确认是否使用 `--force` 覆盖。
   - 如果返回 `ERR_CONFIG_NOT_FOUND`（数据目录全新），可以直接继续；`knowtree import-course` 会自动建立有效的 `config.json`。如果用户想先填写个人资料，也可以让其运行 `knowtree init`。
2. 如果请求的课程匹配内置模板，可以直接运行 `knowtree add-course --name "<课程名>" --rating <0|10|30|60|90> --json`，也可以继续步骤 2–5 查证资料并定制大纲。

### 步骤 2：基于多个权威来源开展网络研究（优先最新开课版本）

按以下严格的来源与时效优先级搜索课程的官方结构：

1. **先查最新版本（强制）**：始终先明确搜索最新学期/年度课程，或最新版教材。例如使用当前年份查询：`<课程> 2026 syllabus`、`<课程> spring 2026` / `fall 2026`、`<课程> latest`，或查询官方 GitHub 组织（例如 `stanford-cs336`）。如果已有更新版本（例如 CS336 Spring 2026），不能停留在过时的 2024/2025 资料。确认没有更新大纲后才能退回较早学期。
2. **官方课程主页 / 最新学期大纲 / 官方 GitHub 仓库**，例如 `cs336.stanford.edu`、`stanford-cs336.github.io`、`ocw.mit.edu`、`pdos.csail.mit.edu`。
3. **权威教材目录**，例如线性代数的 Strang / Axler，操作系统的 OSTEP。
4. **高信噪比讲义、大学课程笔记或结构清晰的工程博客**。

在 `sources` 中收集 **1–3 条规范的原始 `https://...` URL**，优先最新学期的官方页面。不要粘贴搜索引擎跳转链接（例如 `grounding-api-redirect`）。不要编造检索来源无法支持的模块或概念。

### 步骤 3：保留课程原有目录并防止结构漂移

将检索到的课程整理为两层结构（**L3 模块 → L4 原子叶子概念**），并遵循以下规则；`knowtree import-course` 会确定性校验这些约束：

- **优先忠实保留官方目录（强制）**：
  1. 如果课程有明确的官方目录，例如官方 GitHub 的 `s00`–`s20` 课次/章节树、教材章节或大纲主题单元，应**忠实保留原始单元边界、官方前缀/编号（如 `s00`、`s01`、`Ch1`）和顺序**，并将其作为 L3 模块。不要任意把官方章节合并或改写成少数由 Agent 总结的分类桶。如果官方标签只有代号或数字（如 `s08`、`Part 2`），应补上官方主题标题（如 `s08 Context Compact：四步上下文压缩管线`），让 L3 名称本身便于语义路由。
  2. 只删除纯行政或日程噪声（禁止作为模块的名称包括：`Week 1`、`Lecture 3`、`第 2 周`、`Assignment 1`、`Homework 2`、`Midterm`、`Final Exam`、`Guest Lecture`、`Course Logistics`）。如果官方安排使用类似 `Week 1: Tokenization` 的日历名称，去掉 `Week 1` 前缀，保留实际官方主题名称和原有顺序。
  3. **仅在没有清晰官方目录时才由 Agent 归纳**：例如开放式自学主题由分散博客组成、没有明确目录。这种情况下自行整理 **5–10 个**概念型 L3 模块。
- **复用学科，防止 L1 碎片化**：只要现有 `summary` 中有合适的 `discipline`，就复用它。全新领域应选择稳定的 4–8 字分类名称，例如 `数学基础`、`计算机系统`、`大模型与系统前沿`。
- **模块与概念数量限制**：官方目录有多少单元就按目录构建，但 L3 模块最多 **30 个**；仅在自行归纳时使用 **5–10 个**模块。每个模块包含 **3–8 个**原子 L4 概念，每个模块硬上限 **12 个**，每门课程合计最多 **200 个**概念。
- **路径安全的名称与 ID**：`discipline`、`course.name`、`module.name` 和任何 `concept` 中**绝不能含 `/`**，因为它是 KnowTree 的路径分隔符；使用 `与`、`、` 或空格替代。每个概念应简洁（`≤ 48` 字符）、术语规范，不能写成完整句子。`course_id` 和 `module.id` 必须唯一，并使用 ASCII `snake_case`。
- **MECE 去重**：每个概念只能属于一个主要 L3 模块。排除纯行政噪声，例如仅涉及环境配置、评分或截止日期的内容。

### 步骤 4：人工预览与课程级自评

导入前，先向用户展示简洁的 Markdown 树形预览（包含 L3 模块、L4 概念和 `sources` URL），并用普通语言询问：

1. 是否需要增加、合并、重命名或删除任何模块或概念。
2. **只进行一次课程级五档自评**（绝不询问每个模块或概念的评分，也绝不允许 `100` / `精通`）：
   - `0` 没有印象｜`10` 略有印象｜`30` 较为了解｜`60` 熟悉｜`90` 掌握。
3. **学习阶段**（不要向用户展示原始 `ebbinghaus` / `full` 术语）。询问：“这是一门正在/准备新学的课，还是以前已经学过的基础课？”将正在学习或准备学习的课程映射为 `origin="added", ceiling_mode="ebbinghaus"`；已学完的基础课程映射为 `origin="cold_start", ceiling_mode="full"`。

### 步骤 5：确定性校验、归档与原子导入

用户确认后，将课程 Spec JSON 保存至 **`data/curriculum/<course_id>.json`**（在 KnowTree 项目工作区中；在工作区外运行时保存至 `~/.knowtree/curriculum/<course_id>.json`，确保父目录存在），然后运行：

```bash
knowtree import-course --spec data/curriculum/<course_id>.json --json
```

**Spec JSON 必需结构**：

```json
{
  "course_id": "cs336_llm_scratch",
  "discipline": "大模型与系统前沿",
  "name": "CS336",
  "origin": "added",
  "ceiling_mode": "ebbinghaus",
  "initial_rating": 0,
  "sources": ["https://cs336.stanford.edu/"],
  "modules": [
    {
      "id": "foundations_tokenization",
      "name": "基础与分词（Tokenization）",
      "concepts": ["语言建模目标与交叉熵损失", "字节级 BPE（Byte-Pair Encoding）"]
    }
  ]
}
```

- 所有 L4 概念会以预设 `LeafNode` 形式直接创建，初始值等于课程的 `initial_rating`，且 `evidence_count = 0`（因此 `is_measured = false`）。这些节点在真实对话触及之前不会污染复习队列。
- 如果 `knowtree import-course` 返回校验错误（例如名称中含 `/`、模块按时间顺序组织、使用跳转 URL、概念重复），修正 Spec 后重复运行，直到退出码为 `0`。
- 完成后用 1–2 句简要报告课程名称、模块数、预设叶子数量和学习模式。
