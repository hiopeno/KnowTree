"""Maintenance operations that restore interaction data without changing course setup."""

from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
from typing import Any, Sequence

from knowtree.core.models import (
    ChangeSource, ChangelogEntry, CeilingMode, Course, FALLBACK_LEAF_NAME, GroupNode, KnowledgeNode,
    LeafNode, ModuleNode,
)
from knowtree.core.scoring import collect_leaves, initial_ceiling, make_leaf, recompute_course_mastery
from knowtree.core.storage import (
    InvalidPathError, KnowTreeStore, atomic_write_text, parse_path,
)
from knowtree.core.templates import (
    build_course_from_template,
    find_other_knowledge_template,
    is_other_knowledge_course,
    validate_and_build_course_spec,
)
from knowtree.core.utils import normalize_key


def _spec_matches_course_skeleton(spec_course: Course, current_course: Course) -> bool:
    if spec_course.course_id != current_course.course_id:
        return False
    current_modules = {module.id: module for module in current_course.modules}
    for spec_module in spec_course.modules:
        current = current_modules.get(spec_module.id)
        if current is None:
            return False
        current_ids = {child.id for child in current.children}
        if any(child.id not in current_ids for child in spec_module.children):
            return False
    return True


def _try_rebuild_course_from_spec(
    store: KnowTreeStore, course: Course, spec_dirs: Sequence[Path | str]
) -> Course | None:
    candidates: list[Path] = []
    for raw in (store.data_dir / "specs", *(Path(path).expanduser() for path in spec_dirs)):
        path = raw.resolve()
        if path not in candidates:
            candidates.append(path)
    for directory in candidates:
        spec_path = directory / f"{course.course_id}.json"
        if not spec_path.is_file():
            continue
        try:
            raw = json.loads(spec_path.read_text(encoding="utf-8"))
            rebuilt = validate_and_build_course_spec(
                raw, rating_override=course.initial_rating,
                origin_override=course.origin,
                ceiling_mode_override=course.ceiling_mode,
            )
            recompute_course_mastery(rebuilt)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue
        if _spec_matches_course_skeleton(rebuilt, course):
            return rebuilt
    return None


def _reset_course_from_tree(
    course: Course,
    created_paths: set[tuple[str, ...]],
    created_modules: set[str] | None = None,
) -> Course:
    """Remove journaled additions and restore initialized nodes from the saved tree."""
    normalized = {tuple(normalize_key(part) for part in path) for path in created_paths}
    created_module_keys = {normalize_key(name) for name in created_modules or ()}
    rebuilt_modules: list[ModuleNode] = []

    for module in course.modules:
        module_key = normalize_key(module.name)

        def restore(nodes: Sequence[KnowledgeNode], prefix: tuple[str, ...]) -> list[KnowledgeNode]:
            restored: list[KnowledgeNode] = []
            for node in nodes:
                key = (*prefix, normalize_key(node.name))
                if key in normalized:
                    continue
                if isinstance(node, LeafNode):
                    restored.append(make_leaf(node.id, node.name, module.prior, course.ceiling_mode))
                    continue

                fallback_key = (*key, normalize_key(FALLBACK_LEAF_NAME))
                has_preserved_fallback = any(
                    isinstance(child, LeafNode)
                    and normalize_key(child.name) == normalize_key(FALLBACK_LEAF_NAME)
                    for child in node.children
                ) and fallback_key not in normalized
                if has_preserved_fallback:
                    restored.append(make_leaf(node.id, node.name, module.prior, course.ceiling_mode))
                    continue

                children = restore(node.children, key)
                if children:
                    restored.append(GroupNode(node.id, node.name, 0, children))
                elif key not in normalized:
                    # An unjournaled empty group is an original L4 anchor promoted
                    # during interaction; restore its original leaf form.
                    restored.append(make_leaf(node.id, node.name, module.prior, course.ceiling_mode))
            return restored

        if module_key in created_module_keys:
            continue
        children = restore(module.children, (module_key,))
        rebuilt_modules.append(ModuleNode.from_prior(
            id=module.id, name=module.name, prior=module.prior, children=children,
        ))

    rebuilt = Course(
        course_id=course.course_id, discipline=course.discipline, name=course.name,
        origin=course.origin, ceiling_mode=course.ceiling_mode,
        initial_rating=course.initial_rating, computed_mastery=course.initial_rating,
        modules=rebuilt_modules, sources=list(course.sources),
    )
    recompute_course_mastery(rebuilt)
    return rebuilt


def _leaf_has_interaction(leaf: LeafNode, prior: int, mode: CeilingMode) -> bool:
    expected_ceiling = initial_ceiling(prior, mode)
    return leaf.has_history or leaf.mastery != prior or leaf.ceiling != expected_ceiling


def reset_interactions(
    store: KnowTreeStore,
    *,
    spec_dirs: Sequence[Path | str] = (),
    dry_run: bool = False,
) -> dict[str, Any]:
    lock = nullcontext() if dry_run else store._write_lock()
    with lock:
        kept: list[ChangelogEntry] = []
        removed = 0
        created_by_course: dict[str, set[tuple[str, ...]]] = {}
        created_modules_by_course: dict[str, set[str]] = {}
        if store.changelog_path.is_file():
            for raw_line in store.changelog_path.read_text(encoding="utf-8").splitlines():
                if not raw_line.strip():
                    continue
                try:
                    entry = ChangelogEntry.from_json_line(raw_line)
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    removed += 1
                    continue
                if entry.source == ChangeSource.INIT:
                    kept.append(entry)
                    continue
                removed += 1
                if entry.created_node:
                    try:
                        parts = parse_path(entry.resolved_path)
                    except InvalidPathError:
                        continue
                    if entry.created_module and len(parts) >= 2:
                        created_modules_by_course.setdefault(entry.course_id, set()).add(parts[1])
                    for created_path in entry.created_paths:
                        try:
                            created_parts = parse_path(created_path)
                        except InvalidPathError:
                            continue
                        if len(created_parts) >= 2:
                            created_by_course.setdefault(entry.course_id, set()).add(
                                tuple(created_parts[1:])
                            )
                    if not entry.created_paths and len(parts) >= 3:
                        created_by_course.setdefault(entry.course_id, set()).add(tuple(parts[1:]))

        reset_other_courses: list[dict[str, Any]] = []
        reset_courses: list[dict[str, Any]] = []
        unchanged: list[str] = []
        if store.trees_dir.is_dir():
            for path in sorted(store.trees_dir.glob("*.json")):
                try:
                    course = Course.from_dict(json.loads(path.read_text(encoding="utf-8")))
                except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                    continue
                if is_other_knowledge_course(course):
                    leaf_count = sum(len(collect_leaves(module.children)) for module in course.modules)
                    other_tpl = find_other_knowledge_template(course.course_id)
                    assert other_tpl is not None
                    empty = build_course_from_template(other_tpl, 0)
                    recompute_course_mastery(empty)
                    changed = course.to_dict() != empty.to_dict()
                    if changed:
                        reset_other_courses.append({
                            "course_id": course.course_id,
                            "name": course.name,
                            "path": str(path),
                            "leaf_count": leaf_count,
                        })
                        if not dry_run:
                            store.save_course(empty)
                    else:
                        unchanged.append(course.name)
                    continue

                rebuilt = _try_rebuild_course_from_spec(store, course, spec_dirs)
                source = "curriculum_spec"
                if rebuilt is None:
                    rebuilt = _reset_course_from_tree(
                        course, created_by_course.get(course.course_id, set()),
                        created_modules_by_course.get(course.course_id, set()),
                    )
                    source = "tree_reset"
                if course.to_dict() == rebuilt.to_dict():
                    unchanged.append(course.name)
                    continue
                before = [(leaf, module.prior) for module in course.modules
                          for leaf in collect_leaves(module.children)]
                after = [leaf for module in rebuilt.modules for leaf in collect_leaves(module.children)]
                reset_courses.append({
                    "course_id": course.course_id, "name": course.name, "path": str(path),
                    "restore_source": source, "mastery_before": course.computed_mastery,
                    "mastery_after": rebuilt.computed_mastery, "leaves_before": len(before),
                    "leaves_after": len(after),
                    "measured_leaves_reset": sum(
                        _leaf_has_interaction(leaf, prior, course.ceiling_mode)
                        for leaf, prior in before
                    ),
                    "promoted_groups_restored": sum(isinstance(node, GroupNode) for m in course.modules for node in m.children),
                })
                if not dry_run:
                    store.save_course(rebuilt)

        if removed and not dry_run:
            if kept:
                atomic_write_text(store.changelog_path, "\n".join(e.to_json_line() for e in kept) + "\n")
            elif store.changelog_path.exists():
                store.changelog_path.unlink()
        changed = bool(reset_courses or reset_other_courses or removed)
        return {"data_dir": str(store.data_dir), "dry_run": dry_run, "changed": changed,
                "courses_reset": reset_courses, "courses_unchanged": unchanged,
                "reset_other_courses": reset_other_courses, "changelog_removed": removed,
                "changelog_kept": len(kept)}
