"""Shared pure utility helpers for KnowTree (single source of truth).

Centralizes:
- Strict date & ISO timestamp resolution (`resolve_date`, `resolve_date_and_timestamp`)
- Punctuation- and case-tolerant key normalization (`normalize_key`)
- Weak/misconception leaf predicate (`is_weak_leaf`)
- Changelog daily aggregation & timeline grouping (`summarize_changelog`)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
import re
from typing import Any, Sequence

from knowtree.models import (
    ChangeSource,
    ChangelogEntry,
    LeafNode,
    Signal,
    UpdateStatus,
    validate_iso_date,
)

SUMMARY_WEAK_MAX_MASTERY: int = 20
WEAK_NOTE_MAX_MASTERY: int = 60

_PUNCT_TRANS = str.maketrans(
    {
        "（": "(",
        "）": ")",
        "：": ":",
        "，": ",",
        "–": "-",
        "—": "-",
        "－": "-",
        "　": " ",
    }
)
_SPACE_AROUND_PUNCT_RE = re.compile(r"\s*([():,])\s*")


def normalize_key(text: str) -> str:
    """Normalize a path segment, lookup key, or identifier for tolerant matching."""
    folded = text.translate(_PUNCT_TRANS).strip().casefold()
    folded = _SPACE_AROUND_PUNCT_RE.sub(r"\1", folded)
    return " ".join(folded.split())


def resolve_date(today: date | str | None = None) -> date:
    """Resolve an optional `date | YYYY-MM-DD str | None` to a concrete `date`."""
    if today is None:
        return datetime.now().astimezone().date()
    if isinstance(today, date) and not isinstance(today, datetime):
        return today
    if isinstance(today, str):
        checked = validate_iso_date(today, "today")
        assert checked is not None
        return date.fromisoformat(checked)
    raise TypeError(
        f"today must be datetime.date, YYYY-MM-DD str, or None, "
        f"got {type(today).__name__}"
    )


def resolve_date_and_timestamp(
    today: date | str | None = None,
    now_iso: str | None = None,
) -> tuple[date, str, str]:
    """Resolve `(anchor_date, YYYY-MM-DD str, ISO-8601 timestamp)` deterministically."""
    local_now = datetime.now().astimezone()
    if today is None:
        resolved_date = (
            datetime.fromisoformat(now_iso).date()
            if now_iso is not None
            else local_now.date()
        )
    else:
        resolved_date = resolve_date(today)

    today_str = resolved_date.isoformat()
    if now_iso is not None:
        resolved_ts = now_iso
    else:
        resolved_ts = datetime.combine(
            resolved_date,
            local_now.time(),
            tzinfo=local_now.tzinfo,
        ).isoformat(timespec="seconds")
    return resolved_date, today_str, resolved_ts


def is_weak_leaf(leaf: LeafNode) -> bool:
    """Return True when a measured leaf is weak (`<= 20`) or `< 60` with misconception notes."""
    if not leaf.is_measured:
        return False
    return leaf.mastery <= SUMMARY_WEAK_MAX_MASTERY or (
        leaf.mastery < WEAK_NOTE_MAX_MASTERY and bool(leaf.notes)
    )


def _aggregate_changelog_bucket(items: Sequence[ChangelogEntry]) -> dict[str, int]:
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


def summarize_changelog(entries: Sequence[ChangelogEntry]) -> dict[str, Any]:
    """Compute overall summary, chronological daily buckets, and reverse-chronological timeline."""
    buckets: dict[str, list[ChangelogEntry]] = defaultdict(list)
    for entry in entries:
        buckets[entry.date].append(entry)

    daily = [
        {"date": day, **_aggregate_changelog_bucket(buckets[day])}
        for day in sorted(buckets.keys())
    ]
    timeline = [
        {
            "date": day,
            "summary": _aggregate_changelog_bucket(buckets[day]),
            "entries": [e.to_dict() for e in reversed(buckets[day])],
        }
        for day in sorted(buckets.keys(), reverse=True)
    ]
    return {
        "summary": _aggregate_changelog_bucket(entries),
        "daily": daily,
        "timeline": timeline,
        "entries": [entry.to_dict() for entry in entries],
    }
