"""Atomic JSON storage, canonical path addressing, non-leaf protection, and changelog."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterator, Literal, Sequence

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
    collect_leaves,
    initial_ceiling_and_stage,
    make_leaf,
    recompute_course_mastery,
)
from knowtree.templates import (
    OTHER_KNOWLEDGE_TEMPLATE,
    build_custom_course,
    make_unique_id,
    slugify_id,
    validate_and_build_course_spec,
)
from knowtree.utils import normalize_key, resolve_date_and_timestamp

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
    def __init__(
        self, path: str, *, extra_details: dict[str, Any] | None = None
    ) -> None:
        details: dict[str, Any] = {"path": path}
        if extra_details:
            details.update(extra_details)
        super().__init__(
            f"Path not found: {path!r}",
            code="ERR_PATH_NOT_FOUND",
            details=details,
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
    """Raised when a write targets a non-leaf node that cannot accept a fallback leaf."""

    def __init__(
        self,
        target_path: str,
        children: Sequence[str],
        *,
        allow_fallback: bool = True,
    ) -> None:
        child_list = list(children)
        children_display = ", ".join(child_list) if child_list else "(无子节点)"
        if allow_fallback:
            hint = "Specify a finer-grained leaf path or use --non-leaf-policy fallback."
            kind_desc = "is a non-leaf node"
        else:
            hint = "Specify a concrete L4+ concept path '<course>/<module>/<concept>'."
            kind_desc = "is an L3 module"
        super().__init__(
            f"{ERR_NON_LEAF_TARGET}: target {target_path!r} {kind_desc} "
            f"(existing children: [{children_display}]). {hint}",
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
    match_count: int = 1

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
            "match_count": self.match_count,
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

            _, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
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
        if self._is_other_knowledge_identifier(identifier):
            try:
                return self.load_course(OTHER_KNOWLEDGE_TEMPLATE.course_id)
            except CourseNotFoundError:
                pass
        raise CourseNotFoundError(identifier)

    @staticmethod
    def _is_other_knowledge_identifier(identifier: str) -> bool:
        needle = normalize_key(identifier)
        return needle in {
            normalize_key(OTHER_KNOWLEDGE_TEMPLATE.name),
            normalize_key(OTHER_KNOWLEDGE_TEMPLATE.course_id),
            *(normalize_key(alias) for alias in OTHER_KNOWLEDGE_TEMPLATE.aliases),
        }

    @staticmethod
    def _new_other_knowledge_course() -> Course:
        return build_custom_course(
            course_id=OTHER_KNOWLEDGE_TEMPLATE.course_id,
            discipline=OTHER_KNOWLEDGE_TEMPLATE.discipline,
            name=OTHER_KNOWLEDGE_TEMPLATE.name,
            initial_rating=0,
            modules=[],
            origin=CourseOrigin.ADDED,
            ceiling_mode=CeilingMode.EBBINGHAUS,
        )

    @staticmethod
    def _course_init_entry(course: Course, *, today_str: str, ts_str: str,
                           note: str) -> ChangelogEntry:
        ceiling, stage = initial_ceiling_and_stage(course.initial_rating, course.ceiling_mode)
        return ChangelogEntry(
            timestamp=ts_str, date=today_str, course_id=course.course_id,
            discipline=course.discipline, requested_path=course.name,
            resolved_path=course.name, redirected_from=None, signal=None,
            source=ChangeSource.INIT, created_node=True, before=0,
            after=course.initial_rating, delta=course.initial_rating,
            ceiling_after=ceiling, stage_before=stage, stage_after=stage,
            status=UpdateStatus.APPLIED, skip_reason=None, note=note,
            course_mastery_after=course.computed_mastery,
        )

    def _prepare_config_for_course_write(self, ts_str: str) -> None:
        if self.config_path.exists():
            config = self.load_config()
            config.updated_at = ts_str
        else:
            config = KnowTreeConfig(
                schema_version=SCHEMA_VERSION,
                user=UserProfile(education="未填写", major="未填写", focus_topics=[]),
                scoring=ScoringConfig(), created_at=ts_str, updated_at=ts_str,
            )
        self.save_config(config)

    def _course_for_write(self, identifier: str) -> tuple[Course, bool]:
        """Load a course or stage Other Knowledge in memory without persisting it."""
        try:
            return self.find_course(identifier), False
        except CourseNotFoundError:
            if self._is_other_knowledge_identifier(identifier):
                return self._new_other_knowledge_course(), True
            raise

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

            _, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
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
            raise PathNotFoundError(
                path,
                extra_details={
                    "course": course.name,
                    "missing_module": segments[1],
                    "available_modules": [m.name for m in course.modules],
                },
            )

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

    def search_nodes(
        self, keywords: str | Sequence[str], *, limit: int = 10
    ) -> list[SearchHit]:
        """OR-search names, ids and notes, ranking multi-term hits and spreading courses."""
        raw_terms = [keywords] if isinstance(keywords, str) else list(keywords)
        terms = list(dict.fromkeys(normalize_key(term) for term in raw_terms if isinstance(term, str)))
        terms = [term for term in terms if term]
        if not terms or limit <= 0:
            return []

        found: dict[tuple[str, str], SearchHit] = {}

        def record(course: Course, path: str, node_id: str, name: str,
                   kind: Literal["course", "module", "group", "leaf"], mastery: int,
                   ceiling: int | None, notes: list[str], fields: list[tuple[str, str]]) -> None:
            matched_terms = {term for term in terms if any(term in normalize_key(value) for _, value in fields)}
            if not matched_terms:
                return
            matched_in = next((field for field, value in fields
                               if any(term in normalize_key(value) for term in terms)), "name")
            key = (course.course_id, path)
            hit = SearchHit(course.course_id, course.discipline, path, node_id, name,
                            kind, mastery, ceiling, course.ceiling_mode.value,
                            notes, matched_in, len(matched_terms))
            found[key] = hit

        def visit(course: Course, prefix: list[str], nodes: Sequence[KnowledgeNode]) -> None:
            for node in nodes:
                path_parts = [*prefix, node.name]
                path = "/".join(path_parts)
                if isinstance(node, LeafNode):
                    record(course, path, node.id, node.name, "leaf", node.mastery,
                           node.ceiling, list(node.notes), [("name", node.name),
                           ("id", node.id), *(('note', note) for note in node.notes)])
                else:
                    record(course, path, node.id, node.name, "group", node.computed_mastery,
                           None, [], [("name", node.name), ("id", node.id)])
                    visit(course, path_parts, node.children)

        for course in self.list_courses():
            record(course, course.name, course.course_id, course.name, "course",
                   course.computed_mastery, None, [], [("name", course.name), ("id", course.course_id)])
            for module in course.modules:
                path = f"{course.name}/{module.name}"
                record(course, path, module.id, module.name, "module", module.computed_mastery,
                       None, [], [("name", module.name), ("id", module.id)])
                visit(course, [course.name, module.name], module.children)

        kind_rank = {"leaf": 0, "group": 1, "module": 2, "course": 3}
        all_hits = list(found.values())
        all_hits.sort(key=lambda hit: (-hit.match_count, kind_rank[hit.node_kind], len(hit.path), hit.path))
        by_course: dict[str, list[SearchHit]] = {}
        for hit in all_hits:
            by_course.setdefault(hit.course_id, []).append(hit)
        # Course round-robin guarantees every matching course a representative
        # before any one course contributes a second result (when limit allows).
        courses = sorted(by_course, key=lambda cid: (-by_course[cid][0].match_count,
                                                      kind_rank[by_course[cid][0].node_kind],
                                                      by_course[cid][0].path))
        result: list[SearchHit] = []
        depth = 0
        while len(result) < limit:
            added = False
            for course_id in courses:
                if depth < len(by_course[course_id]):
                    result.append(by_course[course_id][depth])
                    added = True
                    if len(result) == limit:
                        break
            if not added:
                break
            depth += 1
        return result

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
                "target path must include at least '<course>/<module>/<concept>'",
            )

        mod_seg = segments[1]
        module = next(
            (m for m in course.modules if _matches_node(m.id, m.name, mod_seg)),
            None,
        )
        effective_allow_new_module = (
            allow_new_module or course.course_id == OTHER_KNOWLEDGE_TEMPLATE.course_id
        )
        if module is None and not effective_allow_new_module:
            raise CourseModuleNotFoundError(
                course.name,
                mod_seg,
                [m.name for m in course.modules],
            )

        # Case 1: Path stops at L3 module — always require an explicit L4+ concept path
        # (never silently fall back to `<module>/基础概念`).
        if len(segments) == 2:
            mod_display_name = module.name if module is not None else mod_seg
            mod_canonical_path = f"{course.name}/{mod_display_name}"
            existing_children = [c.name for c in module.children] if module else []
            raise NonLeafTargetError(
                mod_canonical_path, existing_children, allow_fallback=False
            )

        # Case 2: Path has L4+ segments
        # Reserve `基础概念` (`basic_concepts`) strictly as a terminal leaf under an L4+ concept:
        # never allow it as an intermediate GroupNode or directly as an L4 under an L3 module.
        if any(
            _matches_node(FALLBACK_LEAF_ID, FALLBACK_LEAF_NAME, seg)
            for seg in segments[2:-1]
        ):
            clean_tail = [
                seg
                for seg in segments[2:]
                if not _matches_node(FALLBACK_LEAF_ID, FALLBACK_LEAF_NAME, seg)
            ]
            suggested = "/".join(
                [course.name, module.name if module is not None else mod_seg, *clean_tail]
            )
            raise InvalidPathError(
                "/".join(segments),
                f"{FALLBACK_LEAF_NAME!r} is a reserved leaf-only node and cannot have child nodes; "
                f"write as a sibling under the parent concept instead (e.g. {suggested!r})",
            )
        if len(segments) == 3 and _matches_node(
            FALLBACK_LEAF_ID, FALLBACK_LEAF_NAME, segments[2]
        ):
            raise InvalidPathError(
                "/".join(segments),
                f"{FALLBACK_LEAF_NAME!r} is reserved for preserving history under an L4+ concept "
                "and cannot be used directly as an L4 concept under an L3 module; "
                "specify a concrete concept name instead",
            )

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

    # -- Core Persistent Writes (`update`, `set`, `update_batch`) -----------

    def _mutate_course_in_memory(
        self,
        course: Course,
        *,
        segments: list[str],
        non_leaf_policy: NonLeafPolicy,
        allow_new_module: bool,
        today_str: str,
        ts_str: str,
        source: ChangeSource,
        apply_fn: Callable[[LeafNode, bool], TransitionResult],
    ) -> UpdateOutcome:
        """Apply a single leaf transition to an in-memory `Course` (no disk I/O)."""
        requested_path = "/".join(segments)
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
            non_leaf_policy,
            allow_new_module=allow_new_module,
        )

        created_node = existing_leaf is None
        if existing_leaf is None:
            leaf_id = _generate_node_id(leaf_name, {c.id for c in parent.children})
            leaf = make_leaf(leaf_id, leaf_name, module.prior, course.ceiling_mode)
            transition = apply_fn(leaf, True)
            parent.children.append(leaf)
        else:
            transition = apply_fn(existing_leaf, False)

        transition.source = source
        course_mastery_after = recompute_course_mastery(course)

        entry = ChangelogEntry(
            timestamp=ts_str,
            date=today_str,
            course_id=course.course_id,
            discipline=course.discipline,
            requested_path=requested_path,
            resolved_path=resolved_path,
            redirected_from=redirected_from,
            signal=transition.signal.value if transition.signal is not None else None,
            source=source,
            created_node=created_node,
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

        with self._write_lock():
            course, is_new_other = self._course_for_write(segments[0])
            scoring_cfg = self._load_scoring_config()
            today_date, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
            init_entry = (
                self._course_init_entry(course, today_str=today_str, ts_str=ts_str,
                                        note="初始化其他知识兜底树")
                if is_new_other else None
            )
            outcome = self._mutate_course_in_memory(
                course,
                segments=segments,
                non_leaf_policy=resolved_policy,
                allow_new_module=allow_new_module,
                today_str=today_str,
                ts_str=ts_str,
                source=resolved_source,
                apply_fn=lambda leaf, is_new: apply_signal(
                    leaf,
                    resolved_signal,
                    course.ceiling_mode,
                    created_node=is_new,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                    config=scoring_cfg,
                ),
            )
            if init_entry is not None:
                self._prepare_config_for_course_write(ts_str)
            self.save_course(course)
            if init_entry is not None:
                self.append_changelog(init_entry)
            self.append_changelog(outcome.changelog_entry)
            return outcome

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

        with self._write_lock():
            course, is_new_other = self._course_for_write(segments[0])
            today_date, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
            init_entry = (
                self._course_init_entry(course, today_str=today_str, ts_str=ts_str,
                                        note="初始化其他知识兜底树")
                if is_new_other else None
            )
            outcome = self._mutate_course_in_memory(
                course,
                segments=segments,
                non_leaf_policy=resolved_policy,
                allow_new_module=allow_new_module,
                today_str=today_str,
                ts_str=ts_str,
                source=ChangeSource.MANUAL,
                apply_fn=lambda leaf, is_new: apply_manual_set(
                    leaf,
                    value=value,
                    ceiling_mode=course.ceiling_mode,
                    created_node=is_new,
                    today=today_date,
                    now_iso=ts_str,
                    note=note,
                ),
            )
            if init_entry is not None:
                self._prepare_config_for_course_write(ts_str)
            self.save_course(course)
            if init_entry is not None:
                self.append_changelog(init_entry)
            self.append_changelog(outcome.changelog_entry)
            return outcome

    def update_batch(
        self,
        events: Sequence[dict[str, Any]],
        *,
        default_non_leaf_policy: NonLeafPolicy | str = NonLeafPolicy.FALLBACK,
        default_allow_new_module: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> list[UpdateOutcome]:
        """Atomically execute a batch of update events in memory before persisting.

        Every touched course is loaded once, mutated in memory for all events,
        and written to disk once ONLY if every event succeeds—zero partial writes.
        """
        outcomes: list[UpdateOutcome] = []
        with self._write_lock():
            scoring_cfg = self._load_scoring_config()
            loaded_courses: dict[str, Course] = {}
            course_alias_map: dict[str, str] = {}
            new_other_init: ChangelogEntry | None = None

            for event in events:
                resolved_signal = Signal(event["signal"])
                resolved_policy = NonLeafPolicy(
                    event.get("non_leaf_policy", default_non_leaf_policy)
                )
                allow_new = bool(
                    event.get("allow_new_module", default_allow_new_module)
                )
                segments = parse_path(event["path"])
                alias_key = normalize_key(segments[0])
                if alias_key in course_alias_map:
                    course = loaded_courses[course_alias_map[alias_key]]
                    is_new_other = course.course_id == OTHER_KNOWLEDGE_TEMPLATE.course_id and new_other_init is not None
                else:
                    course, is_new_other = self._course_for_write(segments[0])
                    if course.course_id not in loaded_courses:
                        loaded_courses[course.course_id] = course
                    else:
                        course = loaded_courses[course.course_id]
                    course_alias_map[alias_key] = course.course_id

                today_date, today_str, ts_str = resolve_date_and_timestamp(
                    event.get("date", today), now_iso
                )
                if is_new_other and new_other_init is None:
                    new_other_init = self._course_init_entry(
                        course, today_str=today_str, ts_str=ts_str,
                        note="初始化其他知识兜底树",
                    )
                note = event.get("note")
                outcome = self._mutate_course_in_memory(
                    course,
                    segments=segments,
                    non_leaf_policy=resolved_policy,
                    allow_new_module=allow_new,
                    today_str=today_str,
                    ts_str=ts_str,
                    source=ChangeSource.SKILL,
                    apply_fn=lambda leaf, is_new, _sig=resolved_signal, _course=course, _td=today_date, _ts=ts_str, _note=note: apply_signal(
                        leaf,
                        _sig,
                        _course.ceiling_mode,
                        created_node=is_new,
                        today=_td,
                        now_iso=_ts,
                        note=_note,
                        config=scoring_cfg,
                    ),
                )
                outcomes.append(outcome)

            if new_other_init is not None:
                self._prepare_config_for_course_write(new_other_init.timestamp)
            for course in loaded_courses.values():
                self.save_course(course)
            if new_other_init is not None:
                self.append_changelog(new_other_init)
            for outcome in outcomes:
                self.append_changelog(outcome.changelog_entry)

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
            anchor_date, anchor_str, _ = resolve_date_and_timestamp(today, None)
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

    # -- Reset User/Agent Interactions (Keep Initialized Knowledge Graph) --

    @staticmethod
    def _spec_matches_course_skeleton(
        spec_course: Course, current_course: Course
    ) -> bool:
        """Verify that `spec_course` is a genuine ancestor skeleton of `current_course`."""
        if spec_course.course_id != current_course.course_id:
            return False
        current_modules = {m.id: m for m in current_course.modules}
        for spec_mod in spec_course.modules:
            cur_mod = current_modules.get(spec_mod.id)
            if cur_mod is None:
                return False
            cur_child_ids = {child.id for child in cur_mod.children}
            for spec_child in spec_mod.children:
                if spec_child.id not in cur_child_ids:
                    return False
        return True

    def _try_rebuild_course_from_spec(
        self,
        course: Course,
        spec_dirs: Sequence[Path],
    ) -> Course | None:
        """Rebuild a pristine initial course from an archived curriculum spec if available."""
        seen_dirs: set[Path] = set()
        candidates: list[Path] = []
        for raw_dir in (self.data_dir / "curriculum", *spec_dirs):
            resolved = raw_dir.expanduser().resolve()
            if resolved not in seen_dirs:
                seen_dirs.add(resolved)
                candidates.append(resolved)

        for directory in candidates:
            spec_file = directory / f"{course.course_id}.json"
            if not spec_file.is_file():
                continue
            try:
                spec_data = json.loads(spec_file.read_text(encoding="utf-8"))
                rebuilt = validate_and_build_course_spec(
                    spec_data,
                    rating_override=course.initial_rating,
                    origin_override=course.origin,
                    ceiling_mode_override=course.ceiling_mode,
                )
                recompute_course_mastery(rebuilt)
            except Exception:
                continue
            if self._spec_matches_course_skeleton(rebuilt, course):
                return rebuilt
        return None

    @staticmethod
    def _reset_course_from_tree(
        course: Course,
        created_paths: set[tuple[str, ...]],
    ) -> Course:
        """Strip interaction-added nodes and reset remaining L4 concepts to initial state."""
        reset_modules: list[ModuleNode] = []
        for module in course.modules:
            mod_key = normalize_key(module.name)
            reset_children: list[KnowledgeNode] = []
            for child in module.children:
                child_key = (mod_key, normalize_key(child.name))
                if child_key in created_paths:
                    continue
                reset_children.append(
                    make_leaf(
                        node_id=child.id,
                        name=child.name,
                        prior=course.initial_rating,
                        ceiling_mode=course.ceiling_mode,
                    )
                )
            reset_modules.append(
                ModuleNode.from_prior(
                    id=module.id,
                    name=module.name,
                    prior=course.initial_rating,
                    children=reset_children,
                )
            )
        rebuilt = Course(
            course_id=course.course_id,
            discipline=course.discipline,
            name=course.name,
            origin=course.origin,
            ceiling_mode=course.ceiling_mode,
            initial_rating=course.initial_rating,
            computed_mastery=course.initial_rating,
            modules=reset_modules,
            sources=list(course.sources),
        )
        recompute_course_mastery(rebuilt)
        return rebuilt

    @staticmethod
    def _leaf_has_interaction(
        leaf: LeafNode, initial_rating: int, ceiling_mode: CeilingMode
    ) -> bool:
        init_ceiling, init_stage = initial_ceiling_and_stage(
            initial_rating, ceiling_mode
        )
        return (
            leaf.evidence_count > 0
            or bool(leaf.notes)
            or leaf.last_seen_at is not None
            or leaf.last_applied_date is not None
            or leaf.mastery != initial_rating
            or leaf.ceiling != init_ceiling
            or leaf.stage != init_stage
        )

    def reset_interactions(
        self,
        *,
        spec_dirs: Sequence[Path] = (),
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Clear user/agent interaction traces while preserving initialized graphs.

        Preserves `config.json`, `curriculum/` archives, and initialized course
        skeletons (with their original `initial_rating`, `origin`, and `ceiling_mode`).
        Restores `other_knowledge` to its initialized empty tree, restores modified
        nodes back to their post-init state, and trims non-`init` changelog entries.
        """
        lock_ctx = nullcontext() if dry_run else self._write_lock()
        with lock_ctx:
            kept_changelog: list[ChangelogEntry] = []
            removed_changelog_count = 0
            created_paths_by_course: dict[str, set[tuple[str, ...]]] = {}

            if self.changelog_path.is_file():
                with self.changelog_path.open("r", encoding="utf-8") as handle:
                    for raw_line in handle:
                        stripped = raw_line.strip()
                        if not stripped:
                            continue
                        try:
                            entry = ChangelogEntry.from_json_line(stripped)
                        except Exception:
                            removed_changelog_count += 1
                            continue
                        if (
                            entry.source == ChangeSource.INIT
                        ):
                            kept_changelog.append(entry)
                        else:
                            removed_changelog_count += 1
                            if (
                                entry.source != ChangeSource.INIT
                                and entry.created_node
                            ):
                                try:
                                    segs = parse_path(entry.resolved_path)
                                except InvalidPathError:
                                    continue
                                if len(segs) >= 3:
                                    rel_key = tuple(
                                        normalize_key(seg) for seg in segs[1:]
                                    )
                                    created_paths_by_course.setdefault(
                                        entry.course_id, set()
                                    ).add(rel_key)

            reset_other_knowledge: dict[str, Any] | None = None
            courses_reset: list[dict[str, Any]] = []
            courses_unchanged: list[str] = []

            if self.courses_dir.is_dir():
                for path in sorted(self.courses_dir.glob("*.json")):
                    try:
                        raw = json.loads(path.read_text(encoding="utf-8"))
                        course = Course.from_dict(raw)
                    except Exception:
                        continue

                    if course.course_id == OTHER_KNOWLEDGE_TEMPLATE.course_id:
                        other_leaves = sum(
                            len(collect_leaves(m.children)) for m in course.modules
                        )
                        empty_course = self._new_other_knowledge_course()
                        recompute_course_mastery(empty_course)
                        reset_other_knowledge = {
                            "course_id": course.course_id,
                            "name": course.name,
                            "path": str(path),
                            "leaf_count": other_leaves,
                            "changed": course.to_dict() != empty_course.to_dict(),
                        }
                        if reset_other_knowledge["changed"]:
                            if not dry_run:
                                self.save_course(empty_course)
                            courses_reset.append({
                                "course_id": course.course_id,
                                "name": course.name,
                                "path": str(path),
                                "restore_source": "empty_other_knowledge",
                                "mastery_before": course.computed_mastery,
                                "mastery_after": 0,
                                "leaves_before": other_leaves,
                                "leaves_after": 0,
                                "measured_leaves_reset": other_leaves,
                                "promoted_groups_restored": 0,
                            })
                        else:
                            courses_unchanged.append(course.name)
                        continue

                    rebuilt = self._try_rebuild_course_from_spec(course, spec_dirs)
                    restore_source = "curriculum_spec"
                    if rebuilt is None:
                        rebuilt = self._reset_course_from_tree(
                            course,
                            created_paths_by_course.get(course.course_id, set()),
                        )
                        restore_source = "tree_reset"

                    if course.to_dict() == rebuilt.to_dict():
                        courses_unchanged.append(course.name)
                        continue

                    before_leaves = [
                        leaf
                        for mod in course.modules
                        for leaf in collect_leaves(mod.children)
                    ]
                    after_leaves = [
                        leaf
                        for mod in rebuilt.modules
                        for leaf in collect_leaves(mod.children)
                    ]
                    measured_count = sum(
                        1
                        for leaf in before_leaves
                        if self._leaf_has_interaction(
                            leaf, course.initial_rating, course.ceiling_mode
                        )
                    )
                    promoted_groups = sum(
                        1
                        for mod in course.modules
                        for child in mod.children
                        if isinstance(child, GroupNode)
                    )
                    courses_reset.append(
                        {
                            "course_id": course.course_id,
                            "name": course.name,
                            "path": str(path),
                            "restore_source": restore_source,
                            "mastery_before": course.computed_mastery,
                            "mastery_after": rebuilt.computed_mastery,
                            "leaves_before": len(before_leaves),
                            "leaves_after": len(after_leaves),
                            "measured_leaves_reset": measured_count,
                            "promoted_groups_restored": promoted_groups,
                        }
                    )
                    if not dry_run:
                        self.save_course(rebuilt)

            if removed_changelog_count > 0 and not dry_run:
                if kept_changelog:
                    content = (
                        "\n".join(entry.to_json_line() for entry in kept_changelog)
                        + "\n"
                    )
                    atomic_write_text(self.changelog_path, content)
                elif self.changelog_path.exists():
                    self.changelog_path.unlink()

            changed = bool(
                courses_reset
                or (
                    reset_other_knowledge is not None
                    and reset_other_knowledge["changed"]
                )
                or removed_changelog_count > 0
            )
            return {
                "data_dir": str(self.data_dir),
                "dry_run": dry_run,
                "changed": changed,
                "courses_reset": courses_reset,
                "courses_unchanged": courses_unchanged,
                "reset_other_knowledge": reset_other_knowledge,
                "changelog_removed": removed_changelog_count,
                "changelog_kept": len(kept_changelog),
            }
