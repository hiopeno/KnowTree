"""Shared query and serialization layer for CLI and MCP adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Sequence

from knowtree.core.models import (
    CeilingMode, Course, GroupNode, KnowledgeNode,
    LeafNode, ModuleNode,
)
from knowtree.core.review import build_review_report
from knowtree.core.scoring import (
    collect_leaves, compute_discipline_mastery, get_mastery_label,
    get_mastery_tier, get_next_eligible_date, is_ebbinghaus_cooldown_ready,
)
from knowtree.core.storage import (
    KnowTreeError, KnowTreeStore, ResolvedTarget,
    resolve_path_in_courses,
)
from knowtree.core.utils import normalize_key, resolve_date, summarize_changelog


@dataclass(frozen=True)
class SearchHit:
    course_id: str
    discipline: str
    path: str
    node_id: str
    name: str
    node_kind: Literal["course", "module", "group", "leaf"]
    mastery: int
    ceiling: int | None
    ceiling_mode: str
    misconceptions: list[dict[str, Any]]
    insights: list[dict[str, Any]]
    learned_points: list[dict[str, Any]]
    contexts: list[dict[str, Any]]
    matched_in: Literal["name", "id", "misconception", "insight", "learned", "context", "source"]
    match_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "course_id": self.course_id, "discipline": self.discipline,
            "path": self.path, "node_id": self.node_id, "name": self.name,
            "node_kind": self.node_kind, "mastery": self.mastery,
            "ceiling": self.ceiling, "ceiling_mode": self.ceiling_mode,
            "misconceptions": [dict(item) for item in self.misconceptions],
            "insights": [dict(item) for item in self.insights],
            "learned_points": [dict(item) for item in self.learned_points],
            "contexts": [dict(item) for item in self.contexts],
            "matched_in": self.matched_in,
            "match_count": self.match_count,
        }


def search_nodes(courses: Sequence[Course], keywords: str | Sequence[str], *, limit: int = 10) -> list[SearchHit]:
    raw = [keywords] if isinstance(keywords, str) else list(keywords)
    terms = list(dict.fromkeys(normalize_key(term) for term in raw if isinstance(term, str)))
    terms = [term for term in terms if term]
    if not terms or limit <= 0:
        return []
    found: dict[tuple[str, str], SearchHit] = {}

    def record(course: Course, path: str, node_id: str, name: str,
               kind: Literal["course", "module", "group", "leaf"], mastery: int,
               ceiling: int | None, misconceptions: list[dict[str, Any]],
               insights: list[dict[str, Any]],
               learned_points: list[dict[str, Any]],
               contexts: list[dict[str, Any]],
               fields: list[tuple[str, str]]) -> None:
        normalized = [(field, normalize_key(value)) for field, value in fields]
        matches = {term for term in terms if any(term in value for _, value in normalized)}
        if not matches:
            return
        matched_in = next((field for field, value in normalized
                           if any(term in value for term in terms)), "name")
        found[(course.course_id, path)] = SearchHit(
            course.course_id, course.discipline, path, node_id, name, kind,
            mastery, ceiling, course.ceiling_mode.value, misconceptions,
            insights, learned_points, contexts, matched_in, len(matches),
        )

    def visit(course: Course, prefix: list[str], nodes: Sequence[KnowledgeNode]) -> None:
        for node in nodes:
            parts = [*prefix, node.name]
            path = "/".join(parts)
            if isinstance(node, LeafNode):
                misconceptions = [entry.to_dict() for entry in node.misconceptions]
                insights = [entry.to_dict() for entry in node.insights]
                learned_points = [entry.to_dict() for entry in node.learned_points]
                contexts = [entry.to_dict() for entry in node.contexts]
                fields = [("name", node.name), ("id", node.id),
                          *(('misconception', entry.content) for entry in node.misconceptions),
                          *(('insight', entry.content) for entry in node.insights),
                          *(('learned', entry.content) for entry in node.learned_points),
                          *(('context', entry.context) for entry in node.contexts if entry.context),
                          *(('source', source.label) for entry in node.contexts for source in entry.sources),
                          *(('source', source.ref) for entry in node.contexts for source in entry.sources)]
                record(course, path, node.id, node.name, "leaf", node.mastery,
                       node.ceiling, misconceptions, insights, learned_points, contexts, fields)
            else:
                record(course, path, node.id, node.name, "group", node.computed_mastery,
                       None, [], [], [], [], [("name", node.name), ("id", node.id)])
                visit(course, parts, node.children)

    for course in courses:
        record(course, course.name, course.course_id, course.name, "course",
               course.computed_mastery, None, [], [], [], [], [("name", course.name), ("id", course.course_id)])
        for module in course.modules:
            path = f"{course.name}/{module.name}"
            record(course, path, module.id, module.name, "module", module.computed_mastery,
                   None, [], [], [], [], [("name", module.name), ("id", module.id)])
            visit(course, [course.name, module.name], module.children)
    ranks = {"leaf": 0, "group": 1, "module": 2, "course": 3}
    hits = list(found.values())
    hits.sort(key=lambda hit: (-hit.match_count, ranks[hit.node_kind], len(hit.path), hit.path))
    by_course: dict[str, list[SearchHit]] = {}
    for hit in hits:
        by_course.setdefault(hit.course_id, []).append(hit)
    course_ids = sorted(by_course, key=lambda cid: (-by_course[cid][0].match_count,
                         ranks[by_course[cid][0].node_kind], by_course[cid][0].path))
    result: list[SearchHit] = []
    depth = 0
    while len(result) < limit:
        added = False
        for course_id in course_ids:
            if depth < len(by_course[course_id]):
                result.append(by_course[course_id][depth])
                added = True
                if len(result) == limit:
                    break
        if not added:
            break
        depth += 1
    return result


def build_summary_payload(store: KnowTreeStore, *, today: str | None = None) -> dict[str, Any]:
    config = store.load_config()
    courses = store.list_courses()
    review = build_review_report(courses, today=today, limit=3)
    summaries = []
    for course in courses:
        course_leaves = [leaf for module in course.modules for leaf in collect_leaves(module.children)]
        modules = []
        for module in course.modules:
            leaves = collect_leaves(module.children)
            modules.append({
                "name": module.name, "mastery": module.computed_mastery,
                "measured": sum(leaf.is_measured for leaf in leaves), "total": len(leaves),
            })
        summaries.append({
            "course_id": course.course_id, "name": course.name,
            "discipline": course.discipline, "ceiling_mode": course.ceiling_mode.value,
            "mastery": course.computed_mastery,
            "measured": sum(leaf.is_measured for leaf in course_leaves),
            "total": len(course_leaves), "modules": modules,
        })
    return {
        "as_of_date": resolve_date(today).isoformat(),
        "user": {"education": config.user.education, "major": config.user.major,
                 "focus_topics": list(config.user.focus_topics)},
        "disciplines": compute_discipline_mastery(courses), "courses": summaries,
        "weak_nodes": _select_recent_weak_nodes(courses, limit=5),
        "review_due": [{"path": item.path, "mastery": item.mastery,
                        "target_mastery": item.target_mastery,
                        "gain_reason": item.gain_reason}
                       for item in review.items],
    }


def _select_recent_weak_nodes(courses: Sequence[Course], *, limit: int) -> list[dict[str, Any]]:
    from knowtree.core.utils import is_weak_leaf, iter_course_leaves
    records = [r for course in courses for r in iter_course_leaves(course) if is_weak_leaf(r.leaf)]
    records.sort(key=lambda rec: rec.leaf.mastery)
    records.sort(key=lambda rec: rec.leaf.last_seen_at or "", reverse=True)
    return [{"path": rec.path, "mastery": rec.leaf.mastery,
             **({"misconception": rec.leaf.misconceptions[-1].content} if rec.leaf.misconceptions else {})}
            for rec in records[:limit]]


def _serialize_node(node: KnowledgeNode, *, prefix: str, mode: CeilingMode,
                    anchor: date, depth: int | None) -> dict[str, Any]:
    path = f"{prefix}/{node.name}"
    if isinstance(node, LeafNode):
        result: dict[str, Any] = {
            "node_kind": "leaf", "name": node.name, "path": path,
            "mastery": node.mastery, "tier": get_mastery_tier(node.mastery).value,
            "label": get_mastery_label(node.mastery), "is_measured": node.is_measured,
        }
        next_date = get_next_eligible_date(node, mode)
        ready = is_ebbinghaus_cooldown_ready(node, mode, anchor)
        if node.is_measured or node.ceiling != 100 or node.has_history:
            result.update({"ceiling": node.ceiling, "stage": node.stage,
                           "evidence_count": node.evidence_count,
                           "last_applied_date": node.last_applied_date,
                           "last_seen_at": node.last_seen_at,
                           "misconceptions": [entry.to_dict() for entry in node.misconceptions],
                           "insights": [entry.to_dict() for entry in node.insights],
                           "learned_points": [entry.to_dict() for entry in node.learned_points],
                           "contexts": [entry.to_dict() for entry in node.contexts],
                           "next_eligible_date": next_date, "cooldown_ready": ready})
        return result
    result = {
        "node_kind": "group", "name": node.name, "path": path,
        "mastery": node.computed_mastery,
        "tier": get_mastery_tier(node.computed_mastery).value,
        "label": get_mastery_label(node.computed_mastery),
    }
    if depth is not None and depth <= 0:
        result["children_count"] = len(node.children)
    else:
        child_depth = None if depth is None else depth - 1
        result["children"] = [_serialize_node(child, prefix=path, mode=mode,
                                                anchor=anchor, depth=child_depth)
                              for child in node.children]
    return result


def _serialize_module(module: ModuleNode, *, course_name: str, mode: CeilingMode,
                      anchor: date, depth: int | None) -> dict[str, Any]:
    path = f"{course_name}/{module.name}"
    leaves = collect_leaves(module.children)
    result: dict[str, Any] = {
        "node_kind": "module", "name": module.name, "path": path,
        "mastery": module.computed_mastery,
        "tier": get_mastery_tier(module.computed_mastery).value,
        "label": get_mastery_label(module.computed_mastery),
        "measured": sum(leaf.is_measured for leaf in leaves), "total": len(leaves),
    }
    if depth is not None and depth <= 0:
        result["children_count"] = len(module.children)
    else:
        child_depth = None if depth is None else depth - 1
        result["children"] = [_serialize_node(child, prefix=path, mode=mode,
                                                anchor=anchor, depth=child_depth)
                              for child in module.children]
    return result


def _get_one(target: ResolvedTarget, *, depth: int | None, full: bool,
             anchor: date) -> dict[str, Any]:
    course = target.course
    if target.node_kind == "course":
        result: dict[str, Any] = {
            "node_kind": "course", "course_id": course.course_id, "name": course.name,
            "path": course.name, "discipline": course.discipline,
            "ceiling_mode": course.ceiling_mode.value, "mastery": course.computed_mastery,
            "tier": get_mastery_tier(course.computed_mastery).value,
            "label": get_mastery_label(course.computed_mastery),
        }
        effective = None if full else (1 if depth is None else depth)
        if effective is not None and effective <= 0:
            result["module_count"] = len(course.modules)
        else:
            child_depth = None if effective is None else effective - 1
            result["modules"] = [_serialize_module(m, course_name=course.name,
                mode=course.ceiling_mode, anchor=anchor, depth=child_depth) for m in course.modules]
        return result
    if target.node_kind == "module":
        assert isinstance(target.node, ModuleNode)
        return _serialize_module(target.node, course_name=course.name,
                                 mode=course.ceiling_mode, anchor=anchor, depth=depth)
    assert isinstance(target.node, (LeafNode, GroupNode))
    return _serialize_node(target.node, prefix=target.canonical_path.rsplit("/", 1)[0],
                           mode=course.ceiling_mode, anchor=anchor, depth=depth)


def build_get_payload(store: KnowTreeStore, paths: Sequence[str], *,
                      depth: int | None = None, full: bool = False,
                      today: str | None = None) -> dict[str, Any]:
    if isinstance(paths, str) or not isinstance(paths, Sequence) or not paths:
        raise ValueError("paths must be a non-empty array of path strings")
    if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int) or depth < 0):
        raise ValueError("depth must be a non-negative integer")
    courses = store.list_courses()
    anchor = resolve_date(today)
    items, errors = [], []
    seen: set[str] = set()
    for path in dict.fromkeys(paths):
        if not isinstance(path, str) or not path.strip():
            raise ValueError("each path must be a non-empty string")
        try:
            target = resolve_path_in_courses(courses, path)
            item = _get_one(target, depth=depth, full=full, anchor=anchor)
            canonical = item["path"]
            if canonical not in seen:
                seen.add(canonical)
                items.append(item)
        except KnowTreeError as exc:
            errors.append({"path": path, "code": exc.code,
                           "message": str(exc), "details": exc.details})
    return {"items": items, "errors": errors, "count": len(items)}


def build_search_payload(store: KnowTreeStore, keywords: str | Sequence[str], *,
                         limit: int = 10) -> dict[str, Any]:
    terms = [keywords] if isinstance(keywords, str) else list(keywords)
    results = [hit.to_dict() | {"label": get_mastery_label(hit.mastery)}
               for hit in search_nodes(store.list_courses(), terms, limit=limit)]
    return {"keywords": terms, "count": len(results), "results": results}


def build_history_payload(store: KnowTreeStore, *, days: int = 7,
                          date: str | None = None, filter_date: str | None = None,
                          course: str | None = None,
                          limit: int | None = None) -> dict[str, Any]:
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
        raise ValueError("limit must be a positive integer")
    course_id = store.find_course(course).course_id if course else None
    entries = store.read_changelog(on_date=filter_date, days=None if filter_date else days,
                                   today=date, course_id=course_id)
    if limit is not None:
        entries = entries[-limit:]
    history = summarize_changelog(entries)
    return {"summary": history["summary"], "daily": history["daily"],
            "timeline": history["timeline"]}
