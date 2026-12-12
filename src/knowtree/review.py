"""Review selection, summary extraction, and Markdown recap export for KnowTree.

Implements:
- `knowtree review` candidate selection:
  1. Weak stale leaves: 10 <= mastery <= 30 and unseen for >= `stale_days` days.
  2. Forgetting-curve cooldown-ready leaves: `ceiling_mode == "ebbinghaus"` leaves whose
     cooldown has elapsed so consolidating today immediately unlocks the next +10 stage.
- `knowtree summary` weak/misconception & due-review extraction.
- Markdown daily review checklist formatting.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, Sequence

from knowtree.models import (
    CeilingMode,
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

WEAK_MIN_MASTERY: int = 10
WEAK_MAX_MASTERY: int = 30
SUMMARY_WEAK_MAX_MASTERY: int = 20
DEFAULT_STALE_DAYS: int = 5


@dataclass(frozen=True)
class LeafRecord:
    """Flattened view of a leaf node with its owning course and canonical path."""

    course: Course
    path: str
    leaf: LeafNode


@dataclass(frozen=True)
class ReviewItem:
    """A single review or unlock candidate returned by `build_review_report`."""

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
    reason: Literal["ebbinghaus_cooldown_ready", "weak_stale", "both"]
    days_since_seen: int | None
    last_seen_at: str | None
    last_applied_date: str | None
    next_eligible_date: str | None
    unlock_target_mastery: int | None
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
    """Structured review report containing both categories and deduplicated queue."""

    as_of_date: str
    stale_days: int
    ebbinghaus_ready: list[ReviewItem]
    weak_stale: list[ReviewItem]
    items: list[ReviewItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.as_of_date,
            "stale_days": self.stale_days,
            "counts": {
                "total": len(self.items),
                "ebbinghaus_ready": len(self.ebbinghaus_ready),
                "weak_stale": len(self.weak_stale),
            },
            "ebbinghaus_ready": [item.to_dict() for item in self.ebbinghaus_ready],
            "weak_stale": [item.to_dict() for item in self.weak_stale],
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
    stale_days: int = DEFAULT_STALE_DAYS,
    today: date | str | None = None,
    config: ScoringConfig | None = None,
) -> ReviewReport:
    """Build a deterministic review report across `courses`."""
    if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
        raise ValueError(f"stale_days must be a non-negative int, got {stale_days!r}")
    anchor = _resolve_today(today)

    ebbinghaus_ready: list[ReviewItem] = []
    weak_stale: list[ReviewItem] = []
    combined: list[ReviewItem] = []

    for course in courses:
        for rec in iter_course_leaves(course):
            leaf = rec.leaf
            # Preset syllabus leaves not yet touched in dialogue must not flood review
            if not leaf.is_measured:
                continue
            unseen_days = _days_since_seen(leaf, anchor)

            is_ready = is_ebbinghaus_cooldown_ready(
                leaf,
                course.ceiling_mode,
                anchor,
                config=config,
            )
            is_weak = (
                WEAK_MIN_MASTERY <= leaf.mastery <= WEAK_MAX_MASTERY
                and (unseen_days is None or unseen_days >= stale_days)
            )

            if not is_ready and not is_weak:
                continue

            next_eligible = get_next_eligible_date(
                leaf, course.ceiling_mode, config=config
            )
            unlock_target = (
                min(MAX_MASTERY, leaf.mastery + 10) if is_ready else None
            )
            reason: Literal["ebbinghaus_cooldown_ready", "weak_stale", "both"] = (
                "both"
                if (is_ready and is_weak)
                else ("ebbinghaus_cooldown_ready" if is_ready else "weak_stale")
            )
            item = ReviewItem(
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
                reason=reason,
                days_since_seen=unseen_days,
                last_seen_at=leaf.last_seen_at,
                last_applied_date=leaf.last_applied_date,
                next_eligible_date=next_eligible,
                unlock_target_mastery=unlock_target,
                notes=list(leaf.notes),
            )
            combined.append(item)
            if is_ready:
                ebbinghaus_ready.append(item)
            if is_weak:
                weak_stale.append(item)

    # Sort deterministically: most overdue / lowest mastery first
    ebbinghaus_ready.sort(
        key=lambda x: (
            x.next_eligible_date or "",
            x.mastery,
            x.path,
        )
    )
    weak_stale.sort(
        key=lambda x: (
            x.mastery,
            -(x.days_since_seen if x.days_since_seen is not None else 10**6),
            x.path,
        )
    )
    reason_rank = {"both": 0, "ebbinghaus_cooldown_ready": 1, "weak_stale": 2}
    combined.sort(
        key=lambda x: (
            reason_rank[x.reason],
            x.mastery,
            -(x.days_since_seen if x.days_since_seen is not None else 10**6),
            x.path,
        )
    )

    return ReviewReport(
        as_of_date=anchor.isoformat(),
        stale_days=stale_days,
        ebbinghaus_ready=ebbinghaus_ready,
        weak_stale=weak_stale,
        items=combined,
    )


def select_recent_weak_nodes(
    courses: Sequence[Course],
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select up to `limit` recent weak/misconception leaves (`mastery <= 20` or with `notes`)."""
    candidates: list[LeafRecord] = []
    for course in courses:
        for rec in iter_course_leaves(course):
            if not rec.leaf.is_measured:
                continue
            if rec.leaf.mastery <= SUMMARY_WEAK_MAX_MASTERY or rec.leaf.notes:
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
    stale_days: int = DEFAULT_STALE_DAYS,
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
        stale_days=stale_days,
        today=today,
        config=config,
    )


def format_review_markdown(report: ReviewReport) -> str:
    """Render a Markdown daily review checklist."""
    lines: list[str] = [
        f"# KnowTree 每日复习与复盘清单（{report.as_of_date}）",
        "",
        f"> 筛选条件：遗忘曲线冷却到期可解锁下一档 `+10`，或掌握度 `10 ~ 30` 且超过 `{report.stale_days}` 天未见。",
        f"> 总计待处理：**{len(report.items)}** 项（遗忘曲线到期解锁 **{len(report.ebbinghaus_ready)}** 项｜待巩固薄弱点 **{len(report.weak_stale)}** 项）",
        "",
    ]

    if not report.items:
        lines.append("今日暂无到期解锁或长期未见的薄弱节点，继续保持！")
        return "\n".join(lines) + "\n"

    lines.append("## 遗忘曲线冷却到期（今日巩固可解锁下一档 +10）")
    lines.append("")
    if not report.ebbinghaus_ready:
        lines.append("- 暂无到期可解锁的遗忘曲线节点。")
    else:
        for item in report.ebbinghaus_ready:
            note_suffix = f" — 备注：{item.notes[-1]}" if item.notes else ""
            lines.append(
                f"- [ ] `{item.path}`：`{item.mastery}`（{item.label}，stage `{item.stage}` → "
                f"今日巩固可解锁 `{item.unlock_target_mastery}`，上次巩固 `{item.last_applied_date}`）{note_suffix}"
            )

    lines.append("")
    lines.append(f"## 待巩固薄弱点（10 ~ 30 且 >= {report.stale_days} 天未见）")
    lines.append("")
    if not report.weak_stale:
        lines.append("- 暂无符合条件的薄弱节点。")
    else:
        for item in report.weak_stale:
            days_text = (
                f"已 `{item.days_since_seen}` 天未见"
                if item.days_since_seen is not None
                else "尚未记录最近复习日期"
            )
            mode_tag = (
                "遗忘曲线"
                if item.ceiling_mode == CeilingMode.EBBINGHAUS.value
                else "冷启动置顶"
            )
            note_suffix = f" — 误区/备注：{item.notes[-1]}" if item.notes else ""
            lines.append(
                f"- [ ] `{item.path}`：`{item.mastery}`（{item.label}，{mode_tag}，{days_text}）{note_suffix}"
            )

    return "\n".join(lines) + "\n"
