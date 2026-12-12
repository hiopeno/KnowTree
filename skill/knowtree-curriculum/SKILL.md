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

> **Core Principle (LLM Researches & Structures, Python Validates & Persists)**: Use web search to ground every course in authoritative sources, organize by **conceptual knowledge domains** (never by week/lecture numbers), ask **only one course-level 5-tier rating**, and persist strictly via `knowtree import-course` (never hand-edit `~/.knowtree/courses/*.json`).

## Step 1: Check Existing Courses & Disciplines First

1. Run `knowtree summary --json --compact` to inspect existing courses and L1 `disciplines`:
   - If the course already exists, confirm with the user whether to overwrite with `--force`.
   - If `ERR_CONFIG_NOT_FOUND` is returned (brand-new data directory), you may proceed directly—`knowtree import-course` automatically bootstraps a valid `config.json` (or ask the user to run `knowtree init` if they want to fill their profile first).
2. If the requested course matches a built-in template, you can either run `knowtree add-course --name "<课程名>" --rating <0|10|30|60|90> --json` directly OR research/customize it via Steps 2–5 below.

## Step 2: Authoritative Multi-Source Web Research

Search the web for the requested course's official structure following this **strict source priority**:
1. **Official course homepage / Syllabus / official GitHub repo** (e.g., `cs336.stanford.edu`, `ocw.mit.edu`, `pdos.csail.mit.edu`).
2. **Authoritative textbook Table of Contents** (e.g., Strang / Axler for Linear Algebra, OSTEP for OS).
3. **High-signal lecture slides, university notes, or well-structured engineering blogs**.

Collect **1–3 canonical original `https://...` URLs** into `sources` (NEVER paste search-engine redirect links like `grounding-api-redirect`). Never fabricate modules or concepts unsupported by retrieved sources.

## Step 3: Anti-Drift Tree Structuring Rules (Mandatory Guardrails)

Transform the raw syllabus into a clean 2-level curriculum (**L3 Modules → L4 Atomic Leaf Concepts**) obeying every constraint below (enforced deterministically by `knowtree import-course`):

- **Discipline Reuse (Prevent L1 Fragmentation)**: Reuse an existing `discipline` name from Step 1 `summary` whenever it fits; for a brand-new domain, pick a stable 4–8 character category (e.g., `数学基础`, `计算机系统`, `大模型与系统前沿`).
- **Conceptual, NEVER Chronological**: Reorganize lectures into stable thematic modules. **Forbidden module names**: `Week 1`, `Lecture 3`, `第 2 周`, `Assignment 1`, `Homework 2`, `Midterm`, `Final Exam`, `Guest Lecture`, `Course Logistics`.
- **Module & Concept Budget**: **5–10** L3 modules per course (hard cap `12`); **4–8** atomic L4 concepts per module, **25–65** total concepts per course (hard caps `12` per module / `100` total).
- **Path-Safe Naming & IDs**: **NEVER use `/`** inside `discipline`, `course.name`, `module.name`, or any `concept` (since `/` is KnowTree's path separator; use `与`、`、` or spaces instead). Keep every concept concise (`≤ 48` chars, standard terminology, no full sentences). Use unique ASCII `snake_case` for `course_id` and `module.id`.
- **MECE Deduplication**: Each concept belongs to **exactly one** primary L3 module. Exclude administrative noise (setup, grading, deadlines).

## Step 4: Human-in-the-Loop Preview & Course-Level Self-Assessment

Before importing, present a **concise Markdown tree preview** (L3 modules + L4 concepts + `sources` URLs) and ask the user in plain language:
1. Whether any module or concept should be added, merged, renamed, or removed.
2. **Single course-level 5-tier self-assessment** (NEVER ask per-module or per-concept ratings, and NEVER allow `100` / `精通`):
   - `0` 没有印象｜`10` 略有印象｜`30` 较为了解｜`60` 熟悉｜`90` 掌握
3. **Learning stage** (do NOT expose raw `a2`/`full` jargon to the user): ask *"这是一门正在/准备新学的课，还是以前已经学过的基础课？"* — map new/active courses to `origin="added", ceiling_mode="a2"`, and already-completed foundational courses to `origin="cold_start", ceiling_mode="full"`.

## Step 5: Deterministic Validation & Atomic Import

Once the user confirms, write the spec JSON to a course-specific temp path `/tmp/knowtree_<course_id>_spec.json` (or pipe via `--spec -`) and run:

```bash
knowtree import-course --spec /tmp/knowtree_<course_id>_spec.json --json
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
- If `knowtree import-course` returns a validation error (e.g., `/` in name, chronological module, redirect URL, duplicate concept), fix the spec and re-run until exit code `0`.
- Report the final course name, module count, preset leaf count, and learning mode in 1–2 concise lines.
