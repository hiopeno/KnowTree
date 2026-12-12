---
name: knowtree-curriculum
description: >-
  Web-assisted course curriculum builder for KnowTree. Activate when the user
  wants to add, initialize, or expand a course/subject by name (e.g., "帮我添加
  CS336", "初始化 MIT 6.S081 课程目录", "把概率论加入知识树"). Searches authoritative
  syllabi, lecture notes, textbooks, or curated blogs, structures a drift-proof
  L3 module + L4 atomic concept tree, gets user confirmation and course-level
  5-tier self-assessment, and deterministically imports it via
  `knowtree import-course`.
---

# KnowTree Course Curriculum Builder (Anti-Drift Sub-Skill)

> **Core Principle (LLM Researches & Structures, Python Validates & Persists)**: Use web search to ground every course in authoritative sources, organize by **conceptual knowledge domains** (never by week/lecture numbers), ask **only one course-level 5-tier rating**, and persist strictly via `knowtree import-course --spec <file> --json` (never hand-edit `~/.knowtree/courses/*.json`).

## Step 1: Check Built-In & Existing Courses First

1. Run `knowtree summary --json --compact` to confirm the course is not already initialized (avoid duplicates; if refreshing an existing course, confirm `--force` with the user).
2. If the requested course matches a built-in template (currently `线性代数` or `CS336`), you can either use `knowtree add-course --name "<课程名>" --rating <0|10|30|60|90> --json` directly OR customize it via Step 2–4 below.

## Step 2: Authoritative Multi-Source Web Research

Search the web for the requested course's official structure following this **strict source priority**:
1. **Official course homepage / Syllabus / official GitHub repo** (e.g., `cs336.stanford.edu`, `ocw.mit.edu`, `pdos.csail.mit.edu`).
2. **Authoritative textbook Table of Contents** (e.g., Strang / Axler for Linear Algebra, OSTEP for OS).
3. **High-signal lecture slides, university notes, or well-structured engineering blogs**.

Collect **1–3 concrete source URLs** into `sources`. Never fabricate modules or topics unsupported by retrieved sources.

## Step 3: Anti-Drift Tree Structuring Rules (Mandatory Guardrails)

Transform the raw syllabus into a clean 2-level curriculum (**L3 Modules → L4 Atomic Leaf Concepts**) obeying every constraint below (enforced deterministically by `knowtree import-course`):

- **Conceptual, NEVER Chronological**: Reorganize lectures into stable thematic modules. **Forbidden module names**: `Week 1`, `Lecture 3`, `第 2 周`, `Assignment 1`, `Homework 2`, `Midterm`, `Final Exam`, `Guest Lecture`, `Course Logistics`.
- **Module Budget**: **5–10** L3 modules per course (hard validator ceiling: `12`).
- **Concept Granularity & Budget**: **4–8** atomic L4 concepts per module, **25–65** total concepts per course (hard validator ceiling: `12` per module, `100` total).
- **Concise Canonical Naming**: Use standard, self-contained technical terms (`≤ 48` chars, no `/` characters, no full-sentence descriptions). Prefer crisp bilingual/canonical labels when helpful (e.g., `字节级 BPE（Byte-Pair Encoding）`, `奇异值分解（SVD）`).
- **MECE Deduplication**: Each concept belongs to **exactly one** primary L3 module. Do not repeat the same concept under multiple modules (cross-module links belong in `related_ids` later).
- **Exclude Administrative Noise**: Drop environment setup, grading policies, homework logistics, and paper-reading dates.

## Step 4: Human-in-the-Loop Preview & Course-Level Self-Assessment

Before importing, present a **concise Markdown tree preview** (L3 modules + bullet list of L4 concepts + reference `sources` URLs) and ask the user **only**:
1. Whether any module or concept should be added, merged, renamed, or removed.
2. **Single course-level 5-tier self-assessment** (NEVER ask per-module or per-concept ratings, and NEVER allow `100` / `精通`):
   - `0` 没有印象｜`10` 略有印象｜`30` 较为了解｜`60` 熟悉｜`90` 掌握
3. Course mode (default: `added` + `a2` forgetting curve for new courses; `cold_start` + `full` only if it is an already-completed foundational course).

## Step 5: Deterministic Validation & Atomic Import

Once the user confirms, write the validated spec JSON to a temp file (e.g., `/tmp/knowtree_course_spec.json`) and run:

```bash
knowtree import-course --spec /tmp/knowtree_course_spec.json --json
```

**Required Spec JSON Schema**:
```json
{
  "course_id": "cs336_llm_scratch",
  "discipline": "大模型与系统前沿",
  "name": "CS336",
  "origin": "added",
  "ceiling_mode": "a2",
  "initial_rating": 0,
  "sources": ["https://cs336.stanford.edu/"],
  "modules": [
    {
      "id": "foundations_tokenization",
      "name": "基础与分词（Tokenization）",
      "concepts": ["语言建模目标与交叉熵损失", "字节级 BPE（Byte-Pair Encoding）"]
    }
  ]
}
```

- All L4 concepts are directly created as preset `LeafNode`s at `initial_rating` with `evidence_count = 0` (`is_measured = false`, so they do not pollute review queues until touched in real dialogue).
- If `knowtree import-course` returns a validation error (e.g., chronological name, duplicate concept, oversized list), fix the spec JSON and re-run until exit code `0`.
- Report the final course name, module count, preset leaf count, and ceiling mode in 1–2 concise lines.
