"""Deterministic integer (0 ~ 100) scoring engine for OneTree.

Implements:
- 6-tier mastery semantics (`0`, `1~29`, `30~59`, `60~89`, `90~99`, `100`)
- 5-tier course-level initial self-assessment (`0 / 10 / 30 / 60 / 90`)
- 4 cognitive signals (`misconception` / `unfamiliar` / `exposed` / `applied`)
  with unified `+10` step, daily anti-farming cap, monotonic forgetting-curve
  ceiling (`ebbinghaus`) vs cold-start `full` ceiling, non-punitive guided
  exposure (`0 -> 10`, `>= 10` preserved), and 0-mastery misconception
  auto-downgrade to `unfamiliar`
- Equal-weight layer-by-layer integer half-up aggregation (L4+ -> L3 -> L2 -> L1)
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Sequence

from onetree.core.models import (
    CeilingMode,
    ChangeSource,
    Course,
    EBBINGHAUS_COOLDOWN_DAYS,
    GroupNode,
    INITIAL_RATING_MAP,
    INITIAL_RATING_TIER_MAP,
    INITIAL_RATING_VALUES,
    ContextEntry,
    NoteEntry,
    SourceRef,
    KnowledgeNode,
    LeafNode,
    MASTERY_TIER_LABELS,
    MAX_MASTERY,
    MAX_MISCONCEPTIONS_PER_NODE,
    MasteryTier,
    ModuleNode,
    STAGE_STEP,
    Signal,
    SkipReason,
    TransitionResult,
    UpdateStatus,
    validate_initial_rating,
    validate_mastery,
    validate_non_negative_int,
)
from onetree.core.utils import format_timestamp_minute, resolve_date, resolve_date_and_timestamp

STEP_UP: int = 10
MISCONCEPTION_PENALTY: int = 20
MIN_ACTIVE_SCORE: int = 10
UNFAMILIAR_THRESHOLD: int = 30
UNFAMILIAR_HIGH_RESET: int = 20
UNFAMILIAR_LOW_RESET: int = 10


def get_mastery_tier(score: int) -> MasteryTier:
    """Map an integer mastery score (0 ~ 100) to one of the 6 semantic tiers."""
    checked = validate_mastery(score, "score")
    if checked == 0:
        return MasteryTier.NONE
    if checked < 30:
        return MasteryTier.VAGUE
    if checked < 60:
        return MasteryTier.MODERATE
    if checked < 90:
        return MasteryTier.FAMILIAR
    if checked < 100:
        return MasteryTier.PROFICIENT
    return MasteryTier.MASTERED


def get_mastery_label(score: int) -> str:
    """Map an integer mastery score (0 ~ 100) to its Chinese 6-tier semantic label."""
    return MASTERY_TIER_LABELS[get_mastery_tier(score)]


def resolve_initial_rating(rating: int | str | MasteryTier) -> int:
    """Resolve a 5-tier course-level self-assessment into 0/10/30/60/90.

    Explicitly rejects 100 / '精通' / MasteryTier.MASTERED.
    """
    if isinstance(rating, bool):
        raise TypeError(f"rating cannot be bool: {rating!r}")
    if isinstance(rating, MasteryTier):
        if rating not in INITIAL_RATING_TIER_MAP:
            raise ValueError(
                f"MasteryTier.{rating.name} is not allowed for self-assessment"
            )
        return INITIAL_RATING_TIER_MAP[rating]
    if isinstance(rating, int):
        return validate_initial_rating(rating, "rating")
    if isinstance(rating, str):
        cleaned = rating.strip()
        if cleaned in INITIAL_RATING_MAP:
            return INITIAL_RATING_MAP[cleaned]
        upper = cleaned.upper()
        for tier, score in INITIAL_RATING_TIER_MAP.items():
            if upper == tier.value:
                return score
        if upper == MasteryTier.MASTERED.value:
            raise ValueError("MasteryTier.MASTERED is not allowed for self-assessment")
        if cleaned.isascii() and cleaned.isdigit():
            return validate_initial_rating(int(cleaned), "rating")
        raise ValueError(
            f"Invalid initial rating {rating!r}; expected one of "
            f"{list(INITIAL_RATING_MAP.keys())} or {INITIAL_RATING_VALUES}"
        )
    raise TypeError(
        f"rating must be int, str, or MasteryTier, got {type(rating).__name__}"
    )


def initial_ceiling(
    prior: int,
    ceiling_mode: CeilingMode | str,
) -> int:
    """Compute the initial mastery ceiling for a leaf initialized at `prior`."""
    checked_prior = validate_mastery(prior, "prior")
    mode = CeilingMode(ceiling_mode)
    if mode == CeilingMode.FULL:
        return MAX_MASTERY
    return max(STAGE_STEP, min(MAX_MASTERY, ((checked_prior + 9) // 10) * 10))


def make_leaf(
    node_id: str,
    name: str,
    prior: int,
    ceiling_mode: CeilingMode | str,
) -> LeafNode:
    """Instantiate an untouched LeafNode at `prior` with `evidence_count=0`."""
    checked_prior = validate_mastery(prior, "prior")
    ceiling = initial_ceiling(checked_prior, ceiling_mode)
    return LeafNode(
        id=node_id,
        name=name,
        mastery=checked_prior,
        ceiling=ceiling,
        last_applied_date=None,
        last_seen_at=None,
        evidence_count=0,
        misconceptions=[],
        insights=[],
        learned_points=[],
        contexts=[],
    )


def _append_note_entry(
    entries: list[NoteEntry],
    entry: NoteEntry,
    *,
    max_items: int | None = None,
) -> list[NoteEntry]:
    deduped = [existing for existing in entries if existing.content != entry.content]
    deduped.append(entry)
    return deduped[-max_items:] if max_items is not None else deduped


def _append_context_entry(entries: list[ContextEntry], entry: ContextEntry) -> list[ContextEntry]:
    for index, existing in enumerate(entries):
        if existing.context == entry.context:
            sources = list(existing.sources)
            seen = {(source.kind, source.ref) for source in sources}
            sources.extend(source for source in entry.sources if (source.kind, source.ref) not in seen)
            merged = ContextEntry(existing.at, existing.context, tuple(sources))
            return [*entries[:index], merged, *entries[index + 1:]]
    return [*entries, entry]


def _clean_optional_text(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string or None")
    return value.strip() or None


def _next_eligible_date_obj(
    node: LeafNode,
    mode: CeilingMode,
    cooldown_days: Sequence[int],
) -> date | None:
    if node.mastery >= MAX_MASTERY or node.last_applied_date is None:
        return None
    last_date = date.fromisoformat(node.last_applied_date)
    if mode == CeilingMode.FULL or node.mastery < node.ceiling:
        return last_date + timedelta(days=1)
    return last_date + timedelta(days=cooldown_days[node.stage - 1])


def apply_signal(
    node: LeafNode,
    signal: Signal | str,
    ceiling_mode: CeilingMode | str,
    *,
    created_node: bool = False,
    today: date | str | None = None,
    now_iso: str | None = None,
    note: str | None = None,
    insight: str | None = None,
    learned: str | None = None,
    context: str | None = None,
    sources: Sequence[SourceRef] = (),
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> TransitionResult:
    """Apply a deterministic cognitive signal to `node` in-place."""
    resolved_signal = Signal(signal)
    resolved_mode = CeilingMode(ceiling_mode)
    today_date, today_str, timestamp_str = resolve_date_and_timestamp(today, now_iso)
    at_minute = format_timestamp_minute(timestamp_str, today_str)
    cleaned_note = _clean_optional_text(note, "note")
    cleaned_insight = _clean_optional_text(insight, "insight")
    cleaned_learned = _clean_optional_text(learned, "learned")
    cleaned_context = _clean_optional_text(context, "context")
    resolved_sources = tuple(source if isinstance(source, SourceRef) else SourceRef.from_dict(source) for source in sources)

    base = node.mastery
    ceiling_before = node.ceiling
    stage_before = node.stage

    new_score = base
    new_ceiling = ceiling_before
    new_last_applied = node.last_applied_date
    status = UpdateStatus.APPLIED
    skip_reason: SkipReason | None = None
    next_eligible_date: str | None = None

    # Auto-downgrade `misconception` -> `unfamiliar` on 0-mastery nodes so a
    # negative `misconception` signal never produces a paradoxical 0 -> 10 gain.
    effective_signal = (
        Signal.UNFAMILIAR
        if resolved_signal == Signal.MISCONCEPTION and base == 0
        else resolved_signal
    )

    if effective_signal in {Signal.MISCONCEPTION, Signal.UNFAMILIAR}:
        if effective_signal == Signal.MISCONCEPTION:
            new_score = max(MIN_ACTIVE_SCORE, base - MISCONCEPTION_PENALTY)
        else:
            new_score = (
                UNFAMILIAR_HIGH_RESET
                if base > UNFAMILIAR_THRESHOLD
                else UNFAMILIAR_LOW_RESET
            )
        if resolved_mode == CeilingMode.EBBINGHAUS:
            # Monotonic unlocked ceiling: preserve ceiling/stage.
            # If the node lands at its current ceiling (e.g. 0 -> 10 or re-exposed at 10/10),
            # anchor today as the forgetting-curve start so it enters review on schedule;
            # otherwise clear stale past date for daily +10 recovery (keep today's anti-farming cap).
            if new_score == new_ceiling:
                new_last_applied = today_str
            elif new_last_applied != today_str:
                new_last_applied = None
        else:
            new_ceiling = MAX_MASTERY
        if resolved_signal == Signal.MISCONCEPTION and cleaned_note is not None:
            node.misconceptions = _append_note_entry(
                node.misconceptions,
                NoteEntry(at=at_minute, content=cleaned_note),
                max_items=MAX_MISCONCEPTIONS_PER_NODE,
            )

    elif effective_signal == Signal.EXPOSED:
        new_score = MIN_ACTIVE_SCORE if base == 0 else base
        if resolved_mode == CeilingMode.FULL:
            new_ceiling = MAX_MASTERY
        elif new_score == new_ceiling and new_last_applied is None:
            # First exposure at ceiling (e.g. 0 -> 10 or untouched preset): anchor today
            # without ever resetting an existing cooldown countdown.
            new_last_applied = today_str

    elif effective_signal == Signal.APPLIED:
        if base >= MAX_MASTERY:
            new_score = MAX_MASTERY
            status = UpdateStatus.SKIPPED
            skip_reason = SkipReason.ALREADY_MASTERED
        elif node.last_applied_date == today_str:
            new_score = base
            status = UpdateStatus.SKIPPED
            skip_reason = SkipReason.DAILY_CAP_REACHED
        elif resolved_mode == CeilingMode.FULL or base < ceiling_before:
            if resolved_mode == CeilingMode.FULL:
                new_ceiling = MAX_MASTERY
            new_score = min(new_ceiling, base + STEP_UP)
            new_last_applied = today_str
        else:
            eligible_date = _next_eligible_date_obj(node, resolved_mode, cooldown_days)
            required_days = cooldown_days[stage_before - 1]
            if node.last_applied_date is None:
                new_score = base
                new_last_applied = today_str
                status = UpdateStatus.SKIPPED
                skip_reason = SkipReason.COOLDOWN_ANCHORED
                next_eligible_date = (
                    today_date + timedelta(days=required_days)
                ).isoformat()
            else:
                if eligible_date is not None and today_date >= eligible_date:
                    new_ceiling = min(MAX_MASTERY, (stage_before + 1) * STAGE_STEP)
                    new_score = min(new_ceiling, base + STEP_UP)
                    new_last_applied = today_str
                else:
                    new_score = base
                    status = UpdateStatus.SKIPPED
                    skip_reason = SkipReason.COOLDOWN_ACTIVE
                    next_eligible_date = eligible_date.isoformat() if eligible_date else None
    node.mastery = new_score
    node.ceiling = new_ceiling
    node.last_applied_date = new_last_applied
    node.last_seen_at = timestamp_str
    if cleaned_insight is not None:
        node.insights = _append_note_entry(
            node.insights,
            NoteEntry(at=at_minute, content=cleaned_insight),
        )
    if cleaned_learned is not None:
        node.learned_points = _append_note_entry(
            node.learned_points,
            NoteEntry(at=at_minute, content=cleaned_learned),
        )
    if cleaned_context is not None or resolved_sources:
        node.contexts = _append_context_entry(
            node.contexts,
            ContextEntry(at=at_minute, context=cleaned_context, sources=resolved_sources),
        )
    if created_node:
        node.evidence_count = 1
    elif status == UpdateStatus.APPLIED or (
        node.evidence_count == 0 and skip_reason == SkipReason.COOLDOWN_ANCHORED
    ):
        node.evidence_count += 1

    return TransitionResult(
        node=node,
        signal=effective_signal,
        source=ChangeSource.SKILL,
        created_node=created_node,
        before=base,
        after=new_score,
        delta=new_score - base,
        ceiling_after=new_ceiling,
        status=status,
        skip_reason=skip_reason,
        next_eligible_date=next_eligible_date,
        note=cleaned_note,
        insight=cleaned_insight,
        learned=cleaned_learned,
        context=cleaned_context,
        sources=list(resolved_sources),
    )


def _validate_manual_set_value(value: int) -> int:
    checked = validate_mastery(value, "value")
    if checked % STAGE_STEP != 0:
        raise ValueError(
            f"Manual set value must be a multiple of {STAGE_STEP} in 0..100, got {checked}"
        )
    return checked


def apply_manual_set(
    node: LeafNode,
    value: int,
    ceiling_mode: CeilingMode | str,
    *,
    created_node: bool = False,
    today: date | str | None = None,
    now_iso: str | None = None,
    note: str | None = None,
) -> TransitionResult:
    """Manually override `node`'s mastery to a multiple of 10 (0 ~ 100) in-place."""
    checked_value = _validate_manual_set_value(value)
    resolved_mode = CeilingMode(ceiling_mode)
    _, today_str, timestamp_str = resolve_date_and_timestamp(today, now_iso)
    cleaned_note = note.strip() if note is not None and note.strip() else None

    before = node.mastery
    if resolved_mode == CeilingMode.FULL:
        new_ceiling = MAX_MASTERY
        node.last_applied_date = None
    else:
        new_ceiling = max(STAGE_STEP, checked_value)
        node.last_applied_date = today_str if 0 < checked_value < MAX_MASTERY else None

    node.mastery = checked_value
    node.ceiling = new_ceiling
    node.last_seen_at = timestamp_str
    node.evidence_count = 1 if created_node else node.evidence_count + 1

    return TransitionResult(
        node=node,
        signal=None,
        source=ChangeSource.MANUAL,
        created_node=created_node,
        before=before,
        after=checked_value,
        delta=checked_value - before,
        ceiling_after=new_ceiling,
        status=UpdateStatus.APPLIED,
        skip_reason=None,
        next_eligible_date=None,
        note=cleaned_note,
    )


def get_next_eligible_date(
    node: LeafNode,
    ceiling_mode: CeilingMode | str,
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> str | None:
    """Return ISO YYYY-MM-DD when `node` can next gain +10 via `applied`, or None."""
    mode = CeilingMode(ceiling_mode)
    eligible = _next_eligible_date_obj(node, mode, cooldown_days)
    return eligible.isoformat() if eligible is not None else None


def is_ebbinghaus_cooldown_ready(
    node: LeafNode,
    ceiling_mode: CeilingMode | str,
    today: date | str,
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> bool:
    """Return True if an `ebbinghaus` leaf at its ceiling (< 100) has finished cooldown today."""
    if CeilingMode(ceiling_mode) != CeilingMode.EBBINGHAUS:
        return False
    if node.mastery >= MAX_MASTERY or node.mastery < node.ceiling:
        return False
    today_date = resolve_date(today)
    eligible = _next_eligible_date_obj(node, CeilingMode.EBBINGHAUS, cooldown_days)
    return eligible is not None and today_date >= eligible


def get_today_gain_info(
    node: LeafNode,
    ceiling_mode: CeilingMode | str,
    today: date | str | None = None,
    *,
    cooldown_days: Sequence[int] = EBBINGHAUS_COOLDOWN_DAYS,
) -> tuple[str, int] | None:
    """Return `(gain_reason, target_mastery)` if `applied` today immediately raises mastery.

    Excludes untouched nodes (`not is_measured` or missing `last_seen_at`),
    already-mastered nodes (`100`), same-day `applied` nodes, nodes already
    seen/changed today (`last_seen_at[:10] >= today`, preventing same-day quiz
    loops on `recovery`/`full_mode` nodes), and nodes that would be skipped as
    `cooldown_anchored` or `cooldown_active`.
    """
    if not node.is_measured or not node.last_seen_at or node.mastery >= MAX_MASTERY:
        return None
    anchor = resolve_date(today)
    today_str = anchor.isoformat()
    if node.last_applied_date == today_str or node.last_seen_at[:10] >= today_str:
        return None

    mode = CeilingMode(ceiling_mode)
    if mode == CeilingMode.FULL:
        target = min(MAX_MASTERY, node.mastery + STEP_UP)
        return ("full_mode", target) if target > node.mastery else None
    if node.mastery < node.ceiling:
        target = min(node.ceiling, node.mastery + STEP_UP)
        return ("recovery", target) if target > node.mastery else None
    if is_ebbinghaus_cooldown_ready(node, mode, anchor, cooldown_days=cooldown_days):
        new_ceiling = min(MAX_MASTERY, (node.stage + 1) * STAGE_STEP)
        target = min(new_ceiling, node.mastery + STEP_UP)
        return ("cooldown_ready", target) if target > node.mastery else None
    return None


def round_half_up_div(numerator: int, denominator: int) -> int:
    """Pure-integer half-up division (四舍五入) with zero floating-point error."""
    validate_non_negative_int(numerator, "numerator")
    checked_den = validate_non_negative_int(denominator, "denominator")
    if checked_den == 0:
        raise ValueError("denominator must be positive")
    return (numerator * 2 + checked_den) // (2 * checked_den)


def collect_leaves(nodes: Sequence[KnowledgeNode]) -> list[LeafNode]:
    """Recursively collect all LeafNodes under a sequence of L4+ nodes."""
    leaves: list[LeafNode] = []
    for node in nodes:
        if isinstance(node, LeafNode):
            leaves.append(node)
        else:
            leaves.extend(collect_leaves(node.children))
    return leaves


def recompute_group_mastery(group: GroupNode) -> int:
    """Recompute L4+ GroupNode.computed_mastery as equal-weight mean of direct children."""
    if not group.children:
        group.computed_mastery = 0
        return 0
    child_scores = [
        recompute_group_mastery(child) if isinstance(child, GroupNode) else child.mastery
        for child in group.children
    ]
    group.computed_mastery = round_half_up_div(sum(child_scores), len(child_scores))
    return group.computed_mastery


def compute_module_mastery(
    prior: int,
    child_scores: Sequence[int],
) -> int:
    """Compute L3 module mastery as equal-weight integer arithmetic mean of direct children."""
    checked_prior = validate_mastery(prior, "prior")
    if not child_scores:
        return checked_prior
    total = sum(child_scores)
    return round_half_up_div(total, len(child_scores))


def recompute_module_mastery(module: ModuleNode) -> int:
    """Recompute all L4+ groups inside `module` and update `module.computed_mastery`."""
    child_scores = [
        recompute_group_mastery(child) if isinstance(child, GroupNode) else child.mastery
        for child in module.children
    ]
    module.computed_mastery = compute_module_mastery(module.prior, child_scores)
    return module.computed_mastery


def recompute_course_mastery(course: Course) -> int:
    """Recompute L4+ -> L3 -> L2 mastery across the entire course tree."""
    for module in course.modules:
        recompute_module_mastery(module)
    if not course.modules:
        course.computed_mastery = course.initial_rating
        return course.computed_mastery
    total = sum(module.computed_mastery for module in course.modules)
    course.computed_mastery = round_half_up_div(total, len(course.modules))
    return course.computed_mastery


def compute_discipline_mastery(courses: Sequence[Course]) -> dict[str, int]:
    """Aggregate L1 discipline mastery as arithmetic mean of L2 course masteries.

    When a discipline contains both populated courses and empty fallback categories
    (e.g. `其他知识`), empty courses are excluded so they do not dilute active scores.
    """
    grouped: dict[str, list[Course]] = {}
    for course in courses:
        grouped.setdefault(course.discipline, []).append(course)
    result: dict[str, int] = {}
    for discipline, disc_courses in grouped.items():
        populated = [c for c in disc_courses if c.modules]
        active = populated if populated else disc_courses
        scores = [c.computed_mastery for c in active]
        result[discipline] = round_half_up_div(sum(scores), len(scores))
    return result
