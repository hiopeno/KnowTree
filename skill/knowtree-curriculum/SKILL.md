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

> **Core Principle (LLM Researches & Structures, Python Validates & Persists)**: Use web search to ground every course in authoritative sources, preserve the official course directory and its unit boundaries whenever available, ask **only one course-level 5-tier rating**, and persist strictly via `knowtree import-course` (never hand-edit `~/.knowtree/courses/*.json`). When no explicit directory exists, organize concepts by coherent knowledge domain rather than week or lecture.

## Step 1: Check Existing Courses & Disciplines First

1. Run `knowtree summary --json` to inspect existing courses and L1 `disciplines`:
   - If the course already exists, confirm with the user whether to overwrite with `--force`.
   - If `ERR_CONFIG_NOT_FOUND` is returned (brand-new data directory), you may proceed directly—`knowtree import-course` automatically bootstraps a valid `config.json` (or ask the user to run `python3 scripts/init_skills.py` if they want to fill their profile first).
2. If the requested course matches a built-in template, you can either run `knowtree import-course --builtin "<课程名>" --rating <0|10|30|60|90> --json` directly OR research/customize it via Steps 2–5 below.

## Step 2: Authoritative Multi-Source Web Research (Latest Offering First)

Search the web for the requested course's official structure following this **strict source & recency priority**:
1. **Recency First (Mandatory)**: Always explicitly search for the **latest available semester/year offering or newest textbook edition** first (e.g., query with the current year such as `<course> 2026 syllabus`, `<course> spring 2026` / `fall 2026`, `<course> latest`, or the official GitHub org such as `stanford-cs336`). Do **NOT** stop at an outdated 2024/2025 archive if a newer offering (such as CS336 Spring 2026) is published. Fall back to an earlier term only after verifying no newer syllabus exists.
2. **Official course homepage / latest-term Syllabus / official GitHub repo** (e.g., `cs336.stanford.edu`, `stanford-cs336.github.io`, `ocw.mit.edu`, `pdos.csail.mit.edu`).
3. **Authoritative textbook Table of Contents** (e.g., Strang / Axler for Linear Algebra, OSTEP for OS).
4. **High-signal lecture slides, university notes, or well-structured engineering blogs**.

Collect **1–3 canonical original `https://...` URLs** (preferring the latest-term official page) into `sources` (NEVER paste search-engine redirect links like `grounding-api-redirect`). Never fabricate modules or concepts unsupported by retrieved sources.

## Step 3: Course-Faithful Directory & Anti-Drift Structuring Rules

Transform the retrieved curriculum into a clean 2-level tree (**L3 Modules → L4 Atomic Leaf Concepts**) obeying every constraint below (enforced deterministically by `knowtree import-course`):

- **Course-Faithful Official Directory First (Mandatory Priority)**:
  1. **When the course has an explicit official directory** (e.g., an official GitHub session/chapter tree like `s00`–`s20`, textbook chapters, or official syllabus topic units): **faithfully preserve the course's original unit boundaries, official prefix/numbering (`s00`, `s01`, `Ch1`, etc.), and ordering as L3 modules.** Do **NOT** arbitrarily collapse or rewrite the course's official chapters into a few agent-summarized buckets! If an official label is a bare code/number (e.g., `s08`, `Part 2`), append its official topic title (e.g., `s08 Context Compact：四步上下文压缩管线`) so L3 names remain self-explanatory for semantic routing.
  2. Strip only pure administrative/calendar noise (**forbidden module names**: `Week 1`, `Lecture 3`, `第 2 周`, `Assignment 1`, `Homework 2`, `Midterm`, `Final Exam`, `Guest Lecture`, `Course Logistics`). If an official schedule uses calendar labels like `Week 1: Tokenization`, drop the `Week 1` prefix and keep the actual official topic title in original order.
  3. **Agent Synthesis Fallback ONLY**: Only when no clear official TOC/syllabus directory exists (e.g., an open-ended self-study topic assembled from scattered blogs) should you synthesize `5–10` conceptual L3 modules yourself.
- **Discipline Reuse (Prevent L1 Fragmentation)**: Reuse an existing `discipline` name from Step 1 `summary` whenever it fits; for a brand-new domain, pick a stable 4–8 character category (e.g., `数学基础`, `计算机系统`, `大模型与系统前沿`).
- **Module & Concept Budget**: Follow the official directory count up to hard cap **`30`** L3 modules (`5–10` only in fallback synthesis); `3–8` atomic L4 concepts per module (hard caps **`12`** per module / **`200`** total per course).
- **Path-Safe Naming & IDs**: **NEVER use `/`** inside `discipline`, `course.name`, `module.name`, or any `concept` (since `/` is KnowTree's path separator; use `与`、`、` or spaces instead). Keep every concept concise (`≤ 48` chars, standard terminology, no full sentences). Use unique ASCII `snake_case` for `course_id` and `module.id`.
- **MECE Deduplication**: Each concept belongs to **exactly one** primary L3 module. Exclude administrative noise (setup-only logistics, grading, deadlines).

## Step 4: Human-in-the-Loop Preview & Course-Level Self-Assessment

Before importing, present a **concise Markdown tree preview** (L3 modules + L4 concepts + `sources` URLs) and ask the user in plain language:
1. Whether any module or concept should be added, merged, renamed, or removed.
2. **Single course-level 5-tier self-assessment** (NEVER ask per-module or per-concept ratings, and NEVER allow `100` / `精通`):
   - `0` 没有印象｜`10` 略有印象｜`30` 较为了解｜`60` 熟悉｜`90` 掌握
3. **Learning stage** (do NOT expose raw `ebbinghaus`/`full` jargon to the user): ask *"这是一门正在/准备新学的课，还是以前已经学过的基础课？"* — map new/active courses to `origin="added", ceiling_mode="ebbinghaus"`, and already-completed foundational courses to `origin="cold_start", ceiling_mode="full"`.

## Step 5: Deterministic Validation, Archive & Atomic Import

Once the user confirms, save the structured curriculum Spec JSON to **`data/curriculum/<course_id>.json`** (inside the KnowTree project workspace, or `~/.knowtree/curriculum/<course_id>.json` when running outside the workspace; ensure the parent directory exists) and run:

```bash
knowtree import-course --spec data/curriculum/<course_id>.json --json
```

**Required Spec JSON Schema**:
```json
{
  "course_id": "cs336_llm_scratch",
  "discipline": "大模型与系统前沿",
  "name": "CS336",
  "origin": "added",
  "ceiling_mode": "ebbinghaus",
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
