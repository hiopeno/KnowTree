"""Shared pure utility helpers for KnowTree (single source of truth).

Centralizes:
- Strict date & ISO timestamp resolution (`resolve_date`, `resolve_date_and_timestamp`)
- Punctuation- and case-tolerant key normalization (`normalize_key`)
- Weak/misconception leaf predicate (`is_weak_leaf`)
- Changelog daily aggregation & timeline grouping (`summarize_changelog`)
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import re
from typing import Any, Sequence

from knowtree.core.models import (
    ChangeSource,
    ChangelogEntry,
    Course,
    GroupNode,
    KnowledgeNode,
    LeafNode,
    Signal,
    UpdateStatus,
)

_SUMMARY_WEAK_MAX_MASTERY: int = 20
_WEAK_MISCONCEPTION_MAX_MASTERY: int = 60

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
_SAFE_ID_RE = re.compile(r"[^\w]+", flags=re.UNICODE)


@dataclass(frozen=True)
class LeafRecord:
    course: Course
    path: str
    leaf: LeafNode


def iter_course_leaves(course: Course) -> list[LeafRecord]:
    records: list[LeafRecord] = []

    def walk(prefix: list[str], nodes: Sequence[KnowledgeNode]) -> None:
        for node in nodes:
            path = [*prefix, node.name]
            if isinstance(node, LeafNode):
                records.append(LeafRecord(course, "/".join(path), node))
            elif isinstance(node, GroupNode):
                walk(path, node.children)

    for module in course.modules:
        walk([course.name, module.name], module.children)
    return records


def slugify_id(name: str, prefix: str = "node") -> str:
    cleaned = name.strip().lower()
    slug = _SAFE_ID_RE.sub("_", cleaned).strip("_")
    if not slug or slug in {".", ".."}:
        return f"{prefix}_{hashlib.sha1(name.encode('utf-8')).hexdigest()[:8]}"
    return slug


def make_unique_id(base: str, used: set[str]) -> str:
    if base not in used:
        return base
    counter = 2
    while f"{base}_{counter}" in used:
        counter += 1
    return f"{base}_{counter}"


def split_csv_tokens(raw: str | Sequence[str]) -> list[str]:
    values = [raw] if isinstance(raw, str) else raw
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        for part in re.split(r"[,，;；]", value):
            token = " ".join(part.strip().split())
            if token and token not in seen:
                seen.add(token)
                result.append(token)
    return result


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
        try:
            parsed = date.fromisoformat(today)
        except ValueError as exc:
            raise ValueError(f"today must be a valid YYYY-MM-DD date, got {today!r}") from exc
        if parsed.isoformat() != today:
            raise ValueError(f"today must be a YYYY-MM-DD date, got {today!r}")
        return parsed
    raise TypeError(
        f"today must be datetime.date, YYYY-MM-DD str, or None, "
        f"got {type(today).__name__}"
    )


def resolve_date_and_timestamp(
    today: date | str | None = None,
    now_iso: str | None = None,
) -> tuple[date, str, str]:
    """Resolve `(anchor_date, YYYY-MM-DD str, ISO-8601 timestamp)` deterministically."""
    local_now = datetime.now().astimezone() if now_iso is None else None
    if today is None:
        if now_iso is not None:
            try:
                resolved_date = datetime.fromisoformat(now_iso).date()
            except ValueError as exc:
                raise ValueError(f"now_iso must be a valid ISO timestamp: {now_iso!r}") from exc
        else:
            assert local_now is not None
            resolved_date = local_now.date()
    else:
        resolved_date = resolve_date(today)

    today_str = resolved_date.isoformat()
    if now_iso is not None:
        try:
            datetime.fromisoformat(now_iso)
        except ValueError as exc:
            raise ValueError(f"now_iso must be a valid ISO timestamp: {now_iso!r}") from exc
        resolved_ts = now_iso
    else:
        assert local_now is not None
        resolved_ts = datetime.combine(
            resolved_date,
            local_now.time(),
            tzinfo=local_now.tzinfo,
        ).isoformat(timespec="seconds")
    return resolved_date, today_str, resolved_ts


def format_timestamp_minute(timestamp: str | None, fallback_date: str = "") -> str:
    if timestamp:
        try:
            return datetime.fromisoformat(timestamp).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            pass
    return fallback_date


def is_weak_leaf(leaf: LeafNode) -> bool:
    """Return True for measured low-mastery leaves or leaves with recent misconceptions."""
    if not leaf.is_measured:
        return False
    return leaf.mastery <= _SUMMARY_WEAK_MAX_MASTERY or (
        leaf.mastery < _WEAK_MISCONCEPTION_MAX_MASTERY and bool(leaf.misconceptions)
    )


def _aggregate_changelog_bucket(items: Sequence[dict[str, Any]]) -> dict[str, int]:
    created_nodes = 0
    misconceptions = 0
    unfamiliars = 0
    exposures = 0
    applied_gains = 0
    manual_sets = 0
    inits = 0
    skipped = 0
    net_delta = 0

    for item in items:
        if item["source"] == ChangeSource.INIT.value:
            inits += 1
            continue
        if item["created_node"]:
            created_nodes += 1
        if item["status"] == UpdateStatus.SKIPPED.value:
            skipped += 1
            continue
        net_delta += item["delta"]
        if item["source"] == ChangeSource.MANUAL.value:
            manual_sets += 1
        elif item["signal"] == Signal.MISCONCEPTION.value:
            misconceptions += 1
        elif item["signal"] == Signal.UNFAMILIAR.value:
            unfamiliars += 1
        elif item["signal"] == Signal.EXPOSED.value:
            exposures += 1
        elif item["signal"] == Signal.APPLIED.value:
            applied_gains += 1

    return {
        "event_count": len(items),
        "created_nodes": created_nodes,
        "misconceptions": misconceptions,
        "unfamiliars": unfamiliars,
        "exposures": exposures,
        "applied_gains": applied_gains,
        "manual_sets": manual_sets,
        "inits": inits,
        "skipped": skipped,
        "net_delta": net_delta,
    }


def summarize_changelog(entries: Sequence[ChangelogEntry]) -> dict[str, Any]:
    """Compute overall summary, chronological daily buckets, and reverse-chronological timeline."""
    serialized = [entry.to_dict() for entry in entries]
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in serialized:
        buckets[item["date"]].append(item)

    bucket_summaries = {
        day: _aggregate_changelog_bucket(items) for day, items in buckets.items()
    }
    daily = [{"date": day, **bucket_summaries[day]} for day in sorted(buckets)]
    timeline = [
        {
            "date": day,
            "summary": bucket_summaries[day],
        "entries": list(reversed(buckets[day])),
        }
        for day in sorted(buckets.keys(), reverse=True)
    ]
    return {
        "summary": _aggregate_changelog_bucket(serialized),
        "daily": daily,
        "timeline": timeline,
    }
