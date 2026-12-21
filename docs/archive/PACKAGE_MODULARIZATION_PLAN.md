# `src/knowtree` 模块化重组与 `viz.py` 前端资产拆分重构计划

> **目标定位**：将目前平铺在 `src/knowtree/` 下的 **21 个模块（11,026 行）** 按真实业务边界重组为 **4 个一级子包（`core/`、`briefing/`、`dashboard/`、`setup/`）+ 3 个顶层入口/共享模块（`cli.py`、`mcp_server.py`、`agent_runner.py`）**，并同步把 **2,035 行巨石 `viz.py`** 拆分为 `dashboard/data.py`、`dashboard/render.py` 与真实前端源码 `dashboard/assets/{dashboard.html,dashboard.css,dashboard.js}`。

---

## 0. 硬性红线与零兼容原则（必须 100% 遵守）

1. **严守 `AGENTS.md`（Zero Parallel Paths）**：
   - 一次性迁移并同步更新全部 `src/`、`scripts/`、`tests/` 的导入路径；
   - **必须彻底删除全部 18 个旧顶层 `.py` 文件与旧 `src/knowtree/builtin_curricula/` 目录**；
   - **严禁**在顶层保留旧文件名兼容壳、别名转发模块、`__getattr__` 重导出或双套并行路径；
   - 最终汇报必须附一行**“本次已删除的旧路径/死代码”**。
2. **零行为变更、零新增依赖**：
   - 本次为纯结构重构，不改变任何 CLI 参数、MCP 工具协议、HTTP API、数据落盘格式或前端交互行为；
   - 严禁修改 `pyproject.toml`（`knowtree = "knowtree.cli:main"`、`knowtree-mcp = "knowtree.mcp_server:main"` 与 `packages = ["src/knowtree"]` 均保持不变，hatchling 会自动打包子包与 `assets/` 静态文件）。
3. **保持单文件离线看板与纯整数不变量**：
   - `dashboard/render.py` 在渲染时读取同目录 `assets/` 并内联拼接为自包含单文件 HTML（零外链 `<link>`/`<script src>`，零前端构建工具）；
   - `#knowtree-data` 与简报存储 JSON 严禁出现任何 `float`。
4. **禁止改动无关文件**：
   - 严禁修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/` 内任何文件、`data/` 内用户数据，严禁自动执行 `git commit`。

---

## 1. 目标目录树与完整迁移映射表

### 1.1 目标目录树
```text
src/knowtree/
├── __init__.py              # 保留 __version__ = "0.1.0"，新增统一 REPO_ROOT
├── cli.py                   # CLI 入口（保持 pyproject.toml 锚点稳定）
├── mcp_server.py            # MCP 入口（保持 pyproject.toml 锚点稳定）
├── agent_runner.py          # 共享 Agent 执行器（拆自 curriculum_agent.py）
│
├── core/                    # 知识树核心引擎（零简报/看板/客户端挂载依赖）
│   ├── __init__.py
│   ├── models.py
│   ├── scoring.py
│   ├── storage.py
│   ├── attachments.py       # 原 sources.py（改名消歧）
│   ├── templates.py
│   ├── builtin_curricula/   # 原 src/knowtree/builtin_curricula/*.json
│   ├── queries.py
│   ├── review.py
│   ├── maintenance.py
│   └── utils.py
│
├── briefing/                # 前沿简报子系统（仅依赖 core 与 agent_runner）
│   ├── __init__.py
│   ├── feeds.py             # 原 briefings.py
│   ├── sources.py           # 原 briefing_sources.py
│   ├── curator.py           # 原 briefing_curator.py
│   └── discovery.py         # 原 briefing_discovery.py
│
├── dashboard/               # 看板渲染与本地 HTTP 服务（聚合 core 与 briefing）
│   ├── __init__.py
│   ├── data.py              # 拆自 viz.py：数据序列化
│   ├── render.py            # 拆自 viz.py：读取 assets、拼装单文件 HTML 与浏览器打开
│   ├── server.py            # 原 dashboard_server.py
│   └── assets/              # 从 viz.py 运行时 _HTML_TEMPLATE 提取的真实前端源码
│       ├── dashboard.html
│       ├── dashboard.css
│       └── dashboard.js
│
└── setup/                   # 初始化向导、客户端挂载与课程建树 Prompt
    ├── __init__.py
    ├── onboarding.py
    ├── integrations.py
    └── curriculum.py        # 拆自 curriculum_agent.py：课程建树 Prompt
```

### 1.2 精确迁移与拆分清单

| 新路径 | 原路径 / 内容来源 | 关键调整说明 |
| :--- | :--- | :--- |
| `src/knowtree/__init__.py` | 保留并扩展 | 新增 `REPO_ROOT: Path = Path(__file__).resolve().parents[2]` 作为仓库根目录单一真相源；`__all__ = ["__version__", "REPO_ROOT"]` |
| `src/knowtree/cli.py` | 保留路径 | 更新所有内部导入至新子包 |
| `src/knowtree/mcp_server.py` | 保留路径 | 更新所有内部导入至新子包 |
| `src/knowtree/agent_runner.py` | 拆自 `curriculum_agent.py` | 收纳全部共享执行器常量与函数：`DEFAULT_REPO_ROOT = REPO_ROOT`、`ENV_KNOWTREE_MODEL`、`DEFAULT_MODEL`、`DEFAULT_CODEX_MODEL`、`DEFAULT_CODEX_REASONING_EFFORT`、`DEFAULT_PRINT_TIMEOUT`、`DEFAULT_MAX_RETRIES`、`AgentRunner`、`resolve_default_model`、`default_output`、`format_elapsed`、`find_agy_binary`、`find_codex_binary`、`_parse_timeout_seconds`、`extract_json_object_from_text`、`_NOISY_PROGRESS_KINDS`、`_event_summary`、`_run_subprocess_streaming`、`run_agent_prompt`、`make_agy_runner`、`make_custom_cmd_runner` |
| `src/knowtree/core/models.py` | `models.py` | 迁移 |
| `src/knowtree/core/scoring.py` | `scoring.py` | 更新导入 |
| `src/knowtree/core/storage.py` | `storage.py` | `DEFAULT_DATA_DIR = REPO_ROOT / "data"`；更新 `sources` 导入为 `knowtree.core.attachments` |
| `src/knowtree/core/attachments.py` | `sources.py` | 重命名以彻底与 `briefing/sources.py` 消歧；更新导入 |
| `src/knowtree/core/templates.py` | `templates.py` | `_BUILTIN_DIR = Path(__file__).resolve().parent / "builtin_curricula"` |
| `src/knowtree/core/builtin_curricula/*.json` | `builtin_curricula/*.json` | 完整迁移 4 个内置课程 JSON |
| `src/knowtree/core/queries.py` | `queries.py` | 更新导入 |
| `src/knowtree/core/review.py` | `review.py` | 更新导入 |
| `src/knowtree/core/maintenance.py` | `maintenance.py` | 更新导入 |
| `src/knowtree/core/utils.py` | `utils.py` | 更新导入 |
| `src/knowtree/briefing/feeds.py` | `briefings.py` | 更新导入 |
| `src/knowtree/briefing/sources.py` | `briefing_sources.py` | 更新导入 |
| `src/knowtree/briefing/curator.py` | `briefing_curator.py` | `from knowtree import agent_runner as agent` |
| `src/knowtree/briefing/discovery.py` | `briefing_discovery.py` | `from knowtree import agent_runner as agent`；`DEFAULT_RSSHUB_DIR = REPO_ROOT / "RSSHub"` |
| `src/knowtree/dashboard/data.py` | 拆自 `viz.py` | 收纳 `_count_leaves_under`、`_serialize_tree_node`、`build_dashboard_data` |
| `src/knowtree/dashboard/render.py` | 拆自 `viz.py` | 收纳 `ASSETS_DIR`、`load_dashboard_assets`、`_safe_json_for_script`、`render_dashboard_html`、`export_dashboard`、`_launch_browser`、`open_in_browser`、`open_url_in_browser` |
| `src/knowtree/dashboard/assets/{dashboard.html,dashboard.css,dashboard.js}` | 拆自 `viz.py` 的 `_HTML_TEMPLATE` | **必须对 Python 运行时求值后的 `_HTML_TEMPLATE` 切片落盘**（见第 3.2 节） |
| `src/knowtree/dashboard/server.py` | `dashboard_server.py` | 统一使用 `REPO_ROOT / "RSSHub"` 与 `REPO_ROOT / "scripts" / "rsshub_start.py"`；`prog="python -m knowtree.dashboard.server"` |
| `src/knowtree/setup/onboarding.py` | `onboarding.py` | 更新导入（使用 `knowtree.agent_runner`、`knowtree.setup.curriculum`、`knowtree.dashboard.render`） |
| `src/knowtree/setup/integrations.py` | `integrations.py` | `DEFAULT_REPO_ROOT = REPO_ROOT`；更新注释与导入 |
| `src/knowtree/setup/curriculum.py` | 拆自 `curriculum_agent.py` | 仅保留 `build_curriculum_prompt` 及所需导入 |

### 1.3 必须彻底删除的旧路径（共 18 个旧 `.py` + 1 个旧目录）
- 旧顶层 `.py`：`models.py`、`scoring.py`、`storage.py`、`sources.py`、`templates.py`、`queries.py`、`review.py`、`maintenance.py`、`utils.py`、`briefings.py`、`briefing_sources.py`、`briefing_curator.py`、`briefing_discovery.py`、`viz.py`、`dashboard_server.py`、`onboarding.py`、`integrations.py`、`curriculum_agent.py`
- 旧目录：`src/knowtree/builtin_curricula/`

*(说明：`storage.py` 与 `onboarding.py` 目前内聚度高、职责清晰，本次不做无意义的过度拆分；真正需要拆开的巨石只有混装前端源码的 `viz.py` 与职责混杂的 `curriculum_agent.py`。)*

---

## 2. 单向依赖规则（架构守卫）

重构后必须严格满足以下包级依赖方向（零循环依赖）：

1. **`knowtree.core.*`**：禁止导入 `knowtree.briefing`、`knowtree.dashboard`、`knowtree.setup`、`knowtree.agent_runner`、`knowtree.cli`、`knowtree.mcp_server`。
2. **`knowtree.agent_runner`**：禁止导入 `knowtree.briefing`、`knowtree.dashboard`、`knowtree.setup`、`knowtree.cli`、`knowtree.mcp_server`。
3. **`knowtree.briefing.*`**：仅允许导入 `knowtree.core.*`、`knowtree.agent_runner`、`knowtree.briefing.*`。
4. **`knowtree.setup.*`**：允许导入 `knowtree.core.*`、`knowtree.agent_runner`、`knowtree.dashboard.render`（用于导出看板）、`knowtree.setup.*`；禁止导入 `knowtree.briefing.*`。
5. **`knowtree.dashboard.*`**：允许导入 `knowtree.core.*`、`knowtree.briefing.*`、`knowtree.dashboard.*`。

---

## 3. 高危重构陷阱与精确操作要点

### 3.1 `Path(__file__)` 层级漂移
- 所有依赖仓库根路径的模块统一改为 `from knowtree import REPO_ROOT`，绝不再各自手写 `parents[2]` / `parents[3]`：
  - `core/storage.py`: `DEFAULT_DATA_DIR = REPO_ROOT / "data"`
  - `agent_runner.py`: `DEFAULT_REPO_ROOT = REPO_ROOT`
  - `setup/integrations.py`: `DEFAULT_REPO_ROOT = REPO_ROOT`
  - `briefing/discovery.py`: `DEFAULT_RSSHUB_DIR = REPO_ROOT / "RSSHub"`
  - `dashboard/server.py`: `REPO_ROOT / "RSSHub"`、`REPO_ROOT / "scripts" / "rsshub_start.py"`
- `core/templates.py`: `_BUILTIN_DIR = Path(__file__).resolve().parent / "builtin_curricula"`，随 `builtin_curricula/` 一并迁入 `src/knowtree/core/builtin_curricula/`。

### 3.2 提取 `viz.py` 前端资产时的 Python 转义陷阱（关键！）
- 现有 `src/knowtree/viz.py` 的 `_HTML_TEMPLATE` 是**普通非 raw 三引号字符串（`"""..."""`）**，源码中的 `\\s`、`\\/`、`\\n` 在 Python 运行时会被求值为单反斜杠 `\s`、`\/`、`\n`。
- **操作铁律**：必须用 Python 代码对运行时的 `viz._HTML_TEMPLATE` **求值结果**按 `<style>` / `<script>` 标签精确切片写入 `assets/dashboard.html`、`assets/dashboard.css`、`assets/dashboard.js`，**严禁直接复制 Python 源码文本**，否则 `dashboard.js` 里会出现双反斜杠破坏正则表达式。
- `dashboard.html` 占位符契约：
  - `<style>\n__KNOWTREE_STYLE_CSS__\n</style>`
  - `<script id="knowtree-data" type="application/json">__KNOWTREE_DATA_JSON__</script>`
  - `<script>\nwindow.__KNOWTREE_SERVER__ = __KNOWTREE_SERVER_JSON__;\n__KNOWTREE_APP_JS__\n</script>`
- `dashboard/render.py` 实现：
  - `ASSETS_DIR = Path(__file__).resolve().parent / "assets"`
  - `load_dashboard_assets() -> tuple[str, str, str]`（返回 `(html, css, js)` UTF-8 文本，可加 `functools.lru_cache(maxsize=1)` 或按需读取）
  - `render_dashboard_html(data: dict[str, Any], *, server_config: dict[str, Any] | None = None) -> str` 使用普通 `.replace(..., 1)` 依次替换 `__KNOWTREE_STYLE_CSS__`、`__KNOWTREE_DATA_JSON__`、`__KNOWTREE_SERVER_JSON__`、`__KNOWTREE_APP_JS__`（**禁止**用 `str.format` 以免误解析 CSS/JS 的 `{}`）。
  - 完整保留 `dashboard.js` 中所有既有分段锚点注释（`  function esc(val)` → `  // ---- View 1:`、`  // ---- View 5: Frontier Briefings ----` → `  // Initial render`）。

### 3.3 子进程模块路径更新
- `scripts/open_dashboard.py`：`popen_fn` 命令从 `["-m", "knowtree.dashboard_server", ...]` 改为 `["-m", "knowtree.dashboard.server", ...]`。
- `src/knowtree/dashboard/server.py`：`ArgumentParser(prog="python -m knowtree.dashboard.server")`。
- `tests/test_scripts.py`：同步更新对应断言为 `["-m", "knowtree.dashboard.server", "--data-dir"]`。

### 3.4 `scripts/` 脚本导入路径更新
- `scripts/clean_local_data.py` → `knowtree.core.maintenance`、`knowtree.core.storage`
- `scripts/configure_briefing.py` → `knowtree.briefing.sources`、`knowtree.briefing.feeds`、`knowtree.core.storage`
- `scripts/init_skills.py` → `knowtree.setup.onboarding`
- `scripts/open_dashboard.py` → `knowtree.dashboard.server`、`knowtree.core.storage`、`knowtree.dashboard.render`
- `scripts/remove_skills.py` → `knowtree.setup.integrations`、`knowtree.core.utils`
- `scripts/run_briefing.py` → `knowtree.briefing.feeds`、`knowtree.briefing.curator`、`knowtree.agent_runner`、`knowtree.core.storage`、`knowtree.dashboard.render`
- `scripts/rsshub_start.py` → 无 `knowtree` 导入，保持不动。

### 3.5 `tests/` 测试同步与架构守卫测试
- 同步更新全部 13 个现有测试文件的 `from knowtree...` 导入与 `monkeypatch.setattr` 目标路径（`tests/test_sources.py` 中对对话附件的导入切到 `knowtree.core.attachments`）。
- `tests/test_viz.py`：
  - 将 `from knowtree.viz import _HTML_TEMPLATE, export_dashboard` 替换为 `from knowtree.dashboard.render import export_dashboard, load_dashboard_assets`；
  - CSS/HTML/JS 检查改为读取 `load_dashboard_assets()` 或渲染后的 HTML，全部 4 个 `jsc` 测试继续通过；
  - 确保 `render_dashboard_html` 输出的 HTML 与重构前语义完全一致（无外链、无 JS 语法错误、无重复转义）。
- 新增 `tests/test_architecture.py`：
  - 用标准库 `ast` 静态扫描 `src/knowtree/` 全部 `.py` 文件，断言第 2 节全部 5 条单向依赖规则；
  - 断言 `src/knowtree/` 顶层仅存在 `{__init__.py, cli.py, mcp_server.py, agent_runner.py, core, briefing, dashboard, setup}`，不含任何已迁移的旧平铺模块或旧 `builtin_curricula/`。

---

## 4. 实施顺序与离线验收清单

### 实施顺序
1. 更新 `src/knowtree/__init__.py` 定义 `REPO_ROOT`，创建 `src/knowtree/agent_runner.py`；
2. 创建 `core/`、`briefing/`、`dashboard/`、`setup/` 四个 `__init__.py`；
3. 迁移 `core/`（含 `builtin_curricula/` 与 `sources.py → attachments.py`）；
4. 迁移 `briefing/` 与 `setup/`（含 `curriculum_agent.py → setup/curriculum.py`）；
5. 运行时提取 `viz._HTML_TEMPLATE` 为 `dashboard/assets/{dashboard.html,dashboard.css,dashboard.js}`，拆分 `dashboard/data.py`、`dashboard/render.py`，迁移 `dashboard_server.py → dashboard/server.py`；
6. 更新 `cli.py`、`mcp_server.py` 及全部 `scripts/*.py`；
7. 彻底删除第 1.3 节列出的 18 个旧顶层 `.py` 文件与旧 `src/knowtree/builtin_curricula/` 目录；
8. 同步更新全部 `tests/*.py` 并新增 `tests/test_architecture.py`。

### 验收命令与检查项
- [ ] `uv run --offline pytest -q` → 全部通过（0 失败，含 `test_dashboard_server.py` 与 `test_architecture.py`）
- [ ] `uv run --offline pytest -v tests/test_viz.py -k jsc` → **4 passed**
- [ ] `uv run --offline knowtree --help` → 退出码 0
- [ ] `uv run --offline python -m knowtree.dashboard.server --help` → 退出码 0
- [ ] `ls src/knowtree` → 仅含 `__init__.py`、`cli.py`、`mcp_server.py`、`agent_runner.py`、`core`、`briefing`、`dashboard`、`setup`（及 `__pycache__`）
- [ ] `grep -rnE "knowtree\.(models|scoring|storage|sources|templates|queries|review|maintenance|utils|briefings|briefing_|viz|dashboard_server|onboarding|integrations|curriculum_agent)" src scripts tests --exclude-dir=__pycache__ || true` → **0 匹配**
- [ ] `pyproject.toml`、`RSSHub/`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`data/` 均未改动；未执行 `git commit`。
