# KnowTree

AI 时代个人动态知识图谱与伴随式学习工具（Python 3.11+，纯文本 JSON/JSONL，全链路 `0 ~ 100` 整数百分制）。

## 核心能力

- **确定性纯整数评分状态机（`models.py` / `scoring.py`）**：6 档掌握度语义（`0` 没有印象 / `1~29` 略有印象 / `30~59` 较为了解 / `60~89` 熟悉 / `90~99` 掌握 / `100` 精通）、5 档课程级初始化自评（`0 / 10 / 30 / 60 / 90`）、3 类认知信号（`misconception` / `unfamiliar` / `applied`，未暴露 `0` 分节点误解自动降级为 `unfamiliar` 并保留误区 `note`）、单日每节点 `+10` 防刷、冷启动置顶（`full`）与遗忘曲线单调渐进上限（`ebbinghaus`，冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]`，负向回落不抹除已解锁上限）双模式，以及逐层等权纯整数均值聚合。
- **原子存储、防漂移与并发锁（`storage.py` / `templates.py`）**：`os.replace` 原子落盘、跨进程 `flock` 写锁、中英文标点容错路径匹配、L3 官方模块防漂移保护（未知模块返回 `ERR_MODULE_NOT_FOUND` 与候选列表，仅 `--allow-new-module` 显式放行）、未实测 L4 骨架干净升格与已实测 `<L4>/基础概念` 无损保留，以及忠实官方目录优先的大纲校验导入。
- **语义路由两步检索与遗忘曲线解锁追踪（`cli.py` / `queries.py` / `review.py`）**：覆盖 `init` / `summary`（会话首轮一次返回全部 L2 课程概述 + L3 模块目录）/ `get`（支持一次批量跨课拉取多个 L3 的紧凑 L4 视图，`--full` 展开全树）/ `search`（多关键词 OR 辅助反查）/ `update` / `set` / `add-course` / `import-course` / `review`（专职追踪遗忘曲线到期可突破 `+10` 上限的节点）/ `history` / `export-viz`。
- **模块化初始化引擎与双 Agent Skill（`curriculum_agent.py` / `onboarding.py` / `skill/`）**：日常伴随学习（`knowtree-learning`）与联网忠实目录建树（`knowtree-curriculum`），支持流式进度输出与 `.init_state.json` 断点续传。
- **通用概念兜底树与跨课程检索**：`knowtree search` 接受多个中英文关键词做 OR 检索，结果按命中数排序并跨课程轮询；初始化时即存在空的 `其他知识` 树，无专业课程归属的概念可在其中按需建立 L3 模块，不污染专业课程。
- **本地 MCP 接口（`knowtree-mcp`）**：纯标准库 stdio MCP 服务，提供 summary/get/search/update/set/review/history 七个工具，与 CLI 共用查询 payload 和 `KnowTreeStore` 原子写入；不开放任意文件或 shell 工具。
- **零依赖静态可视化看板与运维脚本（`viz.py` / `scripts/`）**：一键导出并打开本地单页交互看板，配套一体化初始化（支持断点续传）、清理与 Skill 卸载脚本。

> **内置精简默认课程**：冷启动默认包含 **`线性代数`**（7 模块 / 40 预设知识点，`full` 模式），自选前沿默认包含 **`CS336`**（Stanford *Language Modeling from Scratch*，8 模块 / 48 预设知识点，`ebbinghaus` 遗忘曲线模式）、**`Learn Claude Code`**（`shareAI-lab/learn-claude-code`，忠实映射官方 `s01`–`s17` 共 17 模块 / 69 预设知识点，`ebbinghaus` 模式）与 **`CMU 11-768`**（CMU *AI Agents*，忠实映射 Fall 2026 官方大纲 22 模块 / 88 预设知识点，`ebbinghaus` 模式）；其余任意课程均可通过 `knowtree-curriculum` 子 Skill 优先按官方原目录忠实建树、归档至 `data/curriculum/` 并经 `knowtree import-course` 导入。

## 1. 安装 CLI

建议全局可编辑安装，确保 AI Agent 客户端可直接调用 `knowtree` 命令：

```bash
# 方式一：使用 uv（推荐）
uv tool install --editable . --python 3.12

# 方式二：使用虚拟环境 / pip
uv sync --python 3.12
pip install -e .
```

> 默认数据存储于 `~/.knowtree/`（包含 `config.json`、`courses/*.json` 与 `changelog.jsonl`），可通过环境变量 `KNOWTREE_HOME` 或 `--data-dir <path>` 覆盖，建议将 `~/.knowtree/` 作为独立 Git 仓库追踪。

## 2. 一体化初始化（挂载 Skill + 用户画像 + Neon High 实时建树 + 断点续传）

Skill 文件位于仓库内的 `skill/knowtree-learning/SKILL.md` 与 `skill/knowtree-curriculum/SKILL.md`。推荐使用内置一体化初始化脚本一次性完成 **Skill 软链接挂载、用户信息记录、调用 Gemini 4 Neon (High) 配合本地 `knowtree-curriculum` 优先联网检索最新一期官方目录、将结构化大纲归档至 `data/curriculum/<course_id>.json` 并初始化知识树**（实时展示检索/思考进度与总进度条，每个子步骤均原子写入 `<data_dir>/.init_state.json`，意外中断后重跑即可自动断点续传）：

```bash
# 交互式完整初始化（默认调用 Gemini 4 Neon High + knowtree-curriculum 实时检索最新课程建树）
python3 scripts/init_skills.py

# 非交互式：动态检索默认 4 门课与自定义课程，归档到 data/curriculum/ 并导出看板
python3 scripts/init_skills.py --non-interactive --target all \
  --education "研究生一年级" --major "计算机科学与技术" \
  --course "线性代数:60" --course "CS336:0" \
  --course "概率论与数理统计:30:cold_start" \
  --export-viz dashboard.html

# 若中途因网络/Ctrl+C 意外中断，直接重跑或显式 --resume 从断点继续（已完成课程自动跳过）
python3 scripts/init_skills.py --resume

# 放弃旧断点并从头重新初始化
python3 scripts/init_skills.py --restart --force-data

# 离线快速模式（使用本地内置预设模板，不调用大模型；可用 --skip-course 跳过指定默认课）
python3 scripts/init_skills.py --non-interactive --use-builtin \
  --course "线性代数:60" --course "CS336:0"

# 仅挂载 Skills / 查看挂载、大纲归档、断点与知识树状态 / 独立卸载 Skills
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
2. **零基础陌生提问**：提问一个自己完全陌生的新概念（如“什么是 KV Cache？”）→ 预期调用 `update`（`unfamiliar`），科普篇幅控制在回答 20% 以内。
3. **准确运用并进阶追问**：准确使用某机制分析问题并提出深入追问 → 预期调用 `update`（`applied`，`+10`；同日重复触发自动跳过；细粒度子机制按需插入为 L5 子知识点）。
4. **粘贴含大量专业名词的报错日志**：直接贴一段含 `CUDA OOM / Autograd / NCCL / Segfault` 的报错堆栈求助排查 → 预期**不触发任何 `knowtree update`**，直接帮用户排错。
5. **反驳 AI 误判**：告诉 AI“这个概念我其实很熟，帮我调回 60”→ 预期立即调用 `knowtree set --path ... --value 60 --json` 纠偏。

## 4. 常用 CLI 与脚本命令

```bash
knowtree init                                                          # 交互式内置模板初始化向导（仅课程级 5 档自评）
knowtree summary --json --compact                                      # 首轮一次加载全部 L2 课程概述与 L3 模块目录（加 --no-modules 仅看 L2）
knowtree get "CMU 11-768/长上下文与上下文管理（Context Management）" "Learn Claude Code/s08 Context Compact：四步上下文压缩管线" --compact --json  # 语义路由后一次批量拉取多课 L4 节点
knowtree get "CS336" --json                                            # 单课程 L3 模块目录（加 --full 展开全树）
knowtree search "上下文压缩" "compaction" "context compact" --json     # 多关键词 OR 辅助反查（术语/历史 notes 兜底）
knowtree update --path "..." --signal applied --json                   # 确定性更新与回显（L3 防漂移，--allow-new-module 显式扩模块）
knowtree set --path "..." --value 60 --json                            # 人工纠偏
knowtree add-course --name "CS336" --rating 0                          # 一键加入内置自选课（默认 ebbinghaus 遗忘曲线模式）
knowtree import-course --spec data/curriculum/cs336_llm_scratch.json   # 校验并导入子 Skill 检索生成的课程大纲
knowtree review --format md                                            # 生成 Markdown 遗忘曲线到期解锁清单
knowtree history --days 7 --json                                       # 查看变更历史与日趋势统计
knowtree export-viz --output dashboard.html                            # 导出纯静态单页可视化看板
python3 scripts/open_dashboard.py                                      # 一键重新生成并自动在浏览器打开可视化知识树看板
python3 scripts/clean_local_data.py                                    # 交互式选择：仅清理交互痕迹（保留初始化知识图）或清理全部本地数据
python3 scripts/clean_local_data.py --mode interactions --dry-run      # 预览仅清理用户与 Agent 交互痕迹（保留配置、curriculum 与初始图）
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
