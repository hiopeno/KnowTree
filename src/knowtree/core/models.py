"""Data models, enums, constants, and JSON serialization for KnowTree.

All mastery, prior, ceiling, and delta values are pure integers in the 0 ~ 100 range.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
import json
import re
from pathlib import PurePosixPath
from typing import Any, Sequence
from urllib.parse import urlsplit

SCHEMA_VERSION: str = "1.0"

MIN_MASTERY: int = 0
MAX_MASTERY: int = 100
STAGE_STEP: int = 10

EBBINGHAUS_COOLDOWN_DAYS: tuple[int, ...] = (1, 1, 2, 3, 8, 15, 30, 30, 90)
MAX_MISCONCEPTIONS_PER_NODE: int = 5

FALLBACK_LEAF_NAME: str = "基础概念"
FALLBACK_LEAF_ID: str = "basic_concepts"
ERR_KNOWTREE = "ERR_KNOWTREE"
ERR_CONFIG_NOT_FOUND = "ERR_CONFIG_NOT_FOUND"
ERR_ALREADY_INITIALIZED = "ERR_ALREADY_INITIALIZED"
ERR_COURSE_NOT_FOUND = "ERR_COURSE_NOT_FOUND"
ERR_COURSE_ALREADY_EXISTS = "ERR_COURSE_ALREADY_EXISTS"
ERR_INVALID_PATH = "ERR_INVALID_PATH"
ERR_PATH_NOT_FOUND = "ERR_PATH_NOT_FOUND"
ERR_INVALID_ARGUMENT = "ERR_INVALID_ARGUMENT"
ERR_NON_LEAF_TARGET: str = "ERR_NON_LEAF_TARGET"
ERR_MODULE_NOT_FOUND: str = "ERR_MODULE_NOT_FOUND"


class MasteryTier(StrEnum):
    """Six-tier mastery semantics."""

    NONE = "NONE"
    VAGUE = "VAGUE"
    MODERATE = "MODERATE"
    FAMILIAR = "FAMILIAR"
    PROFICIENT = "PROFICIENT"
    MASTERED = "MASTERED"


INITIAL_RATINGS: tuple[tuple[str, int, MasteryTier], ...] = (
    ("没有印象", 0, MasteryTier.NONE),
    ("略有印象", 10, MasteryTier.VAGUE),
    ("较为了解", 30, MasteryTier.MODERATE),
    ("熟悉", 60, MasteryTier.FAMILIAR),
    ("掌握", 90, MasteryTier.PROFICIENT),
)
INITIAL_RATING_VALUES: tuple[int, ...] = tuple(item[1] for item in INITIAL_RATINGS)


MASTERY_TIER_LABELS: dict[MasteryTier, str] = {
    MasteryTier.NONE: "没有印象",
    MasteryTier.VAGUE: "略有印象",
    MasteryTier.MODERATE: "较为了解",
    MasteryTier.FAMILIAR: "熟悉",
    MasteryTier.PROFICIENT: "掌握",
    MasteryTier.MASTERED: "精通",
}

INITIAL_RATING_MAP: dict[str, int] = {label: value for label, value, _ in INITIAL_RATINGS}
INITIAL_RATING_TIER_MAP: dict[MasteryTier, int] = {tier: value for _, value, tier in INITIAL_RATINGS}


class CourseOrigin(StrEnum):
    """How a course entered the knowledge tree."""

    COLD_START = "cold_start"
    ADDED = "added"


class CeilingMode(StrEnum):
    """Mastery ceiling strategy for a course and its leaves."""

    FULL = "full"
    EBBINGHAUS = "ebbinghaus"


class Signal(StrEnum):
    """Four deterministic cognitive signals."""

    MISCONCEPTION = "misconception"
    UNFAMILIAR = "unfamiliar"
    EXPOSED = "exposed"
    APPLIED = "applied"


class SourceKind(StrEnum):
    FILE = "file"
    URL = "url"


class ChangeSource(StrEnum):
    """Origin of a changelog record."""

    SKILL = "skill"
    MANUAL = "manual"
    INIT = "init"


class UpdateStatus(StrEnum):
    """Outcome status of a state transition."""

    APPLIED = "applied"
    SKIPPED = "skipped"


class SkipReason(StrEnum):
    """Reason why an applied signal did not increase mastery."""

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


def validate_ceiling(ceiling: int, field_name: str = "ceiling") -> int:
    """Validate mastery ceiling in [10, 100]."""
    checked = _require_strict_int(ceiling, field_name)
    if not (STAGE_STEP <= checked <= MAX_MASTERY) or checked % STAGE_STEP:
        raise ValueError(f"{field_name} must be a multiple of 10 in 10..100, got {checked}")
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


@dataclass(frozen=True)
class SourceRef:
    kind: SourceKind
    label: str
    ref: str
    sha256: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", SourceKind(self.kind))
        for field_name in ("label", "ref"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())
        if self.kind == SourceKind.FILE:
            if "\\" in self.ref:
                raise ValueError("file source ref must use POSIX separators")
            path = PurePosixPath(self.ref)
            if path.is_absolute() or any(part in {"", ".", ".."} for part in self.ref.split("/")):
                raise ValueError("file source ref must be a safe POSIX relative path")
            if self.sha256 is not None and (
                not isinstance(self.sha256, str)
                or not re.fullmatch(r"[0-9a-fA-F]{12,64}", self.sha256)
            ):
                raise ValueError("file source sha256 must be 12..64 hexadecimal characters")
        else:
            parsed = urlsplit(self.ref)
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
                raise ValueError("URL source must use http or https and include a host")
            if any(ord(char) < 32 for char in self.ref):
                raise ValueError("URL source cannot contain control characters")
            if self.sha256 is not None:
                raise ValueError("URL source cannot have sha256")

    def to_dict(self) -> dict[str, Any]:
        data = {"kind": self.kind.value, "label": self.label, "ref": self.ref}
        if self.sha256 is not None:
            data["sha256"] = self.sha256
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceRef:
        return cls(kind=data["kind"], label=data["label"], ref=data["ref"], sha256=data.get("sha256"))


@dataclass(frozen=True)
class NoteEntry:
    """Timestamped single-text note shared by misconceptions and insights."""

    at: str
    content: str

    def __post_init__(self) -> None:
        if not isinstance(self.at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", self.at):
            raise ValueError("at must match YYYY-MM-DD HH:MM")
        try:
            datetime.strptime(self.at, "%Y-%m-%d %H:%M")
        except ValueError as exc:
            raise ValueError("at must be a valid YYYY-MM-DD HH:MM datetime") from exc
        if not isinstance(self.content, str):
            raise TypeError("content must be a string")
        cleaned = self.content.strip()
        if not cleaned:
            raise ValueError("content must be a non-empty string")
        object.__setattr__(self, "content", cleaned)

    def to_dict(self) -> dict[str, str]:
        return {"at": self.at, "content": self.content}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NoteEntry:
        if not isinstance(data, dict):
            raise TypeError(f"NoteEntry must be a dict with 'at' and 'content' (got {type(data).__name__})")
        return cls(at=data["at"], content=data["content"])


@dataclass(frozen=True)
class ContextEntry:
    """Timestamped learning background and source references, decoupled from learned points."""

    at: str
    context: str | None = None
    sources: tuple[SourceRef, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", self.at):
            raise ValueError("at must match YYYY-MM-DD HH:MM")
        try:
            datetime.strptime(self.at, "%Y-%m-%d %H:%M")
        except ValueError as exc:
            raise ValueError("at must be a valid YYYY-MM-DD HH:MM datetime") from exc
        if self.context is not None and not isinstance(self.context, str):
            raise TypeError("context must be a string or None")
        if isinstance(self.context, str):
            object.__setattr__(self, "context", self.context.strip() or None)
        if not isinstance(self.sources, Sequence) or isinstance(self.sources, (str, bytes)):
            raise TypeError("sources must be a sequence of SourceRef values")
        unique: list[SourceRef] = []
        seen: set[tuple[SourceKind, str]] = set()
        for source in self.sources:
            item = source if isinstance(source, SourceRef) else SourceRef.from_dict(source)
            key = (item.kind, item.ref)
            if key not in seen:
                seen.add(key)
                unique.append(item)
        object.__setattr__(self, "sources", tuple(unique))
        if self.context is None and not self.sources:
            raise ValueError("context and sources cannot both be empty")

    def to_dict(self) -> dict[str, Any]:
        return {"at": self.at, "context": self.context,
                "sources": [source.to_dict() for source in self.sources]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextEntry:
        if not isinstance(data, dict):
            raise TypeError(f"ContextEntry must be a dict (got {type(data).__name__})")
        return cls(at=data["at"], context=data.get("context"),
                   sources=data.get("sources", ()))


@dataclass
class UserProfile:
    """User background in config.json."""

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
class KnowTreeConfig:
    """Root config.json model."""

    user: UserProfile
    schema_version: str = SCHEMA_VERSION
    created_at: str = ""
    updated_at: str = ""
    source_dir: str | None = None

    def __post_init__(self) -> None:
        if self.source_dir is not None:
            if not isinstance(self.source_dir, str):
                raise TypeError("source_dir must be a string or None")
            self.source_dir = self.source_dir.strip() or None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "user": self.user.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source_dir": self.source_dir,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KnowTreeConfig:
        return cls(
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            user=UserProfile.from_dict(data["user"]),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            source_dir=data.get("source_dir"),
        )


@dataclass
class LeafNode:
    """L4+ concrete knowledge leaf holding independent mastery state."""

    id: str
    name: str
    mastery: int
    ceiling: int
    last_applied_date: str | None = None
    last_seen_at: str | None = None
    evidence_count: int = 0
    misconceptions: list[NoteEntry] = field(default_factory=list)
    insights: list[NoteEntry] = field(default_factory=list)
    learned_points: list[NoteEntry] = field(default_factory=list)
    contexts: list[ContextEntry] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "id")
        _require_non_empty_str(self.name, "name")
        validate_mastery(self.mastery, "mastery")
        validate_ceiling(self.ceiling, "ceiling")
        if self.mastery > self.ceiling:
            raise ValueError(
                f"mastery ({self.mastery}) cannot exceed ceiling ({self.ceiling})"
            )
        validate_iso_date(self.last_applied_date, "last_applied_date")
        validate_non_negative_int(self.evidence_count, "evidence_count")
        for field_name in ("misconceptions", "insights", "learned_points"):
            raw_items = getattr(self, field_name)
            if not isinstance(raw_items, list):
                raise TypeError(f"{field_name} must be a list")
            setattr(self, field_name, [
                item if isinstance(item, NoteEntry) else NoteEntry.from_dict(item)
                for item in raw_items
            ])
        if not isinstance(self.contexts, list):
            raise TypeError("contexts must be a list")
        self.contexts = [
            item if isinstance(item, ContextEntry) else ContextEntry.from_dict(item)
            for item in self.contexts
        ]

    @property
    def stage(self) -> int:
        return self.ceiling // STAGE_STEP

    @property
    def is_measured(self) -> bool:
        """True once this leaf has at least one real dialogue or manual record."""
        return self.evidence_count > 0

    @property
    def has_history(self) -> bool:
        return (self.evidence_count > 0 or bool(self.misconceptions)
                or bool(self.insights) or bool(self.learned_points) or bool(self.contexts)
                or self.last_seen_at is not None or self.last_applied_date is not None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "mastery": self.mastery,
            "ceiling": self.ceiling,
            "last_applied_date": self.last_applied_date,
            "last_seen_at": self.last_seen_at,
            "evidence_count": self.evidence_count,
            "misconceptions": [entry.to_dict() for entry in self.misconceptions],
            "insights": [entry.to_dict() for entry in self.insights],
            "learned_points": [entry.to_dict() for entry in self.learned_points],
            "contexts": [entry.to_dict() for entry in self.contexts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LeafNode:
        children = data.get("children", [])
        if children:
            raise ValueError(
                f"LeafNode {data.get('id')!r} cannot have non-empty children"
            )
        raw_misconceptions = data.get("misconceptions", [])
        raw_insights = data.get("insights", [])
        raw_learned_points = data.get("learned_points", [])
        raw_contexts = data.get("contexts", [])
        for field_name, raw_value in (
            ("misconceptions", raw_misconceptions),
            ("insights", raw_insights),
            ("learned_points", raw_learned_points),
            ("contexts", raw_contexts),
        ):
            if not isinstance(raw_value, list):
                raise TypeError(f"{field_name} must be a list")
        return cls(
            id=data["id"],
            name=data["name"],
            mastery=data["mastery"],
            ceiling=data["ceiling"],
            last_applied_date=data.get("last_applied_date"),
            last_seen_at=data.get("last_seen_at"),
            evidence_count=data.get("evidence_count", 0),
            misconceptions=[NoteEntry.from_dict(item) for item in raw_misconceptions],
            insights=[NoteEntry.from_dict(item) for item in raw_insights],
            learned_points=[NoteEntry.from_dict(item) for item in raw_learned_points],
            contexts=[ContextEntry.from_dict(item) for item in raw_contexts],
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
    """L3 core module node with initial prior and child L4+ nodes."""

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
    """L2 course knowledge tree root (courses/<course_id>.json)."""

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
    """Append-only changelog record (changelog.jsonl)."""

    timestamp: str
    date: str
    course_id: str
    discipline: str
    requested_path: str
    resolved_path: str
    redirected_from: str | None
    signal: Signal | None
    source: ChangeSource
    created_node: bool
    before: int
    after: int
    delta: int
    ceiling_after: int
    status: UpdateStatus
    skip_reason: SkipReason | None
    note: str | None
    course_mastery_after: int
    created_module: bool = False
    created_paths: list[str] = field(default_factory=list)
    insight: str | None = None
    learned: str | None = None
    context: str | None = None
    sources: list[SourceRef] = field(default_factory=list)

    def __post_init__(self) -> None:
        for field_name in ("timestamp", "date", "course_id", "discipline", "requested_path", "resolved_path"):
            _require_non_empty_str(getattr(self, field_name), field_name)
        validate_iso_date(self.date, "date")
        self.source = ChangeSource(self.source)
        self.status = UpdateStatus(self.status)
        if self.skip_reason is not None:
            self.skip_reason = SkipReason(self.skip_reason)
        if self.signal is not None:
            self.signal = Signal(self.signal)
        if not isinstance(self.created_node, bool):
            raise TypeError("created_node must be a bool")
        if not isinstance(self.created_module, bool):
            raise TypeError("created_module must be a bool")
        if not isinstance(self.created_paths, list) or any(not isinstance(path, str) for path in self.created_paths):
            raise TypeError("created_paths must be a list of strings")
        validate_mastery(self.before, "before")
        validate_mastery(self.after, "after")
        _require_strict_int(self.delta, "delta")
        if self.delta != self.after - self.before:
            raise ValueError("delta must equal after - before")
        validate_ceiling(self.ceiling_after, "ceiling_after")
        validate_mastery(self.course_mastery_after, "course_mastery_after")
        for field_name in ("insight", "learned", "context"):
            value = getattr(self, field_name)
            if value is not None and not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string or None")
            if isinstance(value, str):
                setattr(self, field_name, value.strip() or None)
        if not isinstance(self.sources, list):
            raise TypeError("sources must be a list")
        self.sources = [s if isinstance(s, SourceRef) else SourceRef.from_dict(s) for s in self.sources]

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "date": self.date,
            "course_id": self.course_id,
            "discipline": self.discipline,
            "requested_path": self.requested_path,
            "resolved_path": self.resolved_path,
            "redirected_from": self.redirected_from,
            "signal": self.signal.value if self.signal is not None else None,
            "source": self.source.value,
            "created_node": self.created_node,
            "before": self.before,
            "after": self.after,
            "delta": self.delta,
            "ceiling_after": self.ceiling_after,
            "status": self.status.value,
            "skip_reason": (
                self.skip_reason.value if self.skip_reason is not None else None
            ),
            "note": self.note,
            "course_mastery_after": self.course_mastery_after,
            "created_module": self.created_module,
            "created_paths": list(self.created_paths),
            "insight": self.insight,
            "learned": self.learned,
            "context": self.context,
            "sources": [source.to_dict() for source in self.sources],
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
            created_node=data["created_node"],
            before=data["before"],
            after=data["after"],
            delta=data["delta"],
            ceiling_after=data["ceiling_after"],
            status=UpdateStatus(data["status"]),
            skip_reason=SkipReason(skip_reason) if skip_reason is not None else None,
            note=data.get("note"),
            course_mastery_after=data["course_mastery_after"],
            created_module=data.get("created_module", False),
            created_paths=list(data.get("created_paths", [])),
            insight=data.get("insight"),
            learned=data.get("learned"),
            context=data.get("context"),
            sources=[SourceRef.from_dict(s) for s in data.get("sources", [])],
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
    ceiling_after: int
    status: UpdateStatus
    skip_reason: SkipReason | None = None
    next_eligible_date: str | None = None
    note: str | None = None
    insight: str | None = None
    learned: str | None = None
    context: str | None = None
    sources: list[SourceRef] = field(default_factory=list)
