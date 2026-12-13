"""Shared read/query payload builders used by the CLI and MCP adapters."""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from knowtree.models import (
    CeilingMode,
    GroupNode,
    KnowledgeNode,
    LeafNode,
    ModuleNode,
    ScoringConfig,
)
from knowtree.review import build_review_report, select_recent_weak_nodes
from knowtree.scoring import (
    collect_leaves,
    compute_discipline_mastery,
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    is_ebbinghaus_cooldown_ready,
)
from knowtree.storage import KnowTreeError, KnowTreeStore
from knowtree.utils import normalize_key, resolve_date, summarize_changelog


def build_summary_payload(
    store: KnowTreeStore,
    *,
    compact: bool = True,
    include_modules: bool = True,
    today: str | None = None,
) -> dict[str, Any]:
    config = store.load_config()
    courses = store.list_courses()
    disciplines = compute_discipline_mastery(courses)
    weak_nodes = select_recent_weak_nodes(courses, limit=5)
    report = build_review_report(courses, today=today, config=config.scoring)
    review_due = [
        {
            "path": item.path,
            "mastery": item.mastery,
            "reason": item.reason,
            "unlock_to": item.unlock_target_mastery,
        }
        for item in report.items[:3]
    ]
    if compact:
        compact_courses: list[dict[str, Any]] = []
        for course in courses:
            leaves = [
                leaf
                for module in course.modules
                for leaf in collect_leaves(module.children)
            ]
            measured = sum(leaf.is_measured for leaf in leaves)
            entry: dict[str, Any] = {
                "name": course.name,
                "discipline": course.discipline,
                "mode": course.ceiling_mode.value,
                "mastery": course.computed_mastery,
                "measured": f"{measured}/{len(leaves)}",
            }
            if include_modules:
                entry["modules"] = [module.name for module in course.modules]
            compact_courses.append(entry)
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
    summaries: list[dict[str, Any]] = []
    for course in courses:
        leaves = [
            leaf
            for module in course.modules
            for leaf in collect_leaves(module.children)
        ]
        summary_entry: dict[str, Any] = {
            "id": course.course_id,
            "name": course.name,
            "discipline": course.discipline,
            "mastery": course.computed_mastery,
            "mode": course.ceiling_mode.value,
            "module_count": len(course.modules),
            "measured_leaf_count": sum(leaf.is_measured for leaf in leaves),
            "total_leaf_count": len(leaves),
        }
        if include_modules:
            summary_entry["modules"] = [module.name for module in course.modules]
        summaries.append(summary_entry)
    return {
        "user": config.user.to_dict(),
        "disciplines": disciplines,
        "courses": summaries,
        "weak_nodes": weak_nodes,
        "review_due": review_due,
    }


def _serialize_node(
    node: KnowledgeNode,
    *,
    prefix: str,
    mode: CeilingMode,
    anchor: date,
    scoring: ScoringConfig,
    depth: int | None,
    compact: bool = False,
) -> dict[str, Any]:
    path = f"{prefix}/{node.name}"
    if isinstance(node, LeafNode):
        cooldown_ready = is_ebbinghaus_cooldown_ready(
            node, mode, anchor, config=scoring
        )
        next_eligible = get_next_eligible_date(node, mode, config=scoring)
        if compact:
            payload: dict[str, Any] = {
                "path": path,
                "mastery": node.mastery,
                "ceiling": node.ceiling,
            }
            if node.is_measured:
                payload["is_measured"] = True
            if node.notes:
                payload["notes"] = list(node.notes)
            if cooldown_ready:
                payload["cooldown_ready"] = True
            elif next_eligible is not None:
                payload["next_eligible_date"] = next_eligible
            return payload
        return {
            "id": node.id,
            "name": node.name,
            "path": path,
            "node_kind": "leaf",
            "mastery": node.mastery,
            "tier": get_mastery_tier(node.mastery).value,
            "label": get_mastery_label(node.mastery),
            "ceiling": node.ceiling,
            "stage": node.stage,
            "ceiling_mode": mode.value,
            "last_applied_date": node.last_applied_date,
            "last_seen_at": node.last_seen_at,
            "evidence_count": node.evidence_count,
            "is_measured": node.is_measured,
            "notes": list(node.notes),
            "next_eligible_date": next_eligible,
            "cooldown_ready": cooldown_ready,
        }
    if compact:
        payload = {
            "path": path,
            "node_kind": "group",
            "computed_mastery": node.computed_mastery,
        }
    else:
        payload = {
            "id": node.id,
            "name": node.name,
            "path": path,
            "node_kind": "group",
            "computed_mastery": node.computed_mastery,
            "tier": get_mastery_tier(node.computed_mastery).value,
            "label": get_mastery_label(node.computed_mastery),
        }
    if depth is not None and depth <= 0:
        payload["children_count"] = len(node.children)
    else:
        next_depth = None if depth is None else depth - 1
        payload["children"] = [
            _serialize_node(
                child,
                prefix=path,
                mode=mode,
                anchor=anchor,
                scoring=scoring,
                depth=next_depth,
                compact=compact,
            )
            for child in node.children
        ]
    return payload


def _serialize_module(
    module: ModuleNode,
    *,
    course_name: str,
    mode: CeilingMode,
    anchor: date,
    scoring: ScoringConfig,
    depth: int | None,
    compact: bool = False,
) -> dict[str, Any]:
    path = f"{course_name}/{module.name}"
    leaves = collect_leaves(module.children)
    measured = sum(leaf.is_measured for leaf in leaves)
    if compact:
        payload: dict[str, Any] = {
            "path": path,
            "node_kind": "module",
            "computed_mastery": module.computed_mastery,
            "ceiling_mode": mode.value,
            "measured": f"{measured}/{len(leaves)}",
        }
    else:
        payload = {
            "id": module.id,
            "name": module.name,
            "path": path,
            "node_kind": "module",
            "prior": module.prior,
            "computed_mastery": module.computed_mastery,
            "tier": get_mastery_tier(module.computed_mastery).value,
            "label": get_mastery_label(module.computed_mastery),
            "has_measured_leaves": measured > 0,
            "measured_leaf_count": measured,
            "total_leaf_count": len(leaves),
        }
    if depth is not None and depth <= 0:
        payload["children_count"] = len(module.children)
    else:
        next_depth = None if depth is None else depth - 1
        payload["children"] = [
            _serialize_node(
                child,
                prefix=path,
                mode=mode,
                anchor=anchor,
                scoring=scoring,
                depth=next_depth,
                compact=compact,
            )
            for child in module.children
        ]
    return payload


def build_get_payload(
    store: KnowTreeStore,
    path: str,
    *,
    depth: int | None = None,
    full: bool = False,
    compact: bool = False,
    today: str | None = None,
) -> dict[str, Any]:
    if not isinstance(path, str):
        raise TypeError("path must be a string")
    if depth is not None:
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise TypeError("depth must be an integer")
        if depth < 0:
            raise ValueError("depth must be >= 0")
    target = store.resolve_path(path)
    course = target.course
    scoring = (
        store.load_config().scoring if store.is_initialized() else ScoringConfig()
    )
    anchor = resolve_date(today)
    if target.node_kind == "course":
        if compact:
            payload: dict[str, Any] = {
                "name": course.name,
                "path": course.name,
                "node_kind": "course",
                "ceiling_mode": course.ceiling_mode.value,
                "computed_mastery": course.computed_mastery,
            }
        else:
            payload = {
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
        effective = None if full else (depth if depth is not None else 1)
        if effective is not None and effective <= 0:
            payload["module_count"] = len(course.modules)
        else:
            child_depth = None if effective is None else effective - 1
            payload["modules"] = [
                _serialize_module(
                    m,
                    course_name=course.name,
                    mode=course.ceiling_mode,
                    anchor=anchor,
                    scoring=scoring,
                    depth=child_depth,
                    compact=compact,
                )
                for m in course.modules
            ]
    elif target.node_kind == "module":
        assert isinstance(target.node, ModuleNode)
        payload = _serialize_module(
            target.node,
            course_name=course.name,
            mode=course.ceiling_mode,
            anchor=anchor,
            scoring=scoring,
            depth=depth,
            compact=compact,
        )
        if not compact:
            payload["ceiling_mode"] = course.ceiling_mode.value
    else:
        assert isinstance(target.node, (LeafNode, GroupNode))
        prefix = target.canonical_path.rsplit("/", 1)[0]
        payload = _serialize_node(
            target.node,
            prefix=prefix,
            mode=course.ceiling_mode,
            anchor=anchor,
            scoring=scoring,
            depth=depth,
            compact=compact,
        )
        if not compact:
            payload["ceiling_mode"] = course.ceiling_mode.value
    return payload


def build_batch_get_payload(
    store: KnowTreeStore,
    paths: Sequence[str],
    *,
    depth: int | None = None,
    full: bool = False,
    compact: bool = True,
    today: str | None = None,
) -> dict[str, Any]:
    if isinstance(paths, str) or not isinstance(paths, Sequence):
        raise TypeError("paths must be an array of path strings")
    if not paths:
        raise ValueError("paths must contain at least one path")
    if depth is not None:
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise TypeError("depth must be an integer")
        if depth < 0:
            raise ValueError("depth must be >= 0")

    unique_paths: list[str] = []
    seen_input_keys: set[tuple[str, ...]] = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("each path in paths must be a non-empty string")
        key = tuple(normalize_key(seg) for seg in raw.split("/"))
        if key not in seen_input_keys:
            seen_input_keys.add(key)
            unique_paths.append(raw)

    items: list[dict[str, Any]] = []
    seen_canonical_paths: set[str] = set()
    errors: list[dict[str, Any]] = []
    first_error: KnowTreeError | None = None

    for raw_path in unique_paths:
        try:
            item = build_get_payload(
                store,
                raw_path,
                depth=depth,
                full=full,
                compact=compact,
                today=today,
            )
        except KnowTreeError as exc:
            if first_error is None:
                first_error = exc
            errors.append(
                {
                    "path": raw_path,
                    "code": exc.code,
                    "message": str(exc),
                    "details": exc.details,
                }
            )
            continue
        canonical = item.get("path")
        if isinstance(canonical, str):
            if canonical in seen_canonical_paths:
                continue
            seen_canonical_paths.add(canonical)
        items.append(item)

    if not items and first_error is not None:
        raise first_error

    return {
        "count": len(items) + len(errors),
        "ok_count": len(items),
        "error_count": len(errors),
        "items": items,
        "errors": errors,
    }


def build_search_payload(
    store: KnowTreeStore,
    keywords: str | Sequence[str],
    *,
    limit: int = 10,
) -> dict[str, Any]:
    terms = [keywords] if isinstance(keywords, str) else list(keywords)
    hits = store.search_nodes(terms, limit=limit)
    results = []
    for hit in hits:
        item = hit.to_dict()
        item["label"] = get_mastery_label(hit.mastery)
        item["match_count"] = hit.match_count
        results.append(item)
    return {
        "keywords": terms,
        "keyword": terms[0] if len(terms) == 1 else None,
        "count": len(results),
        "results": results,
    }


def build_history_payload(
    store: KnowTreeStore,
    *,
    days: int = 7,
    date: str | None = None,
    today: str | None = None,
    course: str | None = None,
) -> dict[str, Any]:
    course_id = store.find_course(course).course_id if course else None
    entries = (
        store.read_changelog(on_date=date, course_id=course_id)
        if date
        else store.read_changelog(days=days, today=today, course_id=course_id)
    )
    history = summarize_changelog(entries)
    return {
        "summary": history["summary"],
        "daily": history["daily"],
        "entries": history["entries"],
    }
