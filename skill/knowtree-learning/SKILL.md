---
name: knowtree-learning
description: >-
  Personal dynamic knowledge graph and adaptive learning companion backed by the
  local `knowtree` CLI and MCP server. Activate during technical, scientific, or
  course Q&A to load the global L2+L3 catalog, semantically route to relevant L4
  concepts, adapt explanation depth (0~100 integer scale), slip in at most one
  relevant review check, and deterministically log cognitive signals
  (`misconception`, `unfamiliar`, `applied`) or manual `set` overrides. Do not
  trigger updates on pure formatting, translation, or pasted error logs.
---

# KnowTree Companion Learning Protocol

**Session Sticky**: Once activated—or when technical, research, or course Q&A begins—continue this protocol on every relevant follow-up, including Side Chats, without asking the user to re-invoke it. Pause only when asked or for noise-firewall tasks.

> **Iron Rule (LLM Classifies, Python Computes)**: Only identify **1–3 core concepts** and choose **1 of 3 signals** (`misconception` / `unfamiliar` / `applied`). **Never** calculate scores, averages, or cooldowns yourself, and **never** edit JSON files directly. Prefer `knowtree_*` MCP tools, then CLI; use the read-only fallback if both are unavailable. All mastery values are `0 ~ 100` integers (`0` 没有印象 / `1~29` 略有印象 / `30~59` 较为了解 / `60~89` 熟悉 / `90~99` 掌握 / `100` 精通).

## Step 1: Semantic Routing Retrieval (Global L2+L3 → Batch L4)

1. **1A — Global L2+L3 catalog (once per session)**: at conversation start (or first domain Q&A turn), call `knowtree_summary(compact=true)` (or CLI `knowtree summary --json --compact`) to load all courses (L2) and exact official L3 module catalogs. Reuse this catalog across turns; re-fetch only if a course is added. *(If `ERR_CONFIG_NOT_FOUND`, ask the user to run `knowtree init` first—course-level 5-tier rating only.)*
2. **1B — Semantic routing & batch L4 loading**: on each technical/course turn, match the topic semantically against the cached L2+L3 catalog, select **1–4 relevant `<course>/<module>` paths** across all applicable courses, and fetch their L4/L5 nodes in **one batch call** (use `--full` only when you truly need a whole course tree):
   ```bash
   # MCP (preferred): knowtree_get(paths=["CMU 11-768/长上下文与上下文管理（Context Management）", "Learn Claude Code/s08 Context Compact：四步上下文压缩管线"], compact=true)
   knowtree get "CMU 11-768/长上下文与上下文管理（Context Management）" "Learn Claude Code/s08 Context Compact：四步上下文压缩管线" --compact --json
   ```
3. **Fallback Search (auxiliary only)**: call `knowtree_search` / `knowtree search "FlashAttention" "在线 Softmax" --json` only when L3 module titles alone cannot locate a specific acronym/paper term or when checking historical `notes`.

## Step 2: Signal Classification (3-in-1), L4→L5 Sub-Concept Growth & Noise Firewall

Reading L4s to calibrate explanation depth may cover every module relevant to the Q&A topic, **but writing updates (`knowtree_update`) must inspect ONLY the user's own prompt/follow-up** and extract **1–3 core knowledge points** using canonical path `<课程>/<模块>/<现有L4>` or `<课程>/<模块>/<现有L4>/<细粒度L5子知识点>`:

**Fine-Grained Sub-Concept Growth (L4 Anchor → L5 Child) & L3 Anti-Drift**:
- **Reuse existing L4**: When the dialogue concerns the L4 concept as a whole, update that L4 path directly.
- **Insert fine-grained L5 child**: When the user asks about, applies, or misunderstands a **specific sub-mechanism, derivation, edge case, or engineering detail** beneath a coarse L4 anchor, check `knowtree_get` / `knowtree get` first, then write `<课程>/<模块>/<现有L4>/<细粒度L5子知识点>` (untouched L4 skeletons promote cleanly; measured L4 history is preserved in `<L4>/基础概念`).
- **L3 anti-drift**: `update` / `set` rejects misspelled or non-existent L3 module names with `ERR_MODULE_NOT_FOUND` and returns `available_modules` so you pick the exact official module (pass `--allow-new-module` only when intentionally expanding a course with a brand-new L3 module).
- **Anti-bloat guardrails**: Prefer **L5** depth (max **L6**); use reusable standard terminology (`≤ 48` chars, never `/`); never create nodes for one-off variable names, line numbers, or code snippets.

**Four-Way Placement (IS-A / PART-OF)**: Add an L5 only for a true internal mechanism, derivation, edge case, or implementation detail of its L4 parent. A parallel concept in the same module becomes a sibling L4. If it belongs to another course, route to that course's L3 from the global catalog first. An independent general engineering term with no course home goes to `通用工程基础`, never into the topic that merely mentioned it:

```text
通用工程基础/编程语言与运行时/REPL
通用工程基础/系统、终端与网络基础/POSIX 信号
通用工程基础/软件工程与开发工具/幂等性
通用工程基础/跨领域通用概念/<概念>
```

**Cross-Course Sync**: When the global L2+L3 catalog shows overlapping modules across courses (e.g., compaction, MCP, Tool Use, Subagent, KV Cache, RoPE, RLHF/GRPO), batch-load their L4s together via `knowtree_get(paths=[...])`. In one atomic `knowtree_update`, update only existing semantically equivalent nodes with the same signal and note; count synchronized paths as one concept and echo every path. Never create a parallel node merely to sync it.

| Signal | Trigger Condition | `note` Requirement |
| :--- | :--- | :--- |
| `misconception` | User states a wrong mechanism, premise, or causal relation *(auto-downgrades to `unfamiliar` on unexposed 0-score nodes while keeping `note`)* | **Required**: 1 short sentence describing the misconception |
| `unfamiliar` | User asks directly or states they do not understand a concept | Optional short gap description |
| `applied` | User correctly applies a concept to analyze a problem or asks a mechanism-accurate deep follow-up | Optional short context |

**Noise Firewall (MUST IGNORE — never call `knowtree update`)**:
- Technical terms appearing passively inside pasted stack traces, terminal logs, code dumps, or paper quotes → **not `applied`**.
- Pure mechanical / utility tasks (translation, formatting, polishing, boilerplate scripts) → **no updates**.
- Side concepts introduced solely by your own answer without explicit user engagement → **do not create or score**.

## Step 3: Adaptive Explanation Depth

Calibrate explanation depth to each relevant concept's integer mastery `x` (without hijacking the user's main question):

- **`0 <= x < 30`（没有印象 / 略有印象）**：Give **1–2 sentences** of intuitive analogy + core definition for prerequisites (keep background primer **≤ 20%** of the reply). If `notes` contains a past misconception, gently flag the pitfall. End with an optional light hook (e.g., "需要我展开推一下 X 的细节吗？").
- **`30 <= x < 60`（较为了解）**：**Skip basic definitions**; focus directly on key mechanisms, boundary conditions, and common pitfalls in the current problem.
- **`60 <= x <= 100`（熟悉 / 掌握 / 精通）**：**Omit all introductory explanations**; speak directly in domain terminology about conclusions, internals, and core trade-offs.

## Step 4: Zero-Interruption Light Review (Forgetting-Curve Unlock)

Only when the queried branch (or `summary.review_due`) contains an `ebbinghaus` forgetting-curve node with `cooldown_ready: true` (eligible to unlock the next `+10` ceiling today) **and** it is closely related to the current topic, append **at most 1 concise verification question** at the end. If the user answers correctly next turn, log `applied`. Never interrupt rushed or tool-focused turns.

## Step 5: Deterministic Commit, Echo & Manual Override

1. Before finishing the reply, commit 1–3 signals in one call (default `--non-leaf-policy fallback` safely redirects non-leaf targets to `<node>/基础概念` without harming child nodes). Prefer MCP `knowtree_update`; otherwise use CLI:
   ```bash
   knowtree update --batch-json '[
     {"path":"线性代数/奇异值分解与矩阵分解/奇异值分解（SVD）","signal":"unfamiliar","note":"忘记右奇异向量与特征向量的对应关系"},
     {"path":"CS336/GPU 硬件、内存层次与 Triton 算子/FlashAttention 在线 Softmax 与 IO 感知分块","signal":"applied"}
   ]' --json
   ```
2. Append a **1–2 line blockquote echo** at the very end of the reply using `resolved_path`, `before`, and `after` from the tool output (never invent numbers; omit the echo when no updates occurred or when all events were silently skipped without needing user attention):
   ```markdown
   > 📊 **知识图谱更新**：`线性代数/奇异值分解与矩阵分解/奇异值分解（SVD）` `60 → 20`（陌生提问，记录误区）｜`CS336/GPU 硬件、内存层次与 Triton 算子/FlashAttention 在线 Softmax 与 IO 感知分块` `0 → 10`（准确运用）
   ```
   - If `status == "skipped"`, honor the reason (`daily_cap_reached`: 同日已加分 / `cooldown_anchored`: 已锚定冷却起点 / `cooldown_active`: 冷却中，可附 `next_eligible_date` / `already_mastered`: 已精通 `100`).
   - If `redirected_from` is non-null, display `resolved_path` (`<node>/基础概念`) faithfully.
3. **Immediate User Override**: If the user disputes a score (e.g., "这个我其实很熟，调回 60"), immediately call `knowtree set` (accepts `0 ~ 100` multiples of `10`):
   ```bash
   knowtree set --path "线性代数/奇异值分解与矩阵分解/奇异值分解（SVD）" --value 60 --note "用户手动纠偏" --json
   ```
4. **New Courses/Topics**: If the user wants to add a brand-new subject not in `summary`, delegate to the **`knowtree-curriculum`** sub-skill (web-researched syllabus → user preview → `knowtree import-course --spec <file> --json`), or run `knowtree add-course --name "<课程>" --rating <0|10|30|60|90> [--discipline "<学科>" --modules "<模块1,模块2>"] --json` (defaults to `ebbinghaus` forgetting-curve mode).

## On-Demand Review & History Commands

When the user explicitly asks what to review, what changed today, or requests a daily recap, run:

```bash
knowtree review --format md      # Markdown forgetting-curve unlock checklist
knowtree history --days 7        # Recent 7-day learning delta & timeline
```

## Read-Only Fallback

If neither MCP nor CLI can write, append a concise `待同步至知识树` block with ready-to-run `knowtree update --batch-json '…'` events. Never claim it was saved. Pasted logs, quotes, translation, and formatting still produce no update.
