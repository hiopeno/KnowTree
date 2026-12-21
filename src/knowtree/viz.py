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
- View 5: Offline frontier briefing snapshots with source health and reading prompts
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

from knowtree.briefings import load_recent_briefings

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
        "briefings": load_recent_briefings(store.briefings_dir, limit=30),
    }


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>KnowTree · 个人动态知识树看板</title>
<style>
/* Offline research workspace */
:root {
  --bg: #f5f6f8;
  --surface: #ffffff;
  --surface-alt: #f8f9fb;
  --surface-hover: #f1f4f9;
  --border: #e5e8ef;
  --border-strong: #cfd6e4;
  --text: #111827;
  --text-muted: #4b5563;
  --text-subtle: #6b7280;
  --accent: #2563eb;
  --accent-soft: #eff6ff;
  --accent-border: #bfdbfe;
  --tier-none-fg: #526174;
  --tier-none-bg: #f1f5f9;
  --tier-none-bar: #94a3b8;
  --tier-vague-fg: #b54746;
  --tier-vague-bg: #fef2f2;
  --tier-vague-bar: #dd7670;
  --tier-moderate-fg: #9a631c;
  --tier-moderate-bg: #fff8eb;
  --tier-moderate-bar: #dca64a;
  --tier-familiar-fg: #337c9e;
  --tier-familiar-bg: #eef7fb;
  --tier-familiar-bar: #59a3c5;
  --tier-proficient-fg: #287b64;
  --tier-proficient-bg: #eef8f3;
  --tier-proficient-bar: #52a88b;
  --tier-mastered-fg: #8b701e;
  --tier-mastered-bg: #fbf8e9;
  --tier-mastered-bar: #c5ad52;
  --radius-lg: 16px;
  --radius: 12px;
  --radius-sm: 8px;
  --shadow-sm: 0 1px 3px rgba(22, 34, 55, 0.035);
  --shadow: 0 4px 20px rgba(22, 34, 55, 0.045);
  --shadow-drawer: -12px 0 48px rgba(22, 34, 55, 0.12);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  font-feature-settings: "kern", "tnum";
  font-variant-numeric: tabular-nums;
  -webkit-font-smoothing: antialiased;
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
}
button, input { font: inherit; }
button { transition: background 0.18s, color 0.18s, border-color 0.18s; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
h1, h2, h3, .leaf-name, .node-title, .learning-line, .timeline-item, .history-item { overflow-wrap: anywhere; }
.container { max-width: 1400px; margin: 0 auto; padding: 32px 28px 72px; }
header.topbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 28px; }
.brand h1 { margin: 0; font-size: 25px; letter-spacing: -0.04em; display: flex; align-items: center; gap: 10px; }
.brand-icon { width: 24px; height: 24px; color: var(--accent); flex-shrink: 0; }
.brand-badge { font-size: 12px; font-weight: 500; color: var(--text-subtle); letter-spacing: 0.02em; }
.user-meta { font-size: 12px; color: var(--text-subtle); margin-top: 6px; }
.legend-bar { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; align-items: center; }
.tier-pill { display: inline-flex; align-items: center; justify-content: center; gap: 5px; font-size: 12px; font-weight: 600; padding: 3px 9px; border-radius: 999px; border: 1px solid transparent; white-space: nowrap; }
.tier-dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; }
.tier-NONE { background: var(--tier-none-bg); color: var(--tier-none-fg); border-color: #e0e6ed; }
.tier-NONE .tier-dot { background: var(--tier-none-bar); }
.tier-VAGUE { background: var(--tier-vague-bg); color: var(--tier-vague-fg); border-color: #f3d5d2; }
.tier-VAGUE .tier-dot { background: var(--tier-vague-bar); }
.tier-MODERATE { background: var(--tier-moderate-bg); color: var(--tier-moderate-fg); border-color: #efe1c2; }
.tier-MODERATE .tier-dot { background: var(--tier-moderate-bar); }
.tier-FAMILIAR { background: var(--tier-familiar-bg); color: var(--tier-familiar-fg); border-color: #d4e8ef; }
.tier-FAMILIAR .tier-dot { background: var(--tier-familiar-bar); }
.tier-PROFICIENT { background: var(--tier-proficient-bg); color: var(--tier-proficient-fg); border-color: #d5eade; }
.tier-PROFICIENT .tier-dot { background: var(--tier-proficient-bar); }
.tier-MASTERED { background: var(--tier-mastered-bg); color: var(--tier-mastered-fg); border-color: #ebe2ba; }
.tier-MASTERED .tier-dot { background: var(--tier-mastered-bar); }
.kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }
.kpi-card { background: var(--surface); border: 1px solid var(--border); border-top: 2px solid var(--accent-border); border-radius: var(--radius); padding: 18px 20px; box-shadow: var(--shadow-sm); transition: box-shadow 0.2s; }
.kpi-card:hover { box-shadow: var(--shadow); }
.kpi-label { font-size: 12px; font-weight: 500; color: var(--text-subtle); letter-spacing: 0.02em; }
.kpi-value { font-size: 32px; font-weight: 700; letter-spacing: -0.035em; margin-top: 6px; line-height: 1.3; }
.kpi-sub { font-size: 11px; color: var(--text-subtle); margin-top: 8px; }
.dist-bar { display: flex; gap: 2px; height: 7px; border-radius: 999px; overflow: hidden; background: var(--border); margin-bottom: 28px; }
.dist-seg { height: 100%; min-width: 0; flex-shrink: 1; border-radius: 2px; transition: width 0.25s; }
.tabs { display: flex; gap: 8px; border-bottom: 1px solid var(--border); margin-bottom: 20px; flex-wrap: wrap; }
.tab-btn { appearance: none; background: transparent; border: none; border-bottom: 2px solid transparent; padding: 12px 16px; font-size: 14px; font-weight: 600; color: var(--text-subtle); cursor: pointer; margin-bottom: -1px; }
.tab-btn:hover { color: var(--text); background: var(--surface-hover); }
.tab-btn.active { color: var(--accent); border-bottom-color: var(--accent); }
.tab-count { font-size: 11px; padding: 2px 6px; border-radius: 5px; background: var(--surface-alt); margin-left: 8px; color: var(--text-muted); }
.tab-btn.active .tab-count { background: var(--accent-soft); color: var(--accent); }
.panel { display: none; }
.panel.active { display: block; }
.toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 14px; background: var(--surface); padding: 14px; border-radius: var(--radius); border: 1px solid var(--border); }
.search-wrap { position: relative; display: flex; flex: 1 1 300px; }
.search-icon { position: absolute; left: 12px; top: 9px; width: 18px; height: 18px; color: var(--text-subtle); pointer-events: none; }
.search-input { width: 100%; min-width: 0; height: 36px; padding: 7px 12px 7px 38px; border-radius: var(--radius-sm); border: 1px solid var(--border); font-size: 13px; background: var(--surface-alt); color: var(--text); outline: none; }
.search-input:focus { border-color: var(--accent-border); background: white; box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08); }
.btn { height: 36px; padding: 6px 12px; border-radius: var(--radius-sm); border: 1px solid var(--border); background: var(--surface); color: var(--text-muted); font-size: 12px; font-weight: 500; cursor: pointer; }
.btn:hover { background: var(--surface-hover); border-color: var(--border-strong); }
.btn.active { background: var(--text); border-color: var(--text); color: white; }
.toggle-label { display: inline-flex; height: 36px; align-items: center; gap: 6px; font-size: 12px; color: var(--text-muted); cursor: pointer; user-select: none; }
.toggle-label input { accent-color: var(--accent); }
.filter-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 18px; }
.filter-chips .btn { height: 30px; border-radius: 999px; background: var(--surface-alt); }
.filter-chips .btn.active { background: var(--text); }
.tree-root { display: flex; flex-direction: column; gap: 18px; }
.disc-card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; box-shadow: var(--shadow); overflow: hidden; }
.node-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 16px 18px; cursor: pointer; user-select: none; border-radius: var(--radius-sm); }
.node-header:hover { background: var(--surface-hover); }
.node-left { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
.chevron { display: inline-block; width: 16px; text-align: center; color: var(--text-subtle); font-size: 12px; transition: transform 0.18s; }
.collapsed > .node-header .chevron { transform: rotate(-90deg); }
.collapsed > .node-children { display: none; }
.node-title { font-weight: 600; font-size: 15px; }
.node-right { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; gap: 8px; flex-shrink: 0; }
.node-right .tier-pill { min-width: 104px; }
.score-bar-wrap { display: inline-block; width: 80px; height: 6px; border-radius: 999px; background: var(--border); overflow: hidden; }
.score-bar-fill { display: block; height: 100%; border-radius: 999px; }
.node-children { padding: 0 14px 14px 24px; display: flex; flex-direction: column; gap: 10px; }
.course-box { border: 1px solid var(--border); border-radius: var(--radius); background: #fafbfd; }
.course-box > .node-header { padding: 12px; }
.mode-tag { font-size: 11px; font-weight: 500; padding: 2px 7px; border-radius: 4px; background: var(--surface-alt); color: var(--text-subtle); }
.mode-tag.mode-ebbinghaus { background: #f0f3f8; color: #536582; }
.mode-tag.mode-full { background: #edf5ef; color: #497254; }
.module-box { border-top: 1px solid var(--border); background: transparent; }
.module-box.prior-only { border-top-style: dashed; border-color: var(--border-strong); }
.module-box > .node-header { padding: 10px 8px; }
.state-tag { font-size: 10px; font-weight: 500; padding: 1px 5px; border-radius: 4px; }
.state-tag.measured { background: #edf5ef; color: #497254; }
.state-tag.estimated { background: var(--surface-alt); color: var(--text-subtle); border: 1px dashed var(--border-strong); }
.group-box { border: 1px solid var(--border); border-radius: var(--radius-sm); background: transparent; }
.group-box > .node-header { padding: 8px 12px; }
.group-box > .node-header .node-title { font-size: 14px; }
.group-box > .node-children { margin: 0 12px 10px 18px; padding: 4px 0 2px 12px; border-left: 2px solid var(--border-strong); }
.leaf-row { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 10px 14px; border-radius: var(--radius-sm); border: 1px solid var(--border); background: var(--surface); cursor: pointer; transition: background 0.18s, border-color 0.18s, transform 0.18s; }
.leaf-row:hover { border-color: var(--accent-border); background: var(--surface-hover); box-shadow: inset 3px 0 var(--accent); transform: translateX(2px); }
.leaf-row.unmeasured { border-style: dashed; background: #fcfcfd; }
.leaf-row.highlight { border-color: #dca64a; background: #fff8eb; }
.leaf-main { flex: 1; min-width: 0; }
.leaf-name { font-size: 14px; font-weight: 600; }
.leaf-learning-preview { font-size: 12px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ready-badge { font-size: 11px; font-weight: 600; padding: 3px 7px; border-radius: 5px; background: #edf7f1; color: #397553; }
.highlight-mark { background: #f5e9b0; padding: 0 2px; border-radius: 3px; }
.card-section { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 22px; box-shadow: var(--shadow); margin-bottom: 20px; }
.card-section h2 { margin: 0 0 16px; font-size: 16px; }
.chart-wrap { width: 100%; overflow-x: auto; }
.chart-legend { display: flex; gap: 18px; font-size: 12px; color: var(--text-muted); margin-bottom: 16px; flex-wrap: wrap; }
.legend-swatch { width: 8px; height: 8px; border-radius: 3px; display: inline-block; margin-right: 6px; }
.timeline-day { margin-bottom: 24px; }
.timeline-day-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; padding: 12px 14px; background: var(--surface-alt); border: 1px solid var(--border); border-radius: var(--radius-sm); font-size: 13px; font-weight: 600; margin-bottom: 10px; }
.timeline-item { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; padding: 12px 14px; border: 1px solid var(--border); border-left: 3px solid var(--border-strong); margin-bottom: 8px; background: var(--surface); border-radius: var(--radius-sm); font-size: 13px; }
.timeline-item > div { flex: 1; min-width: 0; }
.timeline-item.sig-applied, .history-item.sig-applied { border-left-color: #52a88b; }
.timeline-item.sig-exposed, .history-item.sig-exposed { border-left-color: #59a3c5; }
.timeline-item.sig-misconception, .history-item.sig-misconception { border-left-color: #dd7670; }
.timeline-item.sig-unfamiliar, .history-item.sig-unfamiliar { border-left-color: #dca64a; }
.timeline-item.sig-manual, .history-item.sig-manual { border-left-color: #8490b2; }
.timeline-item.sig-skipped, .history-item.sig-skipped { border-left-color: #94a3b8; }
.delta-pill { display: inline-block; flex-shrink: 0; align-self: flex-start; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; font-weight: 600; padding: 3px 8px; border-radius: 6px; white-space: nowrap; }
.delta-pos { background: #edf7f1; color: #397553; }
.delta-neg { background: #fcf0ef; color: #a34c45; }
.delta-zero { background: #f1f4f7; color: #627084; }
.review-list { display: flex; flex-direction: column; gap: 10px; }
.review-item { display: flex; justify-content: space-between; align-items: center; gap: 14px; padding: 16px; border-radius: var(--radius); border: 1px solid var(--border); background: var(--surface); cursor: pointer; }
.review-item:hover { border-color: var(--accent-border); background: var(--surface-hover); }
.review-breadcrumb { color: var(--text-subtle); font-size: 11px; margin-bottom: 4px; overflow-wrap: anywhere; }
.empty-state { text-align: center; padding: 40px 24px; color: var(--text-subtle); background: var(--surface); border: 1px dashed var(--border-strong); border-radius: var(--radius); font-size: 14px; }
/* Detail Drawer */
.drawer-backdrop { position: fixed; inset: 0; background: rgba(17, 24, 39, 0.28); backdrop-filter: blur(4px); opacity: 0; pointer-events: none; transition: opacity 0.2s; z-index: 40; }
.drawer-backdrop.open { opacity: 1; pointer-events: auto; }
aside.drawer { position: fixed; top: 0; right: 0; height: 100dvh; width: min(580px, 94vw); background: var(--surface); box-shadow: var(--shadow-drawer); transform: translateX(102%); transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1); z-index: 50; display: flex; flex-direction: column; }
aside.drawer.open { transform: translateX(0); }
.drawer-head { padding: 24px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }
.drawer-head > div { min-width: 0; }
#drawer-breadcrumb { font-size: 12px; color: var(--text-subtle); overflow-wrap: anywhere; }
#drawer-title { margin: 8px 0 0; font-size: 20px; font-weight: 700; line-height: 1.35; }
.drawer-close { border: 1px solid var(--border); background: var(--surface-alt); border-radius: var(--radius-sm); width: 34px; height: 34px; font-size: 20px; cursor: pointer; flex-shrink: 0; }
.drawer-close:hover { background: var(--surface-hover); color: var(--accent); }
.drawer-body { padding: 24px 24px 36px; overflow-y: auto; flex: 1; scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; }
.drawer-body::-webkit-scrollbar { width: 5px; }
.drawer-body::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 6px; }
.drawer-hero { background: var(--surface-alt); border: 1px solid var(--border); border-radius: var(--radius); padding: 16px 18px; }
.drawer-hero-top { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.drawer-big-score { font-size: 44px; font-weight: 700; letter-spacing: -0.04em; line-height: 1; }
.drawer-score-total { font-size: 14px; color: var(--text-subtle); font-weight: 400; letter-spacing: normal; margin-left: 6px; }
.drawer-progress { display: flex; margin-bottom: 16px; }
.drawer-progress .score-bar-wrap { width: 100%; height: 6px; }
.drawer-meta-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.drawer-meta { padding: 10px 8px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface); min-width: 0; }
.drawer-meta-label { display: block; font-size: 11px; color: var(--text-subtle); margin-bottom: 4px; }
.drawer-meta-value { display: block; font-size: 12px; font-weight: 500; overflow-wrap: anywhere; }
.drawer-section { margin-top: 26px; }
.drawer-section h3 { margin: 0 0 12px; font-size: 13px; color: var(--text-muted); font-weight: 600; letter-spacing: 0.02em; }
.ceiling-heading { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); }
.drawer-callout { padding: 9px 12px; margin-top: 10px; font-size: 12px; border-radius: var(--radius-sm); background: var(--surface-alt); color: var(--text-muted); line-height: 1.65; }
.drawer-callout.ready { background: #edf7f1; color: #397553; }
.stage-grid { display: grid; grid-template-columns: repeat(10, 1fr); gap: 5px; margin: 12px 0 6px; }
.stage-cell { height: 28px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 600; background: var(--surface-alt); color: #98a2b3; border: 1px solid var(--border); }
.stage-cell.unlocked { background: var(--accent-soft); color: var(--accent); border-color: var(--accent-border); }
.stage-cell.filled { background: var(--accent); color: white; border-color: var(--accent); }
.misconception-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.misconception-item { background: #fef2f2; border: 1px solid #fecaca; border-left: 3px solid #ef4444; border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.6; }
.drawer-empty { padding: 12px 14px; color: var(--text-subtle); background: var(--surface-alt); border: 1px dashed var(--border); border-radius: var(--radius-sm); font-size: 12px; }
.learning-list, .history-list { display: flex; flex-direction: column; gap: 10px; }
.learning-card { border-radius: 10px; background: var(--surface-alt); border: 1px solid var(--border); padding: 12px 14px; }
.learning-time { font-size: 12px; color: var(--text-subtle); margin-bottom: 8px; }
.learning-line { font-family: inherit; margin-top: 6px; font-size: 13.5px; color: var(--text); line-height: 1.65; }
.history-item { padding: 12px 14px; background: var(--surface-alt); border: 1px solid var(--border); border-left: 2px solid var(--border-strong); border-radius: var(--radius-sm); }
.history-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.history-time { font-size: 12px; color: var(--text-subtle); }
.history-signal { font-size: 11px; color: var(--text-muted); margin-top: 4px; }
.history-note { font-size: 12.5px; color: var(--text-muted); margin-top: 8px; line-height: 1.6; }
.source-link { color: inherit; font-size: inherit; text-decoration: underline; text-decoration-color: rgba(37, 99, 235, 0.45); text-underline-offset: 3px; overflow-wrap: anywhere; }
.source-link:hover { color: var(--accent); text-decoration-color: currentColor; }
.source-missing { color: var(--text-subtle); }
.briefing-server-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.briefing-job-banner { margin: 0 0 12px; padding: 9px 12px; color: var(--text-muted); background: var(--surface-alt); border: 1px solid var(--border); border-radius: var(--radius-sm); font-size: 12px; }
.feed-manager-drawer { width: min(700px, 96vw); }
.feed-manager-mode { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
.feed-form { display: grid; gap: 9px; padding: 14px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-alt); }
.feed-form label { display: grid; gap: 3px; font-size: 12px; color: var(--text-muted); }
.feed-form input, .feed-form select { width: 100%; min-width: 0; height: 35px; padding: 6px 9px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: white; color: var(--text); }
.feed-actions, .feed-row { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.feed-row { justify-content: space-between; padding: 10px; margin-bottom: 7px; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.feed-row-main { min-width: 0; flex: 1 1 240px; overflow-wrap: anywhere; }
.feed-row-url { display: block; font-size: 11px; color: var(--text-subtle); overflow-wrap: anywhere; }
.feed-manager-candidate { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 8px; padding: 10px; border-bottom: 1px solid var(--border); }
.feed-manager-candidate label { display: block; margin: 3px 0; font-size: 11px; color: var(--text-subtle); }
.feed-manager-candidate input:not([type="checkbox"]) { width: 100%; min-width: 0; height: 30px; padding: 4px 7px; border: 1px solid var(--border); border-radius: 5px; }
.feed-discovery-group h3 { margin: 12px 0 4px; font-size: 13px; }
.feed-manager-candidate small { display: block; color: var(--text-subtle); overflow-wrap: anywhere; }
.feed-manager-drawer[hidden], .feed-manager-candidate[hidden] { display: none; }
.briefing-date-bar { display: flex; flex-wrap: nowrap; overflow-x: auto; gap: 6px; padding-bottom: 6px; margin-bottom: 14px; scrollbar-width: thin; }
.briefing-date-bar .btn { flex-shrink: 0; white-space: nowrap; }
.briefing-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 12px; }
.briefing-toolbar .search-wrap { flex: 1 1 260px; min-width: 0; }
.briefing-toolbar .filter-chips { margin: 0; }
.briefing-view-toggle { display: inline-flex; flex-wrap: wrap; gap: 2px; padding: 3px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-alt); }
.briefing-view-toggle .btn { height: 30px; padding: 4px 9px; border-color: transparent; background: transparent; }
.briefing-view-toggle .btn.active { color: var(--text); background: var(--surface); border-color: var(--border); box-shadow: var(--shadow-sm); }
.briefing-perspectives { margin-bottom: 14px; }
.briefing-perspectives[hidden] { display: none; }
.briefing-health { margin-bottom: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-alt); }
.briefing-health-summary { cursor: pointer; padding: 9px 12px; font-size: 12px; color: var(--text-muted); }
.briefing-health-summary.has-failures { border-left: 3px solid #dca64a; border-radius: var(--radius-sm); background: #fffaf0; color: #9a631c; }
.briefing-health-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap: 6px; padding: 0 10px 10px; }
.briefing-status { font-size: 12px; padding: 6px 10px; border-radius: var(--radius-sm); background: var(--surface); color: var(--text-muted); overflow-wrap: anywhere; }
.briefing-status.failed { background: #fff8eb; color: #9a631c; }
.briefing-failures { display: grid; gap: 6px; margin-bottom: 14px; }
.briefing-overview { padding: 16px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-alt); margin-bottom: 18px; overflow-wrap: anywhere; }
.briefing-overview .briefing-meta:only-child { margin-bottom: 0; }
.briefing-meta { color: var(--text-subtle); font-size: 12px; margin-bottom: 8px; overflow-wrap: anywhere; }
.briefing-section + .briefing-section { margin-top: 26px; }
.briefing-section-head { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.briefing-section-head h3 { margin: 0; font-size: 14px; color: var(--text-muted); font-weight: 600; }
.section-count { font-size: 11px; padding: 1px 7px; border-radius: 5px; color: var(--text-subtle); background: var(--surface-alt); }
.briefing-list { display: flex; flex-direction: column; gap: 14px; }
.briefing-card { border: 1px solid var(--border); border-radius: var(--radius); padding: 18px; background: var(--surface); overflow-wrap: anywhere; }
.briefing-card:hover { border-color: var(--accent-border); }
.briefing-card-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 6px 16px; margin-bottom: 10px; color: var(--text-subtle); font-size: 12px; }
.briefing-source { display: flex; flex-wrap: wrap; align-items: baseline; gap: 7px; min-width: 0; }
.briefing-channel-badge { display: inline-block; border-radius: 4px; padding: 1px 6px; background: var(--surface-alt); color: var(--text-muted); font-size: 10px; font-weight: 600; }
.briefing-channel-badge.ch-github { background: #f0f3f8; color: #536582; }
.briefing-channel-badge.ch-arxiv { background: #fdf5f4; color: #a34c45; }
.briefing-channel-badge.ch-x { background: #f1f4f7; color: #526174; }
.briefing-channel-badge.ch-blog { background: #f1f6f3; color: #466858; }
.briefing-channel-badge.ch-telegram { background: #eef6fb; color: #347096; }
.briefing-published { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; white-space: nowrap; }
.briefing-card h3 { margin: 0 0 10px; font-size: 17px; line-height: 1.5; }
.briefing-title-link { color: var(--text); text-decoration: none; }
.briefing-title-link:hover { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }
.briefing-summary { font-size: 13.5px; line-height: 1.7; white-space: pre-wrap; }
.briefing-takeaway { font-size: 13px; color: var(--text-muted); margin-top: 12px; padding: 10px 12px; border-left: 3px solid var(--border-strong); border-radius: 0 6px 6px 0; background: var(--surface-alt); }
.briefing-takeaway.perspective-design { border-left-color: #59a3c5; background: #f4f9fc; }
.briefing-takeaway.perspective-boundary { border-left-color: #dca64a; background: #fffaf0; }
.briefing-footer { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; margin-top: 16px; }
.briefing-footnotes { flex: 1 1 200px; min-width: 0; font-size: 12px; color: var(--text-subtle); }
.briefing-related { margin-top: 4px; }
@media (max-width: 1100px) and (min-width: 769px) {
  .kpi-grid { grid-template-columns: repeat(6, minmax(0, 1fr)); }
  .kpi-card { grid-column: span 2; }
  .kpi-card:nth-last-child(-n+2) { grid-column: span 3; }
}
@media (max-width: 768px) {
  .container { padding: 20px 12px 40px; }
  .legend-bar { justify-content: flex-start; }
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .kpi-card { padding: 14px; }
  .kpi-card:last-child { grid-column: 1 / -1; }
  .kpi-value { font-size: 28px; }
  .tab-btn { padding: 10px 8px; font-size: 12px; }
  .toolbar { gap: 8px; }
  .search-wrap { flex-basis: 100%; }
  .node-header { padding: 12px; flex-wrap: wrap; }
  .node-left { flex: 1 1 180px; }
  .node-children { padding-left: 10px; padding-right: 10px; }
  .leaf-row, .timeline-item, .review-item { flex-direction: column; align-items: stretch; }
  .leaf-row .node-right, .review-item .node-right { justify-content: flex-start; }
  .card-section { padding: 16px; }
  aside.drawer { width: 100vw; }
  .drawer-head, .drawer-body { padding: 20px; }
  .drawer-meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .drawer-meta:last-child { grid-column: 1 / -1; }
  .tabs { gap: 2px; }
  .briefing-card { padding: 14px; }
  .briefing-toolbar .search-wrap { flex-basis: 100%; }
  .briefing-view-toggle { max-width: 100%; }
  .briefing-card-head { flex-direction: column; gap: 6px; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition: none !important; }
}
</style>
</head>
<body>
<div class="container">
  <header class="topbar">
    <div class="brand">
      <h1><svg class="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M12 6v6M5 18v-6h14v6M12 12v6"/><circle cx="12" cy="4" r="2"/><circle cx="5" cy="20" r="2"/><circle cx="12" cy="20" r="2"/><circle cx="19" cy="20" r="2"/></svg>KnowTree <span class="brand-badge">个人动态知识树</span></h1>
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
    <button class="tab-btn" data-tab="briefing">前沿简报<span class="tab-count" id="tab-count-briefing">0</span></button>
  </nav>

  <section class="panel active" id="panel-tree">
    <div class="toolbar">
      <div class="search-wrap"><svg class="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><input type="search" id="tree-search" class="search-input" aria-label="搜索知识树" placeholder="搜索知识点、误区、学习背景、附件或网址..."></div>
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
        <span><i class="legend-swatch" style="background:#59a3c5"></i>新增叶子</span>
        <span><i class="legend-swatch" style="background:#52a88b"></i>提分（applied）</span>
        <span><i class="legend-swatch" style="background:#8490b2"></i>导读涉猎（exposed）</span>
        <span><i class="legend-swatch" style="background:#dd7670"></i>暴露误区 / 陌生</span>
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
  <section class="panel" id="panel-briefing">
  <div class="card-section">
    <h2>前沿简报</h2>
    <div class="briefing-date-bar" id="briefing-date-chips" aria-label="简报期数"></div>
    <div class="briefing-toolbar">
      <div class="filter-chips" id="briefing-channel-chips"></div>
      <div class="search-wrap"><svg class="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><input type="search" class="search-input" id="briefing-search" aria-label="搜索前沿简报" placeholder="搜索标题、摘要、看点、作者、标签或关联模块"></div>
      <div class="briefing-view-toggle" id="briefing-view-toggle" role="group" aria-label="简报视图"></div>
      <div id="briefing-server-actions" class="briefing-server-actions" hidden>
        <button class="btn" id="feed-manager-open">管理订阅源</button>
        <button class="btn" id="briefing-refresh">立即拉取并精炼</button>
      </div>
    </div>
    <div class="filter-chips briefing-perspectives" id="briefing-perspective-chips" hidden></div>
    <div id="briefing-job-banner" class="briefing-job-banner" hidden aria-live="polite"></div>
    <div id="briefing-source-status"></div>
    <div id="briefing-overview"></div>
    <div id="briefing-root"></div>
  </div>
  </section>
</div>

<div class="drawer-backdrop" id="drawer-backdrop"></div>
<aside class="drawer" id="leaf-drawer" aria-hidden="true">
  <div class="drawer-head">
    <div>
      <div id="drawer-breadcrumb"></div>
      <h2 id="drawer-title"></h2>
    </div>
    <button class="drawer-close" id="drawer-close" aria-label="关闭">&times;</button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>
<div class="drawer-backdrop" id="feed-manager-backdrop"></div>
<aside class="drawer feed-manager-drawer" id="feed-manager-drawer" aria-hidden="true" aria-label="管理订阅源">
  <div class="drawer-head"><div><div id="feed-manager-kicker">前沿简报</div><h2 id="feed-manager-title">管理订阅源</h2></div><button class="drawer-close" id="feed-manager-close" aria-label="关闭">&times;</button></div>
  <div class="drawer-body">
    <div class="filter-chips" id="feed-manager-channel-tabs"></div>
    <div class="feed-manager-mode"><button class="btn active" data-feed-mode="exact">精确添加</button><button class="btn" data-feed-mode="discover">AI 模糊发现（Codex 联网）</button></div>
    <div id="feed-manager-exact"></div><div id="feed-manager-discover" hidden></div>
    <div id="feed-manager-token-hint"></div>
    <div class="drawer-section"><h3>当前渠道订阅</h3><div id="feed-manager-list"></div></div>
  </div>
</aside>

<script id="knowtree-data" type="application/json">__KNOWTREE_DATA_JSON__</script>
<script>
window.__KNOWTREE_SERVER__ = __KNOWTREE_SERVER_JSON__;
(function () {
  "use strict";
  let DATA = JSON.parse(document.getElementById("knowtree-data").textContent);

  const TIER_META = [
    { key: "NONE", label: "没有印象", range: "0", color: "#94a3b8" },
    { key: "VAGUE", label: "略有印象", range: "1~29", color: "#dd7670" },
    { key: "MODERATE", label: "较为了解", range: "30~59", color: "#dca64a" },
    { key: "FAMILIAR", label: "熟悉", range: "60~89", color: "#59a3c5" },
    { key: "PROFICIENT", label: "掌握", range: "90~99", color: "#52a88b" },
    { key: "MASTERED", label: "精通", range: "100", color: "#c5ad52" }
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
    document.getElementById("tab-count-briefing").textContent = String(
      DATA.briefings && DATA.briefings.length ? DATA.briefings[0].items.length : 0
    );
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
        return '<div class="leaf-row' + unmeasuredClass + hlClass + '" role="button" tabindex="0" data-leaf-path="' + esc(node.path) + '">' +
          '<div class="leaf-main"><div class="leaf-name">' + highlightText(node.name, query) + " " + statusTag + "</div>" + previewHtml + "</div>" +
          '<div class="node-right">' + readyTag + scoreBar(node.mastery, node.tier) +
          tierPill(node.mastery, node.tier, node.label) + "</div></div>";
      }
      const collapsedClass = treeState.forceExpand === false ? " collapsed" : "";
      return '<div class="group-box' + collapsedClass + '">' +
        '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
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
            '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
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
          '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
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
        '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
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
    const parents = String(leaf.path || "").split("/").filter(Boolean).slice(0, -1);
    if (leaf.course_name && parents[0] !== leaf.course_name) parents.unshift(leaf.course_name);
    if (leaf.discipline && parents[0] !== leaf.discipline) parents.unshift(leaf.discipline);
    document.getElementById("drawer-breadcrumb").textContent =
      parents.join(" › ");
    document.getElementById("drawer-title").textContent = leaf.name;

    let ceilingHtml = "";
    if (leaf.ceiling_mode === "full") {
      ceilingHtml =
        '<div class="ceiling-heading">' +
        '<span class="mode-tag mode-full">冷启动置顶 100</span>' +
        '</div><div class="drawer-callout">上限固定 100（stage 10/10），不受遗忘曲线冷却限制（仍受单日每节点 +10 防刷约束）。</div>';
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
        '<div class="ceiling-heading">' +
        '<span class="mode-tag mode-ebbinghaus">遗忘曲线 10 → 100</span>' +
        '<span>当前上限 ' + esc(leaf.ceiling) +
        "（stage " + esc(leaf.stage) + "/10）</span></div>" +
        '<div class="stage-grid">' + cells.join("") + "</div>" +
        '<div class="drawer-callout' + (leaf.cooldown_ready ? " ready" : "") + '">' + esc(statusLine) + "</div>";
    }

    const misconceptions = leaf.misconceptions || [];
    const misconceptionsHtml = misconceptions.length
      ? '<ul class="misconception-list">' + misconceptions.map(item => '<li class="misconception-item">' + esc(item) + "</li>").join("") + "</ul>"
      : '<div class="drawer-empty">暂无历史误区记录。</div>';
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
          return '<div class="learning-card">' +
            '<div class="learning-time">' + esc(entry.at) + "</div>" +
            (entry.content ? '<div class="learning-line">新学内容：' + esc(entry.content) + "</div>" : "") +
            backgroundHtml + "</div>";
        }).join("")
      : '<div class="drawer-empty">暂无新学内容记录。</div>';

    const hist = leaf.history || [];
    const histHtml = hist.length
      ? hist.slice().reverse().map(h => {
          const delta = Number(h.delta) || 0;
          const dCls = delta > 0 ? "delta-pos" : (delta < 0 ? "delta-neg" : "delta-zero");
          const dTxt = delta > 0 ? ("+" + delta) : String(delta);
          const tag = h.status === "skipped"
            ? ("skipped: " + (h.skip_reason || ""))
            : (h.signal || h.source || "");
          return '<div class="history-item sig-' + esc(h.status === "skipped" ? "skipped" : (h.signal || h.source)) + '">' +
            '<div class="history-head"><div><div class="history-time">' + esc(formatDateTimeMinute(h.timestamp, h.date)) + "</div>" +
            '<div class="history-signal">' + esc(tag) + '</div></div><span class="delta-pill ' + dCls + '">' +
            esc(h.before) + " → " + esc(h.after) + " (" + esc(dTxt) + ")</span></div>" +
            (h.note ? '<div class="history-note">' + esc(h.note) + "</div>" : "") + "</div>";
        }).join("")
      : '<div class="drawer-empty">暂无变更轨迹记录。</div>';

    document.getElementById("drawer-body").innerHTML =
      '<div class="drawer-hero"><div class="drawer-hero-top"><div class="drawer-big-score">' + esc(leaf.mastery) +
      '<span class="drawer-score-total">/ 100</span></div>' +
      tierPill(leaf.mastery, leaf.tier, leaf.label) + "</div>" +
      '<div class="drawer-progress">' + scoreBar(leaf.mastery, leaf.tier) + '</div><div class="drawer-meta-grid">' +
      '<div class="drawer-meta"><span class="drawer-meta-label">实测次数</span><span class="drawer-meta-value">' + esc(leaf.evidence_count) + " 次</span></div>" +
      '<div class="drawer-meta"><span class="drawer-meta-label">上次巩固</span><span class="drawer-meta-value">' + esc(leaf.last_applied_date || "暂无") + "</span></div>" +
      '<div class="drawer-meta"><span class="drawer-meta-label">最近出现</span><span class="drawer-meta-value">' + esc(formatDateTimeMinute(leaf.last_seen_at, "") || "暂无") + "</span></div></div></div>" +
      '<div class="drawer-section"><h3>上限策略与解锁进度</h3>' + ceilingHtml + "</div>" +
      '<div class="drawer-section"><h3>历史误区</h3>' + misconceptionsHtml + "</div>" +
      '<div class="drawer-section"><h3>新学内容与背景</h3><div class="learning-list">' + learnedHtml + "</div></div>" +
      '<div class="drawer-section"><h3>节点专属变更轨迹</h3><div class="history-list">' + histHtml + "</div></div>";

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
    const barGroupW = 52;
    const padL = 36, padR = 20, padT = 24, padB = 34;
    const width = Math.max(540, padL + padR + visibleDays.length * barGroupW);
    const height = 210;
    const plotH = height - padT - padB;

    let maxVal = 1;
    for (const d of visibleDays) {
      const m = Math.max(
        d.created_nodes || 0,
        d.applied_gains || 0,
        d.exposures || 0,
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
        '" stroke="#e5e8ef" stroke-dasharray="2,5" />' +
        '<text x="' + (padL - 6) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" font-size="11" fill="#64748b">' + val + "</text>"
      );
    }

    const bars = [];
    const bw = 9;
    visibleDays.forEach((d, idx) => {
      const gx = padL + idx * barGroupW + 6;
      const series = [
        { val: d.created_nodes || 0, color: "#59a3c5", name: "新增" },
        { val: d.applied_gains || 0, color: "#52a88b", name: "提分" },
        { val: d.exposures || 0, color: "#8490b2", name: "涉猎" },
        { val: (d.misconceptions || 0) + (d.unfamiliars || 0), color: "#dd7670", name: "误区/陌生" }
      ];
      series.forEach((s, si) => {
        const h = (s.val / maxVal) * plotH;
        const y = padT + plotH - h;
        bars.push(
          '<rect x="' + (gx + si * (bw + 2)) + '" y="' + y.toFixed(1) + '" width="' + bw + '" height="' + h.toFixed(1) +
          '" rx="3" fill="' + s.color + '"><title>' + esc(d.date + " " + s.name + ": " + s.val) + "</title></rect>"
        );
      });
      const shortDate = (d.date || "").slice(5);
      bars.push(
        '<text x="' + (gx + 20) + '" y="' + (height - 10) + '" text-anchor="middle" font-size="10" fill="#64748b">' +
        esc(shortDate) + "</text>"
      );
    });

    wrap.innerHTML =
      '<svg width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="每日演化趋势图">' +
      gridLines.join("") + '<line x1="' + padL + '" y1="' + (height - padB) + '" x2="' +
      (width - padR) + '" y2="' + (height - padB) + '" stroke="#cfd6e4" />' + bars.join("") + "</svg>";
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
          (canOpen ? ' role="button" tabindex="0" style="cursor:pointer" data-leaf-path="' + esc(e.resolved_path) + '"' : "") + ">" +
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
      const pathParts = String(item.path || "").split("/");
      const leafName = pathParts.pop();
      return '<div class="review-item" role="button" tabindex="0" data-leaf-path="' + esc(item.path) + '">' +
        '<div class="leaf-main"><div class="review-breadcrumb">' + esc(pathParts.join(" › ")) +
        '</div><div class="leaf-name">' + esc(leafName) + "</div>" + noteTxt + "</div>" +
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
    if (e.key === "Enter" || e.key === " ") {
      const action = e.target.closest('[role="button"][data-leaf-path], [role="button"][data-toggle]');
      if (action) {
        e.preventDefault();
        action.click();
      }
    }
  });

  // ---- View 5: Frontier Briefings ----
  const briefingState = { date: "", channel: "ALL", perspective: "ALL", query: "", view: "grouped" };
  const feedManagerState = { channel: "github", mode: "exact", feeds: [], tokens: {}, formChannel: "" };
  const BRIEFING_SECTIONS = [
    { key: "harness", label: "Harness 底座与协议" },
    { key: "eval", label: "评测基准与勘误" },
    { key: "research", label: "前沿研究与 RSI" },
    { key: "community", label: "社区信号与其他" }
  ];
  const BRIEFING_PERSPECTIVES = [
    { key: "design", label: "设计取舍" },
    { key: "boundary", label: "踩坑与边界" }
  ];

  function briefingChannelLabel(channel) {
    if (channel === "github") return "GitHub";
    if (channel === "arxiv") return "arXiv";
    if (channel === "x") return "X";
    if (channel === "blog") return "Blog";
    if (channel === "telegram") return "Telegram";
    return channel;
  }

  function classifyBriefingSection(item) {
    const feed = String(item.feed_id || "") + " " + String(item.feed_name || "");
    const tags = (item.tags || []).map(tag => String(tag).toLowerCase());
    if (/benchmark|swe-bench|eval/i.test(feed) || tags.some(tag => ["评测", "swe-bench"].includes(tag))) return "eval";
    if (item.channel === "arxiv") return "research";
    if (item.channel === "github" || tags.some(tag => ["harness", "rsi", "mcp", "codex"].includes(tag))) return "harness";
    return "community";
  }

  function parseBriefingPerspective(takeaway) {
    const text = String(takeaway || "").trim();
    return BRIEFING_PERSPECTIVES.find(p => text.startsWith("【" + p.label + "】")) || null;
  }

  function formatBriefingSourceName(item) {
    const name = String(item.feed_name || "").replace(/^(?:(?:GitHub|arXiv|X|Blog|Telegram)\\s*·\\s*)+/i, "").trim();
    return name.toLowerCase() === String(briefingChannelLabel(item.channel)).toLowerCase() ? "" : name;
  }

  function buildBriefingGuidePrompt(item) {
    const url = /^https?:\\/\\//i.test(String(item.url || "")) && safeSourceHref(item.url) ? item.url : "";
    return "请结合我的 KnowTree 帮我导读这篇前沿内容：" + item.title + (url ? " " + url : "");
  }

  function renderBriefingHealth(statuses) {
    if (!statuses.length) return "";
    const failed = statuses.filter(status => status.ok === false);
    const fetched = statuses.reduce((total, status) => total + status.fetched_count, 0);
    const added = statuses.reduce((total, status) => total + status.new_count, 0);
    const statusHtml = status => '<div class="briefing-status' + (status.ok ? "" : " failed") + '">' +
      esc(status.feed_name) + " · " + (status.ok
        ? "新增 " + esc(status.new_count) + " / 抓取 " + esc(status.fetched_count)
        : esc(status.error)) + "</div>";
    return '<details class="briefing-health"><summary class="briefing-health-summary' +
      (failed.length ? " has-failures" : "") + '">信源状态：' + (statuses.length - failed.length) + "/" + statuses.length +
      " 正常" + (failed.length ? " · " + failed.length + " 路异常" : "") +
      "（新增 " + added + " / 抓取 " + fetched + '） · 展开明细</summary><div class="briefing-health-grid">' +
      statuses.map(statusHtml).join("") + "</div></details>" +
      (failed.length ? '<div class="briefing-failures" role="status">' + failed.map(statusHtml).join("") + "</div>" : "");
  }

  function renderBriefingCard(item, query) {
    const url = String(item.url || "");
    const title = highlightText(item.title, query);
    const titleHtml = /^https?:\\/\\//i.test(url) && safeSourceHref(url)
      ? '<a class="briefing-title-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + title + "</a>"
      : '<span class="briefing-title-link">' + title + "</span>";
    const perspective = parseBriefingPerspective(item.takeaway);
    const channelClass = ["github", "arxiv", "x", "blog", "telegram"].includes(item.channel) ? item.channel : "other";
    const sourceParts = [formatBriefingSourceName(item), item.author].filter(Boolean);
    return '<article class="briefing-card"><div class="briefing-card-head"><div class="briefing-source">' +
      '<span class="briefing-channel-badge ch-' + channelClass + '">' + esc(briefingChannelLabel(item.channel)) + "</span>" +
      (sourceParts.length ? "<span>" + sourceParts.map(text => highlightText(text, query)).join(" · ") + "</span>" : "") +
      "</div>" + (item.published_at ? '<time class="briefing-published">' + esc(item.published_at) + "</time>" : "") +
      "</div><h3>" + titleHtml + '</h3><div class="briefing-summary">' + highlightText(item.summary, query) + "</div>" +
      (item.takeaway ? '<div class="briefing-takeaway' + (perspective ? " perspective-" + perspective.key : "") + '">' +
        highlightText(item.takeaway, query) + "</div>" : "") +
      '<div class="briefing-footer"><div class="briefing-footnotes">' +
      (item.tags && item.tags.length ? '<div class="briefing-tags">' + item.tags.map(tag => highlightText(tag, query)).join(" · ") + "</div>" : "") +
      (item.related_modules && item.related_modules.length ? '<div class="briefing-related">关联模块：' +
        item.related_modules.map(mod => highlightText(mod, query)).join(" · ") + "</div>" : "") +
      '</div><button class="btn" data-briefing-copy="' + esc(item.id) + '">复制导读提示词</button></div></article>';
  }

  function renderBriefings() {
    const reports = DATA.briefings || [];
    const root = document.getElementById("briefing-root");
    const dates = document.getElementById("briefing-date-chips");
    const channelsEl = document.getElementById("briefing-channel-chips");
    const perspectivesEl = document.getElementById("briefing-perspective-chips");
    const viewsEl = document.getElementById("briefing-view-toggle");
    const health = document.getElementById("briefing-source-status");
    const overview = document.getElementById("briefing-overview");
    if (!reports.length) {
      dates.innerHTML = channelsEl.innerHTML = perspectivesEl.innerHTML = viewsEl.innerHTML = health.innerHTML = overview.innerHTML = "";
      perspectivesEl.hidden = true;
      root.innerHTML = '<div class="empty-state">暂无前沿简报。运行 <code>knowtree briefing fetch --save --export-viz dashboard.html</code> 获取首期简报。</div>';
      return;
    }
    const report = reports.find(item => item.date === briefingState.date) || reports[0];
    briefingState.date = report.date;
    const items = report.items || [];
    dates.innerHTML = reports.map(item => '<button class="btn' + (item.date === report.date ? " active" : "") +
      '" data-briefing-date="' + esc(item.date) + '">' + esc(item.date) + " (" + item.items.length + ")</button>").join("");
    const channels = Array.from(new Set([
      ...items.map(item => item.channel),
      ...(report.sources_status || []).map(item => item.channel)
    ]));
    const perspectiveCounts = Object.fromEntries(BRIEFING_PERSPECTIVES.map(p => [p.key, 0]));
    for (const item of items) {
      const perspective = parseBriefingPerspective(item.takeaway);
      if (perspective) perspectiveCounts[perspective.key]++;
    }
    if (briefingState.channel !== "ALL" && !channels.includes(briefingState.channel)) briefingState.channel = "ALL";
    if (briefingState.perspective !== "ALL" && !perspectiveCounts[briefingState.perspective]) briefingState.perspective = "ALL";
    channelsEl.innerHTML = ["ALL", ...channels].map(channel => '<button class="btn' +
      (briefingState.channel === channel ? " active" : "") + '" data-briefing-channel="' + esc(channel) + '">' +
      esc(channel === "ALL" ? "全部" : briefingChannelLabel(channel)) + " (" +
      (channel === "ALL" ? items.length : items.filter(item => item.channel === channel).length) + ")</button>").join("");
    perspectivesEl.hidden = !Object.values(perspectiveCounts).some(count => count > 0);
    perspectivesEl.innerHTML = perspectivesEl.hidden ? "" : [{key:"ALL", label:"全部视角"}, ...BRIEFING_PERSPECTIVES].map(p =>
      '<button class="btn' + (briefingState.perspective === p.key ? " active" : "") + '" data-briefing-perspective="' + p.key + '">' +
      esc(p.label) + " (" + (p.key === "ALL" ? items.length : perspectiveCounts[p.key]) + ")</button>"
    ).join("");
    viewsEl.innerHTML = [{key:"grouped", label:"按板块分组"}, {key:"flat", label:"平铺列表"}].map(view =>
      '<button class="btn' + (briefingState.view === view.key ? " active" : "") + '" data-briefing-view="' + view.key +
      '" aria-pressed="' + (briefingState.view === view.key) + '">' + view.label + "</button>"
    ).join("");
    health.innerHTML = renderBriefingHealth(report.sources_status || []);
    overview.innerHTML = '<div class="briefing-overview"><div class="briefing-meta">' + esc(report.generated_at) +
      " · " + (report.mode === "curated" ? "AI 精炼" : "原始抓取") + "</div>" +
      (report.overview ? "<div>" + esc(report.overview) + "</div>" : "") + "</div>";
    const query = briefingState.query.trim();
    const filtered = items.filter(item => {
      if (briefingState.channel !== "ALL" && item.channel !== briefingState.channel) return false;
      const perspective = parseBriefingPerspective(item.takeaway);
      if (briefingState.perspective !== "ALL" && (!perspective || perspective.key !== briefingState.perspective)) return false;
      return !query || [item.title, item.summary, item.takeaway, item.author, ...(item.tags || []), ...(item.related_modules || [])]
        .some(text => String(text || "").toLowerCase().includes(query.toLowerCase()));
    });
    if (!filtered.length) {
      root.innerHTML = '<div class="empty-state">当前日期与筛选条件下暂无简报条目。</div>';
    } else if (briefingState.view === "flat") {
      root.innerHTML = '<div class="briefing-list">' + filtered.map(item => renderBriefingCard(item, query)).join("") + "</div>";
    } else {
      root.innerHTML = BRIEFING_SECTIONS.map(section => {
        const members = filtered.filter(item => classifyBriefingSection(item) === section.key);
        return members.length ? '<section class="briefing-section"><div class="briefing-section-head"><h3>' +
          section.label + '</h3><span class="section-count">' + members.length + '</span></div><div class="briefing-list">' +
          members.map(item => renderBriefingCard(item, query)).join("") + "</div></section>" : "";
      }).join("");
    }
  }

  document.getElementById("briefing-date-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-date]");
    if (!button) return;
    briefingState.date = button.dataset.briefingDate;
    renderBriefings();
  });
  document.getElementById("briefing-channel-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-channel]");
    if (!button) return;
    briefingState.channel = button.dataset.briefingChannel;
    renderBriefings();
  });
  document.getElementById("briefing-perspective-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-perspective]");
    if (!button) return;
    briefingState.perspective = button.dataset.briefingPerspective;
    renderBriefings();
  });
  document.getElementById("briefing-view-toggle").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-view]");
    if (!button || !["grouped", "flat"].includes(button.dataset.briefingView)) return;
    briefingState.view = button.dataset.briefingView;
    renderBriefings();
  });
  document.getElementById("briefing-search").addEventListener("input", event => {
    briefingState.query = event.target.value;
    renderBriefings();
  });
  document.getElementById("briefing-root").addEventListener("click", async event => {
    const button = event.target.closest("[data-briefing-copy]");
    if (!button) return;
    const report = (DATA.briefings || []).find(item => item.date === briefingState.date);
    const item = report && report.items.find(entry => entry.id === button.dataset.briefingCopy);
    if (!item) return;
    const prompt = buildBriefingGuidePrompt(item);
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(prompt);
      } else {
        const area = document.createElement("textarea");
        area.value = prompt;
        document.body.appendChild(area);
        try {
          area.select();
          if (!document.execCommand("copy")) throw new Error("clipboard unavailable");
        } finally {
          area.remove();
        }
      }
      button.textContent = "已复制";
    } catch (_) {
      button.textContent = "复制失败，请手动复制标题链接";
    }
    setTimeout(() => { button.textContent = "复制导读提示词"; }, 1800);
  });

  async function serverRequest(path, options) {
    const server = window.__KNOWTREE_SERVER__;
    if (!server) throw new Error("本地服务不可用");
    const config = Object.assign({method:"GET", headers:{}}, options || {});
    config.headers = Object.assign({}, config.headers, {"X-KnowTree-Token": server.token});
    if (config.body && typeof config.body !== "string") {
      config.headers["Content-Type"] = "application/json";
      config.body = JSON.stringify(config.body);
    }
    const response = await fetch(server.apiBase + path, config);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
    return data;
  }

  function closeFeedManager() {
    document.getElementById("feed-manager-backdrop").classList.remove("open");
    const drawer = document.getElementById("feed-manager-drawer");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
  }

  function renderFeedManager() {
    const channels = ["github", "arxiv", "x", "blog", "telegram"];
    const titles = {github:"GitHub", arxiv:"arXiv", x:"X", blog:"Blog", telegram:"Telegram"};
    document.getElementById("feed-manager-channel-tabs").innerHTML = channels.map(channel => {
      const entries = feedManagerState.feeds.filter(feed => feed.channel === channel);
      const enabled = entries.filter(feed => feed.enabled).length;
      return '<button class="btn' + (feedManagerState.channel === channel ? " active" : "") +
        '" data-feed-channel="' + channel + '">' + titles[channel] + " (" + enabled + "/" + entries.length + ")</button>";
    }).join("");
    document.getElementById("feed-manager-exact").hidden = feedManagerState.mode !== "exact";
    document.getElementById("feed-manager-discover").hidden = feedManagerState.mode !== "discover";
    document.getElementById("feed-manager-open").textContent = "管理订阅源 (" + feedManagerState.feeds.length + ")";
    document.querySelectorAll("[data-feed-mode]").forEach(button => button.classList.toggle("active", button.dataset.feedMode === feedManagerState.mode));
    const hints = [];
    if (feedManagerState.channel === "github" && !feedManagerState.tokens.has_github_token) hints.push("RSSHub/.env 尚无 GITHUB_ACCESS_TOKEN，匿名 API 请求限额较低。");
    if (feedManagerState.channel === "x" && !feedManagerState.tokens.has_twitter_token) hints.push("RSSHub/.env 尚无 TWITTER_AUTH_TOKEN，部分 X 源可能不可用。");
    document.getElementById("feed-manager-token-hint").innerHTML = hints.map(text => '<div class="drawer-callout">' + esc(text) + "</div>").join("");
    document.getElementById("feed-manager-list").innerHTML = feedManagerState.feeds.filter(feed => feed.channel === feedManagerState.channel).map(feed =>
      '<div class="feed-row"><div class="feed-row-main"><label><input type="checkbox" data-feed-enabled="' + esc(feed.id) + '"' + (feed.enabled ? " checked" : "") + '> ' +
      esc(feed.name) + '</label><span class="feed-row-url">' + esc(feed.url) + " · limit " + esc(feed.limit) +
      '</span><span data-feed-probe="' + esc(feed.id) + '"></span></div><div class="feed-actions"><button class="btn" data-feed-probe-button="' + esc(feed.id) + '">测通</button>' +
      '<button class="btn" data-feed-delete="' + esc(feed.id) + '">删除</button></div></div>'
    ).join("") || '<div class="drawer-empty">当前类别暂无订阅源。</div>';
    if (feedManagerState.formChannel !== feedManagerState.channel) renderExactForm();
  }

  function renderExactForm() {
    const defaultLimit = feedManagerState.channel === "telegram" ? 20 : 10;
    const common = '<label>每次最多条数<input name="limit" type="number" min="1" max="100" value="' + defaultLimit + '"></label>';
    const fields = {
      github: '<label>仓库 owner/repo<input name="repo" placeholder="openai/codex"></label><label>类型<select name="kind"><option>releases</option><option>issues</option><option>pulls</option><option>discussions</option></select></label><label>状态<input name="state" placeholder="open / closed / answered"></label><label>标签或讨论分类<input name="labels" placeholder="bug,help wanted"></label>' + common,
      arxiv: '<label>显示名称<input name="name" placeholder="Agent 运行时"></label><label>关键词（OR）<input name="keywords" placeholder="agent harness,tool sandbox"></label><label>必含词（AND）<input name="must_match"></label><label>分类<input name="categories" placeholder="cs.AI,cs.CL"></label>' + common,
      x: '<label>@handle / X List URL<input name="target" placeholder="@handle 或 https://x.com/i/lists/123"></label>' + common,
      blog: '<label>RSS URL / RSSHub 路由 / 博客首页<input name="url_or_route" placeholder="https://example.org/blog"></label><label>显示名称<input name="name"></label>' + common,
      telegram: '<label>@username / t.me 链接<input name="target" placeholder="@channelname"></label><label>显示名称<input name="name"></label>' + common
    };
    document.getElementById("feed-manager-exact").innerHTML = '<form class="feed-form" id="feed-exact-form">' + fields[feedManagerState.channel] +
      '<div class="feed-actions"><button type="button" class="btn" id="feed-preview">测通预览</button><button type="button" class="btn" id="feed-add" disabled>确认添加</button></div><div id="feed-preview-result"></div></form>';
    document.getElementById("feed-preview").addEventListener("click", previewExactFeed);
    document.getElementById("feed-add").addEventListener("click", addExactFeed);
    feedManagerState.formChannel = feedManagerState.channel;
    window.__KNOWTREE_PREVIEWED_FEED__ = null;
  }

  function readExactSpec() {
    const form = document.getElementById("feed-exact-form");
    const value = name => form.elements[name] ? form.elements[name].value.trim() : "";
    const spec = {limit: Number(value("limit")) || 10};
    for (const key of ["repo", "kind", "state", "target", "url_or_route", "name", "categories"]) if (value(key)) spec[key] = value(key);
    if (value("labels")) spec.labels = value("labels").split(",").map(item => item.trim()).filter(Boolean);
    if (value("keywords")) spec.keywords = value("keywords").split(",").map(item => item.trim()).filter(Boolean);
    if (value("must_match")) spec.must_match = value("must_match").split(",").map(item => item.trim()).filter(Boolean);
    if (value("categories")) spec.categories = value("categories").split(",").map(item => item.trim()).filter(Boolean);
    if (spec.kind === "discussions" && value("labels")) { spec.category = value("labels"); delete spec.labels; }
    return spec;
  }

  async function previewExactFeed() {
    const resultEl = document.getElementById("feed-preview-result");
    const add = document.getElementById("feed-add");
    add.disabled = true;
    try {
      const data = await serverRequest("/api/feeds/preview", {method:"POST", body:{channel:feedManagerState.channel, spec:readExactSpec()}});
      window.__KNOWTREE_PREVIEWED_FEED__ = data.feed;
      add.disabled = !data.probe.ok || data.already_subscribed;
      resultEl.innerHTML = '<div class="drawer-callout">' + (data.probe.ok ? "可用 · " + esc(data.probe.item_count) + " 条" : "不可用 · " + esc(data.probe.error)) +
        (data.probe.resolved_url ? '<br><a class="source-link" href="' + (safeSourceHref(data.probe.resolved_url) ? esc(data.probe.resolved_url) : "#") + '" target="_blank" rel="noopener noreferrer">' + esc(data.probe.resolved_url) + "</a>" : "") +
        (data.probe.needs_token ? '<br>需要配置 ' + esc(data.probe.needs_token) : "") +
        (data.already_subscribed ? "<br>该地址已订阅" : "") + (data.probe.sample_titles || []).map(title => "<br>· " + esc(title)).join("") + "</div>";
    } catch (error) { resultEl.innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  async function addExactFeed() {
    const feed = window.__KNOWTREE_PREVIEWED_FEED__;
    if (!feed) return;
    try { await serverRequest("/api/feeds", {method:"POST", body:{feeds:[feed]}}); await loadFeedManager(); }
    catch (error) { document.getElementById("feed-preview-result").innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  async function loadFeedManager() {
    try {
      const data = await serverRequest("/api/feeds");
      feedManagerState.feeds = data.feeds;
      feedManagerState.tokens = data.tokens;
      renderFeedManager();
    } catch (error) { document.getElementById("feed-manager-list").innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  async function pollBriefingJob(jobId, discover) {
    const banner = document.getElementById(discover ? "feed-discovery-results" : "briefing-job-banner");
    if (!discover) banner.hidden = false;
    for (;;) {
      const data = await serverRequest("/api/jobs/" + encodeURIComponent(jobId));
      const job = data.job;
      if (discover) banner.innerHTML = '<div class="drawer-callout">' + esc(job.progress || job.status) + "</div>";
      else banner.textContent = job.progress || job.status;
      if (job.status === "succeeded") {
        if (!discover) {
          const dashboard = await serverRequest("/api/dashboard");
          DATA = dashboard;
          renderBriefings();
          banner.hidden = true;
        }
        return job.result;
      }
      if (job.status === "failed") throw new Error(job.error || "任务失败");
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
  }

  async function startDiscovery() {
    const input = document.getElementById("feed-discovery-query");
    const channels = Array.from(document.querySelectorAll("[data-discovery-channel]:checked")).map(item => item.value);
    const status = document.getElementById("feed-discovery-results");
    try {
      status.innerHTML = '<div class="drawer-callout">正在创建联网发现任务…</div>';
      const task = await serverRequest("/api/feeds/discover", {method:"POST", body:{query:input.value.trim(), channels}});
      const result = await pollBriefingJob(task.job_id, true);
      const labels = {github:"GitHub", arxiv:"arXiv", x:"X", blog:"Blog", telegram:"Telegram"};
      const cardsFor = channel => result.candidates.map((candidate, index) => ({candidate, index}))
        .filter(row => row.candidate.feed.channel === channel).map(({candidate, index}) => {
          const feed = candidate.feed, probe = candidate.probe;
          const checked = probe.ok && !candidate.already_subscribed ? " checked" : "";
          return '<div class="feed-manager-candidate"><input type="checkbox" data-discovery-index="' + index + '"' + checked + '><div>' +
            '<label>显示名称<input data-discovery-name="' + index + '" value="' + esc(feed.name) + '"></label>' +
            '<label>订阅 URL<input data-discovery-url="' + index + '" value="' + esc(feed.url) + '"></label>' +
            '<label>条数<input type="number" min="1" max="100" data-discovery-limit="' + index + '" value="' + esc(feed.limit) + '"></label>' +
            '<small>' + esc(candidate.reason) + " · " + (probe.ok ? "可用 · " + esc(probe.item_count) + " 条" : "不可用 · " + esc(probe.error)) +
            (probe.needs_token ? " · 需要 " + esc(probe.needs_token) : "") + (candidate.already_subscribed ? " · 已订阅" : "") + "</small>" +
            (probe.sample_titles || []).map(title => "<small>· " + esc(title) + "</small>").join("") + "</div></div>";
        }).join("");
      status.innerHTML = '<div class="drawer-callout">' + esc(result.summary) + "</div>" +
        ["github", "arxiv", "x", "blog", "telegram"].map(channel => {
          const cards = cardsFor(channel);
          return cards ? '<section class="feed-discovery-group"><h3>' + labels[channel] + '</h3>' + cards + "</section>" : "";
        }).join("") + '<button class="btn" id="feed-discovery-add">加入选中源</button>';
      window.__KNOWTREE_DISCOVERY_CANDIDATES__ = result.candidates;
      document.getElementById("feed-discovery-add").addEventListener("click", async () => {
        const selected = Array.from(document.querySelectorAll("[data-discovery-index]:checked")).map(box => {
          const index = Number(box.dataset.discoveryIndex);
          const original = result.candidates[index].feed;
          const name = document.querySelector('[data-discovery-name="' + index + '"]').value.trim();
          const url = document.querySelector('[data-discovery-url="' + index + '"]').value.trim();
          const limit = Number(document.querySelector('[data-discovery-limit="' + index + '"]').value);
          if (!name || !/^https?:\\/\\//i.test(url) || !safeSourceHref(url) || !Number.isInteger(limit) || limit < 1 || limit > 100) return null;
          return Object.assign({}, original, {name, url, limit});
        }).filter(Boolean);
        if (selected.length) { await serverRequest("/api/feeds", {method:"POST", body:{feeds:selected}}); await loadFeedManager(); }
      });
    } catch (error) { status.innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  function setupFeedManager() {
    const server = window.__KNOWTREE_SERVER__;
    const actions = document.getElementById("briefing-server-actions");
    if (!server) { actions.hidden = true; return; }
    actions.hidden = false;
    document.getElementById("feed-manager-open").addEventListener("click", async () => {
      document.getElementById("feed-manager-backdrop").classList.add("open");
      document.getElementById("feed-manager-drawer").classList.add("open");
      document.getElementById("feed-manager-drawer").setAttribute("aria-hidden", "false");
      await loadFeedManager();
    });
    document.getElementById("feed-manager-close").addEventListener("click", closeFeedManager);
    document.getElementById("feed-manager-backdrop").addEventListener("click", closeFeedManager);
    document.getElementById("feed-manager-channel-tabs").addEventListener("click", event => {
      const button = event.target.closest("[data-feed-channel]"); if (!button) return;
      feedManagerState.channel = button.dataset.feedChannel; renderFeedManager();
    });
    const discoveryPanel = document.getElementById("feed-manager-discover");
    discoveryPanel.innerHTML = '<div class="feed-form"><label>自然语言主题<input id="feed-discovery-query" placeholder="GPU 算子优化与 Triton"></label><div class="feed-actions">' +
      ["github", "arxiv", "x", "blog", "telegram"].map(channel => '<label><input type="checkbox" data-discovery-channel value="' + channel + '" checked> ' + esc(briefingChannelLabel(channel)) + "</label>").join("") +
      '</div><button class="btn" id="feed-discovery-start">Codex 联网发现并实测</button><div id="feed-discovery-results"></div></div>';
    document.getElementById("feed-discovery-start").addEventListener("click", startDiscovery);
    document.querySelectorAll("[data-feed-mode]").forEach(button => button.addEventListener("click", () => {
      feedManagerState.mode = button.dataset.feedMode;
      renderFeedManager();
    }));
    for (const eventName of ["input", "change"]) {
      document.getElementById("feed-manager-exact").addEventListener(eventName, event => {
        if (!event.target.closest("#feed-exact-form")) return;
        window.__KNOWTREE_PREVIEWED_FEED__ = null;
        const addButton = document.getElementById("feed-add");
        if (addButton) addButton.disabled = true;
      });
    }
    document.getElementById("feed-manager-list").addEventListener("change", async event => {
      const box = event.target.closest("[data-feed-enabled]"); if (!box) return;
      try { await serverRequest("/api/feeds/" + encodeURIComponent(box.dataset.feedEnabled), {method:"PATCH", body:{enabled:box.checked}}); await loadFeedManager(); }
      catch (error) { box.checked = !box.checked; alert(error.message); }
    });
    document.getElementById("feed-manager-list").addEventListener("click", async event => {
      const remove = event.target.closest("[data-feed-delete]");
      const probe = event.target.closest("[data-feed-probe-button]");
      if (remove && confirm("确定删除这个订阅源？")) {
        try {
          await serverRequest("/api/feeds/" + encodeURIComponent(remove.dataset.feedDelete), {method:"DELETE"});
          await loadFeedManager();
        } catch (error) { alert("删除失败：" + error.message); }
      }
      if (probe) {
        const feed = feedManagerState.feeds.find(item => item.id === probe.dataset.feedProbeButton);
        const output = Array.from(document.querySelectorAll("[data-feed-probe]"))
          .find(element => element.dataset.feedProbe === feed.id);
        if (!output) return;
        output.textContent = "正在测通…";
        try {
          const result = await serverRequest("/api/feeds/preview", {method:"POST", body:{feed_id:feed.id}});
          output.textContent = result.probe.ok
            ? "可用 · " + result.probe.item_count + " 条 · " + (result.probe.sample_titles || []).join(" / ")
            : result.probe.error;
        } catch (error) { output.textContent = error.message; }
      }
    });
    document.getElementById("briefing-refresh").addEventListener("click", async event => {
      const button = event.currentTarget; button.disabled = true;
      try { const task = await serverRequest("/api/briefings/refresh", {method:"POST", body:{}}); await pollBriefingJob(task.job_id, false); }
      catch (error) { const banner = document.getElementById("briefing-job-banner"); banner.hidden = false; banner.textContent = error.message; }
      finally { button.disabled = false; }
    });
    document.addEventListener("keydown", event => { if (event.key === "Escape") closeFeedManager(); });
  }

  // Initial render
  renderOverview();
  renderTierChips();
  renderTree();
  renderTrendChart();
  renderTimeline();
  renderReviewQueue();
  renderBriefings();
  setupFeedManager();
})();
</script>
</body>
</html>
"""


def render_dashboard_html(data: dict[str, Any], *, server_config: dict[str, Any] | None = None) -> str:
    """Render the static dashboard; controls activate only with an in-memory server config."""
    safe_json = _safe_json_for_script(data)
    server_json = _safe_json_for_script(server_config) if server_config is not None else "null"
    return (_HTML_TEMPLATE.replace("__KNOWTREE_DATA_JSON__", safe_json, 1)
            .replace("__KNOWTREE_SERVER_JSON__", server_json, 1))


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


def _launch_browser(target: str) -> bool:
    if sys.platform == "darwin":
        if subprocess.run(["open", target], check=False).returncode == 0:
            return True
    elif sys.platform.startswith("linux"):
        if subprocess.run(["xdg-open", target], check=False).returncode == 0:
            return True
    return bool(webbrowser.open(target))


def open_in_browser(path: Path) -> bool:
    """Open a generated static dashboard."""
    return _launch_browser(path.resolve().as_uri())


def open_url_in_browser(url: str) -> bool:
    """Open a local dashboard HTTP URL."""
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError("dashboard browser URL must be a loopback HTTP URL")
    return _launch_browser(url)
