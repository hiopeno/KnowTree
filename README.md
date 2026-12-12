# KnowTree

AI 时代个人动态知识图谱与伴随式学习工具（Python 3.11+，纯文本 JSON/JSONL，全链路 `0 ~ 100` 整数百分制）。

## 当前进度

- **Phase 1**：项目脚手架、数据模型（`models.py`）与确定性纯整数 `0 ~ 100` 评分状态机（`scoring.py`）。
- **Phase 2**：原子存储层、路径寻址、非叶子保护策略、变更日志（`storage.py`）与内置课程/科研专题模板库（`templates.py`）。
- **Phase 3**：完整 9 命令 CLI 工具（`cli.py`）与复习/每日复盘引擎（`review.py`）。
- **Phase 4**：伴随式学习 AI Skill（`skill/knowtree-learning/SKILL.md`）+ 联网课程骨架构建子 Skill（`skill/knowtree-curriculum/SKILL.md`）与多客户端挂载说明。
- **Phase 5**：零依赖纯静态单页可视化看板生成器（`viz.py`、`knowtree export-viz`）。

> **内置精简课程模板**：冷启动默认仅包含 **`线性代数`**（7 模块 / 40 预设知识点，`full` 模式），自选新增默认仅包含 **`CS336`**（Stanford *Language Modeling from Scratch*，8 模块 / 48 预设知识点，`a2` 模式）；其余任意课程均可通过 `knowtree-curriculum` 子 Skill 联网检索权威大纲后经 `knowtree import-course` 导入。

## 1. 安装 CLI 与冷启动初始化

建议全局可编辑安装，确保 AI Agent 客户端可直接调用 `knowtree` 命令：

```bash
# 方式一：使用 uv（推荐）
uv tool install --editable . --python 3.12

# 方式二：使用虚拟环境 / pip
uv sync --python 3.12
pip install -e .
```

安装完成后，执行交互式冷启动（仅询问**课程级** 5 档自评 `0 / 10 / 30 / 60 / 90`，冷启动课程上限直接置顶 `100`）：

```bash
knowtree init
```

> 默认数据存储于 `~/.knowtree/`（包含 `config.json`、`courses/*.json` 与 `changelog.jsonl`），可通过环境变量 `KNOWTREE_HOME` 或 `--data-dir <path>` 覆盖，建议将 `~/.knowtree/` 作为独立 Git 仓库追踪。

## 2. 将 Skill 挂载到 AI Agent 客户端

Skill 文件位于仓库内的 `skill/knowtree-learning/SKILL.md`。按所用客户端选择以下任一方式挂载（推荐使用软链接 `ln -s`，仓库更新后自动同步）：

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
# 全局生效（推荐）
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skill/knowtree-learning" ~/.claude/skills/knowtree-learning
ln -s "$(pwd)/skill/knowtree-curriculum" ~/.claude/skills/knowtree-curriculum
```

### 其他支持 `SKILL.md` 的 Agent 客户端

将 `skill/knowtree-learning/` 目录复制或软链接到对应客户端的 Skills 发现目录，并确认终端环境 `PATH` 中可执行 `knowtree --help`。

## 3. 五场景 Smoke Test（挂载后联调验证）

挂载 Skill 并完成 `knowtree init` 后，可按以下 5 个典型对话验证闭环行为：

1. **暴露概念误解**：对 AI 说一段包含明确原理错误的陈述（如“条件变量只要 `if` 判断一次就行，不需要 `while` 循环”）→ 预期调用 `update`（`misconception` + 简短 `note`），分数扣减并回显。
2. **零基础陌生提问**：提问一个自己完全陌生的新概念（如“什么是 KV Cache？”）→ 预期调用 `update`（`unfamiliar`），科普篇幅控制在回答 20% 以内。
3. **准确运用并进阶追问**：准确使用某机制分析问题并提出深入追问 → 预期调用 `update`（`applied`，`+10`；同日重复触发自动跳过）。
4. **粘贴含大量专业名词的报错日志**：直接贴一段含 `CUDA OOM / Autograd / NCCL / Segfault` 的报错堆栈求助排查 → 预期**不触发任何 `knowtree update`**，直接帮用户排错。
5. **反驳 AI 误判**：告诉 AI“这个概念我其实很熟，帮我调回 60”→ 预期立即调用 `knowtree set --path ... --value 60 --json` 纠偏。

## 4. 常用 CLI 命令

```bash
knowtree init                                        # 交互式冷启动向导（仅课程级 5 档自评）
knowtree summary --json --compact                    # 常驻超精简知识概览
knowtree get "操作系统/并发与同步" --json            # 按需子树查询
knowtree search "lost wakeup" --json                 # 跨课程模糊检索
knowtree update --path "..." --signal applied --json # 确定性更新与回显
knowtree set --path "..." --value 60 --json          # 人工纠偏
knowtree add-course --name "CS336" --rating 0        # 一键加入内置自选课 CS336（默认 a2）
knowtree import-course --spec course_spec.json       # 校验并导入子 Skill 检索生成的课程大纲
knowtree review --days 5 --format md                 # 生成 GitBook 风格复习清单
knowtree history --days 7 --json                     # 查看变更历史与日趋势统计
knowtree export-viz --output dashboard.html          # 导出纯静态单页可视化看板（双击浏览器即开）
python3 scripts/clean_local_data.py --dry-run        # 预览/清理本地加载的课程、知识树与看板
```

## 5. 开发与测试

```bash
uv sync --python 3.12
uv run pytest
```
