"""Atomic JSON storage, canonical path addressing, non-leaf protection, and changelog."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterator, Literal, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from knowtree import REPO_ROOT
from knowtree.core.models import (
    CeilingMode,
    ChangeSource,
    ChangelogEntry,
    Course,
    CourseOrigin,
    ERR_KNOWTREE,
    ERR_CONFIG_NOT_FOUND,
    ERR_ALREADY_INITIALIZED,
    ERR_COURSE_NOT_FOUND,
    ERR_COURSE_ALREADY_EXISTS,
    ERR_INVALID_PATH,
    ERR_PATH_NOT_FOUND,
    ERR_MODULE_NOT_FOUND,
    ERR_NON_LEAF_TARGET,
    FALLBACK_LEAF_NAME,
    FALLBACK_LEAF_ID,
    GroupNode,
    KnowTreeConfig,
    KnowledgeNode,
    LeafNode,
    ModuleNode,
    NonLeafPolicy,
    SCHEMA_VERSION,
    Signal,
    SourceRef,
    TransitionResult,
    UpdateStatus,
    UserProfile,
)
from knowtree.core.attachments import SourceArchive, SourceStageSession
from knowtree.core.scoring import (
    apply_manual_set,
    apply_signal,
    initial_ceiling,
    make_leaf,
    recompute_course_mastery,
)
from knowtree.core.templates import (
    OTHER_KNOWLEDGE_COURSE_NAMES,
    OTHER_KNOWLEDGE_DISCIPLINE,
    build_course_from_template,
    build_custom_course,
    find_other_knowledge_template,
    is_other_knowledge_course,
    validate_and_build_course_spec,
)
from knowtree.core.utils import (
    make_unique_id, normalize_key, resolve_date, resolve_date_and_timestamp,
    slugify_id,
)

ENV_KNOWTREE_HOME: str = "KNOWTREE_HOME"
DEFAULT_DATA_DIR: Path = REPO_ROOT / "data"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class KnowTreeError(Exception):
    """Base error with machine-readable error code."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ERR_KNOWTREE,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ConfigNotFoundError(KnowTreeError):
    def __init__(self, data_dir: Path) -> None:
        super().__init__(
            f"KnowTree is not initialized in {data_dir} (missing config.json). "
            "Complete initialization before using the knowledge tree.",
            code=ERR_CONFIG_NOT_FOUND,
            details={"data_dir": str(data_dir)},
        )


class AlreadyInitializedError(KnowTreeError):
    def __init__(self, data_dir: Path) -> None:
        super().__init__(
            f"KnowTree is already initialized in {data_dir}.",
            code=ERR_ALREADY_INITIALIZED,
            details={"data_dir": str(data_dir)},
        )


class CourseNotFoundError(KnowTreeError):
    def __init__(self, identifier: str) -> None:
        details: dict[str, Any] = {"course": identifier}
        if normalize_key(identifier) == normalize_key(OTHER_KNOWLEDGE_DISCIPLINE):
            categories = "、".join(OTHER_KNOWLEDGE_COURSE_NAMES)
            message = (
                f"Course not found: {identifier!r}. "
                f"'{OTHER_KNOWLEDGE_DISCIPLINE}' is an L1 discipline; use one of its fixed L2 category courses directly: {categories}"
            )
            details["available_other_knowledge_courses"] = list(OTHER_KNOWLEDGE_COURSE_NAMES)
        else:
            message = f"Course not found: {identifier!r}"
        super().__init__(
            message,
            code=ERR_COURSE_NOT_FOUND,
            details=details,
        )


class CourseAlreadyExistsError(KnowTreeError):
    def __init__(self, course_id: str) -> None:
        super().__init__(
            f"Course already exists: {course_id!r}",
            code=ERR_COURSE_ALREADY_EXISTS,
            details={"course_id": course_id},
        )


class InvalidPathError(KnowTreeError):
    def __init__(self, path: str, reason: str) -> None:
        super().__init__(
            f"Invalid path {path!r}: {reason}",
            code=ERR_INVALID_PATH,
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
            code=ERR_PATH_NOT_FOUND,
            details=details,
        )


class CourseModuleNotFoundError(KnowTreeError):
    """Raised when a write targets a non-existent L3 module."""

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
            "Choose an available module or explicitly allow creation of a new module.",
            code=ERR_MODULE_NOT_FOUND,
            details={
                "course": course_name,
                "requested_module": requested_module,
                "available_modules": mod_list,
            },
        )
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
            hint = "Specify a finer-grained concept path or enable the basic-concept fallback."
            kind_desc = "is a non-leaf node"
        else:
            hint = "Specify a concrete L4+ concept path."
            kind_desc = "is an L3 module"
        super().__init__(
            f"{ERR_NON_LEAF_TARGET}: target {target_path!r} {kind_desc} "
            f"(existing children: [{children_display}]). {hint}",
            code=ERR_NON_LEAF_TARGET,
            details={"target_path": target_path, "children": child_list},
        )


# ---------------------------------------------------------------------------
# Atomic File I/O & Path Utilities
# ---------------------------------------------------------------------------


def resolve_data_dir(data_dir: Path | str | None = None) -> Path:
    """Resolve data directory: explicit arg > KNOWTREE_HOME > repo data/."""
    if data_dir is not None:
        return Path(data_dir).expanduser()
    env_home = os.environ.get(ENV_KNOWTREE_HOME, "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return DEFAULT_DATA_DIR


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


def _append_jsonl_line(path: Path, line: str) -> None:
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


def _generate_node_id(
    name: str, existing_ids: set[str], *, fallback_leaf: bool = False
) -> str:
    base = (
        FALLBACK_LEAF_ID
        if fallback_leaf and normalize_key(name) == normalize_key(FALLBACK_LEAF_NAME)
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


def resolve_path_in_courses(courses: Sequence[Course], path: str) -> ResolvedTarget:
    segments = parse_path(path)
    other_tpl = find_other_knowledge_template(segments[0])
    course = next(
        (item for item in courses
         if _matches_node(item.course_id, item.name, segments[0])
         or (other_tpl is not None and item.course_id == other_tpl.course_id)),
        None,
    )
    if course is None:
        raise CourseNotFoundError(segments[0])
    if len(segments) == 1:
        return ResolvedTarget(course, None, course, course.name, "course")
    module = next((m for m in course.modules if _matches_node(m.id, m.name, segments[1])), None)
    if module is None:
        raise PathNotFoundError(path, extra_details={
            "course": course.name, "missing_module": segments[1],
            "available_modules": [m.name for m in course.modules],
        })
    parts = [course.name, module.name]
    if len(segments) == 2:
        return ResolvedTarget(course, module, module, "/".join(parts), "module")
    children: list[KnowledgeNode] = module.children
    node: KnowledgeNode | None = None
    for idx, segment in enumerate(segments[2:], start=2):
        node = next((child for child in children if _matches_node(child.id, child.name, segment)), None)
        if node is None:
            raise PathNotFoundError(path)
        parts.append(node.name)
        if idx < len(segments) - 1:
            if isinstance(node, LeafNode):
                raise PathNotFoundError(path)
            children = node.children
    assert node is not None
    return ResolvedTarget(course, module, node, "/".join(parts),
                          "leaf" if isinstance(node, LeafNode) else "group")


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
        result = self.changelog_entry.to_dict()
        result["next_eligible_date"] = self.transition.next_eligible_date
        return result


# ---------------------------------------------------------------------------
# KnowTreeStore
# ---------------------------------------------------------------------------


class KnowTreeStore:
    """File-backed JSON + JSONL store for a user's personal knowledge tree."""

    def __init__(self, data_dir: Path | str | None = None, *, source_dir: Path | str | None = None) -> None:
        self.data_dir: Path = resolve_data_dir(data_dir)
        self._explicit_source_dir = Path(source_dir).expanduser() if source_dir is not None else None
        self._lock_depth: int = 0

    @property
    def source_dir(self) -> Path:
        if self._explicit_source_dir is not None:
            return self._explicit_source_dir.resolve()
        env_dir = os.environ.get("KNOWTREE_SOURCE_DIR", "").strip()
        if env_dir:
            return Path(env_dir).expanduser().resolve()
        if self.config_path.is_file():
            config = KnowTreeConfig.from_dict(json.loads(self.config_path.read_text(encoding="utf-8")))
            if config.source_dir:
                return Path(config.source_dir).expanduser().resolve()
        return (self.data_dir / "chat_file_source").resolve()

    @property
    def source_archive(self) -> SourceArchive:
        return SourceArchive(self.source_dir)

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
    def trees_dir(self) -> Path:
        return self.data_dir / "trees"

    @property
    def briefings_dir(self) -> Path:
        return self.data_dir / "briefings"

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
        with self._write_lock():
            atomic_write_json(self.config_path, config.to_dict())
        return self.config_path

    # -- Cold-start initialization -----------------------------------------

    def initialize_cold_start(
        self,
        user: UserProfile,
        courses: Sequence[Course],
        *,
        force: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
        source_dir: Path | str | None = None,
    ) -> KnowTreeConfig:
        """Persist initial config.json and courses atomically."""
        with self._write_lock():
            if self.is_initialized() and not force:
                raise AlreadyInitializedError(self.data_dir)

            _, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
            config = KnowTreeConfig(
                schema_version=SCHEMA_VERSION,
                user=user,
                created_at=ts_str,
                updated_at=ts_str,
                source_dir=(str(Path(source_dir).expanduser().resolve()) if source_dir is not None else str(self.source_dir)),
            )

            self.trees_dir.mkdir(parents=True, exist_ok=True)
            if force:
                for existing in self.trees_dir.glob("*.json"):
                    existing.unlink()
                if self.changelog_path.exists():
                    self.changelog_path.unlink()

            self.save_config(config)
            for course in courses:
                recompute_course_mastery(course)
                self.save_course(course)
                self.append_changelog(self._course_init_entry(
                    course, today_str=today_str, ts_str=ts_str, note="冷启动初始化"
                ))
            return config

    # -- Course CRUD --------------------------------------------------------

    def course_path(self, course_id: str) -> Path:
        return self.trees_dir / f"{course_id}.json"

    def save_course(self, course: Course) -> Path:
        target = self.course_path(course.course_id)
        with self._write_lock():
            atomic_write_json(target, course.to_dict())
        return target

    def load_course(self, course_id: str) -> Course:
        target = self.course_path(course_id)
        if not target.exists():
            raise CourseNotFoundError(course_id)
        data = json.loads(target.read_text(encoding="utf-8"))
        return Course.from_dict(data)

    def list_courses(self) -> list[Course]:
        if not self.trees_dir.exists():
            return []
        courses: list[Course] = []
        for path in sorted(self.trees_dir.glob("*.json")):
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
        courses = self.list_courses()
        for course in courses:
            if needle == normalize_key(course.course_id) or needle == normalize_key(
                course.name
            ):
                return course
        other_tpl = find_other_knowledge_template(identifier)
        if other_tpl is not None:
            alias_match = next(
                (course for course in courses if course.course_id == other_tpl.course_id),
                None,
            )
            if alias_match is not None:
                return alias_match
        raise CourseNotFoundError(identifier)

    @staticmethod
    def _course_init_entry(course: Course, *, today_str: str, ts_str: str,
                           note: str) -> ChangelogEntry:
        ceiling = initial_ceiling(course.initial_rating, course.ceiling_mode)
        return ChangelogEntry(
            timestamp=ts_str, date=today_str, course_id=course.course_id,
            discipline=course.discipline, requested_path=course.name,
            resolved_path=course.name, redirected_from=None, signal=None,
            source=ChangeSource.INIT, created_node=True, before=0,
            after=course.initial_rating, delta=course.initial_rating,
            ceiling_after=ceiling,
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
                created_at=ts_str, updated_at=ts_str,
                source_dir=str(self.source_dir),
            )
        self.save_config(config)

    def _course_for_write(self, identifier: str) -> tuple[Course, bool]:
        """Load a course or stage one of the fixed `其他知识` L2 categories in memory."""
        try:
            return self.find_course(identifier), False
        except CourseNotFoundError:
            other_tpl = find_other_knowledge_template(identifier)
            if other_tpl is not None:
                return build_course_from_template(other_tpl, 0), True
            raise

    def add_course(
        self,
        *,
        discipline: str,
        name: str,
        initial_rating: int | str,
        modules: Sequence[str | dict[str, Any]],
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
        return self.persist_course(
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
        return self.persist_course(
            course,
            force=force,
            today=today,
            now_iso=now_iso,
            note="导入课程大纲",
        )

    def persist_course(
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
            self._prepare_config_for_course_write(ts_str)
            self.append_changelog(self._course_init_entry(
                course, today_str=today_str, ts_str=ts_str, note=note
            ))
            return course

    # -- Read-only Path Resolution & Search --------------------------------

    def resolve_path(self, path: str) -> ResolvedTarget:
        return resolve_path_in_courses(self.list_courses(), path)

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
        bool,
        list[str],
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
            allow_new_module or is_other_knowledge_course(course)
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
            created_module = True
        else:
            created_module = False

        created_paths = (
            [f"{course.name}/{module.name}"] if created_module else []
        )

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
                created_paths.append("/".join([*path_names, new_group.name]))
                parent = new_group
                path_names.append(new_group.name)
            elif isinstance(found_child, GroupNode):
                parent = found_child
                path_names.append(found_child.name)
            else:
                # Existing LeafNode becomes a GroupNode.
                # The `<node>/基础概念` child exists specifically to preserve a user's
                # recorded historical mastery (evidence, misconceptions, learning, or timestamps).
                # Untouched preset L4 skeletons (`evidence_count == 0`, no history,
                # never seen/applied) promote cleanly without a redundant ghost child.
                has_recorded_history = found_child.has_history
                promoted_children: list[KnowledgeNode] = []
                if has_recorded_history:
                    promoted_children.append(
                        LeafNode(
                            id=FALLBACK_LEAF_ID,
                            name=FALLBACK_LEAF_NAME,
                            mastery=found_child.mastery,
                            ceiling=found_child.ceiling,
                                            last_applied_date=found_child.last_applied_date,
                            last_seen_at=found_child.last_seen_at,
                            evidence_count=found_child.evidence_count,
                            misconceptions=list(found_child.misconceptions),
                            insights=list(found_child.insights),
                            learned_points=list(found_child.learned_points),
                            contexts=list(found_child.contexts),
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
            return (module, parent, None, leaf_seg, resolved_path, None,
                    created_module, created_paths)

        if isinstance(matched_target, LeafNode):
            resolved_path = "/".join([*path_names, matched_target.name])
            return (module, parent, matched_target, matched_target.name, resolved_path, None,
                    created_module, created_paths)

        # Existing non-leaf GroupNode
        group_path = "/".join([*path_names, matched_target.name])
        if policy == NonLeafPolicy.REJECT:
            raise NonLeafTargetError(
                group_path, [child.name for child in matched_target.children]
            )
        fallback_slot = self._resolve_fallback_leaf_under(
            module=module,
            container=matched_target,
            path_names=[*path_names, matched_target.name],
            redirected_from=group_path,
        )
        return (*fallback_slot, created_module, created_paths)

    def _resolve_fallback_leaf_under(
        self,
        *,
        module: ModuleNode,
        container: GroupNode,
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
        """Resolve a fallback leaf directly under an L4+ group anchor."""
        fallback = next(
            (child for child in container.children
             if _matches_node(child.id, child.name, FALLBACK_LEAF_NAME)),
            None,
        )
        if fallback is None:
            return (module, container, None, FALLBACK_LEAF_NAME,
                    "/".join([*path_names, FALLBACK_LEAF_NAME]), redirected_from)
        if not isinstance(fallback, LeafNode):
            raise InvalidPathError(
                "/".join([*path_names, FALLBACK_LEAF_NAME]),
                "基础概念必须是终端叶子，不能包含子节点",
            )
        return (module, container, fallback, fallback.name,
                "/".join([*path_names, fallback.name]), redirected_from)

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
            module_created,
            created_paths,
        ) = self._resolve_writable_leaf_slot(
            course,
            segments,
            non_leaf_policy,
            allow_new_module=allow_new_module,
        )

        created_node = existing_leaf is None
        if existing_leaf is None:
            leaf_id = _generate_node_id(
                leaf_name,
                {c.id for c in parent.children},
                fallback_leaf=normalize_key(leaf_name) == normalize_key(FALLBACK_LEAF_NAME),
            )
            leaf = make_leaf(leaf_id, leaf_name, module.prior, course.ceiling_mode)
            transition = apply_fn(leaf, True)
            parent.children.append(leaf)
            created_paths.append(resolved_path)
        else:
            transition = apply_fn(existing_leaf, False)

        course_mastery_after = recompute_course_mastery(course)

        entry = ChangelogEntry(
            timestamp=ts_str,
            date=today_str,
            course_id=course.course_id,
            discipline=course.discipline,
            requested_path=requested_path,
            resolved_path=resolved_path,
            redirected_from=redirected_from,
            signal=transition.signal,
            source=transition.source,
            created_node=created_node,
            before=transition.before,
            after=transition.after,
            delta=transition.delta,
            ceiling_after=transition.ceiling_after,
            status=transition.status,
            skip_reason=transition.skip_reason,
            note=transition.note,
            course_mastery_after=course_mastery_after,
            created_module=module_created,
            created_paths=created_paths,
            insight=transition.insight,
            learned=transition.learned,
            context=transition.context,
            sources=list(transition.sources),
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
        insight: str | None = None,
        learned: str | None = None,
        context: str | None = None,
        sources: Sequence[dict[str, Any]] | None = None,
        non_leaf_policy: NonLeafPolicy | str = NonLeafPolicy.FALLBACK,
        allow_new_module: bool = False,
        today: date | str | None = None,
        now_iso: str | None = None,
    ) -> UpdateOutcome:
        """Apply a deterministic signal to a path, recompute aggregates, save & log."""
        resolved_signal = Signal(signal)
        resolved_policy = NonLeafPolicy(non_leaf_policy)
        segments = parse_path(path)
        return self._commit_single_mutation(
            segments, policy=resolved_policy, allow_new_module=allow_new_module,
            today=today, now_iso=now_iso,
            apply_factory=lambda course, today_date, ts_str, resolved_sources: (
                lambda leaf, is_new: apply_signal(
                    leaf, resolved_signal, course.ceiling_mode,
                    created_node=is_new, today=today_date, now_iso=ts_str, note=note,
                    insight=insight, learned=learned, context=context,
                    sources=resolved_sources,
                )
            ),
            sources=sources,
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

        return self._commit_single_mutation(
            segments, policy=resolved_policy, allow_new_module=allow_new_module,
            today=today, now_iso=now_iso,
            apply_factory=lambda course, today_date, ts_str, resolved_sources: (
                lambda leaf, is_new: apply_manual_set(
                    leaf, value=value, ceiling_mode=course.ceiling_mode,
                    created_node=is_new, today=today_date, now_iso=ts_str, note=note,
                )
            ),
        )

    def _commit_single_mutation(
        self,
        segments: list[str],
        *,
        policy: NonLeafPolicy,
        allow_new_module: bool,
        today: date | str | None,
        now_iso: str | None,
        apply_factory: Callable[[Course, date, str, Sequence[SourceRef]], Callable[[LeafNode, bool], TransitionResult]],
        sources: Sequence[dict[str, Any]] | None = None,
    ) -> UpdateOutcome:
        with self._write_lock():
            course, is_new_other = self._course_for_write(segments[0])
            today_date, today_str, ts_str = resolve_date_and_timestamp(today, now_iso)
            refs: list[SourceRef] = []
            source_session: SourceStageSession | None = None
            if sources is not None:
                if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)):
                    raise TypeError("sources must be a sequence of source objects")
                refs, source_session = self.source_archive.stage(
                    list(sources), timestamp=ts_str, resolved_path=""
                )
            new_other_init = (
                self._course_init_entry(
                    course, today_str=today_str, ts_str=ts_str,
                    note=f"初始化其他知识大类：{course.name}",
                )
                if is_new_other else None
            )
            outcome = self._mutate_course_in_memory(
                course, segments=segments, non_leaf_policy=policy,
                allow_new_module=allow_new_module, today_str=today_str, ts_str=ts_str,
                apply_fn=apply_factory(course, today_date, ts_str, refs),
            )
            if source_session is not None and (
                source_session.staged_files or source_session.monthly_urls or source_session.index_dirty
            ):
                SourceArchive.bind_event_path(source_session, 0, outcome.resolved_path)
                self.source_archive.commit(source_session)
            if new_other_init is not None:
                self._prepare_config_for_course_write(ts_str)
            self.save_course(course)
            if new_other_init is not None:
                self.append_changelog(new_other_init)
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
            loaded_courses: dict[str, Course] = {}
            course_alias_map: dict[str, str] = {}
            new_other_inits: dict[str, ChangelogEntry] = {}
            source_session: SourceStageSession | None = None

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
                staged_new_other = False
                if alias_key in course_alias_map:
                    course = loaded_courses[course_alias_map[alias_key]]
                else:
                    course, staged_new_other = self._course_for_write(segments[0])
                    course = loaded_courses.setdefault(course.course_id, course)
                    course_alias_map[alias_key] = course.course_id
                    course_alias_map[normalize_key(course.name)] = course.course_id
                    course_alias_map[normalize_key(course.course_id)] = course.course_id
                    other_tpl = find_other_knowledge_template(course.course_id)
                    if other_tpl is not None:
                        for alias in other_tpl.aliases:
                            course_alias_map[normalize_key(alias)] = course.course_id

                today_date, today_str, ts_str = resolve_date_and_timestamp(
                    event.get("date", today), now_iso
                )
                if staged_new_other and course.course_id not in new_other_inits:
                    new_other_inits[course.course_id] = self._course_init_entry(
                        course, today_str=today_str, ts_str=ts_str,
                        note=f"初始化其他知识大类：{course.name}",
                    )
                note = event.get("note")
                insight = event.get("insight")
                learned = event.get("learned")
                context = event.get("context")
                refs: list[SourceRef] = []
                raw_sources = event.get("sources")
                if raw_sources is not None:
                    refs, source_session = self.source_archive.stage(
                        raw_sources, timestamp=ts_str, resolved_path="", session=source_session
                    )
                source_event_index = len(source_session.refs_by_event) - 1 if raw_sources else None
                outcome = self._mutate_course_in_memory(
                    course,
                    segments=segments,
                    non_leaf_policy=resolved_policy,
                    allow_new_module=allow_new,
                    today_str=today_str,
                    ts_str=ts_str,
                    apply_fn=lambda leaf, is_new, _sig=resolved_signal, _course=course, _td=today_date, _ts=ts_str, _note=note, _insight=insight, _learned=learned, _context=context, _sources=refs: apply_signal(
                        leaf,
                        _sig,
                        _course.ceiling_mode,
                        created_node=is_new,
                        today=_td,
                        now_iso=_ts,
                        note=_note,
                        insight=_insight,
                        learned=_learned,
                        context=_context,
                        sources=_sources,
                        ),
                )
                if source_session is not None and source_event_index is not None:
                    SourceArchive.bind_event_path(source_session, source_event_index, outcome.resolved_path)
                outcomes.append(outcome)

            if source_session is not None and (
                source_session.staged_files or source_session.monthly_urls or source_session.index_dirty
            ):
                self.source_archive.commit(source_session)
            if new_other_inits:
                last_init_ts = list(new_other_inits.values())[-1].timestamp
                self._prepare_config_for_course_write(last_init_ts)
            for course in loaded_courses.values():
                self.save_course(course)
            for init_entry in new_other_inits.values():
                self.append_changelog(init_entry)
            for outcome in outcomes:
                self.append_changelog(outcome.changelog_entry)

        return outcomes

    # -- Changelog Operations ----------------------------------------------

    def append_changelog(self, entry: ChangelogEntry) -> None:
        with self._write_lock():
            _append_jsonl_line(self.changelog_path, entry.to_json_line())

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

        exact_str = resolve_date(on_date).isoformat() if on_date is not None else None
        start_str = resolve_date(start_date).isoformat() if start_date is not None else None
        end_str = resolve_date(end_date).isoformat() if end_date is not None else None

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
