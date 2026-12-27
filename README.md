# KnowTree

AI 时代个人动态知识树与伴随式学习工具（Python 3.11+，纯文本 JSON/JSONL，全链路 `0 ~ 100` 整数百分制）。

## 核心能力

- **确定性纯整数评分状态机（`models.py` / `scoring.py`）**：6 档掌握度语义（`0` 没有印象 / `1~29` 略有印象 / `30~59` 较为了解 / `60~89` 熟悉 / `90~99` 掌握 / `100` 精通）、5 档课程级初始化自评（`0 / 10 / 30 / 60 / 90`）、4 类认知信号（`misconception` / `unfamiliar` / `exposed` / `applied`，其中 `exposed` 专用于论文/章节导读涉猎：`0 → 10` 且 `≥ 10` 保持原分；在 `ebbinghaus` 模式下节点首次暴露达当前上限即自动以当天作为冷却起点并进入复习节奏，但不重置已在进行的冷却倒计时；未暴露 `0` 分节点的误解评分自动降级为 `unfamiliar` 但仍记录在专属误区列表）、单日每节点 `+10` 防刷、冷启动置顶（`full`）与遗忘曲线单调渐进上限（`ebbinghaus`，冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]`，负向回落不抹除已解锁上限）双模式，以及逐层等权纯整数均值聚合。
- **原子存储、防漂移与并发锁（`storage.py` / `templates.py`）**：`os.replace` 原子落盘、跨进程 `flock` 写锁、中英文标点容错路径匹配、L3 官方模块防漂移保护（未知模块返回 `ERR_MODULE_NOT_FOUND` 与候选列表，仅 `--allow-new-module` 显式放行）、未实测 L4 骨架干净升格与已实测 `<L4>/基础概念` 无损保留，以及忠实官方目录优先的大纲校验导入。
- **语义路由两步检索与遗忘曲线解锁追踪（`cli.py` / `queries.py` / `review.py`）**：覆盖 `summary`（全局 L2 课程概述与 L3 模块目录）/ `get`（一次批量拉取多路径，`--full` 展开全树）/ `search`（名称、误区、个人感悟、新学内容和背景标签多关键词 OR 检索）/ `update`（可选记录 `insight`、`learned` 与 `context`）/ `set` / `import-course` / `review` / `history` / `export-viz`。
- **模块化初始化引擎与双 Agent Skill（`curriculum_agent.py` / `onboarding.py` / `skill/`）**：日常伴随学习（`knowtree-learning`）与联网忠实目录建树（`knowtree-curriculum`），支持流式进度输出；中断后重跑会跳过已导入课程并复用有效归档大纲。
- **固定大类兜底树与跨课程检索**：`knowtree search` 接受多个中英文关键词做 OR 检索，结果按命中数排序并跨课程轮询；初始化时即存在 L1 `其他知识` 下的 12 门固定空大类课程（`数学` / `英语` / `语文` / `化学` / `物理` / `地理` / `生物` / `历史` / `政治` / `计算机` / `电子` / `经济`），无专业课程归属的概念按 `<大类>/<模块>/<概念>` 动态建模块落位，不污染专业课程。
- **本地 MCP 接口（`knowtree-mcp`）**：纯标准库 stdio MCP 服务，提供 `summary`/`get`/`search`/`update`/`set`/`review`/`history`/`briefing` 八个工具，与 CLI 共用查询 payload 和 `KnowTreeStore` 原子写入；不开放任意文件或 shell 工具。
- **零依赖静态可视化看板与运维脚本（`viz.py` / `scripts/`）**：一键导出并打开本地单页交互看板，提供节点历史误区、新学内容、学习背景和分钟级变更时间轴；配套一体化初始化（支持幂等续跑）、清理与 Skill 卸载脚本。

> **内置精简默认课程**：冷启动默认包含 **`线性代数`**（10 模块 / 60 预设知识点，`full` 模式），自选前沿默认包含 **`CS336`**（Stanford *Language Modeling from Scratch*，17 模块 / 109 预设知识点，`ebbinghaus` 遗忘曲线模式）、**`Learn Claude Code`**（`shareAI-lab/learn-claude-code`，忠实映射官方 `s01`–`s17` 共 17 模块 / 98 预设知识点，`ebbinghaus` 模式）与 **`CMU 11-768`**（CMU *AI Agents*，忠实映射 Fall 2026 官方大纲 23 模块 / 138 预设知识点，`ebbinghaus` 模式）；其余任意课程均可通过 `knowtree-curriculum` 子 Skill 优先按官方原目录忠实建树、归档至 `data/specs/` 并经 `knowtree import-course` 导入。

课程 JSON 的叶节点将语义资产与溯源背景彻底解耦：使用带分钟时间戳的 `misconceptions`（`[{at, content}]`）保存历史误区、`insights`（`[{at, content}]`）保存高门槛个人感悟（看板默认折叠）、`learned_points`（`[{at, content}]`）保存去语境的纯知识要点（看板默认展开），并用独立的 `contexts`（`[{at, context, sources}]`）保存学习背景与 `SourceRef` 来源（看板默认折叠，按 `context` 合并去重来源）。对话附件集中归档在 `data/chat_file_source/`，按月保存并以 `.index.json` 做文件 SHA-256 跨月去重，`YYYY-MM/links.md` 按月幂等记录关联网址。变更日志也保存本次更新的 `insight`、`learned`、`context` 与 `sources`。所有归档均本地离线完成，不抓取 URL 内容。

## 1. 安装 CLI

建议全局可编辑安装，确保 AI Agent 客户端可直接调用 `knowtree` 命令：

```bash
# 方式一：使用 uv（推荐）
uv tool install --editable . --python 3.12

# 方式二：使用虚拟环境 / pip
uv sync --python 3.12
pip install -e .
```

> 默认数据存储于仓库 `data/` 目录（包含 `config.json`、`trees/*.json`、`specs/*.json`、`chat_file_source/` 与 `changelog.jsonl`），可通过环境变量 `KNOWTREE_HOME` 或 `--data-dir <path>` 覆盖。

## 2. 一体化初始化（挂载 Skill + 用户画像 + Neon High 实时建树 + 幂等续跑）

Skill 文件位于仓库内的 `skill/knowtree-learning/SKILL.md` 与 `skill/knowtree-curriculum/SKILL.md`。推荐使用内置一体化初始化脚本一次性完成 **Skill 软链接挂载、用户信息记录、调用 Gemini 4 Neon (High) 配合本地 `knowtree-curriculum` 优先联网检索最新一期官方目录、将结构化大纲归档至 `data/specs/<course_id>.json` 并初始化知识树**（实时展示检索进度；意外中断后重跑会跳过已导入课程并复用有效归档大纲）：

```bash
# 交互式完整初始化（默认调用 Gemini 4 Neon High + knowtree-curriculum 实时检索最新课程建树）
python3 scripts/init_skills.py

# 非交互式：动态检索默认 4 门课与自定义课程，归档到 data/specs/ 并导出看板
python3 scripts/init_skills.py --non-interactive --target all \
  --education "研究生一年级" --major "计算机科学与技术" \
  --course "线性代数:60" --course "CS336:0" \
  --course "概率论与数理统计:30:cold_start" \
  --export-viz dashboard.html

# 若中途因网络/Ctrl+C 意外中断，直接重跑；已导入课程自动跳过，有效归档大纲会复用
python3 scripts/init_skills.py

# 离线快速模式（使用本地内置预设模板，不调用大模型；可用 --skip-course 跳过指定默认课）
python3 scripts/init_skills.py --non-interactive --use-builtin \
  --course "线性代数:60" --course "CS336:0"

# 仅挂载 Skills / 查看挂载、大纲归档与知识树状态 / 独立卸载 Skills
python3 scripts/init_skills.py --skip-data --target all
python3 scripts/init_skills.py --status
python3 scripts/remove_skills.py --dry-run
python3 scripts/remove_skills.py --yes
```

如需手动挂载，也可按所用客户端执行软链接命令：

### Antigravity / Codex / 兼容 `.agents/skills` 的客户端

```bash
# 全局生效（推荐，同时挂载日常伴随学习 Skill + 课程骨架构建子 Skill）
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skill/knowtree-learning" ~/.agents/skills/knowtree-learning
ln -s "$(pwd)/skill/knowtree-curriculum" ~/.agents/skills/knowtree-curriculum

# 或者挂载到 Antigravity 全局配置目录
mkdir -p ~/.gemini/config/skills
ln -s "$(pwd)/skill/knowtree-learning" ~/.gemini/config/skills/knowtree-learning
ln -s "$(pwd)/skill/knowtree-curriculum" ~/.gemini/config/skills/knowtree-curriculum
```

### Claude Code

```bash
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skill/knowtree-learning" ~/.claude/skills/knowtree-learning
ln -s "$(pwd)/skill/knowtree-curriculum" ~/.claude/skills/knowtree-curriculum
```

## 3. 五场景 Smoke Test（挂载后联调验证）

挂载 Skill 并完成初始化后，可按以下 5 个典型对话验证闭环行为：

1. **暴露概念误解**：对 AI 说一段包含明确原理错误的陈述（如“RoPE 只加在词嵌入层，不需要在注意力计算时旋转 Q/K”）→ 预期调用 `update`（`misconception` + 简短 `note`），分数扣减并回显。
2. **零基础陌生提问**：明确提问一个具体陌生概念（如“什么是 KV Cache？”）→ 预期调用 `update`（`unfamiliar`），并保留标准专有名词展开定义与直观例子；若仅要求导读论文片段或章节，则触发 `exposed`（`0 → 10`，已有分数保持不变）并记录 `learned` / `context`。
3. **准确运用并进阶追问**：准确使用某机制分析问题并提出深入追问 → 预期调用 `update`（`applied`，`+10`；同日重复触发自动跳过；细粒度子机制按需插入为 L5 子知识点）。
4. **粘贴含大量专业名词的报错日志**：直接贴一段含 `CUDA OOM / Autograd / NCCL / Segfault` 的报错堆栈求助排查 → 预期**不触发任何 `knowtree update`**，直接帮用户排错。
5. **反驳 AI 误判**：告诉 AI“这个概念我其实很熟，帮我调回 60”→ 预期立即调用 `knowtree set --path ... --value 60 --json` 纠偏。

## 4. 常用 CLI 与脚本命令

```bash
knowtree summary --json                                                # 首轮一次加载全部 L2 课程概述与 L3 模块目录
knowtree get "CMU 11-768/长上下文与上下文管理（Context Management）" "Learn Claude Code/s08 Context Compact：四步上下文压缩管线" --json  # 语义路由后一次批量拉取多课 L4 节点
knowtree get "CS336" --json                                            # 单课程 L3 模块目录（加 --full 展开全树）
knowtree search "上下文压缩" "compaction" "context compact" --json     # 多关键词 OR 辅助反查（术语/历史 notes 兜底）
knowtree update --path "..." --signal applied --insight "..." --learned "..." --context "..." --source paper.pdf --source https://example.org/paper --json # 可选感悟与归档来源
knowtree set --path "..." --value 60 --json                            # 人工纠偏
knowtree import-course --builtin cs336_llm_scratch --rating 0        # 离线导入内置课程
knowtree import-course --spec data/specs/cs336_llm_scratch.json   # 校验并导入子 Skill 检索生成的课程大纲
knowtree review --limit 10                                             # 生成今日可巩固涨分清单（默认最近变更前 10 项）
knowtree history --days 7 --json                                       # 查看变更历史与日趋势统计
knowtree briefing get --date 2026-12-26                                # 只读按天输出固定排版前沿简报（返回无损 markdown 字段供原样汇报；支持 --days / --channel / --perspective / --keyword / --json）
knowtree export-viz --output dashboard.html --open                     # 导出并打开纯静态单页看板
python3 scripts/open_dashboard.py                                      # 前台运行本地交互看板（输出实时日志，按 Ctrl+C 停止看板与托管 RSSHub）
python3 scripts/open_dashboard.py --status                             # 查看本地看板与 RSSHub 状态
python3 scripts/open_dashboard.py --stop                               # 停止看板并清理其托管 RSSHub
python3 scripts/clean_local_data.py                                    # 交互式选择：仅清理交互痕迹（保留初始化知识图）或清理全部本地数据
python3 scripts/clean_local_data.py --mode interactions --dry-run      # 预览仅清理用户与 Agent 交互痕迹（保留配置、curriculum 与初始图）
python3 scripts/clean_local_data.py --mode briefings --dry-run        # 预览清理简报历史快照与 seen.json，保留 feeds.json 和知识树
python3 scripts/clean_local_data.py --mode all --dry-run               # 预览清理全部本地数据（课程、curriculum、知识树与看板）
python3 scripts/remove_skills.py --dry-run                             # 预览/移除各 Agent 客户端中已挂载的 KnowTree Skills
python3 scripts/init_skills.py --skip-data --install-sticky-rule # 初始化默认注册 MCP；加 --skip-mcp 可跳过
```

初始化会按 `--target` 注册对应客户端 MCP；默认 `agents` 对应 Codex，`--target all` 会注册 Codex 和 Antigravity。`--skip-mcp` 可跳过；`--skip-skills` 时需显式传 `--install-mcp` 才修改全局配置。`knowtree-mcp` 使用 stdio MCP。`scripts/init_skills.py --status` 会显示 Skills、Sticky Rules、MCP 注册和 `knowtree-mcp` 可执行文件路径；卸载时，`scripts/remove_skills.py` 默认移除对应客户端的 Sticky Rule 和 MCP 项，可分别通过 `--keep-sticky-rules` / `--keep-mcp-config` 保留。

## 5. 开发与测试

```bash
uv sync --python 3.12
uv run pytest
```
