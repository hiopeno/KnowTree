"""Review selection, summary extraction, and Markdown recap export for KnowTree.

Implements:
- `knowtree review` candidate selection:
  Tracks forgetting-curve (`ceiling_mode == "ebbinghaus"`) leaves whose cooldown
  has elapsed so consolidating today immediately unlocks the next `+10` ceiling
  stage (`10 -> 100`).
- `knowtree summary` weak/misconception extraction (`mastery <= 20`, or
  `mastery < 60` with recorded misconception notes).
- Markdown daily unlock checklist formatting.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, Sequence

from knowtree.models import (
    Course,
    GroupNode,
    KnowledgeNode,
    LeafNode,
    MAX_MASTERY,
    ScoringConfig,
)
from knowtree.scoring import (
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    is_ebbinghaus_cooldown_ready,
)
from knowtree.storage import KnowTreeStore

SUMMARY_WEAK_MAX_MASTERY: int = 20
WEAK_NOTE_MAX_MASTERY: int = 60


@dataclass(frozen=True)
class LeafRecord:
    """Flattened view of a leaf node with its owning course and canonical path."""

    course: Course
    path: str
    leaf: LeafNode


@dataclass(frozen=True)
class ReviewItem:
    """A forgetting-curve unlock candidate returned by `build_review_report`."""

    course_id: str
    discipline: str
    course_name: str
    path: str
    node_id: str
    name: str
    mastery: int
    tier: str
    label: str
    ceiling: int
    stage: int
    ceiling_mode: str
    reason: Literal["ebbinghaus_cooldown_ready"]
    days_since_seen: int | None
    last_seen_at: str | None
    last_applied_date: str | None
    next_eligible_date: str | None
    unlock_target_mastery: int
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "course_id": self.course_id,
            "discipline": self.discipline,
            "course_name": self.course_name,
            "path": self.path,
            "node_id": self.node_id,
            "name": self.name,
            "mastery": self.mastery,
            "tier": self.tier,
            "label": self.label,
            "ceiling": self.ceiling,
            "stage": self.stage,
            "ceiling_mode": self.ceiling_mode,
            "reason": self.reason,
            "days_since_seen": self.days_since_seen,
            "last_seen_at": self.last_seen_at,
            "last_applied_date": self.last_applied_date,
            "next_eligible_date": self.next_eligible_date,
            "unlock_target_mastery": self.unlock_target_mastery,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class ReviewReport:
    """Structured review report listing forgetting-curve cooldown-ready nodes."""

    as_of_date: str
    ebbinghaus_ready: list[ReviewItem]
    items: list[ReviewItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.as_of_date,
            "counts": {
                "total": len(self.items),
                "ebbinghaus_ready": len(self.ebbinghaus_ready),
            },
            "ebbinghaus_ready": [item.to_dict() for item in self.ebbinghaus_ready],
            "items": [item.to_dict() for item in self.items],
        }


def iter_course_leaves(course: Course) -> list[LeafRecord]:
    """Flatten all concrete LeafNodes in `course` with their canonical paths."""
    records: list[LeafRecord] = []

    def _walk(prefix: list[str], nodes: Sequence[KnowledgeNode]) -> None:
        for node in nodes:
            cur_path = [*prefix, node.name]
            if isinstance(node, LeafNode):
                records.append(
                    LeafRecord(course=course, path="/".join(cur_path), leaf=node)
                )
            elif isinstance(node, GroupNode):
                _walk(cur_path, node.children)

    for module in course.modules:
        _walk([course.name, module.name], module.children)
    return records


def _resolve_today(today: date | str | None) -> date:
    if today is None:
        return datetime.now().astimezone().date()
    if isinstance(today, date) and not isinstance(today, datetime):
        return today
    if isinstance(today, str):
        return date.fromisoformat(today)
    raise TypeError(f"today must be date, YYYY-MM-DD str, or None, got {type(today).__name__}")


def _extract_seen_date(leaf: LeafNode) -> date | None:
    if leaf.last_seen_at:
        try:
            return datetime.fromisoformat(leaf.last_seen_at).date()
        except ValueError:
            if len(leaf.last_seen_at) >= 10:
                return date.fromisoformat(leaf.last_seen_at[:10])
    if leaf.last_applied_date:
        return date.fromisoformat(leaf.last_applied_date)
    return None


def _days_since_seen(leaf: LeafNode, today: date) -> int | None:
    seen_date = _extract_seen_date(leaf)
    if seen_date is None:
        return None
    return max(0, (today - seen_date).days)


def build_review_report(
    courses: Sequence[Course],
    *,
    today: date | str | None = None,
    config: ScoringConfig | None = None,
) -> ReviewReport:
    """Build a deterministic forgetting-curve unlock review report across `courses`."""
    anchor = _resolve_today(today)
    ebbinghaus_ready: list[ReviewItem] = []

    for course in courses:
        for rec in iter_course_leaves(course):
            leaf = rec.leaf
            # Unmeasured syllabus leaves do not enter the forgetting-curve unlock queue
            if not leaf.is_measured:
                continue
            if not is_ebbinghaus_cooldown_ready(
                leaf,
                course.ceiling_mode,
                anchor,
                config=config,
            ):
                continue

            unseen_days = _days_since_seen(leaf, anchor)
            next_eligible = get_next_eligible_date(
                leaf, course.ceiling_mode, config=config
            )
            unlock_target = min(MAX_MASTERY, leaf.ceiling + 10)
            ebbinghaus_ready.append(
                ReviewItem(
                    course_id=course.course_id,
                    discipline=course.discipline,
                    course_name=course.name,
                    path=rec.path,
                    node_id=leaf.id,
                    name=leaf.name,
                    mastery=leaf.mastery,
                    tier=get_mastery_tier(leaf.mastery).value,
                    label=get_mastery_label(leaf.mastery),
                    ceiling=leaf.ceiling,
                    stage=leaf.stage,
                    ceiling_mode=course.ceiling_mode.value,
                    reason="ebbinghaus_cooldown_ready",
                    days_since_seen=unseen_days,
                    last_seen_at=leaf.last_seen_at,
                    last_applied_date=leaf.last_applied_date,
                    next_eligible_date=next_eligible,
                    unlock_target_mastery=unlock_target,
                    notes=list(leaf.notes),
                )
            )

    # Sort deterministically: earliest eligible date first, then lowest mastery, then path
    ebbinghaus_ready.sort(
        key=lambda x: (
            x.next_eligible_date or "",
            x.mastery,
            x.path,
        )
    )

    return ReviewReport(
        as_of_date=anchor.isoformat(),
        ebbinghaus_ready=ebbinghaus_ready,
        items=list(ebbinghaus_ready),
    )


def select_recent_weak_nodes(
    courses: Sequence[Course],
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select up to `limit` recent weak/misconception leaves.

    Includes measured leaves with `mastery <= 20`, or `mastery < 60` with
    recorded diagnostic notes (so `>= 60` leaves with resolved old notes are
    never flagged as weak).
    """
    candidates: list[LeafRecord] = []
    for course in courses:
        for rec in iter_course_leaves(course):
            if not rec.leaf.is_measured:
                continue
            if rec.leaf.mastery <= SUMMARY_WEAK_MAX_MASTERY or (
                rec.leaf.mastery < WEAK_NOTE_MAX_MASTERY and bool(rec.leaf.notes)
            ):
                candidates.append(rec)

    # Stable two-pass sort: newest last_seen_at desc, then lowest mastery asc, then path asc
    candidates.sort(key=lambda rec: (rec.leaf.mastery, rec.path))
    candidates.sort(key=lambda rec: rec.leaf.last_seen_at or "", reverse=True)

    result: list[dict[str, Any]] = []
    for rec in candidates[:limit]:
        entry: dict[str, Any] = {
            "path": rec.path,
            "mastery": rec.leaf.mastery,
        }
        if rec.leaf.notes:
            entry["note"] = rec.leaf.notes[-1]
        result.append(entry)
    return result


def build_store_review_report(
    store: KnowTreeStore,
    *,
    today: date | str | None = None,
    course_filter: str | None = None,
) -> ReviewReport:
    """Build a review report directly from a KnowTreeStore."""
    config = store.load_config().scoring if store.is_initialized() else ScoringConfig()
    if course_filter:
        courses = [store.find_course(course_filter)]
    else:
        courses = store.list_courses()
    return build_review_report(
        courses,
        today=today,
        config=config,
    )


def format_review_markdown(report: ReviewReport) -> str:
    """Render a Markdown forgetting-curve unlock checklist."""
    lines: list[str] = [
        f"# KnowTree 遗忘曲线复习与解锁清单（{report.as_of_date}）",
        "",
        "> 筛选条件：`ebbinghaus` 遗忘曲线课程中，已触达当前掌握度上限且冷却期已满，今日巩固即可突破下一档 `+10` 上限的实测节点。",
        f"> 今日可突破上限：**{len(report.ebbinghaus_ready)}** 项",
        "",
    ]

    if not report.ebbinghaus_ready:
        lines.append("今日暂无冷却到期的遗忘曲线节点，继续按节奏巩固即可！")
        return "\n".join(lines) + "\n"

    lines.append("## 遗忘曲线冷却到期（今日巩固可突破下一档 +10 上限）")
    lines.append("")
    for item in report.ebbinghaus_ready:
        note_suffix = f" — 备注：{item.notes[-1]}" if item.notes else ""
        lines.append(
            f"- [ ] `{item.path}`：`{item.mastery}`（{item.label}，stage `{item.stage}` → "
            f"今日巩固可解锁 `{item.unlock_target_mastery}`，上次巩固 `{item.last_applied_date}`）{note_suffix}"
        )

    return "\n".join(lines) + "\n"
