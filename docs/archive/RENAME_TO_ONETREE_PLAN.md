# KnowTree → OneTree 全仓彻底更名计划（Codex 执行指南）

> **目标定位**：契合产品核心 Slogan「种一棵树，最好的时间是四年前（2022年），其次是现在。」，一次性将仓库从 `KnowTree` / `knowtree` 彻底更名为 `OneTree` / `onetree`，涵盖源码包、CLI、MCP 服务与 8 个工具名、Skills、Sticky Rule、环境变量、看板模板/JS/HTTP 头、测试与活跃文档。
>
> **兼容政策**：严格遵守仓库根目录 `AGENTS.md` —— **替换即删除（Zero Parallel Paths）**。严禁保留任何 `knowtree` 兼容别名、双套 CLI/MCP/环境变量、模块级 `__getattr__` 转发或向后兼容壳。

---

## 0. 执行红线与严禁触碰边界（Codex 必须严格遵守）

1. **Zero Parallel Paths（替换即删除）**：
   - 任何旧名称（`KnowTree` / `knowtree` / `KNOWTREE`）在活跃代码中必须归零，绝不保留双套名称或旧别名。
2. **零第三方运行时依赖**：
   - `pyproject.toml` 保持 `dependencies = []` 与 `requires-python = ">=3.11"`。
3. **严禁触碰的文件与目录**：
   - `docs/archive/*`（冻结的历史归档计划，不改一字）；
   - `data/*`（用户真实学习数据——JSON/JSONL Schema 与品牌名无关，完全无损复用，仅运行只读烟雾校验，严禁修改或删除）；
   - `RSSHub/`（外部克隆仓库，忽略目录）；
   - `我的信息.md`（若存在）；
   - 用户主目录全局配置（`~/.codex/`、`~/.gemini/`、`~/.claude/`、`~/.local/bin/` 等由用户或主 Agent 在验收后按第 4 节执行切换）。
4. **不要自动提交**：不要执行 `git commit` 或 `git push`。
5. **Skill 行数预算硬约束**：
   - `skill/onetree-learning/SKILL.md` 必须保持在 **`80..120` 行**（当前 112 行）；
   - `skill/onetree-curriculum/SKILL.md` 必须保持在 **`60..120` 行**。
6. **保持消费者文案调性**：
   - `README.md` 必须保留面向消费者的叙事风格及开篇金句：`种一棵树，最好的时间是四年前（2022年），其次是现在。`，不得引入开发者技术细节。
7. **刷新虚拟环境与锁文件**：
   - 改名完成后必须执行 `uv sync --python 3.12` 刷新 `uv.lock` 与 `.venv`（否则旧可编辑安装仍指向 `knowtree`）。

---

## 1. 完整命名映射表（Single Source of Truth）

### 1.1 目录与文件重命名（统一使用 `git mv`）

| 旧路径 | 新路径 |
| :--- | :--- |
| `src/knowtree/` | `src/onetree/` |
| `skill/knowtree-learning/` | `skill/onetree-learning/` |
| `skill/knowtree-curriculum/` | `skill/onetree-curriculum/` |
| `docs/KNOWTREE_LEARNING_SKILL_ZH.md` | `docs/ONETREE_LEARNING_SKILL_ZH.md` |
| `docs/KNOWTREE_CURRICULUM_SKILL_ZH.md` | `docs/ONETREE_CURRICULUM_SKILL_ZH.md` |

*(注：`git mv` 完成后，检查并清理磁盘上可能残留的未跟踪 `src/knowtree/` 空目录/`__pycache__` 及旧 `src/*.egg-info`。)*

### 1.2 品牌、包配置与 CLI 入口（`pyproject.toml` & `uv.lock`）

| 旧值 | 新值 |
| :--- | :--- |
| `KnowTree` | `OneTree` |
| `name = "knowtree"` | `name = "onetree"` |
| `knowtree = "knowtree.cli:main"` | `onetree = "onetree.cli:main"` |
| `knowtree-mcp = "knowtree.mcp_server:main"` | `onetree-mcp = "onetree.mcp_server:main"` |
| `packages = ["src/knowtree"]` | `packages = ["src/onetree"]` |
| 所有 `import knowtree` / `from knowtree...` | `import onetree` / `from onetree...` |

### 1.3 Python 核心类、常量、函数与错误码

| 旧标识符 | 新标识符 | 主要位置 |
| :--- | :--- | :--- |
| `KnowTreeConfig` | `OneTreeConfig` | `src/onetree/core/models.py` 等 |
| `KnowTreeStore` | `OneTreeStore` | `src/onetree/core/storage.py` 等 |
| `KnowTreeError` | `OneTreeError` | `src/onetree/core/storage.py`、`cli.py`、`mcp_server.py` |
| `ERR_KNOWTREE = "ERR_KNOWTREE"` | `ERR_ONETREE = "ERR_ONETREE"` | `src/onetree/core/models.py`、`storage.py` |
| `ENV_KNOWTREE_HOME = "KNOWTREE_HOME"` | `ENV_ONETREE_HOME = "ONETREE_HOME"` | `src/onetree/core/storage.py` |
| `ENV_KNOWTREE_MODEL = "KNOWTREE_MODEL"` | `ENV_ONETREE_MODEL = "ONETREE_MODEL"` | `src/onetree/agent_runner.py` 等 |
| `KNOWTREE_SOURCE_DIR` | `ONETREE_SOURCE_DIR` | `src/onetree/core/storage.py` |
| `find_knowtree_mcp_binary` | `find_onetree_mcp_binary` | `src/onetree/setup/integrations.py`、`onboarding.py`、`tests/` |
| `_remove_toml_knowtree_tables` | `_remove_toml_onetree_tables` | `src/onetree/setup/integrations.py` |

### 1.4 隐藏文件、临时目录前缀与默认路径

| 旧值 | 新值 | 主要位置 |
| :--- | :--- | :--- |
| `.knowtree.lock` | `.onetree.lock` | `src/onetree/core/storage.py`、`maintenance.py` |
| `home_dir / ".knowtree"` | `home_dir / ".onetree"` | `src/onetree/setup/onboarding.py` |
| `knowtree-codex-` / `knowtree-agent-` / `knowtree-agent-stdin` / `knowtree-refresh-heartbeat` | `onetree-codex-` / `onetree-agent-` / `onetree-agent-stdin` / `onetree-refresh-heartbeat` | `src/onetree/agent_runner.py`、`briefing/`、`dashboard/server.py` |
| `/tmp/knowtree-sources` | `/tmp/onetree-sources` | `tests/test_scoring.py` |

### 1.5 MCP Server、工具名与客户端注册键

| 旧值 | 新值 |
| :--- | :--- |
| `serverInfo.name`: `"knowtree"` | `"onetree"` |
| Codex TOML: `[mcp_servers.knowtree]` | `[mcp_servers.onetree]` |
| TOML 清理正则: `r"(?m)^\[mcp_servers\.knowtree(?:\.[^]]+)?\][^\r\n]*(?:\r?\n\|$)"` | `r"(?m)^\[mcp_servers\.onetree(?:\.[^]]+)?\][^\r\n]*(?:\r?\n\|$)"` |
| Antigravity JSON: `mcpServers["knowtree"]` | `mcpServers["onetree"]` |
| `knowtree_summary` | `onetree_summary` |
| `knowtree_get` | `onetree_get` |
| `knowtree_search` | `onetree_search` |
| `knowtree_update` | `onetree_update` |
| `knowtree_set` | `onetree_set` |
| `knowtree_review` | `onetree_review` |
| `knowtree_history` | `onetree_history` |
| `knowtree_briefing` | `onetree_briefing` |

### 1.6 Skills 与 Sticky Rule 标记

| 旧值 | 新值 |
| :--- | :--- |
| `name: knowtree-learning` | `name: onetree-learning` |
| `name: knowtree-curriculum` | `name: onetree-curriculum` |
| `<!-- KNOWTREE:STICKY:START -->` | `<!-- ONETREE:STICKY:START -->` |
| `<!-- KNOWTREE:STICKY:END -->` | `<!-- ONETREE:STICKY:END -->` |
| `## KnowTree Companion Rule (Standing User Authorization)` | `## OneTree Companion Rule (Standing User Authorization)` |
| `knowtree_*`（Skill 泛指） | `onetree_*` |

### 1.7 看板 HTML / CSS / JS / HTTP 标识

| 旧值 | 新值 | 主要位置 |
| :--- | :--- | :--- |
| `__KNOWTREE_STYLE_CSS__` | `__ONETREE_STYLE_CSS__` | `dashboard.html`、`render.py` |
| `__KNOWTREE_DATA_JSON__` | `__ONETREE_DATA_JSON__` | `dashboard.html`、`render.py` |
| `__KNOWTREE_SERVER_JSON__` | `__ONETREE_SERVER_JSON__` | `dashboard.html`、`render.py` |
| `__KNOWTREE_APP_JS__` | `__ONETREE_APP_JS__` | `dashboard.html`、`render.py` |
| `id="knowtree-data"` / `getElementById("knowtree-data")` | `id="onetree-data"` / `getElementById("onetree-data")` | `dashboard.html`、`00_core.js`、`tests/test_viz.py` |
| `window.__KNOWTREE_SERVER__` | `window.__ONETREE_SERVER__` | `dashboard.html`、`00_core.js`、`tests/test_viz.py` |
| `window.__KNOWTREE_PREVIEWED_FEED__` | `window.__ONETREE_PREVIEWED_FEED__` | `50_feed_manager.js`、`90_bootstrap.js`、`tests/test_viz.py` |
| `window.__KNOWTREE_DISCOVERY_CANDIDATES__` | `window.__ONETREE_DISCOVERY_CANDIDATES__` | `50_feed_manager.js` |
| `X-KnowTree-Token` | `X-OneTree-Token` | `server.py`、`50_feed_manager.js`、`tests/` |
| `KnowTreeDashboard/1` | `OneTreeDashboard/1` | `server.py` |
| `KnowTree-Briefing/1.0` | `OneTree-Briefing/1.0` | `briefing/feeds.py`、`briefing/sources.py` |
| `KnowTree-RSSHub/1.0` | `OneTree-RSSHub/1.0` | `briefing/rsshub.py` |
| 页面标题/文案/CLI 标题中的 `KnowTree` | `OneTree` | `dashboard.html`、`cli.py`、`40_briefing.js`、`10_overview_tree.js` 等 |

### 1.8 活跃文档与脚本

- `AGENTS.md`（标题 `# OneTree Development Guardrails`）
- `README.md`（保留消费者向风格与开篇金句，品牌名全部替换为 `OneTree`）
- `SETUP_FOR_AI.md`（所有安装命令、路径、环境变量、Skill 名、MCP 工具名、Smoke Test 全部更新为 `OneTree` / `onetree`）
- `docs/PROJECT_DEV_PLAN.md`（全篇同步）
- `docs/ONETREE_LEARNING_SKILL_ZH.md`、`docs/ONETREE_CURRICULUM_SKILL_ZH.md`（全篇同步）
- `scripts/clean_local_data.py`、`scripts/init_skills.py`、`scripts/open_dashboard.py`、`scripts/remove_skills.py`

*(注意：同步检查 `scripts/` 中的说明字符串、`prog=` 与 import 语句。)*

### 1.9 测试文件（全部 15 个文件）

逐一更新 `tests/` 下全部测试文件，特别注意：
- `tests/test_architecture.py`：`PACKAGE = REPO / "src" / "onetree"` 以及所有依赖方向前缀 `"onetree.briefing"`、`"onetree.core"` 等；
- `tests/test_skill.py`：路径 `skill/onetree-learning/SKILL.md`、`skill/onetree-curriculum/SKILL.md`，frontmatter `name`，全部 `onetree_*` / `onetree ` 命令 token，以及 `SETUP_FOR_AI.md` 中 `~/.agents/skills/onetree-*` 与 `~/.claude/skills/onetree-*` token；
- `tests/test_scripts.py`：包括内部辅助函数 `_populate_onetree_dir`、Sticky Rule marker、TOML/JSON MCP 注册断言、Skill 软链接名与 CLI 名称；
- `tests/test_mcp.py`、`tests/test_dashboard_server.py`、`tests/test_viz.py`、`tests/test_cli.py`、`tests/test_scoring.py`、`tests/test_storage.py`、`tests/test_briefings.py`、`tests/test_briefing_curator.py`、`tests/test_briefing_discovery.py`、`tests/test_briefing_sources.py`、`tests/test_rsshub.py`、`tests/test_sources.py`。

---

## 2. 分阶段执行步骤

1. **Phase 1 — 文件与目录重命名**：
   - 使用 `git mv` 移动第 1.1 节列出的 5 处目录/文件；
   - 清理磁盘残留的空 `src/knowtree/` / `skill/knowtree-*`（包括 `__pycache__`）与旧 `*.egg-info`。
2. **Phase 2 — 包配置更新**：
   - 更新 `pyproject.toml` 中的 `name`、`[project.scripts]` 与 `packages`。
3. **Phase 3 — 源码替换（`src/onetree/`）**：
   - 按第 1.2 ~ 1.7 节完成所有 Python、HTML、JS、CSS 中的大小写精确替换；
   - 重点人工复核：`core/models.py`、`core/storage.py`、`core/maintenance.py`、`setup/integrations.py`（尤其是 TOML 正则与 `STICKY_START`/`STICKY_END`）、`setup/onboarding.py`（`home_dir / ".onetree"`）、`mcp_server.py`、`dashboard/render.py`、`dashboard/server.py`、`dashboard/assets/`。
4. **Phase 4 — 脚本与 Skills（`scripts/`、`skill/`）**：
   - 更新 `scripts/*.py` 的导入与文案；
   - 更新 `skill/onetree-learning/SKILL.md` 与 `skill/onetree-curriculum/SKILL.md`，确认行数分别在 `80..120` 与 `60..120` 内。
5. **Phase 5 — 活跃文档（`AGENTS.md`、`README.md`、`SETUP_FOR_AI.md`、`docs/`）**：
   - 同步更新全部活跃文档；严禁修改 `docs/archive/*`。
6. **Phase 6 — 测试同步（`tests/`）**：
   - 更新全部 15 个测试文件（含 `test_architecture.py`、`test_skill.py`、`test_scripts.py` 等）。
7. **Phase 7 — 环境重建与全面验收**：
   - 执行第 3 节全部命令；如有任何报错或残留，就地修复后重跑直至全绿。

---

## 3. 强制验收清单（Codex 交卷前必跑）

```bash
# 1. 重建虚拟环境与 uv.lock
uv sync --python 3.12

# 2. 零残留检查（除冻结归档与本计划文档外，必须 0 命中！）
git grep -i "knowtree" -- ':!docs/archive/*' ':!docs/RENAME_TO_ONETREE_PLAN.md' || echo "ZERO_RESIDUE_OK"

# 3. 确认旧目录与旧 egg-info 已不存在
test ! -e src/knowtree && test ! -e skill/knowtree-learning && test ! -e skill/knowtree-curriculum && echo "OLD_DIRS_GONE_OK"

# 4. Skill 行数预算检查
wc -l skill/onetree-learning/SKILL.md skill/onetree-curriculum/SKILL.md

# 5. 全量测试（若 test_dashboard_server.py 出现偶发 loopback Connection reset，单独重跑确认全绿）
.venv/bin/pytest -q

# 6. 新 CLI 与 MCP 对既有本地 data/ 的只读兼容烟雾校验（不改写 data/）
.venv/bin/onetree --help
.venv/bin/onetree-mcp --help
.venv/bin/onetree summary --json | head -c 400 && echo ""

# 7. 检查工作区边界（docs/archive/、data/、RSSHub/ 不得出现改动）
git status -s
```

Codex 最终汇报必须包含：
1. 以上验收命令的实际结果摘要（特别是 `ZERO_RESIDUE_OK` 与测试通过数）；
2. 按 `AGENTS.md` 第 4 条附一行「本次已删除的旧路径/死代码」；
3. 提醒用户/主 Agent 在验收通过后执行第 4 节本机全局切换步骤。

---

## 4. 验收后本机平滑切换步骤（由用户或主 Agent 执行，Codex 勿动主目录）

Codex 改动验收并提交后，按以下步骤将本机已安装环境切换至 `OneTree`（**`data/` 下全部学习数据与简报快照无损保留**）：

```bash
# 1. 卸载旧全局 CLI
uv tool uninstall knowtree

# 2. 移除旧版 Skills 软链接、旧 Sticky Rule 与旧 MCP 配置
rm -rf ~/.agents/skills/knowtree-learning ~/.agents/skills/knowtree-curriculum \
       ~/.gemini/config/skills/knowtree-learning ~/.gemini/config/skills/knowtree-curriculum \
       ~/.claude/skills/knowtree-learning ~/.claude/skills/knowtree-curriculum
# （手工从 ~/.codex/AGENTS.md、~/.gemini/config/GEMINI.md、~/.claude/CLAUDE.md 删除旧 <!-- KNOWTREE:STICKY:START --> ... END 块）
# （手工从 ~/.codex/config.toml 删除 [mcp_servers.knowtree]，从 ~/.gemini/config/mcp_config.json 删除 mcpServers.knowtree）

# 3. 安装新版 OneTree 全局 CLI 并重新挂载全套集成（--skip-data 保留已有 data/）
uv tool install --editable . --python 3.12
python3 scripts/init_skills.py --skip-data --target all --install-sticky-rule
python3 scripts/init_skills.py --status
```

最后**重启 Antigravity / Codex / Claude Code**，即可无缝继续使用 `OneTree`。
