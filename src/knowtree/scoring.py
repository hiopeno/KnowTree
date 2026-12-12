"""Deterministic integer (0 ~ 100) scoring engine for KnowTree.

Implements:
- 6-tier mastery semantics (`0`, `1~29`, `30~59`, `60~89`, `90~99`, `100`)
- 5-tier course-level initial self-assessment (`0 / 10 / 30 / 60 / 90`)
- 3 cognitive signals (`misconception` / `unfamiliar` / `applied`) with unified
  `+10` step, daily anti-farming cap, monotonic forgetting-curve ceiling
  (`ebbinghaus`) vs cold-start `full` ceiling, and 0-mastery misconception
  auto-downgrade to `unfamiliar`
- Equal-weight layer-by-layer integer half-up aggregation (L4+ -> L3 -> L2 -> L1)
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Sequence

from knowtree.models import (
    CeilingMode,
    ChangeSource,
    Course,
    EBBINGHAUS_COOLDOWN_DAYS,
    GroupNode,
    INITIAL_RATING_MAP,
    INITIAL_RATING_TIER_MAP,
    INITIAL_RATING_VALUES,
    KnowledgeNode,
    LeafNode,
    MASTERY_TIER_LABELS,
    MAX_MASTERY,
    MAX_NOTES_PER_NODE,
    MAX_STAGE,
    MIN_STAGE,
    MasteryTier,
    ModuleNode,
    STAGE_STEP,
    ScoringConfig,
    Signal,
    SkipReason,
    TransitionResult,
    UpdateStatus,
    validate_initial_rating,
    validate_mastery,
    validate_non_negative_int,
)
from knowtree.utils import resolve_date, resolve_date_and_timestamp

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
        if cleaned.isdigit():
            return validate_initial_rating(int(cleaned), "rating")
        raise ValueError(
            f"Invalid initial rating {rating!r}; expected one of "
            f"{list(INITIAL_RATING_MAP.keys())} or {INITIAL_RATING_VALUES}"
        )
    raise TypeError(
        f"rating must be int, str, or MasteryTier, got {type(rating).__name__}"
    )


def initial_ceiling_and_stage(
    prior: int,
    ceiling_mode: CeilingMode | str,
) -> tuple[int, int]:
    """Compute initial `(ceiling, stage)` for a leaf initialized at `prior`."""
    checked_prior = validate_mastery(prior, "prior")
    mode = CeilingMode(ceiling_mode)
    if mode == CeilingMode.FULL:
        return MAX_MASTERY, MAX_STAGE
    ceiling = max(STAGE_STEP, checked_prior)
    stage = max(MIN_STAGE, min(MAX_STAGE, ceiling // STAGE_STEP))
    return ceiling, stage


def make_leaf(
    node_id: str,
    name: str,
    prior: int,
    ceiling_mode: CeilingMode | str,
) -> LeafNode:
    """Instantiate an untouched LeafNode at `prior` with `evidence_count=0`."""
    checked_prior = validate_mastery(prior, "prior")
    ceiling, stage = initial_ceiling_and_stage(checked_prior, ceiling_mode)
    return LeafNode(
        id=node_id,
        name=name,
        mastery=checked_prior,
        ceiling=ceiling,
        stage=stage,
        last_applied_date=None,
        last_seen_at=None,
        evidence_count=0,
        notes=[],
    )


def _append_note(notes: list[str], note: str | None) -> list[str]:
    """Append a deduplicated note and keep at most MAX_NOTES_PER_NODE recent entries."""
    if note is None:
        return notes
    cleaned = note.strip()
    if not cleaned:
        return notes
    deduped = [existing for existing in notes if existing != cleaned]
    deduped.append(cleaned)
    return deduped[-MAX_NOTES_PER_NODE:]


def _cooldown_table(config: ScoringConfig | None) -> tuple[int, ...]:
    if config is None:
        return EBBINGHAUS_COOLDOWN_DAYS
    return tuple(config.ebbinghaus_cooldown_days)


def apply_signal(
    node: LeafNode,
    signal: Signal | str,
    ceiling_mode: CeilingMode | str,
    *,
    created_node: bool = False,
    today: date | str | None = None,
    now_iso: str | None = None,
    note: str | None = None,
    config: ScoringConfig | None = None,
) -> TransitionResult:
    """Apply a deterministic cognitive signal to `node` in-place."""
    resolved_signal = Signal(signal)
    resolved_mode = CeilingMode(ceiling_mode)
    today_date, today_str, timestamp_str = resolve_date_and_timestamp(today, now_iso)
    cooldowns = _cooldown_table(config)
    cleaned_note = note.strip() if note is not None and note.strip() else None

    base = node.mastery
    ceiling_before = node.ceiling
    stage_before = node.stage

    new_score = base
    new_ceiling = ceiling_before
    new_stage = stage_before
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

    if effective_signal == Signal.MISCONCEPTION:
        new_score = max(MIN_ACTIVE_SCORE, base - MISCONCEPTION_PENALTY)
        if resolved_mode == CeilingMode.EBBINGHAUS:
            # Monotonic unlocked ceiling: preserve ceiling/stage; clear stale past
            # date (keep today's date for same-day anti-farming cap).
            if new_last_applied != today_str:
                new_last_applied = None
        else:
            new_ceiling = MAX_MASTERY
            new_stage = MAX_STAGE
        node.notes = _append_note(node.notes, cleaned_note)

    elif effective_signal == Signal.UNFAMILIAR:
        new_score = (
            UNFAMILIAR_HIGH_RESET
            if base > UNFAMILIAR_THRESHOLD
            else UNFAMILIAR_LOW_RESET
        )
        if resolved_mode == CeilingMode.EBBINGHAUS:
            if new_last_applied != today_str:
                new_last_applied = None
        else:
            new_ceiling = MAX_MASTERY
            new_stage = MAX_STAGE
        node.notes = _append_note(node.notes, cleaned_note)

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
                new_stage = MAX_STAGE
            new_score = min(new_ceiling, base + STEP_UP)
            new_last_applied = today_str
        else:
            required_days = cooldowns[stage_before - 1]
            if node.last_applied_date is None:
                new_score = base
                new_last_applied = today_str
                status = UpdateStatus.SKIPPED
                skip_reason = SkipReason.COOLDOWN_ANCHORED
                next_eligible_date = (
                    today_date + timedelta(days=required_days)
                ).isoformat()
            else:
                last_date = date.fromisoformat(node.last_applied_date)
                if (today_date - last_date).days >= required_days:
                    new_stage = min(MAX_STAGE, stage_before + 1)
                    new_ceiling = min(MAX_MASTERY, new_stage * STAGE_STEP)
                    new_score = min(new_ceiling, base + STEP_UP)
                    new_last_applied = today_str
                else:
                    new_score = base
                    status = UpdateStatus.SKIPPED
                    skip_reason = SkipReason.COOLDOWN_ACTIVE
                    next_eligible_date = (
                        last_date + timedelta(days=required_days)
                    ).isoformat()
    else:
        raise ValueError(f"Unsupported signal: {signal!r}")

    node.mastery = new_score
    node.ceiling = new_ceiling
    node.stage = new_stage
    node.last_applied_date = new_last_applied
    node.last_seen_at = timestamp_str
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
        ceiling_before=ceiling_before,
        ceiling_after=new_ceiling,
        stage_before=stage_before,
        stage_after=new_stage,
        status=status,
        skip_reason=skip_reason,
        next_eligible_date=next_eligible_date,
        note=cleaned_note,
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
    _, _, timestamp_str = resolve_date_and_timestamp(today, now_iso)
    cleaned_note = note.strip() if note is not None and note.strip() else None

    before = node.mastery
    ceiling_before = node.ceiling
    stage_before = node.stage

    if resolved_mode == CeilingMode.FULL:
        new_ceiling = MAX_MASTERY
        new_stage = MAX_STAGE
    else:
        new_ceiling = max(STAGE_STEP, checked_value)
        new_stage = new_ceiling // STAGE_STEP
        node.last_applied_date = None

    node.mastery = checked_value
    node.ceiling = new_ceiling
    node.stage = new_stage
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
        ceiling_before=ceiling_before,
        ceiling_after=new_ceiling,
        stage_before=stage_before,
        stage_after=new_stage,
        status=UpdateStatus.APPLIED,
        skip_reason=None,
        next_eligible_date=None,
        note=cleaned_note,
    )


def get_next_eligible_date(
    node: LeafNode,
    ceiling_mode: CeilingMode | str,
    config: ScoringConfig | None = None,
) -> str | None:
    """Return ISO YYYY-MM-DD when `node` can next gain +10 via `applied`, or None."""
    if node.mastery >= MAX_MASTERY or node.last_applied_date is None:
        return None
    mode = CeilingMode(ceiling_mode)
    last_date = date.fromisoformat(node.last_applied_date)
    if mode == CeilingMode.FULL or node.mastery < node.ceiling:
        return (last_date + timedelta(days=1)).isoformat()
    required_days = _cooldown_table(config)[node.stage - 1]
    return (last_date + timedelta(days=required_days)).isoformat()


def is_ebbinghaus_cooldown_ready(
    node: LeafNode,
    ceiling_mode: CeilingMode | str,
    today: date | str,
    config: ScoringConfig | None = None,
) -> bool:
    """Return True if an `ebbinghaus` leaf at its ceiling (< 100) has finished cooldown today."""
    if CeilingMode(ceiling_mode) != CeilingMode.EBBINGHAUS:
        return False
    if node.mastery >= MAX_MASTERY or node.mastery < node.ceiling:
        return False
    if node.last_applied_date is None:
        return False
    today_date = resolve_date(today)
    last_date = date.fromisoformat(node.last_applied_date)
    required_days = _cooldown_table(config)[node.stage - 1]
    return (today_date - last_date).days >= required_days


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
    total = sum(validate_mastery(score, "child_score") for score in child_scores)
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
    """Aggregate L1 discipline mastery as arithmetic mean of L2 course masteries."""
    grouped: dict[str, list[int]] = {}
    for course in courses:
        grouped.setdefault(course.discipline, []).append(course.computed_mastery)
    return {
        discipline: round_half_up_div(sum(scores), len(scores))
        for discipline, scores in grouped.items()
    }
