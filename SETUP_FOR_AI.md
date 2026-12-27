# OneTree AI 自动安装与技术手册

> 本文档面向 **AI Agent（Antigravity / Codex / Claude Code）** 与开发者，包含完整环境要求、自动安装执行清单、前沿简报本地 RSSHub 配置、环境变量、五场景 Smoke Test、CLI 命令参考与测试说明。面向终端用户的产品介绍请见 [`README.md`](README.md)。

## 0. AI Agent 自动安装执行清单

当用户让你帮他把 OneTree 装好并跑起来时，请严格按以下顺序执行：

1. **确认本地是否已克隆仓库**：
   - 检查当前目录或用户指定路径是否已是 `https://github.com/hiopeno/KnowTree` 的本地 clone（存在 `pyproject.toml` 且 `git remote -v` 指向该仓库）；
   - 若尚未克隆，先确认目标路径（如当前目录或 `~/OneTree`），执行 `git clone https://github.com/hiopeno/KnowTree` 并进入仓库根目录。
2. **检查系统与 Python 环境**：
   - 确认运行在 macOS 或 Linux（Windows 必须在 WSL 内运行，因并发写锁使用 POSIX `fcntl.flock`）。
   - 检查 `python3 --version`（需 `>= 3.11`，推荐 `3.12`）以及是否已安装 `uv`（`which uv`）。
3. **安装 `onetree` 与 `onetree-mcp` CLI**：
   - 若有 `uv`：执行 `uv tool install --editable . --python 3.12`（确保 `~/.local/bin` 在 `PATH` 中）。
   - 若无 `uv`：创建虚拟环境 `python3 -m venv .venv && source .venv/bin/activate && pip install -e .`。
   - 验证：`onetree --help && which onetree-mcp`。
4. **确认目标客户端并检测可选 CLI**：
   - 确认用户常用的 AI 客户端（`codex` / `antigravity` / `claude` / `all`）。
   - 检测 `which agy` 或 `~/.gemini/bin/agy`：
     - **已安装 `agy`**：可执行联网动态建树初始化；
     - **未安装 `agy`**：直接加 `--use-builtin` 走离线内置课程模板模式（不要让用户卡在 `agy` 上）。
5. **完成客户端接入并引导用户自行完成交互式冷启动初始化（务必加 `--install-sticky-rule`）**：
   - **不要擅自用 `--non-interactive` 代填用户的学历、专业、课程或掌握度自评**。
   - 先运行 `python3 scripts/init_skills.py --skip-data --target <client> --install-sticky-rule` 完成 Skill、Sticky Rule 与 MCP 接入。
   - 随后给出清晰指令，引导用户在终端**亲自运行交互式初始化**（若无 `agy` 则加上 `--use-builtin`）：
     `python3 scripts/init_skills.py --target <client> --install-sticky-rule`
     由用户本人逐项填写个人信息、选择课程并完成课程级 5 档自评。
   - 用户完成后，运行 `python3 scripts/init_skills.py --status` 核验全部就绪，并提醒用户**重启对应的 AI 客户端**，让 Skill、Sticky Rule 和 MCP 生效。
6. **（仅当用户需要前沿简报抓取与精炼时）配置本地 RSSHub 与 Codex**：
   - 检查 Node.js 版本（`node -v` 必须 **`>= 26`**）和 `which pnpm`。
   - 克隆并安装 `RSSHub/`（见第 4 节），引导用户按需填写 `RSSHub/.env`（不要代用户提交或泄露 `.env` 密钥）。
   - 检查 `which codex`，然后提示用户用 `python3 scripts/open_dashboard.py` 启动本地交互看板。

## 1. 架构与核心模块

- **`src/onetree/core/`**：
  - `models.py` / `scoring.py`：6 档掌握度语义（`0` 没有印象 / `1~29` 略有印象 / `30~59` 较为了解 / `60~89` 熟悉 / `90~99` 掌握 / `100` 精通）、5 档课程级初始化自评（`0 / 10 / 30 / 60 / 90`）、4 类认知信号（`misconception` / `unfamiliar` / `exposed` / `applied`）、单日每节点 `+10` 防刷、`full` 与 `ebbinghaus`（冷却表 `[1, 1, 2, 3, 8, 15, 30, 30, 90]`）双模式及逐层等权整数均值聚合。
  - `storage.py` / `attachments.py` / `templates.py` / `maintenance.py`：`os.replace` 原子落盘、POSIX `flock` 写锁、中英文标点容错路径匹配、L3 防漂移（未知模块返回 `ERR_MODULE_NOT_FOUND` 与候选列表，仅 `--allow-new-module` 放行）、已实测 `<L4>/基础概念` 无损保留、附件按月离线归档（`data/chat_file_source/`，SHA-256 跨月去重，`YYYY-MM/links.md` 记录 URL）。
  - `queries.py` / `review.py`：`summary` / `get` / `search` / `history` 共享查询层，以及今日可涨分节点巩固测验筛选（`cooldown_ready` / `recovery` / `full_mode`，按最近变更倒序，返回 `total_eligible` / `count` / `learned_points` / `misconceptions` / `insights` / `latest_context`，无状态默认 `limit=10`）。
- **`src/onetree/briefing/`**（`feeds.py` / `curator.py` / `discovery.py` / `sources.py` / `rsshub.py`）：独立前沿简报收件箱，覆盖 `github` / `arxiv` / `x` / `blog` / `telegram` 五类渠道，含 Codex 精炼、AI 模糊发现源、本地 RSSHub 托管与无损固定 `markdown` 渲染。
- **`src/onetree/dashboard/`**（`data.py` / `render.py` / `server.py` / `assets/`）：纯静态 HTML 导出与单进程本地交互看板服务（自动托管本地 RSSHub，支持管理精确/模糊订阅源及一键拉取精炼）。
- **`src/onetree/setup/`**（`onboarding.py` / `integrations.py` / `curriculum.py`）：一体化初始化、Skills / Sticky Rules / MCP 幂等管理与联网建树。
- **`src/onetree/cli.py` / `mcp_server.py` / `agent_runner.py`**：CLI 入口、纯标准库 stdio MCP 服务（`onetree-mcp`，暴露 `summary` / `get` / `search` / `update` / `set` / `review` / `history` / `briefing` 八个工具）与外部 CLI 运行器。

**叶节点解耦 Schema**：
- `misconceptions`（`[{at, content}]`）：历史误区（看板默认折叠）；
- `insights`（`[{at, content}]`）：高门槛个人感悟（看板默认折叠）；
- `learned_points`（`[{at, content}]`）：去语境的纯知识要点（看板默认展开）；
- `contexts`（`[{at, context, sources}]`）：具体触发背景与来源（看板默认折叠，按 `context` 合并去重来源）。

**固定 13 大类兜底树**：L1 `其他知识` 下初始化即存在 13 门固定空大类课程（`数学` / `英语` / `语文` / `化学` / `物理` / `地理` / `生物` / `历史` / `政治` / `计算机` / `电子` / `经济` / `哲学`），无专业课程归属的概念按 `<大类>/<模块>/<概念>` 动态落位，不污染专业课程与均分。

**内置 4 门精简默认课程**：`线性代数`（10 模块 / 60 预设知识点，`full` 模式）、`CS336`（17 模块 / 109 预设知识点，`ebbinghaus`）、`Learn Claude Code`（`s01`–`s17` 共 17 模块 / 98 预设知识点，`ebbinghaus`）、`CMU 11-768`（Fall 2026 官方大纲 23 模块 / 138 预设知识点，`ebbinghaus`）。

## 2. 环境要求

| 模块 | 依赖 | 是否必装 | 说明 |
| :--- | :--- | :--- | :--- |
| 操作系统 | macOS / Linux | **必选** | 并发锁使用 POSIX `fcntl.flock`；Windows 请在 **WSL** 中运行 |
| 知识树核心（CLI / MCP / 静态看板） | Python `>= 3.11`（推荐 `3.12`）、`uv`（或 `venv` + `pip`） | **必选** | `pyproject.toml` 零第三方运行时依赖 |
| 联网动态建树初始化 | Antigravity CLI（`agy`） | 按需 | 默认模型 `gemini-4-neon-high`；没有 `agy` 时在初始化命令加 `--use-builtin` 走离线内置模板即可 |
| 前沿简报精炼 & AI 模糊发现源 | Codex CLI（`codex`） | 按需 | 默认模型 `gpt-6.1-sol`；仅在看板点击「立即拉取并精炼」或 AI 发现订阅源时调用 |
| 前沿简报本地 RSSHub 路由 | **Node.js `>= 26`** + `pnpm` + 本地 `RSSHub/` 克隆 | 按需 | 仓库默认 `data/briefings/feeds.json` 含 `http://localhost:1200/...` 路由（`RSSHub/` 已在 `.gitignore` 中，需自行克隆，见第 4 节） |

## 3. 安装 CLI 与客户端接入

### 3.1 安装 CLI

```bash
# 方式一（推荐）：全局可编辑安装，确保 AI 客户端可直接调用 `onetree` 与 `onetree-mcp`
uv tool install --editable . --python 3.12
# 若提示找不到命令，确认 ~/.local/bin 已加入 PATH

# 方式二：使用项目虚拟环境（避免触发系统 Python 的 PEP 668 限制）
uv sync --python 3.12
# 或者不使用 uv：
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 验证安装
onetree --help && which onetree-mcp
```

### 3.2 一体化初始化（Skills + 用户画像 + 知识树 + MCP + Sticky Rule）

Skill 源文件位于仓库内的 `skill/onetree/SKILL.md`（按需建树参考文档为同目录下的 `skill/onetree/references/curriculum.md`，不单独暴露为顶层 Skill）。`--target` 控制目标客户端：`agents`（默认，对应 Codex）、`antigravity`、`claude`、`all`（全部三个）。建议始终加上 `--install-sticky-rule`。

```bash
# 路径 A（推荐首次体验）：离线快速初始化，使用内置 4 门默认课程模板，不依赖 `agy`
python3 scripts/init_skills.py --use-builtin --target all --install-sticky-rule

# 路径 B：联网动态建树初始化（需提前安装并登录 Antigravity CLI `agy`）
# 支持中断后重跑：已导入课程自动跳过，有效归档大纲（data/specs/）自动复用
python3 scripts/init_skills.py --target all --install-sticky-rule

# 非交互式示例（离线模式）
python3 scripts/init_skills.py --non-interactive --use-builtin --target all --install-sticky-rule \
  --education "研究生一年级" --major "计算机科学与技术" \
  --course "线性代数:60" --course "CS336:0" \
  --export-viz dashboard.html

# 查看状态 / 仅挂载 Skills / 独立卸载
python3 scripts/init_skills.py --status
python3 scripts/init_skills.py --skip-data --target all --install-sticky-rule
python3 scripts/remove_skills.py --dry-run
python3 scripts/remove_skills.py --yes
```

> 默认按 `--target` 注册 MCP：`agents` 注册 Codex，`all` 注册 Codex 与 Antigravity；`--skip-mcp` 可跳过，`--skip-skills` 时需显式传 `--install-mcp`。卸载时默认移除对应客户端的 Sticky Rule 与 MCP 项，可通过 `--keep-sticky-rules` / `--keep-mcp-config` 保留。**完成后请重启对应的 AI 客户端**。

### 3.3 手动挂载软链接（可选）

```bash
# Antigravity / Codex / 兼容 .agents/skills 的客户端
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skill/onetree" ~/.agents/skills/onetree

# 或挂载到 Antigravity 全局配置目录
mkdir -p ~/.gemini/config/skills
ln -s "$(pwd)/skill/onetree" ~/.gemini/config/skills/onetree

# Claude Code
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skill/onetree" ~/.claude/skills/onetree
```

## 4. 前沿简报与本地 RSSHub 配置（可选）

仅使用知识树问答与巩固测验时**不需要**本节。如果要使用看板中的「前沿简报 → 管理订阅源 / 立即拉取并精炼」，按以下步骤配置：

1. **安装 Node.js `>= 26` 与 `pnpm`**（低于 26 会被 `rsshub.py` 拒绝启动）：
   ```bash
   brew install node pnpm    # macOS 示例；Linux 请使用对应的 Node 26+ 安装方式
   node -v && pnpm -v        # 确认 Node 主版本 >= 26
   ```
2. **克隆 RSSHub 到仓库根目录 `RSSHub/`**（已在 `.gitignore` 中）：
   ```bash
   git clone https://github.com/DIYgod/RSSHub.git RSSHub
   cd RSSHub && pnpm install && cd ..
   ```
3. **（可选）创建 `RSSHub/.env` 配置端口与令牌**：
   ```dotenv
   PORT=1200
   # 推荐：避免 GitHub API 未认证限流
   GITHUB_ACCESS_TOKEN=ghp_xxx
   # 可选：仅在需要拉取 X（Twitter）订阅源时填写
   TWITTER_AUTH_TOKEN=xxx
   ```
4. **确认 `codex` CLI 可用**：`which codex`。
5. **启动看板并使用**：运行 `python3 scripts/open_dashboard.py`，看板会自动唤醒本地 `RSSHub/` 并在 `Ctrl+C` 退出时一并停止。不需要某个渠道时，可在看板「管理订阅源」中停用/删除，或编辑 `data/briefings/feeds.json`。

## 5. 环境变量与数据目录

默认数据位于仓库 `data/` 目录（`data/*` 已 gitignore，仅跟踪 `data/briefings/feeds.json`），包含 `config.json`、`trees/*.json`、`specs/*.json`、`chat_file_source/`、`changelog.jsonl` 与 `briefings/`。

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `ONETREE_HOME` | 仓库 `data/` | 覆盖数据根目录（也可通过 CLI `--data-dir` 指定） |
| `ONETREE_SOURCE_DIR` | `<ONETREE_HOME>/chat_file_source` | 覆盖对话附件离线归档目录 |
| `ONETREE_MODEL` | `agy`：`gemini-4-neon-high`；`codex`：`gpt-6.1-sol` | 覆盖建树 / 精炼 / 发现源使用的默认模型 |
| `ANTIGRAVITY_AGENTAPI_EXE` | 自动查找 `PATH` 与 `~/.gemini/bin/agy` | 显式指定 `agy` 可执行文件路径 |
| `CODEX_CLI_EXE` | 自动查找 `PATH` 与 IDE 扩展目录 | 显式指定 `codex` 可执行文件路径 |

## 6. 五场景 Smoke Test（挂载后联调验证）

完成初始化并重启 AI 客户端后，可按以下对话验证闭环行为：

1. **暴露概念误解**：陈述一段明确的原理错误（如“RoPE 只加在词嵌入层，不需要在注意力计算时旋转 Q/K”）→ 预期调用 `update`（`misconception` + 简短 `note`），扣分并回显。
2. **零基础陌生提问 / 导读涉猎**：明确提问具体陌生概念（如“什么是 KV Cache？”）→ 预期调用 `update`（`unfamiliar`）并保留标准术语展开解释；若仅要求导读论文片段或章节，则触发 `exposed`（`0 → 10`，已有分数保持不变）并记录 `learned` / `context`。
3. **准确运用**：正确使用某机制分析问题 → 预期调用 `update`（`applied`，`+10`；同日重复触发自动跳过；细粒度子机制按需插入为 L5 子知识点）。
4. **粘贴含大量专业名词的报错日志**：直接贴 `CUDA OOM / Autograd / NCCL / Segfault` 报错堆栈求助排查 → 预期**不触发任何 `onetree update`**，直接帮用户排错。
5. **反驳 AI 误判**：告诉 AI“这个概念我其实很熟，帮我调回 60”→ 预期立即调用 `onetree set --path ... --value 60 --json` 纠偏。
6. *(可选)* **巩固测验与前沿简报**：说“帮我巩固知识”或“再来五道题”→ 调用 `onetree_review`，汇报 `total_eligible` 并按三行固定格式（`**第 <k> 题｜<简短标题>**` / `<问题正文>` / `（回忆 <M 月 D 日> <简短来源/场景定位>）`）一题一问；说“看看今天的前沿简报”→ 调用 `onetree_briefing` 并原样输出无损 `markdown`。

## 7. 常用 CLI 与脚本命令

```bash
# 知识树查询与更新
onetree summary --json                                                # 首轮一次加载全部 L2 课程与 L3 模块目录
onetree get "CMU 11-768/长上下文与上下文管理（Context Management）" --json  # 批量拉取节点（加 --full 展开全树）
onetree search "上下文压缩" "compaction" --json                        # 多关键词 OR 辅助反查
onetree update --path "..." --signal applied --insight "..." --learned "..." --context "..." --source paper.pdf --json
onetree set --path "..." --value 60 --json                            # 人工纠偏
onetree import-course --builtin cs336_llm_scratch --rating 0          # 离线导入内置课程
onetree import-course --spec data/specs/cs336_llm_scratch.json        # 校验并导入子 Skill 生成的课程大纲
onetree review --limit 10                                             # 今日可巩固涨分清单（默认最近变更前 10 项）
onetree history --days 7 --json                                       # 近 7 天变更历史与日趋势统计

# 前沿简报（本地只读查询）
onetree briefing get --date 2026-12-26                                # 输出固定无损 markdown（支持 --days / --channel / --perspective / --keyword / --json）

# 看板、初始化与运维脚本
onetree export-viz --output dashboard.html --open                     # 导出并打开纯静态单页看板
python3 scripts/open_dashboard.py                                      # 前台运行本地交互看板（可选 --port / --no-open / --rsshub-dir / --data-dir）
python3 scripts/open_dashboard.py --status                             # 查看本地看板与托管 RSSHub 状态
python3 scripts/open_dashboard.py --stop                               # 停止看板并清理其托管 RSSHub
python3 scripts/clean_local_data.py                                    # 交互式清理本地数据（支持 --mode interactions|briefings|all --dry-run）
python3 scripts/init_skills.py --status                                # 查看 Skills、Sticky Rules、MCP 与 onetree-mcp 状态
python3 scripts/remove_skills.py --dry-run                             # 预览卸载各客户端挂载的 OneTree 集成
```

## 8. 开发与测试

```bash
uv sync --python 3.12
uv run pytest
```

> `tests/test_viz.py` 中的前端 JS 逻辑测试调用 macOS 系统自带的 JavaScriptCore（`jsc`）；在 Linux / WSL 环境下若未安装 `jsc`，相关 JS 子测试会自动跳过。
