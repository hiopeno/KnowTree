"""Self-contained static single-page HTML dashboard generator (`knowtree export-viz`).

Features:
- Zero external runtime dependencies (pure inline HTML/CSS/JS/SVG, offline-ready)
- View 1: Top overview KPI metric cards & 6-tier mastery distribution
- View 2: Interactive collapsible L1 -> L2 -> L3 -> L4+ heatmap tree with
          6-tier colors, solid ("已实测") vs dashed ("估算") distinction,
          live search/filtering, and slide-over Leaf Detail Drawer (including
          full-mode badge or forgetting-curve 10->100 unlock progress bar + cooldown countdown,
          misconception history, learned entries, and per-leaf change trajectory)
- View 3: Daily evolution SVG trend chart & day-grouped changelog timeline
- View 4: Pending consolidation & forgetting-curve unlock queue with one-click filter pills
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence
import webbrowser

from knowtree.models import (
    ChangeSource,
    Course,
    KnowledgeNode,
    LeafNode,
    MASTERY_TIER_LABELS,
    MasteryTier,
    SCHEMA_VERSION,
    EBBINGHAUS_COOLDOWN_DAYS,
)
from knowtree.review import (
    build_review_report,
)
from knowtree.utils import iter_course_leaves
from knowtree.scoring import (
    collect_leaves,
    compute_discipline_mastery,
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    is_ebbinghaus_cooldown_ready,
    round_half_up_div,
)
from knowtree.storage import KnowTreeStore, atomic_write_text
from knowtree.sources import SourceArchive
from knowtree.utils import (
    is_weak_leaf,
    resolve_date_and_timestamp,
    summarize_changelog,
)


def _safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for embedding inside `<script type="application/json">`."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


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
            "misconceptions": list(node.misconceptions),
            "learned_entries": [
                {**entry.to_dict(), "sources": [
                    source_archive.resolve_for_dashboard(source, output_dir=output_dir)
                    for source in entry.sources
                ]}
                for entry in node.learned_entries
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
    leaf_history_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    today_changes = 0
    for entry in changelog_entries:
        if entry.date == anchor_str and entry.source != ChangeSource.INIT:
            today_changes += 1
        if entry.source != ChangeSource.INIT:
            leaf_history_map[entry.resolved_path].append(entry.to_dict())

    # Review candidates (forgetting-curve cooldown ready)
    review_report = build_review_report(
        courses,
        today=anchor_date,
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
                            "misconceptions": list(rec.leaf.misconceptions),
                            "learned_entries": [entry.to_dict() for entry in rec.leaf.learned_entries],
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
            "unlock_ready_count": len(review_report.items),
            "weak_leaf_count": len(weak_leaves),
            "tier_distribution": tier_distribution,
        },
        "tree": tree,
        "daily_trend": history_summary["daily"],
        "timeline": history_summary["timeline"],
        "review_queue": review_dict,
    }


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>KnowTree · 个人动态知识树看板</title>
<style>
:root {
  --bg: #f8fafc;
  --surface: #ffffff;
  --surface-alt: #f1f5f9;
  --border: #e2e8f0;
  --border-strong: #cbd5e1;
  --text: #0f172a;
  --text-muted: #475569;
  --text-subtle: #64748b;
  --accent: #0284c7;
  --accent-soft: #e0f2fe;
  --tier-none-fg: #475569;
  --tier-none-bg: #f1f5f9;
  --tier-none-bar: #94a3b8;
  --tier-vague-fg: #b91c1c;
  --tier-vague-bg: #fef2f2;
  --tier-vague-bar: #ef4444;
  --tier-moderate-fg: #b45309;
  --tier-moderate-bg: #fffbeb;
  --tier-moderate-bar: #f59e0b;
  --tier-familiar-fg: #0369a1;
  --tier-familiar-bg: #f0f9ff;
  --tier-familiar-bar: #0ea5e9;
  --tier-proficient-fg: #047857;
  --tier-proficient-bg: #ecfdf5;
  --tier-proficient-bar: #10b981;
  --tier-mastered-fg: #854d0e;
  --tier-mastered-bg: #fefce8;
  --tier-mastered-bar: #eab308;
  --radius: 12px;
  --radius-sm: 8px;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
  --shadow-lg: 0 20px 40px rgba(15, 23, 42, 0.14);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
.container {
  max-width: 1320px;
  margin: 0 auto;
  padding: 24px 20px 64px;
}
header.topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}
.brand h1 {
  margin: 0;
  font-size: 24px;
  letter-spacing: -0.02em;
  display: flex;
  align-items: center;
  gap: 10px;
}
.brand-badge {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.user-meta {
  font-size: 13px;
  color: var(--text-muted);
  margin-top: 4px;
}
.legend-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.tier-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid transparent;
  white-space: nowrap;
}
.tier-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}
.tier-NONE { background: var(--tier-none-bg); color: var(--tier-none-fg); border-color: #cbd5e1; }
.tier-NONE .tier-dot { background: var(--tier-none-bar); }
.tier-VAGUE { background: var(--tier-vague-bg); color: var(--tier-vague-fg); border-color: #fecaca; }
.tier-VAGUE .tier-dot { background: var(--tier-vague-bar); }
.tier-MODERATE { background: var(--tier-moderate-bg); color: var(--tier-moderate-fg); border-color: #fde68a; }
.tier-MODERATE .tier-dot { background: var(--tier-moderate-bar); }
.tier-FAMILIAR { background: var(--tier-familiar-bg); color: var(--tier-familiar-fg); border-color: #bae6fd; }
.tier-FAMILIAR .tier-dot { background: var(--tier-familiar-bar); }
.tier-PROFICIENT { background: var(--tier-proficient-bg); color: var(--tier-proficient-fg); border-color: #a7f3d0; }
.tier-PROFICIENT .tier-dot { background: var(--tier-proficient-bar); }
.tier-MASTERED { background: var(--tier-mastered-bg); color: var(--tier-mastered-fg); border-color: #facc15; box-shadow: inset 0 0 0 1px rgba(234, 179, 8, 0.25); }
.tier-MASTERED .tier-dot { background: var(--tier-mastered-bar); }

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}
.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 16px 18px;
  box-shadow: var(--shadow);
}
.kpi-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-subtle);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.kpi-value {
  font-size: 30px;
  font-weight: 700;
  margin-top: 4px;
  font-variant-numeric: tabular-nums;
}
.kpi-sub {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
}
.dist-bar {
  display: flex;
  height: 10px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--surface-alt);
  margin-bottom: 20px;
  border: 1px solid var(--border);
}
.dist-seg { height: 100%; transition: width 0.25s ease; }

.tabs {
  display: flex;
  gap: 8px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 18px;
  flex-wrap: wrap;
}
.tab-btn {
  appearance: none;
  background: transparent;
  border: none;
  border-bottom: 2px solid transparent;
  padding: 10px 16px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-muted);
  cursor: pointer;
  margin-bottom: -1px;
}
.tab-btn:hover { color: var(--text); }
.tab-btn.active {
  color: var(--accent);
  border-bottom-color: var(--accent);
}
.tab-count {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface-alt);
  margin-left: 6px;
  color: var(--text-muted);
}
.tab-btn.active .tab-count {
  background: var(--accent-soft);
  color: var(--accent);
}
.panel { display: none; }
.panel.active { display: block; }

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 16px;
  background: var(--surface);
  padding: 12px 14px;
  border-radius: var(--radius);
  border: 1px solid var(--border);
}
.search-input {
  flex: 1 1 240px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  font-size: 14px;
  outline: none;
}
.search-input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(2, 132, 199, 0.12); }
.btn {
  padding: 7px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.btn:hover { background: var(--surface-alt); }
.btn.active { background: var(--accent); border-color: var(--accent); color: #fff; }
.toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-muted);
  cursor: pointer;
  user-select: none;
}
.filter-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 14px;
}

.tree-root { display: flex; flex-direction: column; gap: 14px; }
.disc-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  overflow: hidden;
}
.node-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  cursor: pointer;
  user-select: none;
}
.node-header:hover { background: #f8fafc; }
.node-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.chevron {
  display: inline-block;
  width: 16px;
  text-align: center;
  color: var(--text-subtle);
  font-size: 12px;
  transition: transform 0.15s ease;
}
.collapsed > .node-header .chevron { transform: rotate(-90deg); }
.collapsed > .node-children { display: none; }
.node-title { font-weight: 600; font-size: 15px; }
.node-right { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.score-bar-wrap {
  width: 72px;
  height: 7px;
  border-radius: 999px;
  background: var(--surface-alt);
  overflow: hidden;
}
.score-bar-fill { height: 100%; border-radius: 999px; }

.node-children { padding: 0 14px 12px 24px; display: flex; flex-direction: column; gap: 8px; }
.course-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: #fcfdff;
}
.course-box > .node-header { padding: 10px 12px; }
.mode-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--surface-alt);
  color: var(--text-muted);
}
.mode-tag.mode-ebbinghaus { background: #ede9fe; color: #6d28d9; }
.mode-tag.mode-full { background: #e0f2fe; color: #0369a1; }

.module-box {
  border-radius: var(--radius-sm);
  background: var(--surface);
  border: 1px solid var(--border);
}
.module-box.prior-only {
  border-style: dashed;
  border-color: var(--border-strong);
  background: #fafafa;
}
.module-box > .node-header { padding: 8px 12px; }
.state-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
}
.state-tag.measured { background: #dcfce7; color: #166534; }
.state-tag.estimated { background: #f1f5f9; color: #64748b; border: 1px dashed #cbd5e1; }

.group-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.group-box > .node-header {
  padding: 8px 12px;
  border-radius: var(--radius-sm);
}
.group-box > .node-header .node-title { font-size: 14px; }
.group-box > .node-children {
  margin: 0 12px 10px 18px;
  padding: 4px 0 2px 12px;
  border-left: 2px solid var(--border-strong);
}

.leaf-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.12s ease;
}
.leaf-row:hover { border-color: var(--accent); transform: translateX(2px); }
.leaf-row.unmeasured { border-style: dashed; background: #fafafa; opacity: 0.9; }
.leaf-row.highlight { box-shadow: 0 0 0 2px #f59e0b; background: #fffbeb; }
.leaf-main { min-width: 0; }
.leaf-name { font-size: 14px; font-weight: 600; }
.leaf-learning-preview {
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 520px;
}
.ready-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
  background: #dcfce7;
  color: #15803d;
}
.highlight-mark { background: #fef08a; padding: 0 2px; border-radius: 3px; }

.card-section {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px 20px;
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
.card-section h2 {
  margin: 0 0 12px;
  font-size: 16px;
}
.chart-wrap { width: 100%; overflow-x: auto; }
.chart-legend { display: flex; gap: 16px; font-size: 12px; color: var(--text-muted); margin-bottom: 10px; flex-wrap: wrap; }
.legend-swatch { width: 10px; height: 10px; border-radius: 2px; display: inline-block; margin-right: 5px; }

.timeline-day { margin-bottom: 18px; }
.timeline-day-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 10px;
  background: var(--surface-alt);
  border-radius: var(--radius-sm);
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}
.timeline-item {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 9px 12px;
  border-left: 3px solid var(--border-strong);
  margin-left: 6px;
  margin-bottom: 6px;
  background: var(--surface);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  border-top: 1px solid var(--border);
  border-right: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}
.timeline-item.sig-applied { border-left-color: #10b981; }
.timeline-item.sig-exposed { border-left-color: #0ea5e9; }
.timeline-item.sig-misconception { border-left-color: #ef4444; }
.timeline-item.sig-unfamiliar { border-left-color: #f59e0b; }
.timeline-item.sig-manual { border-left-color: #6366f1; }
.timeline-item.sig-skipped { border-left-color: #94a3b8; opacity: 0.85; }
.delta-pill {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 6px;
  white-space: nowrap;
}
.delta-pos { background: #dcfce7; color: #166534; }
.delta-neg { background: #fee2e2; color: #991b1b; }
.delta-zero { background: #f1f5f9; color: #475569; }

.review-list { display: flex; flex-direction: column; gap: 10px; }
.review-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  cursor: pointer;
}
.review-item:hover { border-color: var(--accent); }

.empty-state {
  text-align: center;
  padding: 36px 20px;
  color: var(--text-subtle);
  background: var(--surface);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius);
  font-size: 14px;
}

/* Detail Drawer */
.drawer-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.35);
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.2s ease;
  z-index: 40;
}
.drawer-backdrop.open { opacity: 1; pointer-events: auto; }
aside.drawer {
  position: fixed;
  top: 0;
  right: 0;
  height: 100vh;
  width: min(460px, 94vw);
  background: var(--surface);
  box-shadow: var(--shadow-lg);
  transform: translateX(102%);
  transition: transform 0.22s ease;
  z-index: 50;
  display: flex;
  flex-direction: column;
}
aside.drawer.open { transform: translateX(0); }
.drawer-head {
  padding: 18px 20px;
  border-bottom: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.drawer-close {
  border: 1px solid var(--border);
  background: var(--surface-alt);
  border-radius: 8px;
  width: 32px;
  height: 32px;
  font-size: 18px;
  cursor: pointer;
  flex-shrink: 0;
}
.drawer-body {
  padding: 18px 20px 28px;
  overflow-y: auto;
  flex: 1;
}
.drawer-score-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 14px;
}
.drawer-big-score {
  font-size: 42px;
  font-weight: 800;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}
.drawer-section {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.drawer-section h3 {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--text-subtle);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.stage-grid {
  display: grid;
  grid-template-columns: repeat(10, 1fr);
  gap: 4px;
  margin: 10px 0 6px;
}
.stage-cell {
  height: 22px;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  font-weight: 700;
  background: var(--surface-alt);
  color: var(--text-subtle);
  border: 1px solid var(--border);
}
.stage-cell.unlocked { background: #ede9fe; color: #6d28d9; border-color: #c4b5fd; }
.stage-cell.filled { background: #7c3aed; color: #fff; border-color: #6d28d9; }
.misconception-list { margin: 0; padding-left: 18px; font-size: 13px; }
.misconception-list li { margin-bottom: 6px; }
.learning-line { margin-top: 4px; font-size: 13px; color: var(--text); }
.source-link { color: inherit; text-decoration: underline; text-underline-offset: 2px; }
.source-link:hover { color: var(--accent); }
.source-missing { color: var(--text-subtle); }
</style>
</head>
<body>
<div class="container">
  <header class="topbar">
    <div class="brand">
      <h1>KnowTree <span class="brand-badge">个人动态知识树</span></h1>
      <div class="user-meta" id="user-meta"></div>
    </div>
    <div class="legend-bar" id="legend-bar"></div>
  </header>

  <section class="kpi-grid" id="kpi-grid"></section>
  <div class="dist-bar" id="dist-bar" title="已实测叶子六档分布"></div>

  <nav class="tabs" role="tablist">
    <button class="tab-btn active" data-tab="tree">知识树热力图<span class="tab-count" id="tab-count-tree">0</span></button>
    <button class="tab-btn" data-tab="trend">每日演化与变更轴<span class="tab-count" id="tab-count-trend">0</span></button>
    <button class="tab-btn" data-tab="review">待巩固与到期解锁<span class="tab-count" id="tab-count-review">0</span></button>
  </nav>

  <section class="panel active" id="panel-tree">
    <div class="toolbar">
      <input type="search" id="tree-search" class="search-input" placeholder="搜索学科、课程、模块、知识点、历史误区、新学内容或学习背景...">
      <label class="toggle-label"><input type="checkbox" id="only-measured"> 仅看已实测分支</label>
      <button class="btn" id="btn-expand-all">全部展开</button>
      <button class="btn" id="btn-collapse-all">全部折叠</button>
    </div>
    <div class="filter-chips" id="tier-filter-chips"></div>
    <div class="tree-root" id="tree-root"></div>
  </section>

  <section class="panel" id="panel-trend">
    <div class="card-section">
      <h2>每日学习演化趋势</h2>
      <div class="chart-legend">
        <span><i class="legend-swatch" style="background:#0ea5e9"></i>新增叶子</span>
        <span><i class="legend-swatch" style="background:#10b981"></i>提分（applied）</span>
        <span><i class="legend-swatch" style="background:#ef4444"></i>暴露误区 / 陌生</span>
      </div>
      <div class="chart-wrap" id="trend-chart"></div>
    </div>
    <div class="card-section">
      <h2>按天变更日志时间轴</h2>
      <div class="filter-chips" id="timeline-filter-chips"></div>
      <div id="timeline-root"></div>
    </div>
  </section>

  <section class="panel" id="panel-review">
    <div class="card-section">
      <h2>待巩固薄弱点与遗忘曲线到期解锁清单</h2>
      <div class="filter-chips" id="review-filter-chips"></div>
      <div class="review-list" id="review-root"></div>
    </div>
  </section>
</div>

<div class="drawer-backdrop" id="drawer-backdrop"></div>
<aside class="drawer" id="leaf-drawer" aria-hidden="true">
  <div class="drawer-head">
    <div>
      <div style="font-size:12px;color:var(--text-subtle)" id="drawer-breadcrumb"></div>
      <h2 style="margin:4px 0 0;font-size:19px" id="drawer-title"></h2>
    </div>
    <button class="drawer-close" id="drawer-close" aria-label="关闭">&times;</button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>

<script id="knowtree-data" type="application/json">__KNOWTREE_DATA_JSON__</script>
<script>
(function () {
  "use strict";
  const DATA = JSON.parse(document.getElementById("knowtree-data").textContent);

  const TIER_META = [
    { key: "NONE", label: "没有印象", range: "0", color: "#94a3b8" },
    { key: "VAGUE", label: "略有印象", range: "1~29", color: "#ef4444" },
    { key: "MODERATE", label: "较为了解", range: "30~59", color: "#f59e0b" },
    { key: "FAMILIAR", label: "熟悉", range: "60~89", color: "#0ea5e9" },
    { key: "PROFICIENT", label: "掌握", range: "90~99", color: "#10b981" },
    { key: "MASTERED", label: "精通", range: "100", color: "#eab308" }
  ];
  const TIER_COLOR = Object.fromEntries(TIER_META.map(t => [t.key, t.color]));

  const leafIndex = new Map();
  function indexLeavesFromNodes(nodes) {
    for (const node of nodes || []) {
      if (node.node_kind === "leaf") {
        leafIndex.set(node.path, node);
      } else if (node.children) {
        indexLeavesFromNodes(node.children);
      }
    }
  }
  for (const disc of DATA.tree || []) {
    for (const course of disc.courses || []) {
      for (const mod of course.modules || []) {
        indexLeavesFromNodes(mod.children);
      }
    }
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeSourceHref(href) {
    const value = String(href || "").trim();
    if (!value) return false;
    if (/^https?:\\/\\//i.test(value) || /^file:\\/\\//i.test(value)) return true;
    return !/^[a-z][a-z0-9+.-]*:/i.test(value) && !value.startsWith("//") &&
      !value.startsWith("/") && !value.split("/").some(part => part === "..");
  }

  function formatDateTimeMinute(ts, fallbackDate) {
    const match = String(ts || "").match(/^(\\d{4}-\\d{2}-\\d{2})[T ](\\d{2}:\\d{2})/);
    return match ? match[1] + " " + match[2] : String(fallbackDate || "");
  }

  function formatTimeMinute(ts) {
    const match = String(ts || "").match(/^\\d{4}-\\d{2}-\\d{2}[T ](\\d{2}:\\d{2})/);
    return match ? match[1] : "";
  }

  function highlightText(text, query) {
    const raw = String(text == null ? "" : text);
    if (!query) return esc(raw);
    const low = raw.toLowerCase();
    const qLow = query.toLowerCase();
    let idx = 0;
    let out = "";
    while (idx < raw.length) {
      const hit = low.indexOf(qLow, idx);
      if (hit === -1) {
        out += esc(raw.slice(idx));
        break;
      }
      out += esc(raw.slice(idx, hit)) +
        '<mark class="highlight-mark">' + esc(raw.slice(hit, hit + query.length)) + "</mark>";
      idx = hit + query.length;
    }
    return out;
  }

  function tierPill(score, tier, label) {
    return '<span class="tier-pill tier-' + esc(tier) + '"><i class="tier-dot"></i>' +
      esc(score) + " · " + esc(label) + "</span>";
  }

  function scoreBar(score, tier) {
    const color = TIER_COLOR[tier] || "#94a3b8";
    const pct = Math.max(0, Math.min(100, Number(score) || 0));
    return '<span class="score-bar-wrap"><span class="score-bar-fill" style="width:' +
      pct + "%;background:" + color + '"></span></span>';
  }

  // ---- View 1: Header, Legend & KPI Cards ----
  function renderOverview() {
    const u = (DATA.meta && DATA.meta.user) || {};
    const parts = [];
    if (u.education) parts.push(u.education);
    if (u.major) parts.push(u.major);
    if (u.focus_topics && u.focus_topics.length) parts.push("主攻：" + u.focus_topics.join(" / "));
    parts.push("快照日期：" + ((DATA.meta && DATA.meta.as_of_date) || "-"));
    document.getElementById("user-meta").textContent = parts.join(" · ");

    const legendEl = document.getElementById("legend-bar");
    legendEl.innerHTML = TIER_META.map(t =>
      '<span class="tier-pill tier-' + t.key + '"><i class="tier-dot"></i>' +
      esc(t.range) + " " + esc(t.label) + "</span>"
    ).join("");

    const s = DATA.stats || {};
    const cards = [
      { label: "覆盖学科 / 课程", val: (s.discipline_count || 0) + " / " + (s.course_count || 0), sub: "L1 学科与 L2 课程骨架" },
      { label: "已实测 / 总知识点", val: (s.measured_leaf_count || 0) + " / " + (s.total_leaf_count || 0), sub: "已对话实测叶子与预设大纲总计" },
      { label: "全局平均掌握度", val: String(s.average_mastery || 0), sub: "0 ~ 100 纯整数课程均值" },
      { label: "今日变更数", val: String(s.today_changes || 0), sub: "日期 " + ((DATA.meta && DATA.meta.as_of_date) || "-") },
      { label: "遗忘曲线到期解锁", val: String(s.unlock_ready_count || 0), sub: "到期可突破 +10 · 薄弱/误区 " + (s.weak_leaf_count || 0) }
    ];
    document.getElementById("kpi-grid").innerHTML = cards.map(c =>
      '<div class="kpi-card"><div class="kpi-label">' + esc(c.label) +
      '</div><div class="kpi-value">' + esc(c.val) +
      '</div><div class="kpi-sub">' + esc(c.sub) + "</div></div>"
    ).join("");

    const dist = s.tier_distribution || {};
    const totalLeaves = s.measured_leaf_count || 0;
    const distEl = document.getElementById("dist-bar");
    if (totalLeaves > 0) {
      distEl.innerHTML = TIER_META.map(t => {
        const cnt = dist[t.key] || 0;
        const pct = (cnt / totalLeaves) * 100;
        if (!cnt) return "";
        return '<div class="dist-seg" style="width:' + pct.toFixed(2) + "%;background:" + t.color +
          '" title="' + esc(t.label) + ": " + cnt + '"></div>';
      }).join("");
    } else {
      distEl.innerHTML = '<div class="dist-seg" style="width:100%;background:#e2e8f0" title="暂无已实测叶子"></div>';
    }

    document.getElementById("tab-count-tree").textContent = String(s.measured_leaf_count || 0);
    const totalLogEntries = (DATA.timeline || []).reduce((acc, d) => acc + (d.entries ? d.entries.length : 0), 0);
    document.getElementById("tab-count-trend").textContent = String(totalLogEntries);
    const rq = DATA.review_queue || {};
    const revPaths = new Set();
    for (const it of (rq.items || [])) revPaths.add(it.path);
    for (const it of (rq.weak_leaves || [])) revPaths.add(it.path);
    document.getElementById("tab-count-review").textContent = String(revPaths.size);
  }

  // ---- View 2: Interactive Collapsible Knowledge Tree Heatmap ----
  const treeState = {
    query: "",
    tier: "ALL",
    onlyMeasured: false,
    forceExpand: null
  };

  function leafMatches(leaf, query, tier, onlyMeasured) {
    if (onlyMeasured && !leaf.is_measured) return false;
    if (tier !== "ALL" && leaf.tier !== tier) return false;
    if (!query) return true;
    const q = query.toLowerCase();
    if ((leaf.name || "").toLowerCase().includes(q)) return true;
    if ((leaf.path || "").toLowerCase().includes(q)) return true;
    if ((leaf.misconceptions || []).some(item => String(item).toLowerCase().includes(q))) return true;
    return (leaf.learned_entries || []).some(entry =>
      String(entry.content || "").toLowerCase().includes(q) ||
      String(entry.context || "").toLowerCase().includes(q) ||
      (entry.sources || []).some(source =>
        String(source.label || "").toLowerCase().includes(q) ||
        String(source.ref || "").toLowerCase().includes(q)
      )
    );
  }

  function filterKnowledgeNodes(nodes, query, tier, onlyMeasured) {
    const out = [];
    for (const node of nodes || []) {
      if (node.node_kind === "leaf") {
        if (leafMatches(node, query, tier, onlyMeasured)) out.push(node);
      } else {
        const q = query.toLowerCase();
        const selfMatch = query && ((node.name || "").toLowerCase().includes(q) || (node.path || "").toLowerCase().includes(q));
        const keptChildren = filterKnowledgeNodes(node.children, selfMatch ? "" : query, tier, onlyMeasured);
        if (keptChildren.length > 0 || (selfMatch && tier === "ALL" && !onlyMeasured)) {
          out.push(Object.assign({}, node, { children: keptChildren }));
        }
      }
    }
    return out;
  }

  function renderKnowledgeNodesHtml(nodes, query) {
    return nodes.map(node => {
      if (node.node_kind === "leaf") {
        const hlClass = query ? " highlight" : "";
        const unmeasuredClass = node.is_measured ? "" : " unmeasured";
        const statusTag = node.is_measured
          ? ""
          : '<span class="state-tag estimated">预设</span>';
        const readyTag = node.cooldown_ready ? '<span class="ready-badge">今日可解锁 +10</span>' : "";
        const latestMisconception = (node.misconceptions || []).slice(-1)[0];
        const latestLearned = (node.learned_entries || []).slice(-1)[0];
        const previewHtml = latestMisconception
          ? '<div class="leaf-learning-preview">误区：' + highlightText(latestMisconception, query) + "</div>"
          : (latestLearned
            ? (latestLearned.content
                ? '<div class="leaf-learning-preview">新学内容：' + highlightText(latestLearned.content, query) + "</div>"
                : "") +
              (latestLearned.context
                ? '<div class="leaf-learning-preview">背景：' + highlightText(latestLearned.context, query) + "</div>"
                : "")
            : "");
        return '<div class="leaf-row' + unmeasuredClass + hlClass + '" data-leaf-path="' + esc(node.path) + '">' +
          '<div class="leaf-main"><div class="leaf-name">' + highlightText(node.name, query) + " " + statusTag + "</div>" + previewHtml + "</div>" +
          '<div class="node-right">' + readyTag + scoreBar(node.mastery, node.tier) +
          tierPill(node.mastery, node.tier, node.label) + "</div></div>";
      }
      const collapsedClass = treeState.forceExpand === false ? " collapsed" : "";
      return '<div class="group-box' + collapsedClass + '">' +
        '<div class="node-header" data-toggle="1">' +
        '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
        highlightText(node.name, query) + '</span><span class="state-tag measured">分组 · ' +
        (node.measured_leaf_count || 0) + " 叶</span></div>" +
        '<div class="node-right">' + scoreBar(node.computed_mastery, node.tier) +
        tierPill(node.computed_mastery, node.tier, node.label) + "</div></div>" +
        '<div class="node-children">' + renderKnowledgeNodesHtml(node.children || [], query) + "</div></div>";
    }).join("");
  }

  function renderTree() {
    const root = document.getElementById("tree-root");
    const q = treeState.query.trim();
    const tier = treeState.tier;
    const onlyMeasured = treeState.onlyMeasured;
    const autoOpen = Boolean(q || tier !== "ALL" || treeState.forceExpand === true);

    const discBlocks = [];
    for (const disc of DATA.tree || []) {
      const qLow = q.toLowerCase();
      const discNameMatch = q && (disc.name || "").toLowerCase().includes(qLow);
      const courseBlocks = [];

      for (const course of disc.courses || []) {
        if (onlyMeasured && (course.measured_leaf_count || 0) === 0) continue;
        const courseNameMatch = q && (
          (course.name || "").toLowerCase().includes(qLow) ||
          (course.course_id || "").toLowerCase().includes(qLow)
        );
        const modBlocks = [];
        for (const mod of course.modules || []) {
          if (onlyMeasured && mod.is_prior_only) continue;
          const modNameMatch = q && (mod.name || "").toLowerCase().includes(qLow);
          const effectiveQuery = (discNameMatch || courseNameMatch || modNameMatch) ? "" : q;
          const keptChildren = filterKnowledgeNodes(mod.children || [], effectiveQuery, tier, onlyMeasured);

          const tierOkForEmptyMod = tier === "ALL" || mod.tier === tier;
          const includeMod =
            keptChildren.length > 0 ||
            (!onlyMeasured && tierOkForEmptyMod && (!q || discNameMatch || courseNameMatch || modNameMatch));
          if (!includeMod) continue;

          const modCollapsed = treeState.forceExpand === false
            ? " collapsed"
            : (!autoOpen && mod.is_prior_only ? " collapsed" : "");
          const priorCls = mod.is_prior_only ? " prior-only" : "";
          const stateBadge = mod.is_prior_only
            ? '<span class="state-tag estimated">估算 · 0/' + (mod.total_leaf_count || 0) + " 已实测</span>"
            : '<span class="state-tag measured">已实测 · ' + (mod.measured_leaf_count || 0) + "/" + (mod.total_leaf_count || 0) + "</span>";
          const childrenHtml = keptChildren.length
            ? renderKnowledgeNodesHtml(keptChildren, q)
            : '<div style="font-size:12px;color:var(--text-subtle);padding:4px 6px">暂无具体实测叶子（当前使用模块先验分 ' + esc(mod.prior) + "）</div>";

          modBlocks.push(
            '<div class="module-box' + priorCls + modCollapsed + '">' +
            '<div class="node-header" data-toggle="1">' +
            '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
            highlightText(mod.name, q) + "</span>" + stateBadge + "</div>" +
            '<div class="node-right">' + scoreBar(mod.computed_mastery, mod.tier) +
            tierPill(mod.computed_mastery, mod.tier, mod.label) + "</div></div>" +
            '<div class="node-children">' + childrenHtml + "</div></div>"
          );
        }

        if (!modBlocks.length && (course.modules || []).length === 0 &&
            !onlyMeasured && tier === "ALL" &&
            (!q || discNameMatch || courseNameMatch)) {
          const courseCollapsed = treeState.forceExpand === false ? " collapsed" : "";
          courseBlocks.push(
            '<div class="course-box' + courseCollapsed + '">' +
            '<div class="node-header"><div class="node-left"><span class="node-title">' +
            highlightText(course.name, q) + '</span><span class="state-tag estimated">暂无知识点</span></div>' +
            '<div class="node-right"><span style="font-size:12px;color:var(--text-subtle)">暂无归入的零散知识点</span></div></div></div>'
          );
        }
        if (!modBlocks.length) continue;
        const courseCollapsed = treeState.forceExpand === false ? " collapsed" : "";
        const modeTag = course.ceiling_mode === "ebbinghaus"
          ? '<span class="mode-tag mode-ebbinghaus">遗忘曲线</span>'
          : '<span class="mode-tag mode-full">冷启动置顶 100</span>';
        courseBlocks.push(
          '<div class="course-box' + courseCollapsed + '">' +
          '<div class="node-header" data-toggle="1">' +
          '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
          highlightText(course.name, q) + "</span>" + modeTag +
          '<span style="font-size:12px;color:var(--text-subtle)">' + (course.measured_leaf_count || 0) + " 实测叶</span></div>" +
          '<div class="node-right">' + scoreBar(course.computed_mastery, course.tier) +
          tierPill(course.computed_mastery, course.tier, course.label) + "</div></div>" +
          '<div class="node-children">' + modBlocks.join("") + "</div></div>"
        );
      }

      if (!courseBlocks.length) continue;

      const discCollapsed = treeState.forceExpand === false
        ? " collapsed"
        : (!autoOpen && (disc.total_leaf_count || 0) === 0 ? " collapsed" : "");
      discBlocks.push(
        '<div class="disc-card' + discCollapsed + '">' +
        '<div class="node-header" data-toggle="1">' +
        '<div class="node-left"><span class="chevron">▾</span><span class="node-title" style="font-size:16px">' +
        highlightText(disc.name, q) + '</span><span style="font-size:12px;color:var(--text-subtle)">' +
        (disc.course_count || 0) + " 门课 · " + (disc.measured_leaf_count || 0) + " 实测叶</span></div>" +
        '<div class="node-right">' + scoreBar(disc.mastery, disc.tier) +
        tierPill(disc.mastery, disc.tier, disc.label) + "</div></div>" +
        '<div class="node-children">' + courseBlocks.join("") + "</div></div>"
      );
    }

    if (!discBlocks.length) {
      root.innerHTML = '<div class="empty-state">暂无匹配的知识树节点。可尝试清空搜索条件或运行 <code>python3 scripts/init_skills.py</code> / <code>knowtree update</code>。</div>';
      return;
    }
    root.innerHTML = discBlocks.join("");
  }

  function renderTierChips() {
    const el = document.getElementById("tier-filter-chips");
    const items = [{ key: "ALL", label: "全部档位" }].concat(
      TIER_META.map(t => ({ key: t.key, label: t.range + " " + t.label }))
    );
    el.innerHTML = items.map(it =>
      '<button class="btn' + (treeState.tier === it.key ? " active" : "") +
      '" data-tier="' + it.key + '">' + esc(it.label) + "</button>"
    ).join("");
  }

  // ---- Leaf Detail Drawer ----
  function openLeafDrawer(path) {
    const leaf = leafIndex.get(path);
    if (!leaf) return;
    document.getElementById("drawer-breadcrumb").textContent =
      (leaf.discipline || "") + " / " + (leaf.course_name || "") + " · " + leaf.path;
    document.getElementById("drawer-title").textContent = leaf.name;

    let ceilingHtml = "";
    if (leaf.ceiling_mode === "full") {
      ceilingHtml =
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
        '<span class="mode-tag mode-full">冷启动置顶 100</span>' +
        '<span style="font-size:13px;color:var(--text-muted)">上限固定 100（stage 10/10），不受遗忘曲线冷却限制（仍受单日每节点 +10 防刷约束）。</span></div>';
    } else {
      const cells = [];
      for (let st = 1; st <= 10; st++) {
        const val = st * 10;
        const cls = val <= leaf.mastery ? " filled" : (st <= leaf.stage ? " unlocked" : "");
        cells.push('<div class="stage-cell' + cls + '">' + val + "</div>");
      }
      let statusLine = "";
      if (leaf.mastery >= 100) {
        statusLine = "已达成 100 精通！";
      } else if (leaf.mastery < leaf.ceiling) {
        statusLine = "当前低于已解锁上限 " + leaf.ceiling + "：每日巩固可 +10 快速恢复（到达上限后再走遗忘曲线冷却）" +
          (leaf.next_eligible_date ? "，下次可巩固日期：" + leaf.next_eligible_date : "。");
      } else if (leaf.cooldown_ready) {
        statusLine = "冷却已到期：今日巩固即可解锁下一档 " + Math.min(100, leaf.mastery + 10) + "！";
      } else if (leaf.last_applied_date == null) {
        statusLine = "尚未锚定冷却起点：首次对话暴露或准确运用后将自动以当天为起点。";
      } else if (leaf.next_eligible_date) {
        statusLine = "下次可提分日期：" + leaf.next_eligible_date +
          (leaf.days_until_eligible != null ? "（倒计时 " + leaf.days_until_eligible + " 天）" : "");
      }
      ceilingHtml =
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
        '<span class="mode-tag mode-ebbinghaus">遗忘曲线 10 → 100</span>' +
        '<span style="font-size:13px;color:var(--text-muted)">当前上限 ' + esc(leaf.ceiling) +
        "（stage " + esc(leaf.stage) + "/10）</span></div>" +
        '<div class="stage-grid">' + cells.join("") + "</div>" +
        '<div style="font-size:12px;color:var(--text-muted)">' + esc(statusLine) + "</div>";
    }

    const misconceptions = leaf.misconceptions || [];
    const misconceptionsHtml = misconceptions.length
      ? '<ul class="misconception-list">' + misconceptions.map(item => "<li>" + esc(item) + "</li>").join("") + "</ul>"
      : '<div style="font-size:13px;color:var(--text-subtle)">暂无历史误区记录。</div>';
    const learnedEntries = leaf.learned_entries || [];
    const learnedHtml = learnedEntries.length
      ? learnedEntries.slice().reverse().map(entry => {
          const sources = entry.sources || [];
          const sourceHtml = sources.map(source => {
            if (source.exists === false) {
              return '<span class="source-missing">' + esc(source.label) + "（本地文件已移除）</span>";
            }
            if (!safeSourceHref(source.href)) {
              return '<span class="source-missing">' + esc(source.label) + "（来源链接不安全）</span>";
            }
            return '<a class="source-link" href="' + esc(source.href) + '" target="_blank" rel="noopener noreferrer">' +
              esc(source.label) + "</a>";
          }).join(" · ");
          const context = entry.context || "";
          const backgroundHtml = context || sources.length
            ? '<div class="learning-line">背景：' + esc(context) +
              (sourceHtml ? (context ? "（附件：" : "") + sourceHtml + (context ? "）" : "") : "") +
              "</div>"
            : "";
          return '<div class="timeline-item"><div>' +
            '<div style="font-size:12px;color:var(--text-muted)">' + esc(entry.at) + "</div>" +
            (entry.content ? '<div class="learning-line">新学内容：' + esc(entry.content) + "</div>" : "") +
            backgroundHtml + "</div></div>";
        }).join("")
      : '<div style="font-size:13px;color:var(--text-subtle)">暂无新学内容记录。</div>';

    const hist = leaf.history || [];
    const histHtml = hist.length
      ? hist.slice().reverse().map(h => {
          const delta = Number(h.delta) || 0;
          const dCls = delta > 0 ? "delta-pos" : (delta < 0 ? "delta-neg" : "delta-zero");
          const dTxt = delta > 0 ? ("+" + delta) : String(delta);
          const tag = h.status === "skipped"
            ? ("skipped: " + (h.skip_reason || ""))
            : (h.signal || h.source || "");
          return '<div class="timeline-item sig-' + esc(h.status === "skipped" ? "skipped" : (h.signal || h.source)) + '">' +
            '<div><div style="font-weight:600">' + esc(formatDateTimeMinute(h.timestamp, h.date)) + " · " + esc(tag) + "</div>" +
            (h.note ? '<div style="color:var(--text-muted);margin-top:2px">' + esc(h.note) + "</div>" : "") +
            '</div><span class="delta-pill ' + dCls + '">' + esc(h.before) + " → " + esc(h.after) + " (" + esc(dTxt) + ")</span></div>";
        }).join("")
      : '<div style="font-size:13px;color:var(--text-subtle)">暂无变更轨迹记录。</div>';

    document.getElementById("drawer-body").innerHTML =
      '<div class="drawer-score-row"><div class="drawer-big-score">' + esc(leaf.mastery) + "</div>" +
      tierPill(leaf.mastery, leaf.tier, leaf.label) + "</div>" +
      '<div style="font-size:12px;color:var(--text-muted);display:flex;gap:14px;flex-wrap:wrap">' +
      "<span>实测次数：" + esc(leaf.evidence_count) + "</span>" +
      "<span>上次巩固：" + esc(leaf.last_applied_date || "无") + "</span>" +
      "<span>最近出现：" + esc(leaf.last_seen_at || "无") + "</span></div>" +
      '<div class="drawer-section"><h3>上限策略与解锁进度</h3>' + ceilingHtml + "</div>" +
      '<div class="drawer-section"><h3>历史误区</h3>' + misconceptionsHtml + "</div>" +
      '<div class="drawer-section"><h3>新学内容与背景</h3>' + learnedHtml + "</div>" +
      '<div class="drawer-section"><h3>节点专属变更轨迹</h3>' + histHtml + "</div>";

    document.getElementById("drawer-backdrop").classList.add("open");
    const drawer = document.getElementById("leaf-drawer");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
  }

  function closeLeafDrawer() {
    document.getElementById("drawer-backdrop").classList.remove("open");
    const drawer = document.getElementById("leaf-drawer");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
  }

  // ---- View 3: Daily Evolution Trend SVG & Grouped Changelog Timeline ----
  let timelineFilter = "ALL";

  function renderTrendChart() {
    const wrap = document.getElementById("trend-chart");
    const days = DATA.daily_trend || [];
    if (!days.length) {
      wrap.innerHTML = '<div class="empty-state">暂无按天变更趋势数据。</div>';
      return;
    }
    const visibleDays = days.slice(-30);
    const barGroupW = 42;
    const padL = 36, padR = 16, padT = 16, padB = 34;
    const width = Math.max(540, padL + padR + visibleDays.length * barGroupW);
    const height = 210;
    const plotH = height - padT - padB;

    let maxVal = 1;
    for (const d of visibleDays) {
      const m = Math.max(
        d.created_nodes || 0,
        d.applied_gains || 0,
        (d.misconceptions || 0) + (d.unfamiliars || 0)
      );
      if (m > maxVal) maxVal = m;
    }

    const gridLines = [];
    const ticks = Math.min(4, maxVal);
    for (let i = 0; i <= ticks; i++) {
      const val = Math.round((maxVal * i) / ticks);
      const y = padT + plotH - (val / maxVal) * plotH;
      gridLines.push(
        '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (width - padR) + '" y2="' + y.toFixed(1) +
        '" stroke="#e2e8f0" stroke-dasharray="3,3" />' +
        '<text x="' + (padL - 6) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" font-size="11" fill="#64748b">' + val + "</text>"
      );
    }

    const bars = [];
    const bw = 9;
    visibleDays.forEach((d, idx) => {
      const gx = padL + idx * barGroupW + 6;
      const series = [
        { val: d.created_nodes || 0, color: "#0ea5e9", name: "新增" },
        { val: d.applied_gains || 0, color: "#10b981", name: "提分" },
        { val: (d.misconceptions || 0) + (d.unfamiliars || 0), color: "#ef4444", name: "误区/陌生" }
      ];
      series.forEach((s, si) => {
        const h = (s.val / maxVal) * plotH;
        const y = padT + plotH - h;
        bars.push(
          '<rect x="' + (gx + si * (bw + 2)) + '" y="' + y.toFixed(1) + '" width="' + bw + '" height="' + h.toFixed(1) +
          '" rx="2" fill="' + s.color + '"><title>' + esc(d.date + " " + s.name + ": " + s.val) + "</title></rect>"
        );
      });
      const shortDate = (d.date || "").slice(5);
      bars.push(
        '<text x="' + (gx + 15) + '" y="' + (height - 10) + '" text-anchor="middle" font-size="10" fill="#64748b">' +
        esc(shortDate) + "</text>"
      );
    });

    wrap.innerHTML =
      '<svg width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="每日演化趋势图">' +
      gridLines.join("") + bars.join("") + "</svg>";
  }

  function renderTimeline() {
    const chipsEl = document.getElementById("timeline-filter-chips");
    const filters = [
      { key: "ALL", label: "全部记录" },
      { key: "applied", label: "提分 (applied)" },
      { key: "exposed", label: "导读涉猎 (exposed)" },
      { key: "negative", label: "误区 / 陌生" },
      { key: "manual", label: "人工纠偏" },
      { key: "skipped", label: "冷却 / 防刷跳过" }
    ];
    chipsEl.innerHTML = filters.map(f =>
      '<button class="btn' + (timelineFilter === f.key ? " active" : "") +
      '" data-tl-filter="' + f.key + '">' + esc(f.label) + "</button>"
    ).join("");

    const root = document.getElementById("timeline-root");
    const days = DATA.timeline || [];
    const blocks = [];

    for (const day of days) {
      const filtered = (day.entries || []).filter(e => {
        if (timelineFilter === "ALL") return true;
        if (timelineFilter === "skipped") return e.status === "skipped";
        if (timelineFilter === "manual") return e.source === "manual";
        if (timelineFilter === "applied") return e.signal === "applied" && e.status === "applied";
        if (timelineFilter === "exposed") return e.signal === "exposed";
        if (timelineFilter === "negative") return e.signal === "misconception" || e.signal === "unfamiliar";
        return true;
      });
      if (!filtered.length) continue;

      const s = day.summary || {};
      const net = Number(s.net_delta) || 0;
      const itemsHtml = filtered.map(e => {
        const delta = Number(e.delta) || 0;
        const dCls = delta > 0 ? "delta-pos" : (delta < 0 ? "delta-neg" : "delta-zero");
        const dTxt = delta > 0 ? ("+" + delta) : String(delta);
        const clsTag = e.status === "skipped" ? "skipped" : (e.signal || e.source || "manual");
        const tagText = e.status === "skipped"
          ? ("跳过：" + (e.skip_reason || ""))
          : (e.signal || (e.source === "manual" ? "手动纠偏" : e.source));
        const redirText = e.redirected_from ? "（由 " + e.redirected_from + " 自动落至基础概念）" : "";
        const canOpen = leafIndex.has(e.resolved_path);
        return '<div class="timeline-item sig-' + esc(clsTag) + '"' +
          (canOpen ? ' style="cursor:pointer" data-leaf-path="' + esc(e.resolved_path) + '"' : "") + ">" +
          '<div><div style="font-weight:600">' + esc(e.resolved_path) +
          ' <span style="font-weight:400;color:var(--text-subtle)">· ' + esc(tagText) + esc(redirText) +
          (formatTimeMinute(e.timestamp) ? " · " + esc(formatTimeMinute(e.timestamp)) : "") + "</span></div>" +
          (e.learned ? '<div class="learning-line">新学内容：' + esc(e.learned) + "</div>" : "") +
          (e.context ? '<div class="learning-line">背景：' + esc(e.context) + "</div>" : "") +
          (e.note ? '<div style="color:var(--text-muted);margin-top:4px">' + esc(e.note) + "</div>" : "") +
          '</div><span class="delta-pill ' + dCls + '">' + esc(e.before) + " → " + esc(e.after) + " (" + esc(dTxt) + ")</span></div>";
      }).join("");

      blocks.push(
        '<div class="timeline-day"><div class="timeline-day-header"><span>' + esc(day.date) +
        '</span><span style="font-weight:500;color:var(--text-muted)">新增 ' + (s.created_nodes || 0) +
        " · 提分 " + (s.applied_gains || 0) + " · 涉猎 " + (s.exposures || 0) + " · 误区/陌生 " + ((s.misconceptions || 0) + (s.unfamiliars || 0)) +
        " · 净变化 " + (net >= 0 ? ("+" + net) : String(net)) + "</span></div>" + itemsHtml + "</div>"
      );
    }

    root.innerHTML = blocks.length
      ? blocks.join("")
      : '<div class="empty-state">当前筛选条件下暂无变更记录。</div>';
  }

  // ---- View 4: Pending Consolidation & Forgetting-Curve Unlock Queue ----
  let reviewFilter = "ALL";

  function renderReviewQueue() {
    const rq = DATA.review_queue || {};
    const ebbReady = rq.items || [];
    const misLeaves = rq.weak_leaves || [];

    const weakPool = misLeaves;

    // Deduplicated ALL pool
    const allMap = new Map();
    for (const item of ebbReady) allMap.set(item.path, item);
    for (const item of weakPool) {
      if (!allMap.has(item.path)) allMap.set(item.path, item);
    }
    const allPool = Array.from(allMap.values());

    const chips = [
      { key: "ALL", label: "全部待关注 (" + allPool.length + ")" },
      { key: "EBBINGHAUS_READY", label: "遗忘曲线到期可解锁 +10 (" + ebbReady.length + ")" },
      { key: "WEAK", label: "历史误区与薄弱点 (" + weakPool.length + ")" }
    ];
    document.getElementById("review-filter-chips").innerHTML = chips.map(c =>
      '<button class="btn' + (reviewFilter === c.key ? " active" : "") +
      '" data-rev-filter="' + c.key + '">' + esc(c.label) + "</button>"
    ).join("");

    const list = reviewFilter === "EBBINGHAUS_READY" ? ebbReady : (reviewFilter === "WEAK" ? weakPool : allPool);
    const root = document.getElementById("review-root");
    if (!list.length) {
      root.innerHTML = '<div class="empty-state">当前分类下暂无待复习或可解锁节点 🎉</div>';
      return;
    }

    root.innerHTML = list.map(item => {
      const badges = [];
      if (item.unlock_target_mastery != null) {
        badges.push('<span class="ready-badge">遗忘曲线到期 → 可解锁 ' + esc(item.unlock_target_mastery) + "</span>");
      }
      const noteTxt = item.misconceptions && item.misconceptions.length
        ? '<div class="leaf-learning-preview">误区：' + esc(item.misconceptions[item.misconceptions.length - 1]) + "</div>"
        : "";
      return '<div class="review-item" data-leaf-path="' + esc(item.path) + '">' +
        '<div class="leaf-main"><div class="leaf-name">' + esc(item.path) + "</div>" + noteTxt + "</div>" +
        '<div class="node-right">' + badges.join("") + tierPill(item.mastery, item.tier, item.label) + "</div></div>";
    }).join("");
  }

  // ---- Event Wiring ----
  document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("panel-" + btn.dataset.tab).classList.add("active");
    });
  });

  document.getElementById("tree-search").addEventListener("input", e => {
    treeState.query = e.target.value;
    treeState.forceExpand = null;
    renderTree();
  });
  document.getElementById("only-measured").addEventListener("change", e => {
    treeState.onlyMeasured = e.target.checked;
    renderTree();
  });
  document.getElementById("btn-expand-all").addEventListener("click", () => {
    treeState.forceExpand = true;
    renderTree();
  });
  document.getElementById("btn-collapse-all").addEventListener("click", () => {
    treeState.forceExpand = false;
    renderTree();
  });

  document.getElementById("tier-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-tier]");
    if (!btn) return;
    treeState.tier = btn.dataset.tier;
    renderTierChips();
    renderTree();
  });

  document.getElementById("timeline-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-tl-filter]");
    if (!btn) return;
    timelineFilter = btn.dataset.tlFilter;
    renderTimeline();
  });

  document.getElementById("review-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-rev-filter]");
    if (!btn) return;
    reviewFilter = btn.dataset.revFilter;
    renderReviewQueue();
  });

  document.addEventListener("click", e => {
    const leafEl = e.target.closest("[data-leaf-path]");
    if (leafEl) {
      openLeafDrawer(leafEl.dataset.leafPath);
      return;
    }
    const header = e.target.closest('[data-toggle="1"]');
    if (header && header.parentElement) {
      header.parentElement.classList.toggle("collapsed");
    }
  });

  document.getElementById("drawer-close").addEventListener("click", closeLeafDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeLeafDrawer);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeLeafDrawer();
  });

  // Initial render
  renderOverview();
  renderTierChips();
  renderTree();
  renderTrendChart();
  renderTimeline();
  renderReviewQueue();
})();
</script>
</body>
</html>
"""


def render_dashboard_html(data: dict[str, Any]) -> str:
    """Render a self-contained static HTML dashboard embedding `data`."""
    safe_json = _safe_json_for_script(data)
    return _HTML_TEMPLATE.replace("__KNOWTREE_DATA_JSON__", safe_json, 1)


def export_dashboard(
    store: KnowTreeStore,
    output_path: Path | str = "dashboard.html",
    *,
    today: date | str | None = None,
    now_iso: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Build dashboard data from `store` and atomically write a standalone HTML file."""
    data = build_dashboard_data(
        store,
        today=today,
        now_iso=now_iso,
        output_dir=Path(output_path).expanduser().resolve().parent,
    )
    html = render_dashboard_html(data)
    target = Path(output_path).expanduser()
    atomic_write_text(target, html)
    return target, data


def open_in_browser(path: Path) -> bool:
    """Open a generated dashboard with the platform browser launcher."""
    resolved = path.resolve()
    if sys.platform == "darwin":
        if subprocess.run(["open", str(resolved)], check=False).returncode == 0:
            return True
    elif sys.platform.startswith("linux"):
        if subprocess.run(["xdg-open", str(resolved)], check=False).returncode == 0:
            return True
    return bool(webbrowser.open(resolved.as_uri()))
