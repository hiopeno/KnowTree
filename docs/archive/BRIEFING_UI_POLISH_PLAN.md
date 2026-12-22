# 前沿简报与「管理订阅源」前端美化计划（给 Codex 执行）

## 0. 设计方向、改动范围与硬红线

**设计方向**：冷静克制的**编辑部级研究工作台（Editorial Research Workspace）**。严格沿用 KnowTree 现有设计语言（`#f5f6f8` 浅灰画布、`#ffffff` 白卡、`#2563eb` 强调蓝、低饱和渠道与等级色），**禁止**花哨渐变、大面积饱和色块或霓虹风；通过**信息层级重组、两列表单网格、微控件质感（Switch 开关、Segmented Control、按钮主次、胶囊标签）和语义化状态反馈**提升完成度。

**改动范围**：
- 仅修改：`src/knowtree/dashboard/assets/dashboard.html`、`src/knowtree/dashboard/assets/dashboard.css`、`src/knowtree/dashboard/assets/dashboard.js`、`tests/test_viz.py`。
- 零后端改动、零新增依赖、零外部 CDN/字体（小图标仅用轻量内联 SVG，`stroke="currentColor"`）。
- 禁止修改 `pyproject.toml`、`我的信息.md`、`docs/KNOWTREE_*_SKILL_ZH.md`、`RSSHub/`、`data/`；**不要执行 `git commit`**。

### 必须严格保留的 `tests/test_viz.py` 契约清单（改前先核对）

1. **HTML 契约**：
   - 保留精确片段：`id="briefing-server-actions" class="briefing-server-actions" hidden`
   - 保留精确片段：`<div class="briefing-date-bar" id="briefing-date-chips"`
   - 唯一 ID（各出现 1 次）：`briefing-channel-chips`、`briefing-search`、`briefing-view-toggle`、`briefing-perspective-chips`
2. **CSS 契约**：
   - `.briefing-date-bar` 规则内必须包含：`display: flex`、`flex-wrap: nowrap`、`overflow-x: auto`、`scrollbar-width: thin`
   - `.briefing-date-bar .btn` 规则内必须包含：`flex-shrink: 0`、`white-space: nowrap`
   - `.briefing-takeaway.perspective-design` 规则内必须包含 `#59a3c5` 和 `#f4f9fc`
   - `.briefing-takeaway.perspective-boundary` 规则内必须包含 `#dca64a` 和 `#fffaf0`
   - 保留 `.briefing-perspectives[hidden] { display: none; }`
   - `@media (max-width: 768px)` 块内必须保留 `.briefing-card-head { flex-direction: column;`、`.briefing-toolbar .search-wrap { flex-basis: 100%;`、`.briefing-view-toggle { max-width: 100%;`
   - 禁止出现 `.briefing-status-list`、`.briefing-footer .briefing-meta`、`.perspective-draft`、`.perspective-scar`、`.perspective-unmask`
3. **JS / 交互 / 安全契约**：
   - `#feed-manager-open` 的 `textContent` 必须保持 `"管理订阅源 (" + count + ")"`（不要在里面塞 `innerHTML` 改掉文本，或如要加图标请单独放在外侧或确保 `textContent` 严格匹配，**最稳妥是只在 CSS/HTML 外层或保持原按钮纯文本**）。
   - 渠道筛选按钮文本保持 `GitHub (3)` / `全部 (5)`，视角筛选按钮文本保持 `设计取舍 (2)` / `踩坑与边界 (2)`。
   - `.briefing-takeaway` 内部保持纯文本高亮结构（确保 `perspective-design">【设计取舍】<mark class="highlight-mark">协议权衡</mark>` 精确匹配，不要给 `【设计取舍】` 额外包 `<span>`）。
   - `#briefing-overview` 在 `overview === ""` 时 `innerHTML` 仍以 `AI 精炼</div></div>` 结尾。
   - `renderBriefingHealth` 在全部正常时含 `信源状态：10/10 正常（新增 10 / 抓取 20）` 且不含 `briefing-failures`，异常时含 `class="briefing-failures"`，空数组返回 `""`。
   - 空简报提示保留 `knowtree briefing fetch --save`。
   - 切换「精确添加 / AI 模糊发现」模式时**只切换 `.hidden`**，绝不重建 `#feed-exact-form`。
   - 所有动态字段必须经 `esc(...)` 转义防止 XSS；新增 DOM 操作必须兼容 `tests/test_viz.py` 的精简 `jsc` DOM mock（使用 `if (el) ...`、避免无保护的 `.querySelector`/`.closest` 假设）。

---

## 1. 重头戏：「管理订阅源」抽屉（`#feed-manager-drawer`）全面美化

### 1.1 抽屉头部与全局摘要
- 加宽抽屉：`width: min(740px, 96vw)`，让 2 列表单与订阅列表更舒展。
- 统一头部排版：`#feed-manager-kicker` 设为 `11px` 柔和色眉标；`#feed-manager-title` 为 `20px` 粗体（与 `#drawer-title` 一致）。
- 在标题旁或下方新增统计胶囊 `<span id="feed-manager-summary" class="feed-manager-summary"></span>`，由 `renderFeedManager()` 填充 `已启用 ${enabledTotal} / 共 ${total} 路订阅`。

### 1.2 通用按钮主次体系与禁用态
在 `dashboard.css` 新增可复用按钮变体：
- `.btn-primary`：`background: var(--accent); border-color: var(--accent); color: #fff;`；悬停 `background: #1d4ed8; border-color: #1d4ed8;`。
- `.btn-danger-ghost`：平时克制（透明底、柔和灰字、浅灰边），悬停转危险色（`background: #fef2f2; color: #dc2626; border-color: #fecaca;`）。
- `.btn-sm`：`height: 28px; padding: 0 10px; font-size: 11.5px;`。
- `button:disabled`：`opacity: 0.48; cursor: not-allowed;`（覆盖 `.btn-primary:disabled` 避免悬停变色）。

### 1.3 5 大渠道切换栏（带低饱和渠道色点）
- 为 `#feed-manager-channel-tabs` 中的每个渠道按钮前缀一个 `6px` 圆点 `<span class="channel-dot ch-${channel}"></span>`：
  - `github`: `#536582`、`arxiv`: `#a34c45`、`x`: `#334155`、`blog`: `#466858`、`telegram`: `#347096`。
- 选中态高亮：白底或深炭底配清晰边框，启用比例数字使用 `font-variant-numeric: tabular-nums`。

### 1.4 分段模式切换（Segmented Control）
- 将 `.feed-manager-mode` 改造成带底槽的两等分分段控件，明显区别于上方的渠道胶囊：
  - 容器：`display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; padding: 4px; margin: 14px 0; background: var(--surface-alt); border: 1px solid var(--border); border-radius: 10px;`
  - 按钮：透明无边、居中、`height: 32px; border-radius: 7px; color: var(--text-subtle);`
  - 激活态 `.btn.active`：`background: var(--surface); color: var(--text); border-color: var(--border); box-shadow: var(--shadow-sm);`（覆盖原 `.btn.active` 黑底）。

### 1.5 精确添加表单两列网格 + 语义化测通卡片
- `.feed-form` 升级为 2 列网格：`display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 12px; padding: 16px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-alt);`。
- 新增 `.field-full { grid-column: 1 / -1; }`：
  - `github`：`repo`（整行）、`kind` + `state`（双列）、`labels` + `limit`（双列）
  - `arxiv`：`name` + `limit`（双列）、`keywords`（整行）、`must_match` + `categories`（双列）
  - `x`：`target`（整行）、`limit`（左列，或整行简洁排版）
  - `blog`：`url_or_route`（整行）、`name` + `limit`（双列）
  - `telegram`：`target`（整行）、`name` + `limit`（双列）
  - 底部 `.feed-actions` 与 `#feed-preview-result` 加 `field-full`。
- 表单控件：`input`、`select` 统一 `height: 34px; border-radius: 8px; transition: border-color .15s, box-shadow .15s;`，`:focus` 加 `border-color: var(--accent-border); box-shadow: 0 0 0 3px rgba(37,99,235,0.08); outline: none;`。
- 按钮主次：「测通预览」为次级按钮，「确认添加」为 `.btn-primary`（禁用态清晰区分）。
- `#feed-manager-token-hint` 提示条：改用 `.token-callout`（`#fffaf0` 底、`#efe1c2` 边、左侧 `3px solid #dca64a` 竖线、`#9a631c` 文字、内联警告小图标）。
- `#feed-preview-result` 测通结果升级为语义卡片 `.probe-card`：
  - 可用：`.probe-card.is-ok`（`#f4fbf7` 底、`#cce7d8` 边、顶部绿色「可用」状态徽章 + 条数 + 如已订阅补琥珀「已订阅」徽章）；
  - 不可用：`.probe-card.is-fail`（`#fef6f6` 底、`#f5d0ce` 边、红色「不可用」状态徽章 + 错误原因）；
  - 解析 URL 使用等宽小号链接 `font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px;`；
  - 样本标题改为紧凑 `<ul class="probe-samples">`（最多 3 行柔和圆点列表）。

### 1.6 AI 模糊发现面板重做
- 外层 `#feed-manager-discover` 的 `.feed-form`：主题输入框加 `field-full`，5 个渠道勾选项包裹在 `.channel-check-group.field-full` 中，每项升级为可点击胶囊 `.channel-check-pill`（默认浅灰底，选中态借助 `:has(input:checked)` 变为 `--accent-soft` 底 + `--accent-border` 边 + `--accent` 字，同时隐藏或弱化原生勾框视觉噪音，但保留真实 `<input type="checkbox" data-discovery-channel ...>`）。
- 「Codex 联网发现并实测」升级为 `.btn-primary` 并加 `field-full`。
- 候选结果 `.feed-manager-candidate` 升级为白底圆角卡片（`border: 1px solid var(--border); border-radius: var(--radius); padding: 12px; margin-bottom: 10px; background: var(--surface); box-shadow: var(--shadow-sm);`）：
  - 顶部行：勾选框 + 渠道徽章 `.briefing-channel-badge` + 实测状态胶囊（可用 / 不可用 / 需 Token / 已订阅）；
  - 中部编辑区：2 列网格（`显示名称` + `条数` 并排，`订阅 URL` 跨两列）；
  - 底部脚注块：浅灰背景展示推荐理由与样本标题列表。
- 「加入选中源」升级为 `.btn-primary` 并放在底部对齐的操作栏 `.feed-discovery-footer` 中。
- 注意保留原有 `data-discovery-index`、`data-discovery-name`、`data-discovery-url`、`data-discovery-limit` 全部属性及 `tests/test_viz.py` 对 `Edited candidate` / `limit === 7` / XSS 转义的断言。

### 1.7 当前渠道订阅列表全面升级
- 在 `dashboard.html` 的 `<div class="drawer-section">` 头部改为两端对齐行 `.feed-list-head`：左侧 `<h3>当前渠道订阅</h3>`，右侧增加快速过滤输入框 `<input type="search" id="feed-manager-search" class="feed-search-input" placeholder="筛选名称或 URL…" aria-label="筛选当前渠道订阅">`。
  - 在 `dashboard.js` 的 `feedManagerState` 增加 `query: ""`；输入时实时按 `feed.name` 与 `feed.url` 过滤当前渠道列表（零后端请求）；切换渠道时清空 `query` 与输入框值。
- 每条 `.feed-row` 升级为精致白底卡片（`padding: 11px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; transition: border-color .15s, background .15s, opacity .15s;`）：
  - 悬停：`border-color: var(--border-strong);`；
  - 停用态 `.feed-row.is-disabled`：`opacity: 0.64; border-style: dashed; background: var(--surface-alt);`；
  - **纯 CSS 自定义 Switch 开关**：直接对原生 `<input type="checkbox" class="feed-switch" data-feed-enabled="...">` 使用 `appearance: none` 实现 `32×18px` 圆角滑块（关闭态 `#cbd5e1`，开启态 `var(--accent)`，`::after` 白色 `14px` 圆点平滑右移），**100% 保留原生 checkbox 事件与键盘无障碍**；
  - 主信息区：加粗源名称 + 轻量 `limit X` 胶囊标签；下方等宽单行截断 URL（`white-space: nowrap; overflow: hidden; text-overflow: ellipsis;` + `title="${esc(feed.url)}"` 悬浮可看完整链接）；
  - 操作区：「测通」用 `.btn .btn-sm`，「删除」用 `.btn .btn-sm .btn-danger-ghost`；
  - 测通槽 `[data-feed-probe]`：`display: block; margin-top: 6px; padding: 5px 8px; border-radius: 6px; font-size: 11px;` 且 **`:empty { display: none; }`**（未测通时零占位）；测通中 `.is-loading`（浅灰）、成功 `.is-ok`（浅绿 `#f4fbf7` / `#287b64`）、失败 `.is-fail`（浅红 `#fef6f6` / `#b54746`）。

---

## 2. 「前沿简报」主页面（`#panel-briefing`）编辑感美化

### 2.1 刊头与主操作分层
- 在 `dashboard.html` 将 `<h2>前沿简报</h2>` 与 `#briefing-server-actions` 放进 `.briefing-head` 两端对齐行（`display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px;`），把操作按钮从拥挤的筛选工具栏解放出来。
- 「管理订阅源」保持纯文本 `"管理订阅源 (" + count + ")"`（满足 `test_viz.py` 断言），样式为清晰次级按钮；「立即拉取并精炼」升级为 `.btn .btn-primary` 主按钮。
- **注意保留** `#briefing-server-actions` 的精确 HTML 片段：`id="briefing-server-actions" class="briefing-server-actions" hidden`。

### 2.2 筛选工具栏与日期条
- `.briefing-toolbar` 升级为带柔和浅灰卡片底的工具带：`padding: 10px 12px; background: var(--surface-alt); border: 1px solid var(--border); border-radius: var(--radius); margin-bottom: 12px;`。
- `.briefing-date-bar` 严格保留横向滚动契约，微调内边距与滚动条视觉柔和度。

### 2.3 今日概览与信源状态条
- `.briefing-overview` 升级为编辑导语卡：`padding: 16px 18px; border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: 0 var(--radius) var(--radius) 0; background: var(--surface-alt); line-height: 1.75; white-space: pre-line;`（严守 `overview === ""` 时 `innerHTML` 仍以 `AI 精炼</div></div>` 结尾的契约）。
- `.briefing-health` 折叠条增加圆角过渡与更舒适的内部状态格间距（保留既有全部文案与 `.briefing-failures` 外露错误契约）。

### 2.4 板块分组头与简报阅读卡片
- `.briefing-section-head` 右侧添加延伸细线 `::after { content: ""; flex: 1; height: 1px; background: var(--border); margin-left: 6px; }`，增强杂志目录节奏感。
- `.briefing-card` 增加 `box-shadow: var(--shadow-sm); transition: border-color .18s, box-shadow .18s;`，悬停时 `box-shadow: var(--shadow); border-color: var(--accent-border);`。
- `.briefing-summary` 适当加宽行高至 `1.75`；`.briefing-takeaway` 优化圆角、细边与内边距（严守 `#59a3c5`/`#f4f9fc`、`#dca64a`/`#fffaf0` 与纯文本高亮结构契约）。
- 标签与关联模块渲染为紧凑微型胶囊 `.briefing-tag-pill` / `.briefing-module-pill`（保留 `highlightText(..., query)` 高亮兼容）。
- 「复制导读提示词」复制成功时临时添加 `.is-copied`（浅绿底 `#eef8f3`、绿字 `#287b64`、绿边 `#cde7d9`），1.8 秒后恢复。

### 2.5 响应式与无障碍
- 在 `@media (max-width: 768px)` 中**完整保留**现有 3 条契约断言，并补充：
  - `.feed-form { grid-template-columns: 1fr; }`
  - `.feed-discovery-grid { grid-template-columns: 1fr; }`
  - `.feed-list-head { flex-direction: column; align-items: stretch; }`
  - `.feed-search-input { width: 100%; }`
- 遵守 `@media (prefers-reduced-motion: reduce)`，开关滑块与卡片过渡不干扰减动效偏好。

---

## 3. 测试扩展与验收清单

1. **`tests/test_viz.py`** 补充检查：
   - CSS 契约检查：验证包含 `.btn-primary`、`.btn-danger-ghost`、`.feed-switch`、`.probe-card`、`.briefing-head`、`button:disabled` 与 `.feed-form` 两列网格规则；
   - `jsc` 交互测试：
     - 验证 `#feed-manager-summary` 汇总文本更新；
     - 验证停用源渲染 `.is-disabled` 类；
     - 验证 `#feed-manager-search` 可按名称/URL 实时过滤当前渠道列表且切渠道时清空；
     - 验证测通槽在成功后含 `is-ok`、失败后含 `is-fail` 且 XSS 字符串被转义；
     - 验证既有全部契约断言 100% 绿灯。
2. **验收命令**（完成后贴出输出）：
   ```bash
   uv run --offline pytest -q
   uv run --offline pytest -v tests/test_viz.py -k jsc
   git status -s
   ```
   预期：全量 pytest 0 failed、`jsc` 4 passed、仅修改计划范围内的 4 个文件且未执行 `git commit`。
3. 遵守 `AGENTS.md` 第 4 条：若顺手清理了被替换的旧样式规则，在最终汇报中附一行「本次已删除的旧路径/死代码」。
