"""Load packaged curriculum JSON and validate course Specs into KnowTree models."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from knowtree.core.models import (
    CeilingMode,
    Course,
    CourseOrigin,
    LeafNode,
    ModuleNode,
)
from knowtree.core.scoring import make_leaf, resolve_initial_rating
from knowtree.core.utils import make_unique_id, normalize_key, slugify_id

MAX_SPEC_MODULES: int = 30
MAX_CONCEPTS_PER_MODULE: int = 12
MAX_TOTAL_CONCEPTS: int = 200
MAX_CONCEPT_NAME_LEN: int = 48

_CHRONOLOGICAL_MODULE_RE = re.compile(
    r"(?:^|\b)(?:week\s*\d+|lecture\s*\d+|lec\s*\d+|assignment\s*\d+|homework\s*\d+|hw\s*\d+|"
    r"midterm|final\s*exam|guest\s*lecture|course\s*logistics|syllabus)(?:\b|$)|"
    r"第\s*[0-9一二三四五六七八九十]+\s*[周讲课次]|期中|期末|作业\s*\d+",
    flags=re.IGNORECASE,
)



@dataclass(frozen=True)
class ModuleTemplate:
    """Preset L3 core module with canonical L4 leaf concepts."""

    id: str
    name: str
    concepts: tuple[str, ...]


@dataclass(frozen=True)
class CourseTemplate:
    """Preset L2 course skeleton containing L3 modules and L4 leaf concepts."""

    course_id: str
    discipline: str
    name: str
    modules: tuple[ModuleTemplate, ...]
    default_origin: CourseOrigin = CourseOrigin.COLD_START
    default_ceiling_mode: CeilingMode = CeilingMode.FULL
    aliases: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    order: int = 0


OTHER_KNOWLEDGE_DISCIPLINE: str = "其他知识"

_OTHER_KNOWLEDGE_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("other_math", "数学", ("Mathematics", "Math")),
    ("other_english", "英语", ("English",)),
    ("other_chinese", "语文", ("Chinese",)),
    ("other_chemistry", "化学", ("Chemistry",)),
    ("other_physics", "物理", ("Physics",)),
    ("other_geography", "地理", ("Geography",)),
    ("other_biology", "生物", ("Biology",)),
    ("other_history", "历史", ("History",)),
    ("other_politics", "政治", ("Politics",)),
    ("other_cs", "计算机", ("Computer Science", "CS")),
    ("other_electronics", "电子", ("Electronics",)),
    ("other_economics", "经济", ("Economics", "Econ")),
    ("other_philosophy", "哲学", ("Philosophy", "Phil")),
)

OTHER_KNOWLEDGE_TEMPLATES: tuple[CourseTemplate, ...] = tuple(
    CourseTemplate(
        course_id=course_id,
        discipline=OTHER_KNOWLEDGE_DISCIPLINE,
        name=name,
        default_origin=CourseOrigin.ADDED,
        default_ceiling_mode=CeilingMode.EBBINGHAUS,
        aliases=aliases,
        modules=(),
        order=idx,
    )
    for idx, (course_id, name, aliases) in enumerate(_OTHER_KNOWLEDGE_SPECS, start=1)
)
OTHER_KNOWLEDGE_COURSE_IDS: frozenset[str] = frozenset(
    tpl.course_id for tpl in OTHER_KNOWLEDGE_TEMPLATES
)
OTHER_KNOWLEDGE_COURSE_NAMES: tuple[str, ...] = tuple(
    tpl.name for tpl in OTHER_KNOWLEDGE_TEMPLATES
)


def is_other_knowledge_course(course: Course | CourseTemplate | str) -> bool:
    """Return True if `course` (or its course_id) is one of the fixed `其他知识` L2 categories."""
    if isinstance(course, str):
        return course in OTHER_KNOWLEDGE_COURSE_IDS
    return course.course_id in OTHER_KNOWLEDGE_COURSE_IDS


def find_other_knowledge_template(query: str) -> CourseTemplate | None:
    """Find one of the fixed `其他知识` L2 category templates by id, name, or alias."""
    needle = normalize_key(query)
    if not needle:
        return None
    for tpl in OTHER_KNOWLEDGE_TEMPLATES:
        if needle == normalize_key(tpl.course_id) or needle == normalize_key(tpl.name):
            return tpl
        if any(needle == normalize_key(alias) for alias in tpl.aliases):
            return tpl
    return None


_BUILTIN_DIR = Path(__file__).resolve().parent / "builtin_curricula"
def default_ceiling_mode(origin: CourseOrigin) -> CeilingMode:
    return CeilingMode.FULL if origin == CourseOrigin.COLD_START else CeilingMode.EBBINGHAUS


@lru_cache(maxsize=1)
def list_builtin_templates() -> tuple[CourseTemplate, ...]:
    templates = []
    for path in sorted(_BUILTIN_DIR.glob("*.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        origin = CourseOrigin(spec["origin"])
        modules = tuple(ModuleTemplate(
            id=module["id"], name=module["name"], concepts=tuple(module["concepts"])
        ) for module in spec["modules"])
        templates.append(CourseTemplate(
            course_id=spec["course_id"], discipline=spec["discipline"], name=spec["name"],
            modules=modules, default_origin=origin,
            default_ceiling_mode=default_ceiling_mode(origin),
            aliases=tuple(spec.get("aliases", ())),
            sources=tuple(spec.get("sources", ())),
            order=spec.get("order", 0),
        ))
    return tuple(sorted(
        templates,
        key=lambda template: (
            template.default_origin != CourseOrigin.COLD_START,
            template.order,
        ),
    ))


def find_template(query: str) -> CourseTemplate | None:
    """Find a built-in template by `course_id`, `name`, or alias (punctuation/case-tolerant)."""
    needle = normalize_key(query)
    if not needle:
        return None
    for tpl in (*list_builtin_templates(), *OTHER_KNOWLEDGE_TEMPLATES):
        if needle == normalize_key(tpl.course_id) or needle == normalize_key(tpl.name):
            return tpl
        if any(needle == normalize_key(alias) for alias in tpl.aliases):
            return tpl
    return None


def build_course_from_template(
    template: CourseTemplate,
    initial_rating: int | str,
    *,
    origin: CourseOrigin | str | None = None,
    ceiling_mode: CeilingMode | str | None = None,
) -> Course:
    """Instantiate a Course from a template, directly creating all preset L4 LeafNodes."""
    resolved_origin = (
        CourseOrigin(origin) if origin is not None else template.default_origin
    )
    resolved_mode = (
        CeilingMode(ceiling_mode)
        if ceiling_mode is not None
        else default_ceiling_mode(resolved_origin)
    )
    return build_custom_course(
        course_id=template.course_id,
        discipline=template.discipline,
        name=template.name,
        initial_rating=initial_rating,
        modules=[
            {"id": m.id, "name": m.name, "concepts": list(m.concepts)}
            for m in template.modules
        ],
        origin=resolved_origin,
        ceiling_mode=resolved_mode,
        sources=template.sources,
    )


def build_custom_course(
    *,
    discipline: str,
    name: str,
    initial_rating: int | str,
    modules: Sequence[str | Mapping[str, Any]],
    course_id: str | None = None,
    origin: CourseOrigin | str = CourseOrigin.ADDED,
    ceiling_mode: CeilingMode | str | None = None,
    sources: Sequence[str] = (),
) -> Course:
    """Build a custom Course from module names or `{id, name, concepts}` specs.

    Defaults to `ceiling_mode="full"` when `origin="cold_start"` and
    `ceiling_mode="ebbinghaus"` when `origin="added"`.
    """
    resolved_origin = CourseOrigin(origin)
    resolved_mode = (
        CeilingMode(ceiling_mode)
        if ceiling_mode is not None
        else (
            default_ceiling_mode(resolved_origin)
        )
    )
    rating = resolve_initial_rating(initial_rating)
    resolved_course_id = (
        course_id.strip()
        if course_id is not None and course_id.strip()
        else slugify_id(name, prefix="course")
    )

    used_mod_ids: set[str] = set()
    built_modules: list[ModuleNode] = []
    for item in modules:
        concepts: Sequence[str] = ()
        if isinstance(item, Mapping):
            mod_name = str(item["name"]).strip()
            raw_id = str(item.get("id", "")).strip()
            concepts = [str(c).strip() for c in item.get("concepts", [])]
            mod_id = make_unique_id(
                raw_id or slugify_id(mod_name, prefix="mod"),
                used_mod_ids,
            )
        else:
            if not isinstance(item, str):
                raise TypeError("Each module must be a string or mapping")
            mod_name = item.strip()
            mod_id = make_unique_id(slugify_id(mod_name, prefix="mod"), used_mod_ids)

        if not mod_name:
            raise ValueError("Module name must be non-empty")
        used_mod_ids.add(mod_id)

        used_leaf_ids: set[str] = set()
        leaves: list[LeafNode] = []
        for concept in concepts:
            if not concept:
                raise ValueError(f"Empty concept under module {mod_name!r}")
            leaf_id = make_unique_id(slugify_id(concept, prefix="leaf"), used_leaf_ids)
            used_leaf_ids.add(leaf_id)
            leaves.append(make_leaf(leaf_id, concept, rating, resolved_mode))

        built_modules.append(
            ModuleNode(
                id=mod_id,
                name=mod_name,
                prior=rating,
                computed_mastery=rating,
                children=leaves,
            )
        )

    return Course(
        course_id=resolved_course_id,
        discipline=discipline.strip(),
        name=name.strip(),
        origin=resolved_origin,
        ceiling_mode=resolved_mode,
        initial_rating=rating,
        computed_mastery=rating,
        modules=built_modules,
        sources=list(sources),
    )


def validate_and_build_course_spec(
    spec: Mapping[str, Any],
    *,
    rating_override: int | str | None = None,
    origin_override: CourseOrigin | str | None = None,
    ceiling_mode_override: CeilingMode | str | None = None,
    require_sources: bool = False,
) -> Course:
    """Strictly validate a web-researched course curriculum spec and build a Course.

    Anti-drift guardrails enforced deterministically in Python:
    - 1..30 L3 modules faithfully aligned to the course's official directory (rejects
      calendar/administrative noise like Week/Lecture/Assignment/Midterm)
    - 1..12 atomic L4 concepts per module, <= 200 concepts per course, <= 48 chars each
    - Cross-module MECE deduplication (no duplicate concept names across modules)
    - Course-level 5-tier rating only (0/10/30/60/90; rejects 100/精通)
    """
    if not isinstance(spec, Mapping):
        raise ValueError("Course spec must be a JSON object")

    name = str(spec.get("name", "")).strip()
    discipline = str(spec.get("discipline", "")).strip()
    if not name:
        raise ValueError("Course spec requires non-empty 'name'")
    if "/" in name:
        raise ValueError(f"Course name {name!r} cannot contain '/'")
    if not discipline:
        raise ValueError("Course spec requires non-empty 'discipline'")
    if "/" in discipline:
        raise ValueError(f"Discipline {discipline!r} cannot contain '/'")

    raw_course_id = spec.get("course_id")
    if raw_course_id is not None:
        cid_str = str(raw_course_id).strip()
        if "/" in cid_str or "\\" in cid_str or ".." in cid_str:
            raise ValueError(f"Invalid course_id {cid_str!r}: unsafe path characters")

    raw_rating = (
        rating_override
        if rating_override is not None
        else spec.get("initial_rating", spec.get("rating"))
    )
    if raw_rating is None:
        raise ValueError("Course spec requires 'initial_rating' (0/10/30/60/90)")
    rating = resolve_initial_rating(raw_rating)

    raw_origin = (
        origin_override
        if origin_override is not None
        else spec.get("origin", CourseOrigin.ADDED.value)
    )
    origin = CourseOrigin(raw_origin)

    raw_mode = (
        ceiling_mode_override
        if ceiling_mode_override is not None
        else spec.get(
            "ceiling_mode",
            default_ceiling_mode(origin).value,
        )
    )
    ceiling_mode = CeilingMode(raw_mode)

    raw_modules = spec.get("modules")
    if not isinstance(raw_modules, list) or not raw_modules:
        raise ValueError("Course spec requires a non-empty 'modules' list")
    if len(raw_modules) > MAX_SPEC_MODULES:
        raise ValueError(
            f"Too many L3 modules ({len(raw_modules)} > {MAX_SPEC_MODULES}); "
            "follow the course's official chapter/session directory within 30 modules"
        )

    seen_module_names: set[str] = set()
    seen_concepts: dict[str, str] = {}
    total_concepts = 0
    normalized_modules: list[dict[str, Any]] = []

    for idx, mod in enumerate(raw_modules):
        if not isinstance(mod, Mapping):
            raise ValueError(f"modules[{idx}] must be an object with 'name' and 'concepts'")
        mod_name = str(mod.get("name", "")).strip()
        if not mod_name:
            raise ValueError(f"modules[{idx}] missing non-empty 'name'")
        if "/" in mod_name:
            raise ValueError(f"Module name {mod_name!r} cannot contain '/'")
        if _CHRONOLOGICAL_MODULE_RE.search(mod_name):
            raise ValueError(
                f"Module name {mod_name!r} looks chronological/administrative "
                "(e.g. Week/Lecture/Assignment). Reorganize by conceptual theme."
            )
        mod_key = normalize_key(mod_name)
        if mod_key in seen_module_names:
            raise ValueError(f"Duplicate L3 module name: {mod_name!r}")
        seen_module_names.add(mod_key)

        raw_concepts = mod.get("concepts")
        if not isinstance(raw_concepts, list) or not raw_concepts:
            raise ValueError(f"Module {mod_name!r} must include a non-empty 'concepts' list")
        if len(raw_concepts) > MAX_CONCEPTS_PER_MODULE:
            raise ValueError(
                f"Module {mod_name!r} has {len(raw_concepts)} concepts "
                f"(max {MAX_CONCEPTS_PER_MODULE}); keep 4~8 atomic core concepts per module"
            )

        clean_concepts: list[str] = []
        for concept in raw_concepts:
            c_name = " ".join(str(concept).strip().split())
            if not c_name:
                raise ValueError(f"Empty concept in module {mod_name!r}")
            if "/" in c_name:
                raise ValueError(
                    f"Concept {c_name!r} in module {mod_name!r} cannot contain '/'"
                )
            if len(c_name) > MAX_CONCEPT_NAME_LEN:
                raise ValueError(
                    f"Concept {c_name!r} exceeds {MAX_CONCEPT_NAME_LEN} chars; "
                    "use concise atomic terminology instead of full sentences"
                )
            c_key = normalize_key(c_name)
            if c_key in seen_concepts:
                raise ValueError(
                    f"Duplicate concept {c_name!r} across modules "
                    f"({seen_concepts[c_key]!r} vs {mod_name!r}); keep concepts MECE"
                )
            seen_concepts[c_key] = mod_name
            clean_concepts.append(c_name)
            total_concepts += 1

        normalized_modules.append(
            {
                "id": str(mod.get("id", "")).strip(),
                "name": mod_name,
                "concepts": clean_concepts,
            }
        )

    if total_concepts > MAX_TOTAL_CONCEPTS:
        raise ValueError(
            f"Course has {total_concepts} concepts (max {MAX_TOTAL_CONCEPTS}); "
            "keep concise high-signal core concepts per module"
        )

    raw_sources = spec.get("sources", [])
    if not isinstance(raw_sources, list):
        raise ValueError("'sources' must be a list of URLs or references")
    sources: list[str] = []
    for raw_src in raw_sources:
        cleaned_src = str(raw_src).strip()
        if not cleaned_src:
            continue
        if "grounding-api-redirect" in cleaned_src:
            raise ValueError(
                f"Source URL {cleaned_src!r} is a search redirect link; "
                "use the canonical original URL instead"
            )
        sources.append(cleaned_src)

    if require_sources and not sources:
        raise ValueError("Course spec requires at least one non-empty source")

    return build_custom_course(
        course_id=spec.get("course_id"),
        discipline=discipline,
        name=name,
        initial_rating=rating,
        modules=normalized_modules,
        origin=origin,
        ceiling_mode=ceiling_mode,
        sources=sources,
    )
