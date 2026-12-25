"""Forgetting-curve unlock review selection, weak-node summary, and Markdown export.

`knowtree review` tracks ONLY measured `ebbinghaus` leaves whose cooldown has
elapsed so consolidating today immediately unlocks the next `+10` ceiling stage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Sequence

from knowtree.core.models import (
    Course,
    EBBINGHAUS_COOLDOWN_DAYS,
    MAX_MASTERY,
)
from knowtree.core.scoring import (
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    is_ebbinghaus_cooldown_ready,
)
from knowtree.core.storage import KnowTreeStore
from knowtree.core.utils import iter_course_leaves, resolve_date


@dataclass(frozen=True)
class ReviewItem:
    """A forgetting-curve unlock candidate returned by `build_review_report`."""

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
    next_eligible_date: str | None
    unlock_target_mastery: int
    misconceptions: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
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
            "next_eligible_date": self.next_eligible_date,
            "unlock_target_mastery": self.unlock_target_mastery,
            "misconceptions": [dict(item) for item in self.misconceptions],
        }


@dataclass(frozen=True)
class ReviewReport:
    """Structured review report listing forgetting-curve cooldown-ready nodes."""

    as_of_date: str
    items: list[ReviewItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.as_of_date,
            "count": len(self.items),
            "items": [item.to_dict() for item in self.items],
        }


def build_review_report(
    courses: Sequence[Course],
    *,
    today: date | str | None = None,
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> ReviewReport:
    """Build a deterministic forgetting-curve unlock review report across `courses`."""
    anchor = resolve_date(today)
    items: list[ReviewItem] = []

    for course in courses:
        for rec in iter_course_leaves(course):
            leaf = rec.leaf
            if not leaf.is_measured:
                continue
            if not is_ebbinghaus_cooldown_ready(
                leaf,
                course.ceiling_mode,
                anchor,
                cooldown_days=cooldown_days,
            ):
                continue

            items.append(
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
                    next_eligible_date=get_next_eligible_date(
                        leaf, course.ceiling_mode, cooldown_days=cooldown_days
                    ),
                    unlock_target_mastery=min(MAX_MASTERY, leaf.ceiling + 10),
                    misconceptions=[entry.to_dict() for entry in leaf.misconceptions],
                )
            )

    items.sort(key=lambda x: (x.next_eligible_date or "", x.mastery, x.path))
    return ReviewReport(as_of_date=anchor.isoformat(), items=items)


def build_store_review_report(
    store: KnowTreeStore,
    *,
    today: date | str | None = None,
    course_filter: str | None = None,
) -> ReviewReport:
    """Build a review report directly from a KnowTreeStore."""
    courses = (
        [store.find_course(course_filter)]
        if course_filter
        else store.list_courses()
    )
    return build_review_report(courses, today=today)
