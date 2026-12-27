"""Consolidation review selection for leaves that can immediately gain mastery today.

`knowtree review` collects all measured, previously changed leaves eligible for a
guaranteed `+10` gain via `applied` today (`cooldown_ready`, `recovery`, and
`full_mode`), sorted by most recent change (`last_seen_at` descending).
"""

from __future__ import annotations

from collections.abc import Sequence as SequenceABC
from dataclasses import dataclass
from datetime import date
from typing import Any, Sequence

from knowtree.core.models import (
    Course,
    EBBINGHAUS_COOLDOWN_DAYS,
)
from knowtree.core.scoring import (
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    get_today_gain_info,
)
from knowtree.core.storage import KnowTreeStore
from knowtree.core.utils import iter_course_leaves, resolve_date

DEFAULT_REVIEW_LIMIT: int = 10
MAX_REVIEW_LIMIT: int = 50


@dataclass(frozen=True)
class ReviewItem:
    """A gainable consolidation candidate returned by `build_review_report`."""

    course_id: str
    discipline: str
    course_name: str
    path: str
    name: str
    mastery: int
    tier: str
    label: str
    ceiling: int
    last_applied_date: str | None
    last_seen_at: str | None
    next_eligible_date: str | None
    target_mastery: int
    gain_reason: str
    misconceptions: list[dict[str, Any]]
    learned_points: list[dict[str, Any]]
    insights: list[dict[str, Any]]
    latest_context: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        latest_context: dict[str, Any] | None = None
        if self.latest_context is not None:
            latest_context = dict(self.latest_context)
            if "sources" in latest_context:
                latest_context["sources"] = [dict(src) for src in latest_context["sources"]]
        return {
            "course_id": self.course_id,
            "discipline": self.discipline,
            "course_name": self.course_name,
            "path": self.path,
            "name": self.name,
            "mastery": self.mastery,
            "tier": self.tier,
            "label": self.label,
            "ceiling": self.ceiling,
            "last_applied_date": self.last_applied_date,
            "last_seen_at": self.last_seen_at,
            "next_eligible_date": self.next_eligible_date,
            "target_mastery": self.target_mastery,
            "gain_reason": self.gain_reason,
            "misconceptions": [dict(item) for item in self.misconceptions],
            "learned_points": [dict(item) for item in self.learned_points],
            "insights": [dict(item) for item in self.insights],
            "latest_context": latest_context,
        }


@dataclass(frozen=True)
class ReviewReport:
    """Structured review report listing gainable nodes sorted by recency."""

    as_of_date: str
    total_eligible: int
    items: list[ReviewItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.as_of_date,
            "total_eligible": self.total_eligible,
            "count": len(self.items),
            "items": [item.to_dict() for item in self.items],
        }


def _validate_review_limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError(f"limit must be an integer between 1 and {MAX_REVIEW_LIMIT}")
    if limit < 1 or limit > MAX_REVIEW_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_REVIEW_LIMIT}, got {limit}")
    return limit


def _normalize_exclude_paths(exclude_paths: Sequence[str] | None) -> set[str]:
    if exclude_paths is None:
        return set()
    if isinstance(exclude_paths, (str, bytes)) or not isinstance(exclude_paths, SequenceABC):
        raise TypeError("exclude_paths must be an array of strings")
    excluded: set[str] = set()
    for raw in exclude_paths:
        if not isinstance(raw, str):
            raise TypeError("exclude_paths must be an array of strings")
        cleaned = raw.strip()
        if cleaned:
            excluded.add(cleaned)
    return excluded


def build_review_report(
    courses: Sequence[Course],
    *,
    today: date | str | None = None,
    limit: int | None = None,
    exclude_paths: Sequence[str] | None = None,
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> ReviewReport:
    """Build a deterministic consolidation review report across `courses`."""
    checked_limit = _validate_review_limit(limit)
    excluded = _normalize_exclude_paths(exclude_paths)
    anchor = resolve_date(today)
    all_eligible: list[ReviewItem] = []

    for course in courses:
        for rec in iter_course_leaves(course):
            leaf = rec.leaf
            gain_info = get_today_gain_info(
                leaf,
                course.ceiling_mode,
                anchor,
                cooldown_days=cooldown_days,
            )
            if gain_info is None:
                continue
            gain_reason, target_mastery = gain_info

            all_eligible.append(
                ReviewItem(
                    course_id=course.course_id,
                    discipline=course.discipline,
                    course_name=course.name,
                    path=rec.path,
                    name=leaf.name,
                    mastery=leaf.mastery,
                    tier=get_mastery_tier(leaf.mastery).value,
                    label=get_mastery_label(leaf.mastery),
                    ceiling=leaf.ceiling,
                    last_applied_date=leaf.last_applied_date,
                    last_seen_at=leaf.last_seen_at,
                    next_eligible_date=get_next_eligible_date(
                        leaf, course.ceiling_mode, cooldown_days=cooldown_days
                    ),
                    target_mastery=target_mastery,
                    gain_reason=gain_reason,
                    misconceptions=[entry.to_dict() for entry in leaf.misconceptions],
                    learned_points=[entry.to_dict() for entry in leaf.learned_points],
                    insights=[entry.to_dict() for entry in leaf.insights],
                    latest_context=leaf.contexts[-1].to_dict() if leaf.contexts else None,
                )
            )

    total_eligible = len(all_eligible)
    items = [item for item in all_eligible if item.path not in excluded]
    items.sort(key=lambda x: x.path)
    items.sort(key=lambda x: x.last_seen_at or "", reverse=True)
    if checked_limit is not None:
        items = items[:checked_limit]
    return ReviewReport(
        as_of_date=anchor.isoformat(),
        total_eligible=total_eligible,
        items=items,
    )


def build_store_review_report(
    store: KnowTreeStore,
    *,
    today: date | str | None = None,
    course_filter: str | None = None,
    limit: int | None = DEFAULT_REVIEW_LIMIT,
    exclude_paths: Sequence[str] | None = None,
) -> ReviewReport:
    """Build a review report directly from a KnowTreeStore."""
    courses = (
        [store.find_course(course_filter)]
        if course_filter
        else store.list_courses()
    )
    return build_review_report(
        courses,
        today=today,
        limit=limit,
        exclude_paths=exclude_paths,
    )
