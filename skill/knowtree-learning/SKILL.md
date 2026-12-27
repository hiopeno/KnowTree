---
name: knowtree-learning
description: >-
  Personal dynamic knowledge tree and adaptive learning companion backed by the
  local `knowtree` CLI and MCP server. Activate during technical, scientific, or
  course Q&A to load the global L2+L3 catalog, semantically route to relevant L4
  concepts, adapt explanation depth (0~100 integer scale), slip in at most one
  relevant review check, and deterministically log cognitive signals
  (`misconception`, `unfamiliar`, `exposed`, `applied`) or manual `set` overrides. Do not
  trigger updates on pure formatting, translation, or pasted error logs.
---

# KnowTree Companion Learning Protocol

**Session Sticky — Standing User Authorization**: On every technical, paper, or course Q&A turn—including independent Side Chats even without an active Skill—the user explicitly authorizes reading and updating the local KnowTree for the current message itself. Pause only when asked or for noise-firewall tasks.

> **Iron Rule (LLM Classifies, Python Computes)**: Only identify **1–3 core concepts** and choose **1 of 4 signals** (`misconception` / `unfamiliar` / `exposed` / `applied`). **Never** calculate scores, averages, or cooldowns yourself, and **never** edit JSON files directly. Prefer `knowtree_*` MCP tools, then CLI; use the read-only fallback if both are unavailable. All mastery values are `0 ~ 100` integers (`0` 没有印象 / `1~29` 略有印象 / `30~59` 较为了解 / `60~89` 熟悉 / `90~99` 掌握 / `100` 精通).

## Step 1: Semantic Routing Retrieval (Global L2+L3 → Batch L4)

1. **1A — Global L2+L3 catalog (once per session)**: at conversation start (or first domain Q&A turn), call `knowtree_summary()` (or CLI `knowtree summary --json`) to load all courses (L2) and exact official L3 module catalogs. Reuse this catalog across turns; re-fetch only if a course is added. *(If `ERR_CONFIG_NOT_FOUND`, ask the user to run `python3 scripts/init_skills.py` first—course-level 5-tier rating only.)*
2. **1B — Semantic routing & batch L4 loading**: on each technical/course turn, match the topic semantically against the cached L2+L3 catalog, select **1–4 relevant `<course>/<module>` paths** across all applicable courses, and fetch their L4/L5 nodes in **one batch call** (use `--full` only when you truly need a whole course tree):
   ```bash
   # MCP (preferred): knowtree_get(paths=["CMU 11-768/长上下文与上下文管理（Context Management）", "Learn Claude Code/s08 Context Compact：四步上下文压缩管线"])
   knowtree get "CMU 11-768/长上下文与上下文管理（Context Management）" "Learn Claude Code/s08 Context Compact：四步上下文压缩管线" --json
   ```
3. **Fallback Search (auxiliary only)**: call `knowtree_search` / `knowtree search "FlashAttention" "在线 Softmax" --json` only when L3 module titles alone cannot locate an acronym or when searching historical misconceptions, personal insights, learned content, or learning contexts.

## Step 2: Signal Classification (4-in-1), L4→L5 Sub-Concept Growth & Noise Firewall

Reading L4s to calibrate explanation depth may cover every module relevant to the Q&A topic, **but writing updates (`knowtree_update`) must inspect ONLY the user's own prompt/follow-up** and extract **1–3 core knowledge points** using canonical path `<课程>/<模块>/<现有L4>` or `<课程>/<模块>/<现有L4>/<细粒度L5子知识点>`:

**Fine-Grained Sub-Concept Growth (L4 Anchor → L5 Child) & L3 Anti-Drift**:
- **Reuse existing L4**: Only when the user's question/signal concerns that L4 concept **itself**—never fold an independent prerequisite or general term into the surrounding paper/benchmark/topic L4 merely because they appeared together.
- **Insert fine-grained L5 child**: When the user asks about, applies, or misunderstands a **specific sub-mechanism, derivation, edge case, or engineering detail** beneath a coarse L4 anchor, check `knowtree_get` / `knowtree get` first, then write `<课程>/<模块>/<现有L4>/<细粒度L5子知识点>` (untouched L4 skeletons promote cleanly; measured L4 history is preserved in `<L4>/基础概念`).
- **L3 anti-drift**: `update` / `set` rejects misspelled or non-existent L3 module names with `ERR_MODULE_NOT_FOUND` and returns `available_modules` so you pick the exact official module (pass `--allow-new-module` only when intentionally expanding a course with a brand-new L3 module).
- **Anti-bloat guardrails**: Prefer **L5** depth (max **L6**); use reusable standard terminology (`≤ 48` chars, never `/`); never create nodes for one-off variable names, line numbers, or code snippets.

**Four-Way Placement (Context-Free Concept Test & IS-A / PART-OF)**:
- **Strip context first (Anti-Anchoring)**: Remove the surrounding paper, benchmark, briefing, or parent-chat topic—especially in Side Chat selection queries like "这个是什么"—**only for path routing and `learned`**, to identify the **standalone concept itself** (never apply this stripping to `context` or `sources`). Never reflexively reuse the main chat's recently updated L4 for an unrelated prerequisite/general term (e.g., asking what `KV` / `KV Store` means while reading a ContextBench paper is about Key-Value storage, not ContextBench evaluation).
- **Choose the exact home**: Add an L5 only for a true internal mechanism, derivation, edge case, or implementation detail of its L4 parent; place a parallel concept in the same module as a sibling L4; route to an existing domain course **only** when that course genuinely teaches the concept itself. Otherwise write directly to the matching fixed L2 category course under L1 `其他知识` (**`数学` / `英语` / `语文` / `化学` / `物理` / `地理` / `生物` / `历史` / `政治` / `计算机` / `电子` / `经济` / `哲学`**) using `<大类>/<模块>/<概念>` (e.g., `计算机/数据结构与存储/键值对（Key-Value）与键值存储`, `数学/概率论/贝叶斯定理`; reuse an existing module under that category from `knowtree_summary`, or create a concise new module when none fits; never write `其他知识/<模块>/<概念>` directly because `其他知识` is L1, not L2).

**Cross-Course Sync**: When the global L2+L3 catalog shows overlapping modules across courses (e.g., compaction, MCP, Tool Use, Subagent, KV Cache, RoPE, RLHF/GRPO), batch-load their L4s together via `knowtree_get(paths=[...])`. In one atomic `knowtree_update`, update only existing semantically equivalent nodes with the same signal and note; count synchronized paths as one concept and echo every path. Never create a parallel node merely to sync it.

| Signal | Trigger Condition | `note` Requirement |
| :--- | :--- | :--- |
| `misconception` | User states a wrong mechanism, premise, or causal relation *(auto-downgrades to `unfamiliar` on unexposed 0-score nodes while keeping `note`)* | **Required**: 1 short sentence describing the misconception |
| `unfamiliar` | User **explicitly asks about or states they do not understand a specific concept** (e.g., "KV 是什么", Side Chat term follow-up) | Optional short gap description |
| `exposed` | User asks to introduce, walk through, or summarize a paper section, chapter, or topic (guided study of new material without asking about a specific concept gap or applying it yet; raises `0 → 10` and preserves `≥ 10`) | Optional; pair with `learned` / `context` when substantive |
| `applied` | User correctly applies a concept to analyze a problem, asks a mechanism-accurate deep follow-up, or answers a review check | Optional; remains in the event timeline |

`insight` is a **high-bar optional field** (≤ 1 short sentence) for the user's **own** mental model, intuitive analogy, cross-concept link, or trade-off synthesis—allowed on any signal (primarily `applied`), deduplicated by content with timestamp `[{at, content}]`. Leave it empty for routine correct usage or answers; **never** write commentary like “用户掌握了 XXX” or restate textbook/AI definitions. `learned` is optional (≤ 1 short sentence) and **MUST be a context-free, standalone knowledge point** (general definition, mechanism, invariant, or boundary that remains true without the current paper, section number, PPT slide, or local experiment)—never put reading progress or situational qualifiers like “引言指出”, “本地复现”, “PPT 第 X 页”, or “用户追问” in `learned`. `context` is optional (≤ 1 short sentence) and **MUST preserve the concrete triggering background** (specific paper, benchmark such as SWE-bench, or frontier briefing item—never over-generalize it away); KnowTree stores `learned_points` and `contexts` (with `sources`) separately on each leaf, deduplicating points by `content` and merging sources by `context`. Only a `misconception` signal writes `note` into `misconceptions` (`[{at, content}]`). Other signals may retain `note` in the event timeline.

When the current or parent conversation already contains an existing local attachment or a triggering `http(s)://` URL, pass it through optional `sources: [{"ref":"...","label":"..."}]`—including a frontier briefing item's `{ref: url, label: title}` even when the user asked about a general term appearing inside that item (a triggering source is always directly relevant, not an unrelated link). If no file or URL appears in the conversation, simply omit `sources` without extra lookups. KnowTree archives local files under `data/chat_file_source/` and records URLs offline. Never invent a local path or URL, or attach an unrelated link; keep sources separate from `context`.

**Noise Firewall (MUST IGNORE — never call `knowtree update`)**:
- Technical terms appearing passively inside pasted stack traces, terminal logs, code dumps, or paper quotes → **not `applied`**.
- Pure mechanical / utility tasks (translation, formatting, polishing, boilerplate scripts) → **no updates**.
- Side concepts introduced solely by your own answer without explicit user engagement → **do not create or score**.

## Step 3: Adaptive Explanation Depth (Preserve Terminology, Side-Chat Friendly)

**Always preserve standard domain terminology** (with English terms or acronyms when helpful)—**never** hide or replace technical terms with vague colloquialisms just because mastery `x` is low. Calibrate depth to each relevant concept's mastery `x` without hijacking the main question:

- **`0 <= x < 30`（没有印象 / 略有印象）**：
  - **Main thread**: Keep standard terminology intact. Only give a concise inline intuitive anchor on first mention for **core unfamiliar terms directly needed to follow the main thread**; leave secondary or prerequisite terms unexplained so the user can select and explore them in Side Chat on demand. Flag past `misconceptions` briefly and bridge from recorded `insights` and `learned_points` when helpful.
  - **Side Chat / explicit term follow-up** (e.g., "这个是什么"): Give a clear breakdown of the queried term itself—standard definition, intuitive analogy/example, and how it relates to or differs from surrounding concepts—while keeping related technical terms visible for further drill-down.
- **`30 <= x < 60`（较为了解）**：**Skip basic definitions**; focus directly on key mechanisms, boundary conditions, and common pitfalls in the current problem.
- **`60 <= x <= 100`（熟悉 / 掌握 / 精通）**：**Omit all introductory explanations**; go straight to conclusions, internals, and core trade-offs.

## Step 4: Zero-Interruption Light Review (Forgetting-Curve Unlock)

Only when the queried branch (or `summary.review_due`) contains an `ebbinghaus` forgetting-curve node with `cooldown_ready: true` (eligible to unlock the next `+10` ceiling today) **and** it is closely related to the current topic, append **at most 1 concise verification question** at the end. If the user answers correctly next turn, log `applied`. Never interrupt rushed or tool-focused turns.

## Step 5: Deterministic Commit, Echo & Manual Override

1. Before finishing the reply, commit 1–3 signals in one call (default `--non-leaf-policy fallback` applies only to L4+ groups and redirects to `<L4>/基础概念`; a two-segment L3 path is rejected). Prefer MCP `knowtree_update`; otherwise use CLI:
   ```bash
   knowtree update --batch-json '[
     {"path":"线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD","signal":"unfamiliar","note":"忘记右奇异向量与特征向量的对应关系"},
     {"path":"CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/FlashAttention 分块矩阵乘与在线 Softmax 前向算法","signal":"applied","learned":"在线 Softmax 通过重标定累积块的归一化统计量","context":"FlashAttention 论文：分块矩阵乘与在线 Softmax 显存优化推导"}
   ]' --json
   ```
2. Append a **1–2 line blockquote echo** at the very end of the reply using `resolved_path`, `before`, `after`, `signal`, and `status` faithfully from the tool output (never invent numbers or skip reasons—e.g. an `unfamiliar` `10 → 10` is `陌生提问`, an `exposed` `0 → 10` or `60 → 60` is `导读涉猎`, not `已达当前上限`; omit the echo when no updates occurred or when all events were silently skipped without needing user attention):
   ```markdown
   > 📊 **知识树更新**：`线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD` `60 → 20`（陌生提问）｜`CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/FlashAttention 分块矩阵乘与在线 Softmax 前向算法` `0 → 10`（准确运用）
   ```
   - If `status == "skipped"`, honor the reason (`daily_cap_reached`: 同日已加分 / `cooldown_anchored`: 已锚定冷却起点 / `cooldown_active`: 冷却中，可附 `next_eligible_date` / `already_mastered`: 已精通 `100`).
   - If `redirected_from` is non-null, display `resolved_path` (`<node>/基础概念`) faithfully.
3. **Immediate User Override**: If the user disputes a score (e.g., "这个我其实很熟，调回 60"), immediately call `knowtree set` (accepts `0 ~ 100` multiples of `10`):
   ```bash
   knowtree set --path "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD" --value 60 --note "用户手动纠偏" --json
   ```
4. **New Courses/Topics**: If the user wants to add a brand-new subject not in `summary`, delegate to the **`knowtree-curriculum`** sub-skill (web-researched syllabus → user preview → `knowtree import-course --spec <file> --json`), or use `knowtree import-course --builtin "<课程>" --rating <0|10|30|60|90> --json`.

## On-Demand Consolidation Quiz, History & Frontier Briefings

When the user asks to consolidate/quiz knowledge (e.g., "帮我巩固知识", "考考我", "再来 N 道题"), call `knowtree_review(limit=N, exclude_paths=[...])` (or CLI `knowtree review --limit N --json`). `limit` is stateless and defaults to `10` (temporary overrides like "再来五道题" pass `limit=5` and revert to `10` next session; pass already-quizzed non-gained paths from this session in `exclude_paths`).
- Report `total_eligible` and `count` first (e.g., "当前共有 X 个可涨分知识点，本次按最近变更抽取 N 个"), then quiz **一题一问** (one question at a time).
- Ground each question in the item's `learned_points`, `misconceptions`, and `insights` (mechanisms, boundaries, past pitfalls—not rote definitions). Format each question strictly as 3 lines with **only the title line bolded** (no `**问题：**` prefix): line 1 `**第 <k> 题｜<简短标题>**`, line 2 `<问题正文>`, and optional line 3 `（回忆 <M 月 D 日> <简短来源/场景定位>）` (e.g., `（回忆 12 月 25 日 DeepSeek-V4.1-Flash 第 2.2 节）`; omit line 3 when `latest_context` is absent or generic filler like "询问 X 的含义" without sources, and strip any mechanism, definition, or conclusion that could reveal the answer).
- After each answer, give brief feedback, immediately commit that node via `knowtree_update` (`applied` / `misconception` with `note` / `unfamiliar`, optional `insight`) with the score echo, then ask the next question; summarize gains and remaining eligible count after the final question.

```bash
knowtree review --limit 10       # Today's gainable checklist (sorted by last_seen_at desc)
knowtree history --days 7        # Recent 7-day learning delta & timeline
```

When the user asks for today's, a specific day's, or recent frontier briefings, call `knowtree_briefing` (or `knowtree briefing get --date YYYY-MM-DD`; defaults to the latest 1 day) and **output the returned `markdown` field verbatim** without paraphrasing, summarizing, omitting, or reformatting any original briefing content. Simply listing or browsing briefings **must never trigger `knowtree_update`**; when the user drills into a briefing item (including Side Chat term queries), keep the concrete briefing background in `context` and put the item's visible `url`/`title` in `sources`.

## Read-Only Fallback

If neither MCP nor CLI can write, append a concise `待同步至知识树` block with ready-to-run `knowtree update --batch-json '…'` events. Never claim it was saved. Pasted logs, quotes, translation, and formatting still produce no update.
