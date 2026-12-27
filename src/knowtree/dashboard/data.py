"""Dashboard data assembly and serialization."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Sequence

from knowtree.briefing.feeds import load_recent_briefings
from knowtree.core.models import (ChangeSource, Course, FALLBACK_LEAF_NAME, KnowledgeNode, LeafNode, MASTERY_TIER_LABELS, MasteryTier, SCHEMA_VERSION, EBBINGHAUS_COOLDOWN_DAYS)
from knowtree.core.review import build_review_report
from knowtree.core.scoring import (collect_leaves, compute_discipline_mastery, get_mastery_label, get_mastery_tier, get_next_eligible_date, is_ebbinghaus_cooldown_ready, round_half_up_div)
from knowtree.core.storage import KnowTreeStore
from knowtree.core.attachments import SourceArchive
from knowtree.core.utils import is_weak_leaf, iter_course_leaves, resolve_date_and_timestamp, summarize_changelog


def _resolve_current_leaf_path(path: str, leaf_paths: set[str]) -> str:
    """Follow promoted `<path>` -> `<path>/基础概念` when the original leaf became a group."""
    if path in leaf_paths:
        return path
    promoted = f"{path}/{FALLBACK_LEAF_NAME}"
    return promoted if promoted in leaf_paths else path


def _count_leaves_under(nodes: Sequence[KnowledgeNode]) -> tuple[int, int]:
    """Return `(total_leaf_count, measured_leaf_count)` under `nodes`."""
    leaves = collect_leaves(nodes)
    return len(leaves), sum(1 for leaf in leaves if leaf.is_measured)

def _serialize_tree_node(
    node: KnowledgeNode,
    *,
    course: Course,
    path_prefix: str,
    anchor_date: date,
    cooldown_days: Sequence[int],
    leaf_history_map: dict[str, list[dict[str, Any]]],
    source_archive: SourceArchive,
    output_dir: Path | None,
) -> dict[str, Any]:
    cur_path = f"{path_prefix}/{node.name}"
    if isinstance(node, LeafNode):
        next_eligible = get_next_eligible_date(
            node, course.ceiling_mode, cooldown_days=cooldown_days
        )
        cooldown_ready = is_ebbinghaus_cooldown_ready(
            node, course.ceiling_mode, anchor_date, cooldown_days=cooldown_days
        )
        days_until_eligible: int | None = None
        if next_eligible is not None:
            days_until_eligible = max(
                0, (date.fromisoformat(next_eligible) - anchor_date).days
            )
        return {
            "node_kind": "leaf",
            "id": node.id,
            "name": node.name,
            "path": cur_path,
            "course_id": course.course_id,
            "course_name": course.name,
            "discipline": course.discipline,
            "mastery": node.mastery,
            "tier": get_mastery_tier(node.mastery).value,
            "label": get_mastery_label(node.mastery),
            "ceiling": node.ceiling,
            "stage": node.stage,
            "ceiling_mode": course.ceiling_mode.value,
            "last_applied_date": node.last_applied_date,
            "last_seen_at": node.last_seen_at,
            "evidence_count": node.evidence_count,
            "is_measured": node.is_measured,
            "misconceptions": [entry.to_dict() for entry in node.misconceptions],
            "insights": [entry.to_dict() for entry in node.insights],
            "learned_points": [entry.to_dict() for entry in node.learned_points],
            "contexts": [
                {**entry.to_dict(), "sources": [
                    source_archive.resolve_for_dashboard(source, output_dir=output_dir)
                    for source in entry.sources
                ]}
                for entry in node.contexts
            ],
            "next_eligible_date": next_eligible,
            "cooldown_ready": cooldown_ready,
            "days_until_eligible": days_until_eligible,
            "is_weak": is_weak_leaf(node),
            "history": leaf_history_map.get(cur_path, []),
        }

    children_serialized = [
        _serialize_tree_node(
            child,
            course=course,
            path_prefix=cur_path,
            anchor_date=anchor_date,
            cooldown_days=cooldown_days,
            leaf_history_map=leaf_history_map,
            source_archive=source_archive,
            output_dir=output_dir,
        )
        for child in node.children
    ]
    total_cnt, measured_cnt = _count_leaves_under(node.children)
    return {
        "node_kind": "group",
        "id": node.id,
        "name": node.name,
        "path": cur_path,
        "computed_mastery": node.computed_mastery,
        "tier": get_mastery_tier(node.computed_mastery).value,
        "label": get_mastery_label(node.computed_mastery),
        "total_leaf_count": total_cnt,
        "measured_leaf_count": measured_cnt,
        "children": children_serialized,
    }

def build_dashboard_data(
    store: KnowTreeStore,
    *,
    today: date | str | None = None,
    now_iso: str | None = None,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Assemble pure-integer structured dashboard data from local JSON & JSONL files."""
    anchor_date, anchor_str, generated_at = resolve_date_and_timestamp(today, now_iso)

    if store.is_initialized():
        cfg = store.load_config()
        user_dict = cfg.user.to_dict()
        schema_version = cfg.schema_version
    else:
        user_dict = {"education": "", "major": "", "focus_topics": []}
        schema_version = SCHEMA_VERSION
    cooldown_days = EBBINGHAUS_COOLDOWN_DAYS
    source_archive = store.source_archive

    courses = store.list_courses()
    changelog_entries = store.read_changelog()

    # Map per-leaf chronological change trajectory (excluding course init events)
    current_leaf_paths = {
        rec.path for course in courses for rec in iter_course_leaves(course)
    }
    leaf_history_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    today_changes = 0
    for entry in changelog_entries:
        if entry.date == anchor_str and entry.source != ChangeSource.INIT:
            today_changes += 1
        if entry.source != ChangeSource.INIT:
            target_leaf = _resolve_current_leaf_path(
                entry.resolved_path, current_leaf_paths
            )
            leaf_history_map[target_leaf].append(entry.to_dict())

    # Consolidation candidates (all leaves gainable today across cooldown/recovery/full)
    review_report = build_review_report(
        courses,
        today=anchor_date,
        limit=None,
    )

    # Discipline aggregation & hierarchical tree
    discipline_scores = compute_discipline_mastery(courses)
    courses_by_discipline: dict[str, list[Course]] = defaultdict(list)
    for course in courses:
        courses_by_discipline[course.discipline].append(course)

    tier_distribution: dict[str, int] = {tier.value: 0 for tier in MasteryTier}
    weak_leaves: list[dict[str, Any]] = []
    total_measured_leaves = 0
    total_all_leaves = 0

    tree: list[dict[str, Any]] = []
    for disc_name, disc_courses in courses_by_discipline.items():
        disc_measured_count = 0
        disc_total_count = 0
        course_nodes: list[dict[str, Any]] = []
        for course in disc_courses:
            course_measured_count = 0
            course_total_count = 0
            module_nodes: list[dict[str, Any]] = []
            for module in course.modules:
                mod_total_count, mod_measured_count = _count_leaves_under(module.children)
                course_total_count += mod_total_count
                course_measured_count += mod_measured_count
                children_serialized = [
                    _serialize_tree_node(
                        child,
                        course=course,
                        path_prefix=f"{course.name}/{module.name}",
                        anchor_date=anchor_date,
                        cooldown_days=cooldown_days,
                        leaf_history_map=leaf_history_map,
                        source_archive=source_archive,
                        output_dir=output_dir,
                    )
                    for child in module.children
                ]
                module_nodes.append(
                    {
                        "node_kind": "module",
                        "id": module.id,
                        "name": module.name,
                        "path": f"{course.name}/{module.name}",
                        "prior": module.prior,
                        "computed_mastery": module.computed_mastery,
                        "tier": get_mastery_tier(module.computed_mastery).value,
                        "label": get_mastery_label(module.computed_mastery),
                        "is_prior_only": mod_measured_count == 0,
                        "total_leaf_count": mod_total_count,
                        "measured_leaf_count": mod_measured_count,
                        "children": children_serialized,
                    }
                )

            for rec in iter_course_leaves(course):
                if not rec.leaf.is_measured:
                    continue
                tier = get_mastery_tier(rec.leaf.mastery)
                tier_distribution[tier.value] += 1
                if is_weak_leaf(rec.leaf):
                    weak_leaves.append(
                        {
                            "course_id": course.course_id,
                            "discipline": course.discipline,
                            "course_name": course.name,
                            "path": rec.path,
                            "name": rec.leaf.name,
                            "mastery": rec.leaf.mastery,
                            "tier": tier.value,
                            "label": get_mastery_label(rec.leaf.mastery),
                            "ceiling": rec.leaf.ceiling,
                            "stage": rec.leaf.stage,
                            "ceiling_mode": course.ceiling_mode.value,
                            "last_seen_at": rec.leaf.last_seen_at,
                            "misconceptions": [entry.to_dict() for entry in rec.leaf.misconceptions],
                            "insights": [entry.to_dict() for entry in rec.leaf.insights],
                            "learned_points": [entry.to_dict() for entry in rec.leaf.learned_points],
                            "contexts": [entry.to_dict() for entry in rec.leaf.contexts],
                        }
                    )

            disc_measured_count += course_measured_count
            disc_total_count += course_total_count
            total_measured_leaves += course_measured_count
            total_all_leaves += course_total_count
            course_nodes.append(
                {
                    "node_kind": "course",
                    "course_id": course.course_id,
                    "discipline": course.discipline,
                    "name": course.name,
                    "origin": course.origin.value,
                    "ceiling_mode": course.ceiling_mode.value,
                    "initial_rating": course.initial_rating,
                    "computed_mastery": course.computed_mastery,
                    "tier": get_mastery_tier(course.computed_mastery).value,
                    "label": get_mastery_label(course.computed_mastery),
                    "total_leaf_count": course_total_count,
                    "measured_leaf_count": course_measured_count,
                    "sources": list(course.sources),
                    "modules": module_nodes,
                }
            )

        disc_mastery = discipline_scores[disc_name]
        tree.append(
            {
                "node_kind": "discipline",
                "name": disc_name,
                "mastery": disc_mastery,
                "tier": get_mastery_tier(disc_mastery).value,
                "label": get_mastery_label(disc_mastery),
                "course_count": len(disc_courses),
                "total_leaf_count": disc_total_count,
                "measured_leaf_count": disc_measured_count,
                "courses": course_nodes,
            }
        )

    weak_leaves.sort(key=lambda x: (x["mastery"], x["path"]))
    measured_courses = [course for course in courses if course.modules]
    average_mastery = round_half_up_div(
        sum(course.computed_mastery for course in measured_courses),
        len(measured_courses),
    ) if measured_courses else 0

    history_summary = summarize_changelog(changelog_entries)
    review_dict = review_report.to_dict()
    review_dict["weak_leaves"] = weak_leaves

    return {
        "meta": {
            "schema_version": schema_version,
            "generated_at": generated_at,
            "as_of_date": anchor_str,
            "user": user_dict,
            "ebbinghaus_cooldown_days": list(cooldown_days),
            "tier_labels": {t.value: MASTERY_TIER_LABELS[t] for t in MasteryTier},
        },
        "stats": {
            "discipline_count": len(tree),
            "course_count": len(courses),
            "total_leaf_count": total_all_leaves,
            "measured_leaf_count": total_measured_leaves,
            "average_mastery": average_mastery,
            "today_changes": today_changes,
            "gainable_count": review_report.total_eligible,
            "weak_leaf_count": len(weak_leaves),
            "tier_distribution": tier_distribution,
        },
        "tree": tree,
        "daily_trend": history_summary["daily"],
        "timeline": history_summary["timeline"],
        "review_queue": review_dict,
        "briefings": load_recent_briefings(store.briefings_dir, limit=30),
    }
