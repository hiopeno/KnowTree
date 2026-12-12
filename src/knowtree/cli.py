"""Command-line interface (`knowtree`) for KnowTree.

Implements all 10 CLI subcommands from Chapter 4 of PROJECT_DEV_PLAN.md:
`init`, `summary`, `get`, `search`, `update`, `set`, `add-course`, `review`,
`history`, and `export-viz`. All mastery inputs/outputs are strictly `0 ~ 100`
integers.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime
import json
from pathlib import Path
import sys
from typing import Any, Callable, Sequence

from knowtree.models import (
    CeilingMode,
    ChangeSource,
    ChangelogEntry,
    Course,
    CourseOrigin,
    GroupNode,
    KnowledgeNode,
    LeafNode,
    ModuleNode,
    NonLeafPolicy,
    ScoringConfig,
    Signal,
    UpdateStatus,
    UserProfile,
)
from knowtree.review import (
    build_review_report,
    build_store_review_report,
    format_review_markdown,
    select_recent_weak_nodes,
)
from knowtree.scoring import (
    collect_leaves,
    compute_discipline_mastery,
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    is_ebbinghaus_cooldown_ready,
    resolve_initial_rating,
)
from knowtree.storage import (
    KnowTreeError,
    KnowTreeStore,
    UpdateOutcome,
)
from knowtree.templates import (
    CourseTemplate,
    build_cold_start_course,
    build_course_from_template,
    build_custom_course,
    find_template,
    get_cold_start_templates,
    get_elective_templates,
)
from knowtree.viz import export_dashboard


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dump_json(payload: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _split_csv_items(raw_items: Sequence[str] | None) -> list[str]:
    result: list[str] = []
    for raw in raw_items or ():
        for part in raw.replace("，", ",").split(","):
            cleaned = part.strip()
            if cleaned:
                result.append(cleaned)
    return result


def _parse_int_strict(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected integer, got {raw!r}") from exc


def _resolve_anchor_date(date_str: str | None) -> date:
    if date_str is None:
        return datetime.now().astimezone().date()
    return date.fromisoformat(date_str)


# ---------------------------------------------------------------------------
# Subcommand 1: `init`
# ---------------------------------------------------------------------------


def _build_courses_from_init_config(config_data: dict[str, Any]) -> list[Course]:
    """Build initial courses from `--config` JSON (cold-start + optional electives)."""
    user_data = config_data.get("user", {})
    courses: list[Course] = []
    seen_ids: set[str] = set()

    raw_courses = config_data.get("courses")
    raw_ratings = config_data.get("course_ratings")

    if raw_courses is not None:
        if not isinstance(raw_courses, list):
            raise ValueError("'courses' in init config must be a list")
        for item in raw_courses:
            if not isinstance(item, dict):
                raise ValueError("Each item in 'courses' must be an object")
            if "rating" not in item and "initial_rating" not in item:
                raise ValueError(f"Course entry missing 'rating': {item!r}")
            raw_rating = item.get("rating", item.get("initial_rating"))
            rating = resolve_initial_rating(raw_rating)

            lookup_key = item.get("course_id") or item.get("name") or ""
            tpl = find_template(str(lookup_key)) if lookup_key else None
            origin_override = item.get("origin")
            mode_override = item.get("ceiling_mode")

            if tpl is not None and "modules" not in item:
                course = build_course_from_template(
                    tpl,
                    rating,
                    origin=origin_override,
                    ceiling_mode=mode_override,
                )
            else:
                name = str(item.get("name") or (tpl.name if tpl else "")).strip()
                discipline = str(
                    item.get("discipline")
                    or (tpl.discipline if tpl else "自定义课程")
                ).strip()
                modules = item.get("modules")
                if modules is None and tpl is not None:
                    modules = [
                        {"id": m.id, "name": m.name, "concepts": list(m.concepts)}
                        for m in tpl.modules
                    ]
                elif modules is None:
                    modules = []
                resolved_origin = (
                    CourseOrigin(origin_override)
                    if origin_override is not None
                    else (
                        tpl.default_origin
                        if tpl is not None
                        else CourseOrigin.COLD_START
                    )
                )
                resolved_mode = (
                    CeilingMode(mode_override)
                    if mode_override is not None
                    else (
                        CeilingMode.FULL
                        if resolved_origin == CourseOrigin.COLD_START
                        else CeilingMode.EBBINGHAUS
                    )
                )
                course = build_custom_course(
                    course_id=item.get("course_id") or (tpl.course_id if tpl else None),
                    discipline=discipline,
                    name=name,
                    initial_rating=rating,
                    modules=modules,
                    origin=resolved_origin,
                    ceiling_mode=resolved_mode,
                    sources=item.get("sources", tpl.sources if tpl else ()),
                )
            if course.course_id not in seen_ids:
                courses.append(course)
                seen_ids.add(course.course_id)
    elif isinstance(raw_ratings, dict):
        for key, raw_rating in raw_ratings.items():
            tpl = find_template(str(key))
            if tpl is None:
                raise ValueError(f"Unknown built-in course template: {key!r}")
            course = build_course_from_template(tpl, raw_rating)
            if course.course_id not in seen_ids:
                courses.append(course)
                seen_ids.add(course.course_id)
    else:
        default_rating = resolve_initial_rating(config_data.get("default_rating", 0))
        templates: list[CourseTemplate] = list(get_cold_start_templates())
        tpl_ids = {t.course_id for t in templates}
        for topic in user_data.get("focus_topics", []):
            matched = find_template(str(topic))
            if matched is not None and matched.course_id not in tpl_ids:
                templates.append(matched)
                tpl_ids.add(matched.course_id)
        for tpl in templates:
            courses.append(build_course_from_template(tpl, default_rating))

    return courses


def _run_interactive_init(
    store: KnowTreeStore,
    *,
    force: bool,
    today: str | None,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[UserProfile, list[Course]]:
    """Interactive cold-start wizard: strictly asks ONLY course-level 5-tier ratings."""
    output_fn("=== KnowTree 冷启动初始化向导 ===")
    output_fn("规则说明：仅对每门课程进行 5 档自评（0/10/30/60/90），绝不逐知识点提问。")
    output_fn("冷启动课程默认 ceiling_mode=full（上限置顶 100）；自选新增课程默认 ceiling_mode=ebbinghaus（遗忘曲线渐进上限）。\n")

    education = input_fn("1. 学历/阶段 [默认: 研究生一年级]: ").strip() or "研究生一年级"
    major = input_fn("2. 专业 [默认: 计算机科学与技术]: ").strip() or "计算机科学与技术"

    elective_templates = get_elective_templates()
    elective_names = "、".join(t.name for t in elective_templates)
    raw_topics = input_fn(
        f"3. 默认自选/主攻课程（逗号分隔，内置默认：{elective_names}）[回车默认加入 {elective_names}，输入 none 跳过]: "
    ).strip()
    if raw_topics.lower() == "none":
        focus_topics: list[str] = []
    elif not raw_topics:
        focus_topics = [t.name for t in elective_templates]
    else:
        focus_topics = _split_csv_items([raw_topics])

    selected: list[CourseTemplate] = list(get_cold_start_templates())
    seen_ids = {t.course_id for t in selected}
    for topic in focus_topics:
        matched = find_template(topic)
        if matched is not None and matched.course_id not in seen_ids:
            selected.append(matched)
            seen_ids.add(matched.course_id)

    output_fn("\n已选课程清单（仅课程级自评）：")
    for idx, tpl in enumerate(selected, start=1):
        concept_cnt = sum(len(m.concepts) for m in tpl.modules)
        mode_hint = (
            "冷启动/full"
            if tpl.default_origin == CourseOrigin.COLD_START
            else "自选/遗忘曲线"
        )
        output_fn(
            f"  [{idx}] [{tpl.discipline}] {tpl.name}（{mode_hint}，{len(tpl.modules)} 模块 / {concept_cnt} 预设知识点）"
        )

    raw_remove = input_fn(
        "\n如需移除课程，请输入序号（逗号分隔）[留空保留全部]: "
    ).strip()
    if raw_remove:
        remove_indices: set[int] = set()
        for token in _split_csv_items([raw_remove]):
            if token.isdigit():
                remove_indices.add(int(token))
        selected = [
            tpl for idx, tpl in enumerate(selected, start=1) if idx not in remove_indices
        ]

    custom_specs: list[tuple[str, str, list[str]]] = []
    raw_extra = input_fn(
        "如需追加自定义课程/专题，请输入名称（逗号分隔；更复杂课程推荐用 knowtree-curriculum 子 Skill 导入）[留空跳过]: "
    ).strip()
    for extra_name in _split_csv_items([raw_extra]):
        matched = find_template(extra_name)
        if matched is not None and all(t.course_id != matched.course_id for t in selected):
            selected.append(matched)
        elif matched is None:
            custom_specs.append(("自定义专题", extra_name, ["核心概念", "方法与实践"]))

    output_fn(
        "\n请对以下每门课程进行 5 档自评（输入分数或中文标签，不开放 100/精通）：\n"
        "  0=没有印象 | 10=略有印象 | 30=较为了解 | 60=熟悉 | 90=掌握"
    )

    def _ask_course_rating(course_label: str) -> int:
        while True:
            raw_val = input_fn(f"  - {course_label} 自评 [0/10/30/60/90，默认 30]: ").strip()
            if not raw_val:
                return 30
            try:
                return resolve_initial_rating(raw_val)
            except (ValueError, TypeError):
                output_fn(
                    "    无效输入：仅接受 0/10/30/60/90 或 没有印象/略有印象/较为了解/熟悉/掌握。"
                )

    courses: list[Course] = []
    for tpl in selected:
        mode_tag = (
            "冷启动/full"
            if tpl.default_origin == CourseOrigin.COLD_START
            else "自选/遗忘曲线"
        )
        rating = _ask_course_rating(f"[{tpl.discipline}] {tpl.name} ({mode_tag})")
        courses.append(build_course_from_template(tpl, rating))

    for discipline, cname, mods in custom_specs:
        rating = _ask_course_rating(f"[{discipline}] {cname} (自选/遗忘曲线)")
        courses.append(
            build_custom_course(
                discipline=discipline,
                name=cname,
                initial_rating=rating,
                modules=mods,
                origin=CourseOrigin.ADDED,
                ceiling_mode=CeilingMode.EBBINGHAUS,
            )
        )

    user = UserProfile(education=education, major=major, focus_topics=focus_topics)
    store.initialize_cold_start(
        user=user,
        courses=courses,
        force=force,
        today=today,
    )
    return user, courses


def _cmd_init(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> int:
    if args.non_interactive:
        if not args.config:
            raise ValueError("--non-interactive requires --config <file>")
        cfg_path = Path(args.config).expanduser()
        if not cfg_path.exists():
            raise ValueError(f"Init config file not found: {cfg_path}")
        raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        user = UserProfile.from_dict(raw_cfg["user"])
        scoring = (
            ScoringConfig.from_dict(raw_cfg["scoring"])
            if "scoring" in raw_cfg
            else ScoringConfig()
        )
        courses = _build_courses_from_init_config(raw_cfg)
        config = store.initialize_cold_start(
            user=user,
            courses=courses,
            scoring=scoring,
            force=args.force,
            today=args.date,
        )
    else:
        user, courses = _run_interactive_init(
            store,
            force=args.force,
            today=args.date,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        config = store.load_config()

    payload = {
        "ok": True,
        "data_dir": str(store.data_dir),
        "user": config.user.to_dict(),
        "course_count": len(courses),
        "courses": [
            {
                "course_id": c.course_id,
                "discipline": c.discipline,
                "name": c.name,
                "origin": c.origin.value,
                "ceiling_mode": c.ceiling_mode.value,
                "initial_rating": c.initial_rating,
                "computed_mastery": c.computed_mastery,
                "module_count": len(c.modules),
            }
            for c in courses
        ],
    }
    if args.json:
        output_fn(_dump_json(payload))
    else:
        full_cnt = sum(1 for c in courses if c.ceiling_mode == CeilingMode.FULL)
        ebb_cnt = len(courses) - full_cnt
        output_fn(
            f"\n初始化完成：已生成 {len(courses)} 门课程（冷启动 full {full_cnt} 门｜遗忘曲线 ebbinghaus {ebb_cnt} 门），"
            f"存储目录：{store.data_dir}"
        )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 2: `summary`
# ---------------------------------------------------------------------------


def _build_summary_payload(
    store: KnowTreeStore,
    *,
    compact: bool,
    today: str | None,
) -> dict[str, Any]:
    config = store.load_config()
    courses = store.list_courses()
    disciplines = compute_discipline_mastery(courses)
    weak_nodes = select_recent_weak_nodes(courses, limit=5)
    review_report = build_review_report(
        courses,
        today=today,
        config=config.scoring,
    )
    review_due: list[dict[str, Any]] = []
    for item in review_report.items[:3]:
        review_due.append(
            {
                "path": item.path,
                "mastery": item.mastery,
                "reason": item.reason,
                "unlock_to": item.unlock_target_mastery,
            }
        )

    if compact:
        compact_courses: list[str] = []
        for course in courses:
            all_leaves = [
                lf for m in course.modules for lf in collect_leaves(m.children)
            ]
            measured_cnt = sum(1 for lf in all_leaves if lf.is_measured)
            total_cnt = len(all_leaves)
            mode_tag = "*" if course.ceiling_mode == CeilingMode.EBBINGHAUS else ""
            compact_courses.append(
                f"{course.name}{mode_tag}:{course.computed_mastery}({measured_cnt}/{total_cnt})"
            )
        return {
            "user": {
                "edu": config.user.education,
                "major": config.user.major,
                "topics": config.user.focus_topics,
            },
            "disciplines": disciplines,
            "courses": compact_courses,
            "weak_nodes": weak_nodes,
            "review_due": review_due,
        }

    course_summaries: list[dict[str, Any]] = []
    for course in courses:
        all_leaves = [lf for m in course.modules for lf in collect_leaves(m.children)]
        measured_cnt = sum(1 for lf in all_leaves if lf.is_measured)
        item_dict: dict[str, Any] = {
            "id": course.course_id,
            "name": course.name,
            "mastery": course.computed_mastery,
            "mode": course.ceiling_mode.value,
            "module_count": len(course.modules),
            "measured_leaf_count": measured_cnt,
            "total_leaf_count": len(all_leaves),
        }
        course_summaries.append(item_dict)

    return {
        "user": config.user.to_dict(),
        "disciplines": disciplines,
        "courses": course_summaries,
        "weak_nodes": weak_nodes,
        "review_due": review_due,
    }


def _cmd_summary(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    payload = _build_summary_payload(store, compact=args.compact, today=args.date)
    if args.json:
        output_fn(_dump_json(payload, compact=True))
        return 0

    user = payload["user"]
    edu = user.get("education") or user.get("edu", "")
    major = user.get("major", "")
    topics = user.get("focus_topics") or user.get("topics") or []
    lines = [
        f"用户画像：{edu} · {major}" + (f" · 主攻：{' / '.join(topics)}" if topics else ""),
        "学科总览："
        + "｜".join(f"{disc} {score}" for disc, score in payload["disciplines"].items()),
    ]
    if args.compact:
        lines.append("课程概览：" + "｜".join(payload["courses"]))
    else:
        course_parts: list[str] = []
        for c in payload["courses"]:
            mode_suffix = "(遗忘曲线)" if c["mode"] == "ebbinghaus" else ""
            course_parts.append(
                f"{c['name']}{mode_suffix}:{c['mastery']}"
                f"({c['measured_leaf_count']}/{c['total_leaf_count']}叶,{c['module_count']}模块)"
            )
        lines.append("课程概览：" + "｜".join(course_parts))

    if payload["weak_nodes"]:
        weak_str = "；".join(
            f"{w['path']}({w['mastery']})"
            + (f"[{w['note']}]" if w.get("note") else "")
            for w in payload["weak_nodes"]
        )
        lines.append(f"近期薄弱/误区：{weak_str}")
    if payload["review_due"]:
        due_str = "；".join(
            f"{d['path']}({d['mastery']}"
            + (f"→{d['unlock_to']}" if "unlock_to" in d else "")
            + ")"
            for d in payload["review_due"]
        )
        lines.append(f"待复习到期：{due_str}")

    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: `get`
# ---------------------------------------------------------------------------


def _serialize_knowledge_node(
    node: KnowledgeNode,
    *,
    path_prefix: str,
    ceiling_mode: CeilingMode,
    anchor_date: date,
    scoring_config: ScoringConfig,
    depth: int | None,
) -> dict[str, Any]:
    cur_path = f"{path_prefix}/{node.name}"
    if isinstance(node, LeafNode):
        return {
            "id": node.id,
            "name": node.name,
            "path": cur_path,
            "node_kind": "leaf",
            "mastery": node.mastery,
            "tier": get_mastery_tier(node.mastery).value,
            "label": get_mastery_label(node.mastery),
            "ceiling": node.ceiling,
            "stage": node.stage,
            "ceiling_mode": ceiling_mode.value,
            "last_applied_date": node.last_applied_date,
            "last_seen_at": node.last_seen_at,
            "evidence_count": node.evidence_count,
            "is_measured": node.is_measured,
            "notes": list(node.notes),
            "next_eligible_date": get_next_eligible_date(
                node, ceiling_mode, config=scoring_config
            ),
            "cooldown_ready": is_ebbinghaus_cooldown_ready(
                node, ceiling_mode, anchor_date, config=scoring_config
            ),
        }

    group_dict: dict[str, Any] = {
        "id": node.id,
        "name": node.name,
        "path": cur_path,
        "node_kind": "group",
        "computed_mastery": node.computed_mastery,
        "tier": get_mastery_tier(node.computed_mastery).value,
        "label": get_mastery_label(node.computed_mastery),
    }
    if depth is not None and depth <= 0:
        group_dict["children_count"] = len(node.children)
    else:
        next_depth = None if depth is None else depth - 1
        group_dict["children"] = [
            _serialize_knowledge_node(
                child,
                path_prefix=cur_path,
                ceiling_mode=ceiling_mode,
                anchor_date=anchor_date,
                scoring_config=scoring_config,
                depth=next_depth,
            )
            for child in node.children
        ]
    return group_dict


def _serialize_module(
    module: ModuleNode,
    *,
    course_name: str,
    ceiling_mode: CeilingMode,
    anchor_date: date,
    scoring_config: ScoringConfig,
    depth: int | None,
) -> dict[str, Any]:
    mod_path = f"{course_name}/{module.name}"
    mod_leaves = collect_leaves(module.children)
    measured_cnt = sum(1 for lf in mod_leaves if lf.is_measured)
    mod_dict: dict[str, Any] = {
        "id": module.id,
        "name": module.name,
        "path": mod_path,
        "node_kind": "module",
        "prior": module.prior,
        "computed_mastery": module.computed_mastery,
        "tier": get_mastery_tier(module.computed_mastery).value,
        "label": get_mastery_label(module.computed_mastery),
        "has_measured_leaves": measured_cnt > 0,
        "measured_leaf_count": measured_cnt,
        "total_leaf_count": len(mod_leaves),
    }
    if depth is not None and depth <= 0:
        mod_dict["children_count"] = len(module.children)
    else:
        next_depth = None if depth is None else depth - 1
        mod_dict["children"] = [
            _serialize_knowledge_node(
                child,
                path_prefix=mod_path,
                ceiling_mode=ceiling_mode,
                anchor_date=anchor_date,
                scoring_config=scoring_config,
                depth=next_depth,
            )
            for child in module.children
        ]
    return mod_dict


def _render_get_text(data: dict[str, Any], indent: int = 0) -> list[str]:
    prefix = "  " * indent
    kind = data["node_kind"]
    lines: list[str] = []
    if kind == "course":
        lines.append(
            f"{prefix}[课程] {data['name']} ({data['course_id']}) — "
            f"{data['computed_mastery']} ({data['label']}) | "
            f"origin={data['origin']} | ceiling_mode={data['ceiling_mode']}"
        )
        for mod in data.get("modules", []):
            lines.extend(_render_get_text(mod, indent + 1))
    elif kind == "module":
        tag = "实测" if data["has_measured_leaves"] else "先验"
        count_hint = (
            f" · 共 {data['children_count']} 项，实测 {data['measured_leaf_count']}/{data['total_leaf_count']}"
            if "children_count" in data
            else ""
        )
        lines.append(
            f"{prefix}[模块] {data['name']} — {data['computed_mastery']} "
            f"({data['label']}, prior={data['prior']}, {tag}{count_hint})"
        )
        for child in data.get("children", []):
            lines.extend(_render_get_text(child, indent + 1))
    elif kind == "group":
        lines.append(
            f"{prefix}[分组] {data['name']} — {data['computed_mastery']} ({data['label']})"
        )
        for child in data.get("children", []):
            lines.extend(_render_get_text(child, indent + 1))
    else:
        extra = f"ceiling={data['ceiling']}, stage={data['stage']}"
        if data.get("next_eligible_date"):
            extra += f", next_eligible={data['next_eligible_date']}"
        if data.get("cooldown_ready"):
            extra += ", 可解锁+10"
        lines.append(
            f"{prefix}- {data['name']} — {data['mastery']} ({data['label']}; {extra})"
        )
        for note in data.get("notes", []):
            lines.append(f"{prefix}    note: {note}")
    return lines


def _cmd_get(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    if args.depth is not None and args.depth < 0:
        raise ValueError("--depth must be >= 0")

    target = store.resolve_path(args.path)
    scoring_config = (
        store.load_config().scoring if store.is_initialized() else ScoringConfig()
    )
    anchor_date = _resolve_anchor_date(args.date)
    course = target.course

    if target.node_kind == "course":
        payload: dict[str, Any] = {
            "course_id": course.course_id,
            "discipline": course.discipline,
            "name": course.name,
            "path": course.name,
            "node_kind": "course",
            "origin": course.origin.value,
            "ceiling_mode": course.ceiling_mode.value,
            "initial_rating": course.initial_rating,
            "computed_mastery": course.computed_mastery,
            "tier": get_mastery_tier(course.computed_mastery).value,
            "label": get_mastery_label(course.computed_mastery),
            "sources": list(course.sources),
        }
        effective_depth = (
            None
            if args.full
            else (args.depth if args.depth is not None else 1)
        )
        if effective_depth is not None and effective_depth <= 0:
            payload["module_count"] = len(course.modules)
        else:
            next_depth = None if effective_depth is None else effective_depth - 1
            payload["modules"] = [
                _serialize_module(
                    m,
                    course_name=course.name,
                    ceiling_mode=course.ceiling_mode,
                    anchor_date=anchor_date,
                    scoring_config=scoring_config,
                    depth=next_depth,
                )
                for m in course.modules
            ]
    elif target.node_kind == "module":
        assert isinstance(target.node, ModuleNode)
        payload = _serialize_module(
            target.node,
            course_name=course.name,
            ceiling_mode=course.ceiling_mode,
            anchor_date=anchor_date,
            scoring_config=scoring_config,
            depth=args.depth,
        )
        payload["ceiling_mode"] = course.ceiling_mode.value
    else:
        assert isinstance(target.node, (LeafNode, GroupNode))
        parent_prefix = target.canonical_path.rsplit("/", 1)[0]
        payload = _serialize_knowledge_node(
            target.node,
            path_prefix=parent_prefix,
            ceiling_mode=course.ceiling_mode,
            anchor_date=anchor_date,
            scoring_config=scoring_config,
            depth=args.depth,
        )
        payload["ceiling_mode"] = course.ceiling_mode.value

    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        output_fn("\n".join(_render_get_text(payload)))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: `search`
# ---------------------------------------------------------------------------


def _cmd_search(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    hits = store.search_nodes(args.keyword, limit=args.limit)
    results = []
    for hit in hits:
        item = hit.to_dict()
        item["label"] = get_mastery_label(hit.mastery)
        results.append(item)

    payload = {
        "keyword": args.keyword,
        "count": len(results),
        "results": results,
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
        return 0

    if not results:
        output_fn(f"未找到与 {args.keyword!r} 匹配的知识点。")
        return 0

    lines = [f"检索 {args.keyword!r}（共 {len(results)} 条）："]
    for item in results:
        note_hint = f" | notes: {item['notes'][-1]}" if item["notes"] else ""
        lines.append(
            f"  - [{item['node_kind']}] {item['path']} — {item['mastery']} "
            f"({item['label']}, mode={item['ceiling_mode']}){note_hint}"
        )
    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 5 & 6: `update` & `set`
# ---------------------------------------------------------------------------


def _format_outcome_echo(outcome: UpdateOutcome) -> str:
    t = outcome.transition
    path_text = outcome.resolved_path
    redir = (
        f" [redirected from {outcome.redirected_from}]"
        if outcome.redirected_from
        else ""
    )
    if t.status == UpdateStatus.SKIPPED:
        reason = t.skip_reason.value if t.skip_reason else "skipped"
        extra = f", next={t.next_eligible_date}" if t.next_eligible_date else ""
        return f"`{path_text}` `{t.before}`（跳过：{reason}{extra}）{redir}"
    tag = (
        t.signal.value
        if t.signal is not None
        else ("手动纠偏" if t.source == ChangeSource.MANUAL else t.source.value)
    )
    note_part = f"，{t.note}" if t.note else ""
    return f"`{path_text}` `{t.before} → {t.after}`（{tag}{note_part}）{redir}"


def _load_batch_events(raw_batch: str) -> list[dict[str, Any]]:
    text = raw_batch.strip()
    if text.startswith("@"):
        text = Path(text[1:]).expanduser().read_text(encoding="utf-8")
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                raise ValueError("Each item in --batch-json must be a JSON object")
            if "path" not in item or "signal" not in item:
                raise ValueError(
                    f"Each batch item requires 'path' and 'signal', got {item!r}"
                )
        return parsed
    raise ValueError("--batch-json must decode to a JSON array or object")


def _cmd_update(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    has_batch = args.batch_json is not None
    has_single = args.path is not None or args.signal is not None
    if has_batch and has_single:
        raise ValueError("Specify either --batch-json OR (--path and --signal), not both")
    if not has_batch and (args.path is None or args.signal is None):
        raise ValueError("Must specify --batch-json OR both --path and --signal")

    if has_batch:
        events = _load_batch_events(args.batch_json)
        if not events:
            raise ValueError("--batch-json cannot be empty")
        outcomes = store.update_batch(
            events,
            default_non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
            default_allow_new_module=args.allow_new_module,
            today=args.date,
        )
    else:
        outcomes = [
            store.update_node(
                path=args.path,
                signal=Signal(args.signal),
                note=args.note,
                non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
                allow_new_module=args.allow_new_module,
                today=args.date,
            )
        ]

    payload = {
        "ok": True,
        "count": len(outcomes),
        "updates": [o.to_dict() for o in outcomes],
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        summary_line = "｜".join(_format_outcome_echo(o) for o in outcomes)
        output_fn(f"知识图谱更新：{summary_line}")
    return 0


def _cmd_set(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    outcome = store.set_node(
        path=args.path,
        value=args.value,
        note=args.note,
        non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
        allow_new_module=args.allow_new_module,
        today=args.date,
    )
    payload = {
        "ok": True,
        "update": outcome.to_dict(),
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        output_fn(f"知识图谱更新：{_format_outcome_echo(outcome)}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 7: `add-course`
# ---------------------------------------------------------------------------


def _cmd_add_course(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    modules: list[str | tuple[str, str] | dict[str, Any]] = list(
        _split_csv_items(args.modules)
    )
    tpl = find_template(args.name)
    sources: tuple[str, ...] = ()
    discipline = args.discipline
    course_id = args.course_id

    if not modules and tpl is not None:
        modules = [
            {"id": m.id, "name": m.name, "concepts": list(m.concepts)}
            for m in tpl.modules
        ]
        sources = tpl.sources
        if not discipline:
            discipline = tpl.discipline
        if not course_id:
            course_id = tpl.course_id
    elif not discipline:
        raise ValueError("--discipline is required when adding a non-template course")

    course = store.add_course(
        discipline=discipline,
        name=tpl.name if (tpl is not None and not args.modules) else args.name,
        initial_rating=args.rating,
        modules=modules,
        course_id=course_id,
        ceiling_mode=CeilingMode(args.ceiling_mode),
        sources=sources,
        today=args.date,
    )
    payload = {
        "ok": True,
        "course": course.to_dict(),
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        leaf_cnt = sum(len(collect_leaves(m.children)) for m in course.modules)
        output_fn(
            f"已新增课程：{course.name} ({course.course_id})｜学科：{course.discipline}｜"
            f"初始分：{course.initial_rating}｜上限模式：{course.ceiling_mode.value}｜"
            f"模块数：{len(course.modules)}｜预设知识点：{leaf_cnt}"
        )
    return 0


def _cmd_import_course(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    if args.spec == "-":
        raw_text = sys.stdin.read()
    else:
        spec_path = Path(args.spec).expanduser()
        if not spec_path.exists():
            raise ValueError(f"Course spec file not found: {spec_path}")
        raw_text = spec_path.read_text(encoding="utf-8")

    spec = json.loads(raw_text)
    course = store.import_course_spec(
        spec,
        rating_override=args.rating,
        origin_override=args.origin,
        ceiling_mode_override=args.ceiling_mode,
        force=args.force,
        today=args.date,
    )
    leaf_cnt = sum(len(collect_leaves(m.children)) for m in course.modules)
    payload = {
        "ok": True,
        "course": course.to_dict(),
        "module_count": len(course.modules),
        "preset_leaf_count": leaf_cnt,
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        output_fn(
            f"已导入课程大纲：{course.name} ({course.course_id})｜学科：{course.discipline}｜"
            f"初始分：{course.initial_rating}｜模式：{course.origin.value}/{course.ceiling_mode.value}｜"
            f"模块：{len(course.modules)}｜预设知识点：{leaf_cnt}"
        )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 8: `review`
# ---------------------------------------------------------------------------


def _cmd_review(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    report = build_store_review_report(
        store,
        today=args.date,
        course_filter=args.course,
    )
    fmt = "json" if args.json else args.format
    if fmt == "json":
        output_fn(_dump_json(report.to_dict(), compact=True))
    else:
        output_fn(format_review_markdown(report).rstrip("\n"))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 9: `history`
# ---------------------------------------------------------------------------


def _summarize_history(entries: Sequence[ChangelogEntry]) -> dict[str, Any]:
    daily_buckets: dict[str, list[ChangelogEntry]] = defaultdict(list)
    for entry in entries:
        daily_buckets[entry.date].append(entry)

    def _agg(items: Sequence[ChangelogEntry]) -> dict[str, int]:
        created_nodes = 0
        misconceptions = 0
        unfamiliars = 0
        applied_gains = 0
        manual_sets = 0
        inits = 0
        skipped = 0
        net_delta = 0

        for item in items:
            if item.source == ChangeSource.INIT:
                inits += 1
                continue
            if item.created_node:
                created_nodes += 1
            if item.status == UpdateStatus.SKIPPED:
                skipped += 1
                continue
            net_delta += item.delta
            if item.source == ChangeSource.MANUAL:
                manual_sets += 1
            elif item.signal == Signal.MISCONCEPTION.value:
                misconceptions += 1
            elif item.signal == Signal.UNFAMILIAR.value:
                unfamiliars += 1
            elif item.signal == Signal.APPLIED.value:
                applied_gains += 1

        return {
            "event_count": len(items),
            "created_nodes": created_nodes,
            "misconceptions": misconceptions,
            "unfamiliars": unfamiliars,
            "applied_gains": applied_gains,
            "manual_sets": manual_sets,
            "inits": inits,
            "skipped": skipped,
            "net_delta": net_delta,
        }

    daily = [
        {"date": day, **_agg(daily_buckets[day])}
        for day in sorted(daily_buckets.keys())
    ]
    return {
        "summary": _agg(entries),
        "daily": daily,
        "entries": [entry.to_dict() for entry in entries],
    }


def _cmd_history(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    course_id: str | None = None
    if args.course:
        course_id = store.find_course(args.course).course_id

    if args.date:
        entries = store.read_changelog(on_date=args.date, course_id=course_id)
    else:
        entries = store.read_changelog(
            days=args.days,
            today=args.today,
            course_id=course_id,
        )

    payload = _summarize_history(entries)
    if args.json:
        output_fn(_dump_json(payload, compact=True))
        return 0

    if not entries:
        output_fn("所选时间范围内暂无知识图谱变更记录。")
        return 0

    s = payload["summary"]
    lines = [
        f"历史变更统计（共 {s['event_count']} 条｜新增节点 {s['created_nodes']}｜"
        f"提分 {s['applied_gains']}｜误区 {s['misconceptions']}｜陌生 {s['unfamiliars']}｜"
        f"手动纠偏 {s['manual_sets']}｜跳过 {s['skipped']}｜净变化 {s['net_delta']:+d}）"
    ]
    for day_stat in payload["daily"]:
        lines.append(
            f"\n[{day_stat['date']}] 事件 {day_stat['event_count']} | "
            f"新增 {day_stat['created_nodes']} | 提分 {day_stat['applied_gains']} | "
            f"误区 {day_stat['misconceptions']} | 陌生 {day_stat['unfamiliars']} | "
            f"净变化 {day_stat['net_delta']:+d}"
        )
        for entry in entries:
            if entry.date != day_stat["date"]:
                continue
            status_tag = (
                f"skipped:{entry.skip_reason.value}"
                if entry.status == UpdateStatus.SKIPPED and entry.skip_reason
                else (entry.signal or entry.source.value)
            )
            redir = (
                f" (from {entry.redirected_from})" if entry.redirected_from else ""
            )
            note = f" — {entry.note}" if entry.note else ""
            lines.append(
                f"  - {entry.resolved_path}: {entry.before} → {entry.after} "
                f"({status_tag}){redir}{note}"
            )
    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 10: `export-viz`
# ---------------------------------------------------------------------------


def _cmd_export_viz(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    out_path, data = export_dashboard(
        store,
        output_path=args.output,
        today=args.date,
    )
    payload = {
        "ok": True,
        "output": str(out_path.resolve()),
        "stats": data["stats"],
    }
    if args.json:
        output_fn(_dump_json(payload, compact=True))
    else:
        s = data["stats"]
        output_fn(
            f"已导出本地可视化看板：{out_path.resolve()} "
            f"（学科 {s['discipline_count']}｜课程 {s['course_count']}｜"
            f"实测叶 {s['measured_leaf_count']}｜平均分 {s['average_mastery']}｜"
            f"待复习 {s['review_due_count']}）"
        )
    return 0


# ---------------------------------------------------------------------------
# Argument Parser & Entry Point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--data-dir",
        dest="data_dir",
        default=argparse.SUPPRESS,
        help="Override KnowTree data directory (default: $KNOWTREE_HOME or ~/.knowtree)",
    )

    parser = argparse.ArgumentParser(
        prog="knowtree",
        description="KnowTree: personal dynamic knowledge graph and companion learning CLI",
    )
    parser.add_argument(
        "--data-dir",
        dest="data_dir",
        default=None,
        help="Override KnowTree data directory (default: $KNOWTREE_HOME or ~/.knowtree)",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = subparsers.add_parser(
        "init",
        parents=[shared],
        help="Cold-start initialization wizard (course-level 5-tier rating only)",
    )
    p_init.add_argument("--non-interactive", action="store_true", help="Read setup from --config")
    p_init.add_argument("--config", help="Path to JSON config for --non-interactive")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing data directory")
    p_init.add_argument("--date", help="Override init date (YYYY-MM-DD)")
    p_init.add_argument("--json", action="store_true", help="Emit JSON output")

    # summary
    p_summary = subparsers.add_parser(
        "summary",
        parents=[shared],
        help="Compact always-on knowledge graph overview for AI context injection",
    )
    p_summary.add_argument("--json", action="store_true", help="Emit compact JSON output")
    p_summary.add_argument("--compact", action="store_true", help="Emit ultra-compact overview")
    p_summary.add_argument("--date", help="Reference date (YYYY-MM-DD) for review due check")

    # get
    p_get = subparsers.add_parser(
        "get",
        parents=[shared],
        help="Inspect a course, module, group, or leaf subtree on demand",
    )
    p_get.add_argument("path", help="Course name/id or slash-separated node path")
    p_get.add_argument(
        "--depth",
        type=_parse_int_strict,
        default=None,
        help="Max subtree depth (course queries default to 1 for L3 module TOC)",
    )
    p_get.add_argument(
        "--full",
        action="store_true",
        help="Expand full course subtree instead of default L3 module TOC",
    )
    p_get.add_argument("--date", help="Reference date (YYYY-MM-DD) for cooldown check")
    p_get.add_argument("--json", action="store_true", help="Emit JSON output")

    # search
    p_search = subparsers.add_parser(
        "search",
        parents=[shared],
        help="Fuzzy-search node names, ids, and misconception notes across courses",
    )
    p_search.add_argument("keyword", help="Search keyword")
    p_search.add_argument("--limit", type=_parse_int_strict, default=10, help="Max results")
    p_search.add_argument("--json", action="store_true", help="Emit JSON output")

    # update
    p_update = subparsers.add_parser(
        "update",
        parents=[shared],
        help="Apply deterministic cognitive signal(s) and persist changelog",
    )
    p_update.add_argument("--path", help="Target slash-separated path")
    p_update.add_argument(
        "--signal",
        choices=[s.value for s in Signal],
        help="Cognitive signal: misconception | unfamiliar | applied",
    )
    p_update.add_argument("--note", default=None, help="Optional concise note/misconception")
    p_update.add_argument(
        "--batch-json",
        dest="batch_json",
        default=None,
        help="JSON array of update events (or @path/to/file.json)",
    )
    p_update.add_argument(
        "--non-leaf-policy",
        dest="non_leaf_policy",
        choices=[p.value for p in NonLeafPolicy],
        default=NonLeafPolicy.FALLBACK.value,
        help="Behavior when target is an existing non-leaf node (default: fallback)",
    )
    p_update.add_argument(
        "--allow-new-module",
        dest="allow_new_module",
        action="store_true",
        help="Allow creating a new L3 module if it does not already exist in the course",
    )
    p_update.add_argument("--date", default=None, help="Override event date (YYYY-MM-DD)")
    p_update.add_argument("--json", action="store_true", help="Emit JSON output")

    # set
    p_set = subparsers.add_parser(
        "set",
        parents=[shared],
        help="Manually override a node's mastery (0 ~ 100 multiple of 10)",
    )
    p_set.add_argument("--path", required=True, help="Target slash-separated path")
    p_set.add_argument(
        "--value",
        required=True,
        type=_parse_int_strict,
        help="Mastery value (0 ~ 100 multiple of 10)",
    )
    p_set.add_argument("--note", default=None, help="Optional manual override note")
    p_set.add_argument(
        "--non-leaf-policy",
        dest="non_leaf_policy",
        choices=[p.value for p in NonLeafPolicy],
        default=NonLeafPolicy.FALLBACK.value,
        help="Behavior when target is an existing non-leaf node (default: fallback)",
    )
    p_set.add_argument(
        "--allow-new-module",
        dest="allow_new_module",
        action="store_true",
        help="Allow creating a new L3 module if it does not already exist in the course",
    )
    p_set.add_argument("--date", default=None, help="Override date (YYYY-MM-DD)")
    p_set.add_argument("--json", action="store_true", help="Emit JSON output")

    # add-course
    p_add = subparsers.add_parser(
        "add-course",
        parents=[shared],
        help="Add a new course or built-in elective (e.g. CS336; defaults to ceiling_mode=ebbinghaus)",
    )
    p_add.add_argument("--discipline", default=None, help="L1 discipline name (optional for built-in templates)")
    p_add.add_argument("--name", required=True, help="L2 course name")
    p_add.add_argument(
        "--rating",
        required=True,
        help="5-tier initial self-assessment (0/10/30/60/90 or Chinese/English label)",
    )
    p_add.add_argument(
        "--modules",
        action="append",
        default=None,
        help="Comma-separated or repeated L3 module names",
    )
    p_add.add_argument("--course-id", dest="course_id", default=None, help="Optional custom course_id")
    p_add.add_argument(
        "--ceiling-mode",
        dest="ceiling_mode",
        choices=[m.value for m in CeilingMode],
        default=CeilingMode.EBBINGHAUS.value,
        help="Mastery ceiling strategy: full | ebbinghaus (default: ebbinghaus)",
    )
    p_add.add_argument("--date", default=None, help="Override date (YYYY-MM-DD)")
    p_add.add_argument("--json", action="store_true", help="Emit JSON output")

    # import-course
    p_import = subparsers.add_parser(
        "import-course",
        parents=[shared],
        help="Validate and import a structured course curriculum spec JSON (used by knowtree-curriculum)",
    )
    p_import.add_argument(
        "--spec",
        required=True,
        help="Path to course spec JSON file, or '-' to read from stdin",
    )
    p_import.add_argument(
        "--rating",
        default=None,
        help="Optional course-level 5-tier rating override (0/10/30/60/90)",
    )
    p_import.add_argument(
        "--origin",
        choices=[o.value for o in CourseOrigin],
        default=None,
        help="Optional origin override: cold_start | added",
    )
    p_import.add_argument(
        "--ceiling-mode",
        dest="ceiling_mode",
        choices=[m.value for m in CeilingMode],
        default=None,
        help="Optional ceiling_mode override: full | ebbinghaus",
    )
    p_import.add_argument("--force", action="store_true", help="Overwrite if course_id already exists")
    p_import.add_argument("--date", default=None, help="Override date (YYYY-MM-DD)")
    p_import.add_argument("--json", action="store_true", help="Emit JSON output")

    # review
    p_review = subparsers.add_parser(
        "review",
        parents=[shared],
        help="List forgetting-curve cooldown-ready nodes eligible to unlock the next +10 stage",
    )
    p_review.add_argument(
        "--format",
        choices=["md", "json"],
        default="md",
        help="Output format: md | json (default: md)",
    )
    p_review.add_argument("--json", action="store_true", help="Shorthand for --format json")
    p_review.add_argument("--course", default=None, help="Optional course id or name filter")
    p_review.add_argument("--date", default=None, help="Reference date (YYYY-MM-DD)")

    # history
    p_history = subparsers.add_parser(
        "history",
        parents=[shared],
        help="Inspect daily changelog statistics and detailed change stream",
    )
    p_history.add_argument("--days", type=_parse_int_strict, default=7, help="Recent N days (default: 7)")
    p_history.add_argument("--date", default=None, help="Inspect a single exact date (YYYY-MM-DD)")
    p_history.add_argument("--today", default=None, help="Anchor date for --days (YYYY-MM-DD)")
    p_history.add_argument("--course", default=None, help="Optional course id or name filter")
    p_history.add_argument("--json", action="store_true", help="Emit JSON output")

    # export-viz
    p_viz = subparsers.add_parser(
        "export-viz",
        parents=[shared],
        help="Export a self-contained static single-page HTML dashboard",
    )
    p_viz.add_argument(
        "--output",
        default="dashboard.html",
        help="Output HTML path (default: dashboard.html)",
    )
    p_viz.add_argument("--date", default=None, help="Snapshot reference date (YYYY-MM-DD)")
    p_viz.add_argument("--json", action="store_true", help="Emit JSON output")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] | None = None,
    error_fn: Callable[[str], None] | None = None,
) -> int:
    """CLI entry point returning POSIX exit code."""
    out = output_fn if output_fn is not None else print
    err = error_fn if error_fn is not None else (lambda msg: print(msg, file=sys.stderr))

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    want_json = bool(getattr(args, "json", False)) or (
        getattr(args, "format", None) == "json"
    )
    store = KnowTreeStore(args.data_dir)

    try:
        cmd = args.command
        if cmd == "init":
            return _cmd_init(args, store, input_fn=input_fn, output_fn=out)
        if cmd == "summary":
            return _cmd_summary(args, store, output_fn=out)
        if cmd == "get":
            return _cmd_get(args, store, output_fn=out)
        if cmd == "search":
            return _cmd_search(args, store, output_fn=out)
        if cmd == "update":
            return _cmd_update(args, store, output_fn=out)
        if cmd == "set":
            return _cmd_set(args, store, output_fn=out)
        if cmd == "add-course":
            return _cmd_add_course(args, store, output_fn=out)
        if cmd == "import-course":
            return _cmd_import_course(args, store, output_fn=out)
        if cmd == "review":
            return _cmd_review(args, store, output_fn=out)
        if cmd == "history":
            return _cmd_history(args, store, output_fn=out)
        if cmd == "export-viz":
            return _cmd_export_viz(args, store, output_fn=out)
        raise ValueError(f"Unknown command: {cmd!r}")
    except KnowTreeError as exc:
        if want_json:
            err(
                _dump_json(
                    {
                        "ok": False,
                        "error": {
                            "code": exc.code,
                            "message": str(exc),
                            "details": exc.details,
                        },
                    },
                    compact=True,
                )
            )
        else:
            err(f"Error [{exc.code}]: {exc}")
        return 1
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        if want_json:
            err(
                _dump_json(
                    {
                        "ok": False,
                        "error": {
                            "code": "ERR_INVALID_INPUT",
                            "message": str(exc),
                            "details": {},
                        },
                    },
                    compact=True,
                )
            )
        else:
            err(f"Error [ERR_INVALID_INPUT]: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
