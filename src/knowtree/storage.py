"""Atomic JSON storage, canonical path addressing, non-leaf protection, and changelog.

Implements Chapter 2 (Storage Layout & Schema) and Chapter 3 (Path Addressing &
Non-Leaf Protection Policy) of PROJECT_DEV_PLAN.md.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator, Literal, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from knowtree.models import (
    CeilingMode,
    ChangeSource,
    ChangelogEntry,
    Course,
    CourseOrigin,
    ERR_MODULE_NOT_FOUND,
    ERR_NON_LEAF_TARGET,
    FALLBACK_LEAF_NAME,
    GroupNode,
    KnowTreeConfig,
    KnowledgeNode,
    LeafNode,
    ModuleNode,
    NonLeafPolicy,
    SCHEMA_VERSION,
    ScoringConfig,
    Signal,
    TransitionResult,
    UpdateStatus,
    UserProfile,
    validate_iso_date,
)
from knowtree.scoring import (
    apply_manual_set,
    apply_signal,
    create_and_apply_manual_set,
    create_and_apply_signal,
    initial_ceiling_and_stage,
    recompute_course_mastery,
)
from knowtree.templates import (
    build_custom_course,
    make_unique_id,
    slugify_id,
    validate_and_build_course_spec,
)

FALLBACK_LEAF_ID: str = "basic_concepts"
ENV_KNOWTREE_HOME: str = "KNOWTREE_HOME"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class KnowTreeError(Exception):
    """Base error with machine-readable error code."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ERR_KNOWTREE",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ConfigNotFoundError(KnowTreeError):
    def __init__(self, data_dir: Path) -> None:
        super().__init__(
            f"KnowTree is not initialized in {data_dir} (missing config.json). "
            f"Run `knowtree init` first.",
            code="ERR_CONFIG_NOT_FOUND",
            details={"data_dir": str(data_dir)},
        )


class AlreadyInitializedError(KnowTreeError):
    def __init__(self, data_dir: Path) -> None:
        super().__init__(
            f"KnowTree is already initialized in {data_dir}. Pass --force to overwrite.",
            code="ERR_ALREADY_INITIALIZED",
            details={"data_dir": str(data_dir)},
        )


class CourseNotFoundError(KnowTreeError):
    def __init__(self, identifier: str) -> None:
        super().__init__(
            f"Course not found: {identifier!r}",
            code="ERR_COURSE_NOT_FOUND",
            details={"course": identifier},
        )


class CourseAlreadyExistsError(KnowTreeError):
    def __init__(self, course_id: str) -> None:
        super().__init__(
            f"Course already exists: {course_id!r}",
            code="ERR_COURSE_ALREADY_EXISTS",
            details={"course_id": course_id},
        )


class InvalidPathError(KnowTreeError):
    def __init__(self, path: str, reason: str) -> None:
        super().__init__(
            f"Invalid path {path!r}: {reason}",
            code="ERR_INVALID_PATH",
            details={"path": path, "reason": reason},
        )


class PathNotFoundError(KnowTreeError):
    def __init__(self, path: str) -> None:
        super().__init__(
            f"Path not found: {path!r}",
            code="ERR_PATH_NOT_FOUND",
            details={"path": path},
        )


class CourseModuleNotFoundError(KnowTreeError):
    """Raised when a write targets a non-existent L3 module without `--allow-new-module`."""

    def __init__(
        self,
        course_name: str,
        requested_module: str,
        available_modules: Sequence[str],
    ) -> None:
        mod_list = list(available_modules)
        preview = ", ".join(mod_list) if mod_list else "(暂无模块)"
        super().__init__(
            f"{ERR_MODULE_NOT_FOUND}: module {requested_module!r} not found in course "
            f"{course_name!r}. Available L3 modules: [{preview}]. "
            f"Check `knowtree get {course_name!r} --json` or pass --allow-new-module to create it.",
            code=ERR_MODULE_NOT_FOUND,
            details={
                "course": course_name,
                "requested_module": requested_module,
                "available_modules": mod_list,
            },
        )
        self.course_name = course_name
        self.requested_module = requested_module
        self.available_modules = mod_list


class NonLeafTargetError(KnowTreeError):
    """Raised when `--non-leaf-policy reject` blocks a write to a non-leaf node."""

    def __init__(self, target_path: str, children: Sequence[str]) -> None:
        child_list = list(children)
        children_display = ", ".join(child_list) if child_list else "(无子节点)"
        super().__init__(
            f"{ERR_NON_LEAF_TARGET}: target {target_path!r} is a non-leaf node "
            f"(existing children: [{children_display}]). Specify a finer-grained "
            f"leaf path or use --non-leaf-policy fallback.",
            code=ERR_NON_LEAF_TARGET,
            details={"target_path": target_path, "children": child_list},
        )
        self.target_path = target_path
        self.children = child_list


# ---------------------------------------------------------------------------
# Atomic File I/O & Path Utilities
# ---------------------------------------------------------------------------


def resolve_data_dir(data_dir: Path | str | None = None) -> Path:
    """Resolve data directory: explicit arg > KNOWTREE_HOME > ~/.knowtree."""
    if data_dir is not None:
        return Path(data_dir).expanduser()
    env_home = os.environ.get(ENV_KNOWTREE_HOME, "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".knowtree"


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via a same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write formatted UTF-8 JSON."""
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, serialized)


def append_jsonl_line(path: Path, line: str) -> None:
    """Append a single UTF-8 JSONL line and fsync to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line.rstrip("\n") + "\n")
        handle.flush()
        os.fsync(handle.fileno())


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
    """Normalize a path segment or identifier for case- and punctuation-tolerant matching."""
    folded = text.translate(_PUNCT_TRANS).strip().casefold()
    folded = _SPACE_AROUND_PUNCT_RE.sub(r"\1", folded)
    return " ".join(folded.split())


def parse_path(path: str) -> list[str]:
    """Parse a slash-separated path into trimmed, non-empty segments."""
    if not isinstance(path, str):
        raise InvalidPathError(str(path), "path must be a string")
    stripped = path.strip()
    if not stripped:
        raise InvalidPathError(path, "path cannot be empty")
    trimmed = stripped.strip("/")
    if not trimmed:
        raise InvalidPathError(path, "path cannot consist solely of slashes")
    raw_segments = trimmed.split("/")
    segments: list[str] = []
    for raw in raw_segments:
        cleaned = " ".join(raw.strip().split())
        if not cleaned:
            raise InvalidPathError(path, "path contains an empty segment")
        segments.append(cleaned)
    return segments


def _matches_node(node_id: str, node_name: str, segment: str) -> bool:
    needle = normalize_key(segment)
    return needle == normalize_key(node_name) or needle == normalize_key(node_id)


def _generate_node_id(name: str, existing_ids: set[str]) -> str:
    base = (
        FALLBACK_LEAF_ID
        if normalize_key(name) == normalize_key(FALLBACK_LEAF_NAME)
        else slugify_id(name, prefix="node")
    )
    return make_unique_id(base, existing_ids)


def _now_iso_and_date(
    today: date | str | None = None,
    now_iso: str | None = None,
) -> tuple[date, str, str]:
    local_now = datetime.now().astimezone()
    if today is None:
        if now_iso is not None:
            resolved_date = datetime.fromisoformat(now_iso).date()
        else:
            resolved_date = local_now.date()
    elif isinstance(today, date) and not isinstance(today, datetime):
        resolved_date = today
    elif isinstance(today, str):
        checked = validate_iso_date(today, "today")
        assert checked is not None
        resolved_date = date.fromisoformat(checked)
    else:
        raise TypeError(
            f"today must be date, YYYY-MM-DD str, or None, got {type(today).__name__}"
        )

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


# ---------------------------------------------------------------------------
# Query / Write Result Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResolvedTarget:
    """Resolved node returned by `KnowTreeStore.resolve_path`."""

    course: Course
    module: ModuleNode | None
    node: Course | ModuleNode | KnowledgeNode
    canonical_path: str
    node_kind: Literal["course", "module", "group", "leaf"]


@dataclass(frozen=True)
class SearchHit:
    """Single cross-course search match."""

    course_id: str
    discipline: str
    path: str
    node_id: str
    name: str
    node_kind: Literal["course", "module", "group", "leaf"]
    mastery: int
    ceiling: int | None
    ceiling_mode: str
    notes: list[str]
    matched_in: Literal["name", "id", "note"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "course_id": self.course_id,
            "discipline": self.discipline,
            "path": self.path,
            "node_id": self.node_id,
            "name": self.name,
            "node_kind": self.node_kind,
            "mastery": self.mastery,
            "ceiling": self.ceiling,
            "ceiling_mode": self.ceiling_mode,
            "notes": list(self.notes),
            "matched_in": self.matched_in,
        }


@dataclass(frozen=True)
class UpdateOutcome:
    """Complete result of a persistent update or manual set."""

    course: Course
    module: ModuleNode
    requested_path: str
    resolved_path: str
    redirected_from: str | None
    transition: TransitionResult
    changelog_entry: ChangelogEntry
    course_mastery_after: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "course_id": self.course.course_id,
            "discipline": self.course.discipline,
            "requested_path": self.requested_path,
            "resolved_path": self.resolved_path,
            "redirected_from": self.redirected_from,
            "signal": (
                self.transition.signal.value
                if self.transition.signal is not None
                else None
            ),
            "source": self.transition.source.value,
            "created_node": self.transition.created_node,
            "before": self.transition.before,
            "after": self.transition.after,
            "delta": self.transition.delta,
            "ceiling_after": self.transition.ceiling_after,
            "stage_before": self.transition.stage_before,
            "stage_after": self.transition.stage_after,
            "status": self.transition.status.value,
            "skip_reason": (
                self.transition.skip_reason.value
                if self.transition.skip_reason is not None
                else None
            ),
            "next_eligible_date": self.transition.next_eligible_date,
            "note": self.transition.note,
            "course_mastery_after": self.course_mastery_after,
        }


# ---------------------------------------------------------------------------
# KnowTreeStore
# ---------------------------------------------------------------------------


class KnowTreeStore:
    """File-backed JSON + JSONL store for a user's personal knowledge graph."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir: Path = resolve_data_dir(data_dir)
        self._lock_depth: int = 0

    @property
    def lock_path(self) -> Path:
        return self.data_dir / ".knowtree.lock"

    @contextmanager
    def _write_lock(self) -> Iterator[None]:
        """Acquire a reentrant cross-process exclusive file lock for read-modify-write safety."""
        if self._lock_depth > 0 or fcntl is None:
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
            return

        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    @property
    def courses_dir(self) -> Path:
        return self.data_dir / "courses"

    @property
    def changelog_path(self) -> Path:
        return self.data_dir / "changelog.jsonl"

    def is_initialized(self) -> bool:
        return self.config_path.exists()

    # -- Config -------------------------------------------------------------

    def load_config(self) -> KnowTreeConfig:
        if not self.config_path.exists():
            raise ConfigNotFoundError(self.data_dir)
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        return KnowTreeConfig.from_dict(data)

    def save_config(self, config: KnowTreeConfig) -> Path:
        atomic_write_json(self.config_path, config.to_dict())
        return self.config_path

    def _load_scoring_config(self) -> ScoringConfig:
        if self.config_path.exists():
            return self.load_config().scoring
        return ScoringConfig()

    # -- Cold-start initialization -----------------------------------------

    def initialize_cold_start(
        self,
        user: UserProfile,
        courses: Sequence[Course],
        *,
        scoring: ScoringConfig | None = None,
        force: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> KnowTreeConfig:
        """Persist initial config.json and courses atomically."""
        with self._write_lock():
            if self.is_initialized() and not force:
                raise AlreadyInitializedError(self.data_dir)

            _, today_str, ts_str = _now_iso_and_date(today, now_iso)
            scoring_cfg = scoring if scoring is not None else ScoringConfig()
            config = KnowTreeConfig(
                schema_version=SCHEMA_VERSION,
                user=user,
                scoring=scoring_cfg,
                created_at=ts_str,
                updated_at=ts_str,
            )

            self.courses_dir.mkdir(parents=True, exist_ok=True)
            if force:
                for existing in self.courses_dir.glob("*.json"):
                    existing.unlink()
                if self.changelog_path.exists():
                    self.changelog_path.unlink()

            self.save_config(config)
            for course in courses:
                recompute_course_mastery(course)
                self.save_course(course)
                init_ceiling, init_stage = initial_ceiling_and_stage(
                    course.initial_rating, course.ceiling_mode
                )
                self.append_changelog(
                    ChangelogEntry(
                        timestamp=ts_str,
                        date=today_str,
                        course_id=course.course_id,
                        discipline=course.discipline,
                        requested_path=course.name,
                        resolved_path=course.name,
                        redirected_from=None,
                        signal=None,
                        source=ChangeSource.INIT,
                        created_node=True,
                        before=0,
                        after=course.initial_rating,
                        delta=course.initial_rating,
                        ceiling_after=init_ceiling,
                        stage_before=init_stage,
                        stage_after=init_stage,
                        status=UpdateStatus.APPLIED,
                        skip_reason=None,
                        note="冷启动初始化",
                        course_mastery_after=course.computed_mastery,
                    )
                )
            return config

    # -- Course CRUD --------------------------------------------------------

    def course_path(self, course_id: str) -> Path:
        return self.courses_dir / f"{course_id}.json"

    def save_course(self, course: Course) -> Path:
        target = self.course_path(course.course_id)
        atomic_write_json(target, course.to_dict())
        return target

    def load_course(self, course_id: str) -> Course:
        target = self.course_path(course_id)
        if not target.exists():
            raise CourseNotFoundError(course_id)
        data = json.loads(target.read_text(encoding="utf-8"))
        return Course.from_dict(data)

    def list_courses(self) -> list[Course]:
        if not self.courses_dir.exists():
            return []
        courses: list[Course] = []
        for path in sorted(self.courses_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            courses.append(Course.from_dict(data))
        return courses

    def find_course(self, identifier: str) -> Course:
        """Find a course by `course_id` or `name` (trimmed, case-insensitive)."""
        needle = normalize_key(identifier)
        if not needle:
            raise CourseNotFoundError(identifier)
        direct = self.course_path(identifier.strip())
        if direct.exists():
            data = json.loads(direct.read_text(encoding="utf-8"))
            return Course.from_dict(data)
        for course in self.list_courses():
            if needle == normalize_key(course.course_id) or needle == normalize_key(
                course.name
            ):
                return course
        raise CourseNotFoundError(identifier)

    def add_course(
        self,
        *,
        discipline: str,
        name: str,
        initial_rating: int | str,
        modules: Sequence[str | tuple[str, str] | dict[str, Any]],
        course_id: str | None = None,
        ceiling_mode: CeilingMode | str = CeilingMode.EBBINGHAUS,
        origin: CourseOrigin | str = CourseOrigin.ADDED,
        sources: Sequence[str] = (),
        force: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> Course:
        """Add a new course (defaults to `origin='added', ceiling_mode='ebbinghaus'`)."""
        course = build_custom_course(
            discipline=discipline,
            name=name,
            initial_rating=initial_rating,
            modules=modules,
            course_id=course_id,
            origin=origin,
            ceiling_mode=ceiling_mode,
            sources=sources,
        )
        return self._persist_new_course(
            course,
            force=force,
            today=today,
            now_iso=now_iso,
            note="新增课程",
        )

    def import_course_spec(
        self,
        spec: dict[str, Any],
        *,
        rating_override: int | str | None = None,
        origin_override: CourseOrigin | str | None = None,
        ceiling_mode_override: CeilingMode | str | None = None,
        force: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> Course:
        """Validate a curriculum spec JSON (from `knowtree-curriculum`) and persist it."""
        course = validate_and_build_course_spec(
            spec,
            rating_override=rating_override,
            origin_override=origin_override,
            ceiling_mode_override=ceiling_mode_override,
        )
        return self._persist_new_course(
            course,
            force=force,
            today=today,
            now_iso=now_iso,
            note="导入课程大纲",
        )

    def _persist_new_course(
        self,
        course: Course,
        *,
        force: bool,
        today: date | str | None,
        now_iso: str | None,
        note: str,
    ) -> Course:
        with self._write_lock():
            if self.course_path(course.course_id).exists() and not force:
                raise CourseAlreadyExistsError(course.course_id)

            recompute_course_mastery(course)
            self.save_course(course)

            _, today_str, ts_str = _now_iso_and_date(today, now_iso)
            if self.config_path.exists():
                config = self.load_config()
                config.updated_at = ts_str
                self.save_config(config)
            else:
                # Auto-bootstrap a minimal valid config.json so `summary` works immediately
                # when importing or adding courses into a fresh data directory.
                bootstrap_cfg = KnowTreeConfig(
                    schema_version=SCHEMA_VERSION,
                    user=UserProfile(education="未填写", major="未填写", focus_topics=[]),
                    scoring=ScoringConfig(),
                    created_at=ts_str,
                    updated_at=ts_str,
                )
                self.save_config(bootstrap_cfg)

            init_ceiling, init_stage = initial_ceiling_and_stage(
                course.initial_rating, course.ceiling_mode
            )
            self.append_changelog(
                ChangelogEntry(
                    timestamp=ts_str,
                    date=today_str,
                    course_id=course.course_id,
                    discipline=course.discipline,
                    requested_path=course.name,
                    resolved_path=course.name,
                    redirected_from=None,
                    signal=None,
                    source=ChangeSource.INIT,
                    created_node=True,
                    before=0,
                    after=course.initial_rating,
                    delta=course.initial_rating,
                    ceiling_after=init_ceiling,
                    stage_before=init_stage,
                    stage_after=init_stage,
                    status=UpdateStatus.APPLIED,
                    skip_reason=None,
                    note=note,
                    course_mastery_after=course.computed_mastery,
                )
            )
            return course

    # -- Read-only Path Resolution & Search --------------------------------

    def resolve_path(self, path: str) -> ResolvedTarget:
        """Resolve an existing L2/L3/L4+ canonical path for read queries."""
        segments = parse_path(path)
        course = self.find_course(segments[0])
        if len(segments) == 1:
            return ResolvedTarget(
                course=course,
                module=None,
                node=course,
                canonical_path=course.name,
                node_kind="course",
            )

        module = next(
            (m for m in course.modules if _matches_node(m.id, m.name, segments[1])),
            None,
        )
        if module is None:
            raise PathNotFoundError(path)

        path_parts = [course.name, module.name]
        if len(segments) == 2:
            return ResolvedTarget(
                course=course,
                module=module,
                node=module,
                canonical_path="/".join(path_parts),
                node_kind="module",
            )

        current_children: list[KnowledgeNode] = module.children
        current_node: KnowledgeNode | None = None
        for idx, seg in enumerate(segments[2:], start=2):
            matched = next(
                (c for c in current_children if _matches_node(c.id, c.name, seg)),
                None,
            )
            if matched is None:
                raise PathNotFoundError(path)
            path_parts.append(matched.name)
            current_node = matched
            if idx < len(segments) - 1:
                if isinstance(matched, LeafNode):
                    raise PathNotFoundError(path)
                current_children = matched.children

        assert current_node is not None
        return ResolvedTarget(
            course=course,
            module=module,
            node=current_node,
            canonical_path="/".join(path_parts),
            node_kind="leaf" if isinstance(current_node, LeafNode) else "group",
        )

    def search_nodes(self, keyword: str, *, limit: int = 10) -> list[SearchHit]:
        """Fuzzy case-insensitive search across node names, ids, and leaf notes."""
        needle = normalize_key(keyword)
        if not needle or limit <= 0:
            return []

        hits: list[SearchHit] = []

        def _visit_knowledge_nodes(
            course: Course,
            prefix: list[str],
            nodes: Sequence[KnowledgeNode],
        ) -> None:
            for node in nodes:
                cur_path = [*prefix, node.name]
                if isinstance(node, LeafNode):
                    matched_in: Literal["name", "id", "note"] | None = None
                    if needle in normalize_key(node.name):
                        matched_in = "name"
                    elif needle in normalize_key(node.id):
                        matched_in = "id"
                    elif any(needle in normalize_key(n) for n in node.notes):
                        matched_in = "note"
                    if matched_in is not None:
                        hits.append(
                            SearchHit(
                                course_id=course.course_id,
                                discipline=course.discipline,
                                path="/".join(cur_path),
                                node_id=node.id,
                                name=node.name,
                                node_kind="leaf",
                                mastery=node.mastery,
                                ceiling=node.ceiling,
                                ceiling_mode=course.ceiling_mode.value,
                                notes=list(node.notes),
                                matched_in=matched_in,
                            )
                        )
                else:
                    if needle in normalize_key(node.name):
                        hits.append(
                            SearchHit(
                                course_id=course.course_id,
                                discipline=course.discipline,
                                path="/".join(cur_path),
                                node_id=node.id,
                                name=node.name,
                                node_kind="group",
                                mastery=node.computed_mastery,
                                ceiling=None,
                                ceiling_mode=course.ceiling_mode.value,
                                notes=[],
                                matched_in="name",
                            )
                        )
                    elif needle in normalize_key(node.id):
                        hits.append(
                            SearchHit(
                                course_id=course.course_id,
                                discipline=course.discipline,
                                path="/".join(cur_path),
                                node_id=node.id,
                                name=node.name,
                                node_kind="group",
                                mastery=node.computed_mastery,
                                ceiling=None,
                                ceiling_mode=course.ceiling_mode.value,
                                notes=[],
                                matched_in="id",
                            )
                        )
                    _visit_knowledge_nodes(course, cur_path, node.children)

        for course in self.list_courses():
            if needle in normalize_key(course.name) or needle in normalize_key(
                course.course_id
            ):
                hits.append(
                    SearchHit(
                        course_id=course.course_id,
                        discipline=course.discipline,
                        path=course.name,
                        node_id=course.course_id,
                        name=course.name,
                        node_kind="course",
                        mastery=course.computed_mastery,
                        ceiling=None,
                        ceiling_mode=course.ceiling_mode.value,
                        notes=[],
                        matched_in=(
                            "name"
                            if needle in normalize_key(course.name)
                            else "id"
                        ),
                    )
                )
            for module in course.modules:
                mod_path = [course.name, module.name]
                if needle in normalize_key(module.name) or needle in normalize_key(
                    module.id
                ):
                    hits.append(
                        SearchHit(
                            course_id=course.course_id,
                            discipline=course.discipline,
                            path="/".join(mod_path),
                            node_id=module.id,
                            name=module.name,
                            node_kind="module",
                            mastery=module.computed_mastery,
                            ceiling=None,
                            ceiling_mode=course.ceiling_mode.value,
                            notes=[],
                            matched_in=(
                                "name"
                                if needle in normalize_key(module.name)
                                else "id"
                            ),
                        )
                    )
                _visit_knowledge_nodes(course, mod_path, module.children)

        # Rank leaves first, then exact/shorter matches for practical disambiguation
        kind_rank = {"leaf": 0, "group": 1, "module": 2, "course": 3}
        hits.sort(key=lambda h: (kind_rank[h.node_kind], len(h.path), h.path))
        return hits[:limit]

    # -- Writable Leaf Slot Resolution (Leaf Invariant + Non-Leaf Policy) --

    def _resolve_writable_leaf_slot(
        self,
        course: Course,
        segments: list[str],
        policy: NonLeafPolicy,
        *,
        allow_new_module: bool = False,
    ) -> tuple[
        ModuleNode,
        ModuleNode | GroupNode,
        LeafNode | None,
        str,
        str,
        str | None,
    ]:
        """Locate or prepare a writable leaf slot under `course`.

        Returns:
            (module, parent_container, existing_leaf_or_None, leaf_name,
             resolved_path, redirected_from)
        """
        if len(segments) < 2:
            raise InvalidPathError(
                "/".join(segments),
                "target path must include at least '<course>/<module>'",
            )

        mod_seg = segments[1]
        module = next(
            (m for m in course.modules if _matches_node(m.id, m.name, mod_seg)),
            None,
        )
        if module is None and not allow_new_module:
            raise CourseModuleNotFoundError(
                course.name,
                mod_seg,
                [m.name for m in course.modules],
            )

        # Case 1: Path stops at L3 module (always a non-leaf node)
        if len(segments) == 2:
            mod_display_name = module.name if module is not None else mod_seg
            mod_canonical_path = f"{course.name}/{mod_display_name}"
            if policy == NonLeafPolicy.REJECT:
                existing_children = [c.name for c in module.children] if module else []
                raise NonLeafTargetError(mod_canonical_path, existing_children)
            if module is None:
                mod_id = _generate_node_id(
                    mod_seg, {m.id for m in course.modules}
                )
                module = ModuleNode.from_prior(
                    id=mod_id,
                    name=mod_seg,
                    prior=course.initial_rating,
                )
                course.modules.append(module)
            return self._resolve_fallback_leaf_under(
                module=module,
                container=module,
                path_names=[course.name, module.name],
                redirected_from=f"{course.name}/{module.name}",
            )

        # Case 2: Path has L4+ segments
        if module is None:
            mod_id = _generate_node_id(mod_seg, {m.id for m in course.modules})
            module = ModuleNode.from_prior(
                id=mod_id,
                name=mod_seg,
                prior=course.initial_rating,
            )
            course.modules.append(module)

        parent: ModuleNode | GroupNode = module
        path_names: list[str] = [course.name, module.name]

        # Walk intermediate L4+ segments (everything except the final leaf segment)
        for seg in segments[2:-1]:
            found_idx: int | None = None
            found_child: KnowledgeNode | None = None
            for idx, child in enumerate(parent.children):
                if _matches_node(child.id, child.name, seg):
                    found_idx = idx
                    found_child = child
                    break

            if found_child is None:
                new_group = GroupNode(
                    id=_generate_node_id(seg, {c.id for c in parent.children}),
                    name=seg,
                    computed_mastery=0,
                    children=[],
                )
                parent.children.append(new_group)
                parent = new_group
                path_names.append(new_group.name)
            elif isinstance(found_child, GroupNode):
                parent = found_child
                path_names.append(found_child.name)
            else:
                # Existing LeafNode becomes a GroupNode.
                # The `<node>/基础概念` child exists specifically to preserve a user's
                # recorded historical mastery (evidence, notes, or timestamps).
                # Untouched preset L4 skeletons (`evidence_count == 0`, no notes,
                # never seen/applied) promote cleanly without a redundant ghost child.
                has_recorded_history = (
                    found_child.evidence_count > 0
                    or bool(found_child.notes)
                    or found_child.last_seen_at is not None
                    or found_child.last_applied_date is not None
                )
                promoted_children: list[KnowledgeNode] = []
                if has_recorded_history:
                    promoted_children.append(
                        LeafNode(
                            id=FALLBACK_LEAF_ID,
                            name=FALLBACK_LEAF_NAME,
                            mastery=found_child.mastery,
                            ceiling=found_child.ceiling,
                            stage=found_child.stage,
                            last_applied_date=found_child.last_applied_date,
                            last_seen_at=found_child.last_seen_at,
                            evidence_count=found_child.evidence_count,
                            notes=list(found_child.notes),
                        )
                    )
                promoted = GroupNode(
                    id=found_child.id,
                    name=found_child.name,
                    computed_mastery=found_child.mastery,
                    children=promoted_children,
                )
                assert found_idx is not None
                parent.children[found_idx] = promoted
                parent = promoted
                path_names.append(promoted.name)

        # Final target segment
        leaf_seg = segments[-1]
        matched_target = next(
            (c for c in parent.children if _matches_node(c.id, c.name, leaf_seg)),
            None,
        )
        if matched_target is None:
            resolved_path = "/".join([*path_names, leaf_seg])
            return module, parent, None, leaf_seg, resolved_path, None

        if isinstance(matched_target, LeafNode):
            resolved_path = "/".join([*path_names, matched_target.name])
            return module, parent, matched_target, matched_target.name, resolved_path, None

        # Existing non-leaf GroupNode
        group_path = "/".join([*path_names, matched_target.name])
        if policy == NonLeafPolicy.REJECT:
            raise NonLeafTargetError(
                group_path, [child.name for child in matched_target.children]
            )
        return self._resolve_fallback_leaf_under(
            module=module,
            container=matched_target,
            path_names=[*path_names, matched_target.name],
            redirected_from=group_path,
        )

    def _resolve_fallback_leaf_under(
        self,
        *,
        module: ModuleNode,
        container: ModuleNode | GroupNode,
        path_names: list[str],
        redirected_from: str,
    ) -> tuple[
        ModuleNode,
        ModuleNode | GroupNode,
        LeafNode | None,
        str,
        str,
        str | None,
    ]:
        """Descend to `<container>/基础概念` safely until a leaf or free leaf slot is found."""
        current = container
        names = list(path_names)
        while True:
            fallback_child = next(
                (
                    c
                    for c in current.children
                    if _matches_node(c.id, c.name, FALLBACK_LEAF_NAME)
                ),
                None,
            )
            if fallback_child is None:
                return (
                    module,
                    current,
                    None,
                    FALLBACK_LEAF_NAME,
                    "/".join([*names, FALLBACK_LEAF_NAME]),
                    redirected_from,
                )
            if isinstance(fallback_child, LeafNode):
                return (
                    module,
                    current,
                    fallback_child,
                    fallback_child.name,
                    "/".join([*names, fallback_child.name]),
                    redirected_from,
                )
            current = fallback_child
            names.append(fallback_child.name)

    # -- Core Persistent Writes (`update` & `set`) --------------------------

    def update_node(
        self,
        path: str,
        signal: Signal | str,
        *,
        note: str | None = None,
        non_leaf_policy: NonLeafPolicy | str = NonLeafPolicy.FALLBACK,
        allow_new_module: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
        source: ChangeSource | str = ChangeSource.SKILL,
    ) -> UpdateOutcome:
        """Apply a deterministic signal to a path, recompute aggregates, save & log."""
        resolved_signal = Signal(signal)
        resolved_policy = NonLeafPolicy(non_leaf_policy)
        resolved_source = ChangeSource(source)
        segments = parse_path(path)
        requested_path = "/".join(segments)

        with self._write_lock():
            course = self.find_course(segments[0])
            scoring_cfg = self._load_scoring_config()
            today_date, today_str, ts_str = _now_iso_and_date(today, now_iso)

            (
                module,
                parent,
                existing_leaf,
                leaf_name,
                resolved_path,
                redirected_from,
            ) = self._resolve_writable_leaf_slot(
                course,
                segments,
                resolved_policy,
                allow_new_module=allow_new_module,
            )

            if existing_leaf is None:
                leaf_id = _generate_node_id(leaf_name, {c.id for c in parent.children})
                transition = create_and_apply_signal(
                    node_id=leaf_id,
                    name=leaf_name,
                    prior=module.prior,
                    signal=resolved_signal,
                    ceiling_mode=course.ceiling_mode,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                    config=scoring_cfg,
                )
                parent.children.append(transition.node)
            else:
                transition = apply_signal(
                    existing_leaf,
                    resolved_signal,
                    course.ceiling_mode,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                    config=scoring_cfg,
                )

            transition.source = resolved_source
            course_mastery_after = recompute_course_mastery(course)
            self.save_course(course)

            effective_signal_str = (
                transition.signal.value
                if transition.signal is not None
                else resolved_signal.value
            )
            entry = ChangelogEntry(
                timestamp=ts_str,
                date=today_str,
                course_id=course.course_id,
                discipline=course.discipline,
                requested_path=requested_path,
                resolved_path=resolved_path,
                redirected_from=redirected_from,
                signal=effective_signal_str,
                source=resolved_source,
                created_node=transition.created_node,
                before=transition.before,
                after=transition.after,
                delta=transition.delta,
                ceiling_after=transition.ceiling_after,
                stage_before=transition.stage_before,
                stage_after=transition.stage_after,
                status=transition.status,
                skip_reason=transition.skip_reason,
                note=transition.note,
                course_mastery_after=course_mastery_after,
            )
            self.append_changelog(entry)

            return UpdateOutcome(
                course=course,
                module=module,
                requested_path=requested_path,
                resolved_path=resolved_path,
                redirected_from=redirected_from,
                transition=transition,
                changelog_entry=entry,
                course_mastery_after=course_mastery_after,
            )

    def set_node(
        self,
        path: str,
        value: int,
        *,
        note: str | None = None,
        non_leaf_policy: NonLeafPolicy | str = NonLeafPolicy.FALLBACK,
        allow_new_module: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> UpdateOutcome:
        """Manually override mastery at `path`, obeying non-leaf policy & aggregation."""
        resolved_policy = NonLeafPolicy(non_leaf_policy)
        segments = parse_path(path)
        requested_path = "/".join(segments)

        with self._write_lock():
            course = self.find_course(segments[0])
            today_date, today_str, ts_str = _now_iso_and_date(today, now_iso)

            (
                module,
                parent,
                existing_leaf,
                leaf_name,
                resolved_path,
                redirected_from,
            ) = self._resolve_writable_leaf_slot(
                course,
                segments,
                resolved_policy,
                allow_new_module=allow_new_module,
            )

            if existing_leaf is None:
                leaf_id = _generate_node_id(leaf_name, {c.id for c in parent.children})
                transition = create_and_apply_manual_set(
                    node_id=leaf_id,
                    name=leaf_name,
                    prior=module.prior,
                    value=value,
                    ceiling_mode=course.ceiling_mode,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                )
                parent.children.append(transition.node)
            else:
                transition = apply_manual_set(
                    existing_leaf,
                    value=value,
                    ceiling_mode=course.ceiling_mode,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                )

            course_mastery_after = recompute_course_mastery(course)
            self.save_course(course)

            entry = ChangelogEntry(
                timestamp=ts_str,
                date=today_str,
                course_id=course.course_id,
                discipline=course.discipline,
                requested_path=requested_path,
                resolved_path=resolved_path,
                redirected_from=redirected_from,
                signal=None,
                source=ChangeSource.MANUAL,
                created_node=transition.created_node,
                before=transition.before,
                after=transition.after,
                delta=transition.delta,
                ceiling_after=transition.ceiling_after,
                stage_before=transition.stage_before,
                stage_after=transition.stage_after,
                status=transition.status,
                skip_reason=transition.skip_reason,
                note=transition.note,
                course_mastery_after=course_mastery_after,
            )
            self.append_changelog(entry)

            return UpdateOutcome(
                course=course,
                module=module,
                requested_path=requested_path,
                resolved_path=resolved_path,
                redirected_from=redirected_from,
                transition=transition,
                changelog_entry=entry,
                course_mastery_after=course_mastery_after,
            )

    def update_batch(
        self,
        events: Sequence[dict[str, Any]],
        *,
        default_non_leaf_policy: NonLeafPolicy | str = NonLeafPolicy.FALLBACK,
        default_allow_new_module: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> list[UpdateOutcome]:
        """Execute a sequence of update events (`path`, `signal`, optional `note`/`non_leaf_policy`).

        Pre-validates every event's signal, policy, path, course, and L3 module
        existence before writing to disk so a typo in a later event never leaves
        earlier events half-applied.
        """
        outcomes: list[UpdateOutcome] = []
        with self._write_lock():
            course_cache: dict[str, Course] = {}
            planned_modules: dict[str, set[str]] = {}
            for event in events:
                Signal(event["signal"])
                NonLeafPolicy(event.get("non_leaf_policy", default_non_leaf_policy))
                segments = parse_path(event["path"])
                if len(segments) < 2:
                    raise InvalidPathError(
                        "/".join(segments),
                        "target path must include at least '<course>/<module>'",
                    )
                course_key = normalize_key(segments[0])
                if course_key not in course_cache:
                    course_cache[course_key] = self.find_course(segments[0])
                course = course_cache[course_key]
                mod_seg = segments[1]
                mod_norm = normalize_key(mod_seg)
                allow_new = bool(
                    event.get("allow_new_module", default_allow_new_module)
                )
                exists_in_course = any(
                    _matches_node(m.id, m.name, mod_seg) for m in course.modules
                )
                exists_in_batch = mod_norm in planned_modules.get(
                    course.course_id, set()
                )
                if not exists_in_course and not exists_in_batch:
                    if not allow_new:
                        raise CourseModuleNotFoundError(
                            course.name,
                            mod_seg,
                            [m.name for m in course.modules],
                        )
                    planned_modules.setdefault(course.course_id, set()).add(mod_norm)

            for event in events:
                outcomes.append(
                    self.update_node(
                        path=event["path"],
                        signal=event["signal"],
                        note=event.get("note"),
                        non_leaf_policy=event.get(
                            "non_leaf_policy", default_non_leaf_policy
                        ),
                        allow_new_module=bool(
                            event.get("allow_new_module", default_allow_new_module)
                        ),
                        today=event.get("date", today),
                        now_iso=now_iso,
                    )
                )
        return outcomes

    # -- Changelog Operations ----------------------------------------------

    def append_changelog(self, entry: ChangelogEntry) -> None:
        append_jsonl_line(self.changelog_path, entry.to_json_line())

    def read_changelog(
        self,
        *,
        on_date: date | str | None = None,
        start_date: date | str | None = None,
        end_date: date | str | None = None,
        days: int | None = None,
        today: date | str | None = None,
        course_id: str | None = None,
    ) -> list[ChangelogEntry]:
        """Read `changelog.jsonl` with optional exact-date, range, last-N-days, and course filters."""
        if not self.changelog_path.exists():
            return []

        def _parse_filter_date(val: date | str | None, name: str) -> str | None:
            if val is None:
                return None
            if isinstance(val, date) and not isinstance(val, datetime):
                return val.isoformat()
            if isinstance(val, str):
                return validate_iso_date(val, name)
            raise TypeError(
                f"{name} must be date, YYYY-MM-DD str, or None, got {type(val).__name__}"
            )

        exact_str = _parse_filter_date(on_date, "on_date")
        start_str = _parse_filter_date(start_date, "start_date")
        end_str = _parse_filter_date(end_date, "end_date")

        if days is not None:
            if isinstance(days, bool) or not isinstance(days, int) or days < 1:
                raise ValueError(f"days must be a positive int, got {days!r}")
            anchor_date, anchor_str, _ = _now_iso_and_date(today, None)
            computed_start = (anchor_date - timedelta(days=days - 1)).isoformat()
            if start_str is None or computed_start > start_str:
                start_str = computed_start
            if end_str is None or anchor_str < end_str:
                end_str = anchor_str

        entries: list[ChangelogEntry] = []
        with self.changelog_path.open("r", encoding="utf-8") as handle:
            for raw_line in handle:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                entry = ChangelogEntry.from_json_line(stripped)
                if course_id is not None and entry.course_id != course_id:
                    continue
                if exact_str is not None and entry.date != exact_str:
                    continue
                if start_str is not None and entry.date < start_str:
                    continue
                if end_str is not None and entry.date > end_str:
                    continue
                entries.append(entry)
        return entries
