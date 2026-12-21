# KnowTree 对话附件归档、URL 清单与知识点溯源索引开发计划

> **目标定位**：为 KnowTree 增加“对话附件本地归档 + 全局 URL 清单 + 知识节点溯源超链接”闭环能力：
> 1. 对话中涉及的本地上传文件统一按 `YYYY-MM/<文件名>`（做法 B，扁平去重）归档到 `data/chat_file_source/`；
> 2. 对话中与知识点直接相关的网址（URL）统一幂等记录到 `data/chat_file_source/links.md`，并在知识节点与看板中保存可直跳的原始 `http(s)://` 超链接；
> 3. 采用“集中资产索引（`chat_file_source/index.json`）+ 节点轻量相对引用（`LearningEntry.sources`）”双层索引，保证跨月/跨 Side Chat 去重、零本机绝对路径硬编码、两阶段原子落盘与高安全防 XSS；
> 4. 在可视化看板「新学内容与背景」区块的**背景描述末尾**，以一致纯文本字体样式追加可点击超链接（本地文件直接打开，网址新标签页跳转）。

---

## 0. 开发约束（严格遵守仓库根目录 `AGENTS.md`）

1. **纯标准库 & 离线零网络依赖**：严禁引入第三方依赖，严禁对 URL 发起外网抓取请求。
2. **零并行路径（Zero Parallel Paths）**：统一通过 `SourceRef` 与 `SourceArchive` 处理文件与 URL 溯源，不保留两套并行的附件字段或兼容壳。
3. **两阶段原子性（Zero Partial Writes）**：`update_node` / `update_batch` 必须先完成全部路径、信号、文件存在性、URL 协议校验与内存状态演进；仅在全部通过后再落盘拷贝文件、更新 `index.json` / `links.md`、写入课程 JSON 与 `changelog.jsonl`。
4. **严格安全护栏**：
   - 文件来源仅接受存在的普通文件（拒绝目录、设备文件与不存在的虚构文件名），归档路径必须校验 `is_relative_to(source_dir)` 防路径穿越；
   - URL 仅放行 `http://` 与 `https://` 且 `netloc` 非空，拒绝 `javascript:`、`data:`、`file:`、`ftp:` 等协议；
   - 看板链接渲染必须全量转义并对协议做前后端双白名单校验。
5. **不碰受保护文件**：不要修改 `我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md` 或无关历史归档计划文档。

---

## 1. 核心设计：双层索引与目录结构

### 1.1 本地归档目录结构（做法 B：按月扁平 + 统一 `links.md`）

```text
data/chat_file_source/
├── index.json                  # 集中资产索引表（文件 SHA-256 跨月去重 + URL 登记）
├── links.md                    # 统一全局 URL 归档清单（按 URL + 关联知识点幂等更新）
├── 2026-12/
│   ├── 2609.3725v1.pdf         # 优先保留原文件名（仅清洗非法路径字符）
│   ├── notes__a1b2c3d4.pdf     # 同月同名但内容不同时自动附加 8 位 SHA-256 后缀，防覆盖
│   └── diagram.png
└── 2027-01/
    └── ...
```

### 1.2 归档根目录 `source_dir` 解析优先级

在 `KnowTreeConfig`（`~/.knowtree/config.json`）新增可选字段 `source_dir: str | None = None`。
`KnowTreeStore` 按以下优先级解析 `source_dir`：
1. 构造函数显式传入 `KnowTreeStore(data_dir, source_dir=...)`；
2. 环境变量 `KNOWTREE_SOURCE_DIR`（非空时）；
3. `config.json` 中已配置的 `source_dir`（`onboarding.py` / `scripts/init_skills.py` 初始化用户配置时，默认写入 `<REPO_ROOT>/data/chat_file_source` 的绝对路径，确保在其他项目目录调用 `knowtree-mcp` 时仍能准确落盘到本仓库 `data/chat_file_source`）；
4. 兜底回退：`self.data_dir / "chat_file_source"`（保证单元测试使用 `tmp_path` 时完全隔离，不污染仓库真实 `data/` 目录）。

### 1.3 双层索引设计（知识树节点如何索引附件）

#### 第一层：集中资产索引 `data/chat_file_source/index.json`（归档层去重与元数据真相源）
```json
{
  "schema_version": 1,
  "files": {
    "a1b2c3d4e5f6...64hex": {
      "sha256": "a1b2c3d4e5f6...64hex",
      "rel_path": "2026-12/2609.3725v1.pdf",
      "original_name": "2609.3725v1.pdf",
      "size_bytes": 1842910,
      "first_archived_at": "2026-12-16 19:50"
    }
  },
  "urls": {
    "https://arxiv.org/abs/2609.3725": {
      "url": "https://arxiv.org/abs/2609.3725",
      "label": "arXiv 2609.3725",
      "first_seen_at": "2026-12-16 19:50",
      "last_seen_at": "2026-12-16 19:50",
      "paths": [
        "CMU 11-768/长上下文与上下文管理（Context Management）/上下文文件"
      ]
    }
  }
}
```
- **跨月 / 跨文件名 / 跨 Side Chat O(1) 去重**：新传入本地文件计算完整 SHA-256，若 `sha256` 已在 `index.json["files"]` 中且对应磁盘文件存在，直接复用既有 `rel_path`，零重复拷贝；若磁盘文件曾被手动删除，自动重新拷贝恢复。
- **已在归档目录内的文件直接复用**：若传入路径本身就在 `source_dir` 内，不执行自拷贝，直接基于其相对路径与 SHA-256 登记复用。
- **全局 `links.md` 同步生成**：每次 `commit` 新增或更新 URL 登记时，基于 `index.json["urls"]` 原子重写 `data/chat_file_source/links.md`，按最近记录倒序清晰列出每个 URL 的时间、标题、可点击链接及关联知识点路径，杜绝重复行与并发损坏。

#### 第二层：知识树节点轻量引用 `LearningEntry.sources: tuple[SourceRef, ...]`（节点层自包含索引）
```json
{
  "at": "2026-12-16 19:50",
  "content": "将对话上下文镜像为可编辑文件并跨轮同步",
  "context": "CLM 论文：第 1 节动机与上下文文件模型导读",
  "sources": [
    {
      "kind": "file",
      "label": "2609.3725v1.pdf",
      "ref": "2026-12/2609.3725v1.pdf",
      "sha256": "a1b2c3d4e5f6"
    },
    {
      "kind": "url",
      "label": "arXiv 2609.3725",
      "ref": "https://arxiv.org/abs/2609.3725"
    }
  ]
}
```
- **绝不把超链接混写进 `context` 纯文本**：`context` 保持纯文本描述，`sources` 结构化独立存储。
- **绝不在节点 JSON 存本机绝对路径**：`file` 类型只存相对于 `source_dir` 的 POSIX 相对路径 `ref`（如 `2026-12/2609.3725v1.pdf`）与 12 位短 `sha256`；`url` 类型存规范化 `http(s)://` 地址。
- **节点自包含可读**：`knowtree_get` 与人工翻看 `courses/*.json` 无需二次 join `index.json` 即可直接读懂附件名与路径。
- **同学习条目附件合并去重**：在 `scoring.py::_append_learning_entry` 中，若新旧 `LearningEntry` 的 `(content, context)` 相同，按 `(kind, ref)` 合并去重 `sources`（保留已有项顺序并追加新附件），避免同一背景补充新附件时被静默丢弃。
- **允许仅带附件的学习条目**：`LearningEntry` 校验改为 `content`、`context`、`sources` 不能三者同时为空。

---

## 2. 逐模块改造清单

### 模块 1：数据模型（`src/knowtree/models.py`）
1. 新增 `SourceKind(StrEnum)`：`FILE = "file"`、`URL = "url"`。
2. 新增冻结数据类 `SourceRef`：
   - 字段：`kind: SourceKind`、`label: str`、`ref: str`、`sha256: str | None = None`。
   - `__post_init__` 校验：
     - `kind = SourceKind(self.kind)`；`label`、`ref` 均为非空去首尾空白字符串；
     - 当 `kind == SourceKind.FILE`：`ref` 必须为安全 POSIX 相对路径（禁止绝对路径、禁止 `..` 路径段、禁止反斜杠）；`sha256` 若非 `None` 需为合法十六进制串（12~64 位）；
     - 当 `kind == SourceKind.URL`：`urlsplit(ref)` 必须满足 `scheme in {"http", "https"}` 且 `netloc` 非空；`sha256` 强制为 `None`。
   - `to_dict()` / `from_dict()`：序列化简洁干净（`sha256` 非空时输出，保证 round-trip 严格一致）。
3. 扩展 `LearningEntry`：
   - 新增字段 `sources: tuple[SourceRef, ...] = ()`（`__post_init__` 接收 `Sequence[SourceRef | dict]` 并按 `(kind, ref)` 去重归一化为 `tuple[SourceRef, ...]`）；
   - 空值校验改为 `content`、`context`、`sources` 不能三者同时为空；
   - `to_dict()` 包含 `"sources": [s.to_dict() for s in self.sources]`；`from_dict()` 读取 `sources=data.get("sources", ())`。
4. 扩展 `KnowTreeConfig`：
   - 新增 `source_dir: str | None = None`；`to_dict()` / `from_dict()` 同步读写（空白字符串归一化为 `None`）。
5. 扩展 `ChangelogEntry` 与 `TransitionResult`：
   - 新增 `sources: list[SourceRef] = field(default_factory=list)`（默认空列表，兼容现有历史 `changelog.jsonl` 记录）；
   - `to_dict()` / `from_dict()` 与 `UpdateOutcome.to_dict()` 同步包含 `sources`。

### 模块 2：归档引擎（新增 `src/knowtree/sources.py`）
纯标准库单职责模块，提供：
1. `normalize_source_inputs(raw_sources)`：
   - 接受 `None` 或对象列表 `[{"ref": "...", "label": "..."}]`（可选 `"kind": "file" | "url"`）；
   - 严格类型检查：非列表、项非 dict、`ref` 非非空字符串、`label` 非字符串/None、`kind` 非法均抛 `ValueError`/`TypeError`（CLI/MCP 自动映射为 `ERR_INVALID_ARGUMENT`）；
   - 未显式传 `kind` 时自动识别：以 `http://` 或 `https://`（大小写不敏感）开头判为 `URL`，若含其他 scheme（如 `javascript:` / `data:` / `file:` / `ftp:`）显式拒绝报错，其余判为 `FILE`；
   - 未传 `label` 时自动生成友好默认标签：文件取原始文件名（`Path(ref).name`）；URL 取 `host + 截断路径`（如 `arxiv.org/abs/2609.3725`）。
2. `SourceArchive(source_dir: Path)`：
   - `index_path -> source_dir / "index.json"`、`links_path -> source_dir / "links.md"`；
   - `SourceStageSession` / `stage(...)`（**只读不写盘**）：
     - 同一 `update_batch` 共享同一个 stage session，跨多条 event 复用同哈希文件（同 batch 仅拷贝一次）；
     - 对 `FILE`：验证文件存在且 `is_file()`（非目录），流式计算完整 `sha256`（64KB 分块）；若已在 `source_dir` 内直接登记其相对路径；否则查 session 与 `index.json`，若已存在且磁盘文件在盘直接复用 `rel_path`，否则确定 `YYYY-MM/<sanitized_name>`（同名不同内容追加 `__<sha8>` 后缀），并校验 `target.resolve().is_relative_to(source_dir.resolve())`；
     - 对 `URL`：校验 `http(s)` 合法性并生成 `SourceRef(URL, label, ref)`，暂存 `(url, label, ts_str, resolved_path)`；
   - `commit(session)`：
     - 创建月份目录，拷贝至同目录临时文件后 `os.replace` 原子落盘；
     - 原子更新 `index.json`（`atomic_write_json`）；
     - 当本次提交包含 URL 时，基于 `index.json["urls"]` 原子重写 `links.md`（`atomic_write_text`）：
       ```markdown
       # KnowTree 对话网址归档

       - [2026-12-16 19:50] [arXiv 2609.3725](https://arxiv.org/abs/2609.3725) — `CMU 11-768/长上下文与上下文管理（Context Management）/上下文文件`
       ```
   - `resolve_for_dashboard(ref: SourceRef, *, output_dir: Path | None) -> dict[str, Any]`：
     - `URL`：`{"kind": "url", "label": ref.label, "ref": ref.ref, "href": ref.ref, "exists": True}`；
     - `FILE`：解析 `abs_path = (source_dir / ref.ref).resolve()`，确认 `abs_path.is_relative_to(source_dir.resolve())`，检测 `exists = abs_path.is_file()`；当 `output_dir` 传入且 `abs_path.is_relative_to(output_dir.resolve())` 时生成对路径段做 `urllib.parse.quote` 的 POSIX 相对路径（如 `data/chat_file_source/2026-12/2609.3725v1.pdf`），否则回退 `abs_path.as_uri()`（`file:///...`）。

### 模块 3：评分、存储、检索与初始化（`scoring.py` / `storage.py` / `queries.py` / `onboarding.py`）
1. **`src/knowtree/scoring.py`**：
   - `apply_signal(...)` 新增参数 `sources: Sequence[SourceRef] = ()`；
   - `_append_learning_entry` 升级为：同 `(content, context)` 时按 `(kind, ref)` 合并去重 `sources`；
   - 当 `cleaned_learned is not None or cleaned_context is not None or resolved_sources` 时写入 `LearningEntry`；`TransitionResult` 携带 `sources=list(resolved_sources)`。
2. **`src/knowtree/storage.py`**：
   - `KnowTreeStore.__init__(self, data_dir=None, *, source_dir=None)` 新增 `source_dir` 属性与 `source_archive` 助手；
   - `initialize_cold_start(...)` 支持将 `source_dir` 写入 `config.json`；
   - `update_node(...)` 与 `update_batch(...)` 新增 `sources` 参数，在 `with self._write_lock():` 中严格执行两阶段提交：先 stage 全部 event 的 `sources` 并完成所有 `_mutate_course_in_memory`，全部通过后再 `archive.commit(session)` → `save_course(...)` → `append_changelog(...)`。
   - `UpdateOutcome.to_dict()` 增加 `"sources": [s.to_dict() for s in t.sources]`。
3. **`src/knowtree/queries.py`**：
   - `build_search_payload` 将 `entry.sources` 中的 `s.label` 与 `s.ref` 纳入检索文本，支持直接搜索文件名或网址关键词命中知识点。
4. **`src/knowtree/onboarding.py`**：
   - 初始化 `config.json` 时写入默认 `source_dir = str((DEFAULT_REPO_ROOT / "data" / "chat_file_source").resolve())`（并支持 `--source-dir` 可选覆盖）。

### 模块 4：CLI 与 MCP（`cli.py` / `mcp_server.py`）
1. **`src/knowtree/cli.py`**：
   - `update` 子命令新增可重复参数 `--source`（`action="append"`，传入本地文件路径或 `http(s)://` URL）；
   - `_load_batch_events` 校验每个 event 可选的 `sources` 字段（调用 `normalize_source_inputs` 校验结构）并传递给 `store.update_batch`；
   - `_render_get_text` 在 `背景：...` 后（或无 `context` 时单独展示）呈现附件信息；
   - `_cmd_search` / `_cmd_history` 文本展示按需简洁附带附件名。
2. **`src/knowtree/mcp_server.py`**：
   - `knowtree_update` 的 `events.items.properties` 新增可选 `sources` schema（`array` of `{ref (required), label, kind}`，`additionalProperties: False`）；
   - `call_tool` 中透传 `sources`（非法输入由校验层抛出并自动映射为 `ERR_INVALID_ARGUMENT`）；
   - 更新 `knowtree_update` 的 `description`，说明仅传入真实存在的本地文件路径或与本知识点直接相关的 `http(s)://` URL。

### 模块 5：可视化看板（`src/knowtree/viz.py`）
1. **`build_dashboard_data` / `export_dashboard`**：
   - `build_dashboard_data(store, ..., output_dir: Path | None = None)` 为每条 `leaf.learned_entries` 的每个 `source` 调用 `archive.resolve_for_dashboard(source, output_dir=output_dir)` 注入 `href` 与 `exists`；
   - `export_dashboard` 将 `Path(output_path).expanduser().resolve().parent` 传给 `build_dashboard_data`，使仓库根目录 `dashboard.html` 自动产出相对路径 `data/chat_file_source/YYYY-MM/...`。
2. **CSS 与抽屉渲染（严禁蓝色胶囊，字体与渲染保持一致）**：
   - 新增简洁样式：
     ```css
     .source-link { color: inherit; text-decoration: underline; text-underline-offset: 2px; }
     .source-link:hover { color: var(--accent); }
     .source-missing { color: var(--text-subtle); }
     ```
   - 在 `openLeafDrawer` 的 **「新学内容与背景」** 区块中：
     - 先渲染 `新学内容：...`（`.learning-line`）；
     - 下方渲染 `背景：...`（`.learning-line`），并将本次对话涉及的附件超链接直接追加在背景描述的**最后**（例如：`背景：CLM 论文第 1 节导读（附件：<a>2609.3725v1.pdf</a> · <a>arXiv 2609.3725</a>）`）；
     - 若某条记录仅有 `sources` 而无 `context` 文本，则渲染 `背景：<a>...</a>`；
     - 前端渲染链接前再次校验 `href` 不含 `javascript:` 等非法协议（仅放行 `https://`、`http://`、`file://` 或无冒号相对路径），统一附 `target="_blank" rel="noopener noreferrer"`；若 `exists === false`，渲染为 `.source-missing` 纯文本并标注 `（本地文件已移除）`。
   - **知识树搜索框（`renderTree`）**：同步检索 `entry.sources` 的 `label` 与 `ref`，搜文件名/网址可直接命中高亮叶子；
   - **「节点专属变更轨迹」**：继续保持纯粹的分数演化记录，不重复渲染附件链接。

### 模块 6：清理脚本、Skill 与 Sticky Rule（`scripts/clean_local_data.py` / `skill/` / `integrations.py` / 文档）
1. **`scripts/clean_local_data.py`**：
   - `KNOWN_DATA_DIRS` 新增 `"chat_file_source"`；
   - `all` 模式扫描 `workspace_root / "data" / "chat_file_source"` 与 `store.source_dir`；
   - `interactions` 模式（重置交互痕迹、保留初始化知识树）同步清理归档附件目录中的交互归档文件、`index.json` 与 `links.md`（支持 `--dry-run` 预览）。
2. **`skill/knowtree-learning/SKILL.md`**（注意总行数严格保持在 `80..120` 行测试预算内）与 **`src/knowtree/integrations.py`**（`COMPANION_PROTOCOL_INSTRUCTIONS`）：
   - 补充简明规则：当本轮对话涉及真实存在的本地附件路径或与当前知识点直接相关的 `http(s)://` URL（无论来自用户还是回答中的核心参考来源）时，将其通过可选 `sources: [{"ref": "...", "label": "..."}]` 传给 `knowtree_update`（由 KnowTree 自动归档去重与记录 `links.md`）；切勿虚构不存在的本地路径或附加无关链接。
3. **`README.md` & `docs/PROJECT_DEV_PLAN.md`**：同步补充 `sources` 字段、`data/chat_file_source/` 归档与 `links.md` 说明。

---

## 3. 验收测试矩阵（必须全部覆盖并通过）

1. **新增 `tests/test_sources.py`**：
   - 本地文件归档到 `YYYY-MM/<原文件名>`；
   - 跨月/跨不同源路径的**同内容文件（同 SHA-256）**复用已有 `rel_path`，零重复拷贝；
   - 同月**同名不同内容文件**自动追加 `__<sha8>` 后缀，不覆盖旧文件；
   - 已在 `source_dir` 内的文件不自拷贝，直接登记复用；
   - URL 校验与 `links.md` 幂等写入（同 URL + 同路径不重复行；不同路径合并展示）；
   - 安全边界测试：拒绝目录、拒绝不存在文件、拒绝 `javascript:` / `data:` / `file:` URL、拒绝 `../` 路径穿越；
   - 两阶段原子性测试：`update_batch` 第 2 个 event 失败时，第 1 个 event 的文件**不得**拷贝到磁盘，`index.json` 与 `links.md` **不得**被写入。
2. **扩展 `tests/test_scoring.py` / `tests/test_storage.py`**：
   - 同 `(content, context)` 再次更新带新附件时合并去重 `sources`；
   - `LeafNode` / `ChangelogEntry` / `KnowTreeConfig` round-trip 与仅含 `sources` 的 `LearningEntry`。
3. **扩展 `tests/test_cli.py` & `tests/test_mcp.py`**：
   - CLI `--source` 单条更新、`--batch-json` 批量更新与 `get` / `search` 命中文件名与 URL；
   - MCP `knowtree_update` schema 含 `sources`，正常归档文件与 URL，并拒绝非法输入（返回 `ERR_INVALID_ARGUMENT`）。
4. **扩展 `tests/test_viz.py`（含 `jsc` JavaScriptCore 实测）**：
   - 验证 `export_dashboard` 在同仓库生成相对路径 `href`（含中文文件名 URL 编码）与外部 `https://` 链接；
   - `jsc` 实测 `openLeafDrawer`：超链接精确出现在「新学内容与背景」的 `背景：` 末尾、带 `target="_blank" rel="noopener noreferrer"`、使用 `.source-link`（无 `context-tag`）、不存在的本地文件显示「本地文件已移除」；
   - `jsc` 实测 `renderTree` 搜索附件文件名与 URL 关键词可命中叶子；
   - `jsc` 实测「节点专属变更轨迹」不重复渲染附件链接；
   - XSS 测试：带 `<script>` 的 `label` 或非法 `javascript:` URL 均被安全拦截/转义。
5. **扩展 `tests/test_scripts.py` & `tests/test_skill.py`**：
   - `clean_local_data.py` 的 `all` 与 `interactions` 模式正确预览并清理 `chat_file_source`；
   - `SKILL.md` 仍在 `80..120` 行预算内且全部契约测试通过。
6. **全量验证命令**：
   - `uv run --offline pytest -q` 100% 通过；
   - `uv run --offline pytest -v tests/test_viz.py -k jsc` 实测通过（非 skipped）；
   - 重新刷新本机三端 Sticky Rule（`uv run --offline python scripts/init_skills.py --skip-skills --skip-mcp --skip-data --install-sticky-rule --rule-target all`）并重新导出 `dashboard.html`（同时确保 `~/.knowtree/config.json` 中已写入 `source_dir` 或在计划验收里提示刷新）。
