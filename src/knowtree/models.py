"""Data models, enums, constants, and JSON serialization for KnowTree.

Strictly follows Chapter 2 (Data Schema) and Chapter 3 (Scoring Spec) of
PROJECT_DEV_PLAN.md. All mastery, prior, ceiling, and delta values are pure
integers in the 0 ~ 100 range.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
import json
from typing import Any, Sequence

SCHEMA_VERSION: str = "1.0"

MIN_MASTERY: int = 0
MAX_MASTERY: int = 100
MIN_STAGE: int = 1
MAX_STAGE: int = 10
STAGE_STEP: int = 10

DEFAULT_DAILY_APPLIED_CAP: int = 1
A2_COOLDOWN_DAYS: tuple[int, ...] = (1, 1, 2, 3, 8, 15, 30, 30, 90)
MAX_NOTES_PER_NODE: int = 5

INITIAL_RATING_VALUES: tuple[int, ...] = (0, 10, 30, 60, 90)

FALLBACK_LEAF_NAME: str = "基础概念"
ERR_NON_LEAF_TARGET: str = "ERR_NON_LEAF_TARGET"


class MasteryTier(StrEnum):
    """Six-tier mastery semantics (Section 3.1)."""

    NONE = "NONE"
    VAGUE = "VAGUE"
    MODERATE = "MODERATE"
    FAMILIAR = "FAMILIAR"
    PROFICIENT = "PROFICIENT"
    MASTERED = "MASTERED"


MASTERY_TIER_LABELS: dict[MasteryTier, str] = {
    MasteryTier.NONE: "没有印象",
    MasteryTier.VAGUE: "略有印象",
    MasteryTier.MODERATE: "较为了解",
    MasteryTier.FAMILIAR: "熟悉",
    MasteryTier.PROFICIENT: "掌握",
    MasteryTier.MASTERED: "精通",
}

INITIAL_RATING_MAP: dict[str, int] = {
    "没有印象": 0,
    "略有印象": 10,
    "较为了解": 30,
    "熟悉": 60,
    "掌握": 90,
}

INITIAL_RATING_TIER_MAP: dict[MasteryTier, int] = {
    MasteryTier.NONE: 0,
    MasteryTier.VAGUE: 10,
    MasteryTier.MODERATE: 30,
    MasteryTier.FAMILIAR: 60,
    MasteryTier.PROFICIENT: 90,
}


class CourseOrigin(StrEnum):
    """How a course entered the knowledge graph."""

    COLD_START = "cold_start"
    ADDED = "added"


class CeilingMode(StrEnum):
    """Mastery ceiling strategy for a course and its leaves."""

    FULL = "full"
    A2 = "a2"


class Signal(StrEnum):
    """Three deterministic cognitive signals (Section 3.3)."""

    MISCONCEPTION = "misconception"
    UNFAMILIAR = "unfamiliar"
    APPLIED = "applied"


class ChangeSource(StrEnum):
    """Origin of a changelog record (Section 2.4)."""

    SKILL = "skill"
    MANUAL = "manual"
    INIT = "init"


class UpdateStatus(StrEnum):
    """Outcome status of a state transition (Section 2.4)."""

    APPLIED = "applied"
    SKIPPED = "skipped"


class SkipReason(StrEnum):
    """Reason why an applied signal did not increase mastery (Section 3.3)."""

    DAILY_CAP_REACHED = "daily_cap_reached"
    COOLDOWN_ANCHORED = "cooldown_anchored"
    COOLDOWN_ACTIVE = "cooldown_active"
    ALREADY_MASTERED = "already_mastered"


class NonLeafPolicy(StrEnum):
    """How writes targeting an existing non-leaf node are handled."""

    FALLBACK = "fallback"
    REJECT = "reject"


def _require_strict_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"{field_name} must be an int (got {type(value).__name__}: {value!r})"
        )
    return value


def validate_mastery(value: int, field_name: str = "mastery") -> int:
    """Validate an integer mastery value in [0, 100]."""
    checked = _require_strict_int(value, field_name)
    if not (MIN_MASTERY <= checked <= MAX_MASTERY):
        raise ValueError(
            f"{field_name} must be between {MIN_MASTERY} and {MAX_MASTERY}, got {checked}"
        )
    return checked


def validate_initial_rating(value: int, field_name: str = "initial_rating") -> int:
    """Validate one of the 5 allowed self-assessment ratings: 0/10/30/60/90."""
    checked = _require_strict_int(value, field_name)
    if checked not in INITIAL_RATING_VALUES:
        raise ValueError(
            f"{field_name} must be one of {INITIAL_RATING_VALUES}, got {checked}"
        )
    return checked


def validate_stage(stage: int, field_name: str = "stage") -> int:
    """Validate unlocked ceiling stage in [1, 10]."""
    checked = _require_strict_int(stage, field_name)
    if not (MIN_STAGE <= checked <= MAX_STAGE):
        raise ValueError(
            f"{field_name} must be between {MIN_STAGE} and {MAX_STAGE}, got {checked}"
        )
    return checked


def validate_ceiling(ceiling: int, field_name: str = "ceiling") -> int:
    """Validate mastery ceiling in [10, 100]."""
    checked = _require_strict_int(ceiling, field_name)
    if not (STAGE_STEP <= checked <= MAX_MASTERY):
        raise ValueError(
            f"{field_name} must be between {STAGE_STEP} and {MAX_MASTERY}, got {checked}"
        )
    return checked


def validate_non_negative_int(value: int, field_name: str) -> int:
    """Validate an integer >= 0."""
    checked = _require_strict_int(value, field_name)
    if checked < 0:
        raise ValueError(f"{field_name} must be >= 0, got {checked}")
    return checked


def validate_iso_date(value: str | None, field_name: str) -> str | None:
    """Validate an optional YYYY-MM-DD date string."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError(
            f"{field_name} must be a YYYY-MM-DD string or None, got {value!r}"
        )
    date.fromisoformat(value)
    return value


def _require_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string, got {value!r}")
    return value


@dataclass
class UserProfile:
    """User background in config.json (Section 2.2)."""

    education: str
    major: str
    focus_topics: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.education, "education")
        _require_non_empty_str(self.major, "major")
        self.focus_topics = [str(topic) for topic in self.focus_topics]

    def to_dict(self) -> dict[str, Any]:
        return {
            "education": self.education,
            "major": self.major,
            "focus_topics": list(self.focus_topics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserProfile:
        return cls(
            education=data["education"],
            major=data["major"],
            focus_topics=list(data.get("focus_topics", [])),
        )


@dataclass
class ScoringConfig:
    """Scoring parameters in config.json (Section 2.2)."""

    daily_applied_cap: int = DEFAULT_DAILY_APPLIED_CAP
    a2_cooldown_days: list[int] = field(default_factory=lambda: list(A2_COOLDOWN_DAYS))

    def __post_init__(self) -> None:
        cap = _require_strict_int(self.daily_applied_cap, "daily_applied_cap")
        if cap < 1:
            raise ValueError(f"daily_applied_cap must be >= 1, got {cap}")
        cooldowns = list(self.a2_cooldown_days)
        if len(cooldowns) != len(A2_COOLDOWN_DAYS):
            raise ValueError(
                f"a2_cooldown_days must have length {len(A2_COOLDOWN_DAYS)}, "
                f"got {len(cooldowns)}"
            )
        validated: list[int] = []
        for idx, days in enumerate(cooldowns):
            checked = _require_strict_int(days, f"a2_cooldown_days[{idx}]")
            if checked < 1:
                raise ValueError(
                    f"a2_cooldown_days[{idx}] must be >= 1, got {checked}"
                )
            validated.append(checked)
        self.a2_cooldown_days = validated

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_applied_cap": self.daily_applied_cap,
            "a2_cooldown_days": list(self.a2_cooldown_days),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScoringConfig:
        return cls(
            daily_applied_cap=data.get("daily_applied_cap", DEFAULT_DAILY_APPLIED_CAP),
            a2_cooldown_days=list(data.get("a2_cooldown_days", A2_COOLDOWN_DAYS)),
        )


@dataclass
class KnowTreeConfig:
    """Root config.json model (Section 2.2)."""

    user: UserProfile
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    schema_version: str = SCHEMA_VERSION
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "user": self.user.to_dict(),
            "scoring": self.scoring.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KnowTreeConfig:
        return cls(
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            user=UserProfile.from_dict(data["user"]),
            scoring=ScoringConfig.from_dict(data.get("scoring", {})),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )


@dataclass
class LeafNode:
    """L4+ concrete knowledge leaf holding independent mastery state (Section 2.3)."""

    id: str
    name: str
    mastery: int
    ceiling: int
    stage: int
    last_applied_date: str | None = None
    last_seen_at: str | None = None
    evidence_count: int = 0
    notes: list[str] = field(default_factory=list)
    related_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "id")
        _require_non_empty_str(self.name, "name")
        validate_mastery(self.mastery, "mastery")
        validate_ceiling(self.ceiling, "ceiling")
        validate_stage(self.stage, "stage")
        if self.mastery > self.ceiling:
            raise ValueError(
                f"mastery ({self.mastery}) cannot exceed ceiling ({self.ceiling})"
            )
        validate_iso_date(self.last_applied_date, "last_applied_date")
        validate_non_negative_int(self.evidence_count, "evidence_count")
        self.notes = [str(n) for n in self.notes]
        self.related_ids = [str(rid) for rid in self.related_ids]

    @property
    def is_leaf(self) -> bool:
        return True

    @property
    def is_measured(self) -> bool:
        """True once this leaf has at least one real dialogue or manual record."""
        return self.evidence_count > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "mastery": self.mastery,
            "ceiling": self.ceiling,
            "stage": self.stage,
            "last_applied_date": self.last_applied_date,
            "last_seen_at": self.last_seen_at,
            "evidence_count": self.evidence_count,
            "notes": list(self.notes),
            "related_ids": list(self.related_ids),
            "children": [],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LeafNode:
        children = data.get("children", [])
        if children:
            raise ValueError(
                f"LeafNode {data.get('id')!r} cannot have non-empty children"
            )
        return cls(
            id=data["id"],
            name=data["name"],
            mastery=data["mastery"],
            ceiling=data["ceiling"],
            stage=data["stage"],
            last_applied_date=data.get("last_applied_date"),
            last_seen_at=data.get("last_seen_at"),
            evidence_count=data.get("evidence_count", 0),
            notes=list(data.get("notes", [])),
            related_ids=list(data.get("related_ids", [])),
        )


@dataclass
class GroupNode:
    """L4+ intermediate grouping node whose mastery is aggregated from leaves."""

    id: str
    name: str
    computed_mastery: int = 0
    children: list[KnowledgeNode] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "id")
        _require_non_empty_str(self.name, "name")
        validate_mastery(self.computed_mastery, "computed_mastery")

    @property
    def is_leaf(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "computed_mastery": self.computed_mastery,
            "children": [child.to_dict() for child in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GroupNode:
        return cls(
            id=data["id"],
            name=data["name"],
            computed_mastery=data.get("computed_mastery", 0),
            children=[
                knowledge_node_from_dict(child) for child in data.get("children", [])
            ],
        )


KnowledgeNode = LeafNode | GroupNode


def knowledge_node_from_dict(data: dict[str, Any]) -> KnowledgeNode:
    """Deserialize either a LeafNode or an intermediate GroupNode."""
    children = data.get("children", [])
    if children or ("mastery" not in data and "computed_mastery" in data):
        return GroupNode.from_dict(data)
    return LeafNode.from_dict(data)


@dataclass
class ModuleNode:
    """L3 core module node with initial prior and child L4+ nodes (Section 2.3)."""

    id: str
    name: str
    prior: int
    computed_mastery: int
    children: list[KnowledgeNode] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "id")
        _require_non_empty_str(self.name, "name")
        validate_mastery(self.prior, "prior")
        validate_mastery(self.computed_mastery, "computed_mastery")

    @property
    def is_leaf(self) -> bool:
        return False

    @classmethod
    def from_prior(
        cls,
        id: str,
        name: str,
        prior: int,
        children: Sequence[KnowledgeNode] | None = None,
    ) -> ModuleNode:
        return cls(
            id=id,
            name=name,
            prior=prior,
            computed_mastery=prior,
            children=list(children) if children is not None else [],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "prior": self.prior,
            "computed_mastery": self.computed_mastery,
            "children": [child.to_dict() for child in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModuleNode:
        prior = data["prior"]
        return cls(
            id=data["id"],
            name=data["name"],
            prior=prior,
            computed_mastery=data.get("computed_mastery", prior),
            children=[
                knowledge_node_from_dict(child) for child in data.get("children", [])
            ],
        )


@dataclass
class Course:
    """L2 course knowledge tree root (courses/<course_id>.json, Section 2.3)."""

    course_id: str
    discipline: str
    name: str
    origin: CourseOrigin
    ceiling_mode: CeilingMode
    initial_rating: int
    computed_mastery: int
    modules: list[ModuleNode] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.course_id, "course_id")
        _require_non_empty_str(self.discipline, "discipline")
        _require_non_empty_str(self.name, "name")
        self.origin = CourseOrigin(self.origin)
        self.ceiling_mode = CeilingMode(self.ceiling_mode)
        validate_initial_rating(self.initial_rating, "initial_rating")
        validate_mastery(self.computed_mastery, "computed_mastery")
        self.sources = [str(s).strip() for s in self.sources if str(s).strip()]

    @classmethod
    def create_cold_start(
        cls,
        course_id: str,
        discipline: str,
        name: str,
        initial_rating: int,
        module_specs: Sequence[tuple[str, str]],
        *,
        sources: Sequence[str] = (),
    ) -> Course:
        """Create a cold-start course (origin='cold_start', ceiling_mode='full').

        Assigns the course-level initial_rating uniformly to every preset L3 module.
        """
        rating = validate_initial_rating(initial_rating, "initial_rating")
        modules = [
            ModuleNode.from_prior(id=mod_id, name=mod_name, prior=rating)
            for mod_id, mod_name in module_specs
        ]
        return cls(
            course_id=course_id,
            discipline=discipline,
            name=name,
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
            initial_rating=rating,
            computed_mastery=rating,
            modules=modules,
            sources=list(sources),
        )

    @classmethod
    def create_added(
        cls,
        course_id: str,
        discipline: str,
        name: str,
        initial_rating: int,
        module_specs: Sequence[tuple[str, str]],
        ceiling_mode: CeilingMode = CeilingMode.A2,
        *,
        sources: Sequence[str] = (),
    ) -> Course:
        """Create a newly added course/topic (origin='added', default ceiling_mode='a2')."""
        rating = validate_initial_rating(initial_rating, "initial_rating")
        mode = CeilingMode(ceiling_mode)
        modules = [
            ModuleNode.from_prior(id=mod_id, name=mod_name, prior=rating)
            for mod_id, mod_name in module_specs
        ]
        return cls(
            course_id=course_id,
            discipline=discipline,
            name=name,
            origin=CourseOrigin.ADDED,
            ceiling_mode=mode,
            initial_rating=rating,
            computed_mastery=rating,
            modules=modules,
            sources=list(sources),
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "course_id": self.course_id,
            "discipline": self.discipline,
            "name": self.name,
            "origin": self.origin.value,
            "ceiling_mode": self.ceiling_mode.value,
            "initial_rating": self.initial_rating,
            "computed_mastery": self.computed_mastery,
            "modules": [module.to_dict() for module in self.modules],
        }
        if self.sources:
            data["sources"] = list(self.sources)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Course:
        initial_rating = data["initial_rating"]
        return cls(
            course_id=data["course_id"],
            discipline=data["discipline"],
            name=data["name"],
            origin=CourseOrigin(data["origin"]),
            ceiling_mode=CeilingMode(data["ceiling_mode"]),
            initial_rating=initial_rating,
            computed_mastery=data.get("computed_mastery", initial_rating),
            modules=[ModuleNode.from_dict(m) for m in data.get("modules", [])],
            sources=list(data.get("sources", [])),
        )


@dataclass
class ChangelogEntry:
    """Append-only changelog record (changelog.jsonl, Section 2.4)."""

    timestamp: str
    date: str
    course_id: str
    discipline: str
    requested_path: str
    resolved_path: str
    redirected_from: str | None
    signal: str | None
    source: ChangeSource
    created_node: bool
    before: int
    after: int
    delta: int
    ceiling_after: int
    stage_before: int
    stage_after: int
    status: UpdateStatus
    skip_reason: SkipReason | None
    note: str | None
    course_mastery_after: int

    def __post_init__(self) -> None:
        validate_iso_date(self.date, "date")
        self.source = ChangeSource(self.source)
        self.status = UpdateStatus(self.status)
        if self.skip_reason is not None:
            self.skip_reason = SkipReason(self.skip_reason)
        if isinstance(self.signal, Signal):
            self.signal = self.signal.value
        validate_mastery(self.before, "before")
        validate_mastery(self.after, "after")
        _require_strict_int(self.delta, "delta")
        validate_ceiling(self.ceiling_after, "ceiling_after")
        validate_stage(self.stage_before, "stage_before")
        validate_stage(self.stage_after, "stage_after")
        validate_mastery(self.course_mastery_after, "course_mastery_after")

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "date": self.date,
            "course_id": self.course_id,
            "discipline": self.discipline,
            "requested_path": self.requested_path,
            "resolved_path": self.resolved_path,
            "redirected_from": self.redirected_from,
            "signal": self.signal,
            "source": self.source.value,
            "created_node": self.created_node,
            "before": self.before,
            "after": self.after,
            "delta": self.delta,
            "ceiling_after": self.ceiling_after,
            "stage_before": self.stage_before,
            "stage_after": self.stage_after,
            "status": self.status.value,
            "skip_reason": (
                self.skip_reason.value if self.skip_reason is not None else None
            ),
            "note": self.note,
            "course_mastery_after": self.course_mastery_after,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChangelogEntry:
        skip_reason = data.get("skip_reason")
        return cls(
            timestamp=data["timestamp"],
            date=data["date"],
            course_id=data["course_id"],
            discipline=data["discipline"],
            requested_path=data["requested_path"],
            resolved_path=data["resolved_path"],
            redirected_from=data.get("redirected_from"),
            signal=data.get("signal"),
            source=ChangeSource(data["source"]),
            created_node=bool(data["created_node"]),
            before=data["before"],
            after=data["after"],
            delta=data["delta"],
            ceiling_after=data["ceiling_after"],
            stage_before=data["stage_before"],
            stage_after=data["stage_after"],
            status=UpdateStatus(data["status"]),
            skip_reason=SkipReason(skip_reason) if skip_reason is not None else None,
            note=data.get("note"),
            course_mastery_after=data["course_mastery_after"],
        )

    def to_json_line(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_json_line(cls, line: str) -> ChangelogEntry:
        return cls.from_dict(json.loads(line))


@dataclass
class TransitionResult:
    """Result returned by deterministic leaf scoring transitions."""

    node: LeafNode
    signal: Signal | None
    source: ChangeSource
    created_node: bool
    before: int
    after: int
    delta: int
    ceiling_before: int
    ceiling_after: int
    stage_before: int
    stage_after: int
    status: UpdateStatus
    skip_reason: SkipReason | None = None
    next_eligible_date: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node.id,
            "node_name": self.node.name,
            "signal": self.signal.value if self.signal is not None else None,
            "source": self.source.value,
            "created_node": self.created_node,
            "before": self.before,
            "after": self.after,
            "delta": self.delta,
            "ceiling_before": self.ceiling_before,
            "ceiling_after": self.ceiling_after,
            "stage_before": self.stage_before,
            "stage_after": self.stage_after,
            "status": self.status.value,
            "skip_reason": (
                self.skip_reason.value if self.skip_reason is not None else None
            ),
            "next_eligible_date": self.next_eligible_date,
            "note": self.note,
        }
