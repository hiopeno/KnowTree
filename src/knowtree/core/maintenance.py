"""Maintenance operations that restore interaction data without changing course setup."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
from typing import Any, Callable, Sequence

from knowtree import REPO_ROOT
from knowtree.core.models import (
    ChangeSource, ChangelogEntry, CeilingMode, Course, FALLBACK_LEAF_NAME, GroupNode, KnowledgeNode,
    LeafNode, ModuleNode,
)
from knowtree.core.scoring import collect_leaves, initial_ceiling, make_leaf, recompute_course_mastery
from knowtree.core.storage import (
    InvalidPathError, KnowTreeStore, atomic_write_text, parse_path, resolve_data_dir,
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

# Safe cleanup of user-facing KnowTree data.
# 仅允许在数据目录内清理的 KnowTree 已知产物名称（all 模式）
KNOWN_DATA_FILES: tuple[str, ...] = (
    "config.json",
    "changelog.jsonl",
    "dashboard.html",
    ".init_state.json",
    ".knowtree.lock",
    ".dashboard_server.json",
    ".dashboard_server.log",
)
KNOWN_DATA_DIRS: tuple[str, ...] = (
    "trees",
    "specs",
    "chat_file_source",
    "briefings",
)

MODE_ALL = "all"
MODE_INTERACTIONS = "interactions"
MODE_BRIEFINGS = "briefings"


def collect_briefing_cache_targets(*, home_data_dir: Path | None,
                                   workspace_root: Path | None) -> list[Path]:
    targets: set[Path] = set()
    data_dirs = []
    if home_data_dir is not None:
        data_dirs.append(Path(home_data_dir))
    if workspace_root is not None:
        data_dirs.append(Path(workspace_root) / "data")
    for data_dir in data_dirs:
        briefing_dir = data_dir / "briefings"
        if not briefing_dir.exists():
            continue
        if _is_unsafe_root(data_dir):
            raise ValueError(f"拒绝清理危险根目录：{data_dir}")
        for child in briefing_dir.iterdir():
            if child.name != "feeds.json":
                targets.add(child.resolve())
    return sorted(targets, key=str)


def _is_unsafe_root(path: Path) -> bool:
    resolved = path.resolve()
    return resolved == resolved.parent or resolved == Path.home().resolve()


def collect_targets(
    *,
    home_data_dir: Path | None,
    workspace_root: Path | None,
    keep_config: bool = False,
    source_dirs: Sequence[Path] = (),
) -> list[Path]:
    """收集 `all` 模式下所有待清理的 KnowTree 已知文件与子目录（去重并排序）。"""
    targets: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        resolved = p.resolve()
        if resolved not in seen and resolved.exists():
            seen.add(resolved)
            targets.append(resolved)

    def _scan_data_dir(data_dir: Path) -> None:
        if not data_dir.exists() or not data_dir.is_dir():
            return
        if _is_unsafe_root(data_dir):
            raise ValueError(f"拒绝清理危险根目录：{data_dir}")

        for fname in KNOWN_DATA_FILES:
            if keep_config and fname == "config.json":
                continue
            candidate = data_dir / fname
            if candidate.exists():
                _add(candidate)

        for dname in KNOWN_DATA_DIRS:
            candidate = data_dir / dname
            if candidate.exists():
                if keep_config and dname == "briefings" and candidate.is_dir():
                    for child in candidate.iterdir():
                        if child.name != "feeds.json":
                            _add(child)
                else:
                    _add(candidate)

        # 同时清理残留的原子写入临时文件（*.tmp）
        for tmp_file in data_dir.glob("*.tmp"):
            _add(tmp_file)

    if home_data_dir is not None:
        _scan_data_dir(home_data_dir)

    if workspace_root is not None:
        ws_data = workspace_root / "data"
        _scan_data_dir(ws_data)
        ws_dashboard = workspace_root / "dashboard.html"
        if ws_dashboard.exists():
            _add(ws_dashboard)

    for source_dir in source_dirs:
        if source_dir.exists():
            if _is_unsafe_root(source_dir):
                raise ValueError(f"拒绝清理危险归档目录：{source_dir}")
            _add(source_dir)

    targets.sort(key=lambda p: str(p))
    return targets


def remove_targets(targets: Sequence[Path]) -> list[Path]:
    """执行实际删除并返回已删除路径列表。"""
    removed: list[Path] = []
    for path in targets:
        if not path.exists():
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path)
    return removed


def collect_interaction_scope(
    *,
    home_data_dir: Path | None,
    workspace_root: Path | None,
) -> tuple[list[Path], list[Path]]:
    """收集 `interactions` 模式下需要扫描的数据目录与旧看板路径。"""
    data_dirs: list[Path] = []
    seen_dirs: set[Path] = set()
    dashboards: list[Path] = []
    seen_dashboards: set[Path] = set()

    def _add_dir(path: Path) -> None:
        if not path.exists() or not path.is_dir():
            return
        resolved = path.resolve()
        if _is_unsafe_root(resolved):
            raise ValueError(f"拒绝清理危险根目录：{resolved}")
        if resolved not in seen_dirs:
            seen_dirs.add(resolved)
            data_dirs.append(resolved)

    def _add_dashboard(path: Path) -> None:
        if not path.exists() or path.is_dir():
            return
        resolved = path.resolve()
        if resolved not in seen_dashboards:
            seen_dashboards.add(resolved)
            dashboards.append(resolved)

    if home_data_dir is not None:
        _add_dir(home_data_dir)
        _add_dashboard(home_data_dir / "dashboard.html")

    if workspace_root is not None:
        ws_data = workspace_root / "data"
        _add_dir(ws_data)
        _add_dashboard(ws_data / "dashboard.html")
        _add_dashboard(workspace_root / "dashboard.html")

    dashboards.sort(key=lambda p: str(p))
    return data_dirs, dashboards


def _print_interaction_preview(
    previews: Sequence[dict[str, Any]],
    dashboards: Sequence[Path],
    source_dirs: Sequence[Path],
    output_fn: Callable[[str], None],
) -> None:
    output_fn(
        "将保留用户配置（config.json）、课程大纲归档（specs/）与初始化知识图结构，"
        "仅清理以下交互痕迹："
    )
    restore_labels = {
        "curriculum_spec": "归档大纲还原",
        "tree_reset": "树结构还原",
    }
    for report in previews:
        if not report["changed"] and not report["courses_unchanged"]:
            continue
        output_fn(f"\n数据目录：{report['data_dir']}")
        for item in report["courses_reset"]:
            source_label = restore_labels.get(
                item["restore_source"], item["restore_source"]
            )
            detail_parts = [
                f"掌握度 {item['mastery_before']} -> {item['mastery_after']}",
                f"重置 {item['measured_leaves_reset']} 个已交互节点",
            ]
            if item["leaves_before"] != item["leaves_after"]:
                detail_parts.append(
                    f"叶节点 {item['leaves_before']} -> {item['leaves_after']}"
                )
            if item["promoted_groups_restored"] > 0:
                detail_parts.append(
                    f"还原 {item['promoted_groups_restored']} 个展开子概念组"
                )
            output_fn(
                f"  - [重置课程] {item['name']} ({item['course_id']}): "
                f"{'，'.join(detail_parts)}（{source_label}）"
            )
        for other in report["reset_other_courses"]:
            output_fn(
                f"  - [清空其他知识大类] {other['name']} ({other['course_id']}): "
                f"移除 {other['leaf_count']} 个交互新增叶节点并保留空树 ({other['path']})"
            )
        if report["changelog_removed"] > 0:
            output_fn(
                f"  - [清理日志] changelog.jsonl: "
                f"移除 {report['changelog_removed']} 条交互记录"
                f"（保留 {report['changelog_kept']} 条初始化记录）"
            )
        if report["courses_unchanged"]:
            output_fn(
                f"  - [已干净，无需改动] {', '.join(report['courses_unchanged'])}"
            )

    if dashboards:
        output_fn("\n待清理的旧可视化看板（避免展示过期交互痕迹）：")
        for board in dashboards:
            output_fn(f"  - [旧看板] {board}")
    if source_dirs:
        output_fn("\n待清理的对话来源归档：")
        for source_dir in source_dirs:
            count = sum(1 for p in source_dir.rglob("*") if p.is_file())
            output_fn(f"  - [归档目录，{count} 个文件] {source_dir}")


def build_clean_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clean_local_data.py", description="Clean KnowTree data safely")
    parser.add_argument("--mode", choices=(MODE_ALL, MODE_INTERACTIONS, MODE_BRIEFINGS))
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--workspace-only", action="store_true")
    scope.add_argument("--home-only", action="store_true")
    parser.add_argument("--data-dir", help="Override the KnowTree data directory")
    parser.add_argument("--source-dir", help="Override the conversation source archive directory")
    parser.add_argument("--keep-config", action="store_true", help="Keep config.json in all mode")
    parser.add_argument("--dry-run", action="store_true", help="Preview without changing files")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")
    return parser


def _resolve_mode(
    args: argparse.Namespace,
    *,
    has_any_data: bool,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> str | None:
    if args.mode is not None:
        mode = args.mode
    elif args.keep_config or args.yes or args.dry_run:
        mode = MODE_ALL
    else:
        if not has_any_data:
            output_fn("未发现需要清理的本地 KnowTree 数据。")
            return None
        output_fn("请选择清理模式：")
        output_fn(
            "  [1] 仅清理用户与 Agent 交互痕迹和记录（保留初始化知识图、大纲归档与用户配置）"
        )
        output_fn("  [2] 仅清理前沿简报缓存（保留 feeds.json 与知识树）")
        output_fn("  [3] 清理全部本地数据（停止看板服务并彻底删除课程知识树、大纲归档、简报、日志、配置与看板）")
        output_fn("  [0] 取消")
        choice = input_fn("请输入选项 [1/2/3/0]（默认 0）: ").strip().lower()
        if choice in {"1", MODE_INTERACTIONS, "reset"}:
            mode = MODE_INTERACTIONS
        elif choice in {"2", MODE_BRIEFINGS}:
            mode = MODE_BRIEFINGS
        elif choice in {"3", MODE_ALL}:
            mode = MODE_ALL
        else:
            output_fn("已取消清理。")
            return None

    if mode == MODE_INTERACTIONS and args.keep_config:
        output_fn(
            "参数错误：--keep-config 仅用于 all 模式；interactions 模式默认已保留 config.json。"
        )
        return "error"
    if mode == MODE_BRIEFINGS and args.keep_config:
        output_fn("参数错误：--keep-config 仅用于 all 模式；briefings 模式会保留 feeds.json。")
        return "error"
    return mode


def _run_full_clean(
    *,
    targets: Sequence[Path],
    dry_run: bool,
    yes: bool,
    stop_server_fn: Callable[[KnowTreeStore], bool] | None,
    data_dirs: Sequence[Path],
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> int:
    if not targets:
        output_fn("未发现需要清理的本地 KnowTree 课程或知识树数据。")
        return 0

    output_fn(f"发现以下 {len(targets)} 项待清理内容：")
    for item in targets:
        kind = "目录" if item.is_dir() else "文件"
        output_fn(f"  - [{kind}] {item}")

    if dry_run:
        output_fn("\n[dry-run] 仅预览模式，未删除任何文件。")
        return 0

    if not yes:
        answer = input_fn("\n确认永久删除以上所有内容？[y/N]: ").strip().lower()
        if answer not in {"y", "yes"}:
            output_fn("已取消清理。")
            return 0

    if stop_server_fn is not None:
        for data_dir in data_dirs:
            try:
                if stop_server_fn(KnowTreeStore(data_dir)):
                    output_fn(f"已停止后台看板服务：{data_dir}")
            except (OSError, ValueError):
                pass

    removed = remove_targets(targets)
    output_fn(f"\n清理完成，共删除 {len(removed)} 项。")
    return 0


def _run_interactions_clean(
    *,
    home_dir: Path | None,
    ws_root: Path | None,
    source_dirs: Sequence[Path],
    workspace_root: Path,
    dry_run: bool,
    yes: bool,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> int:
    data_dirs, stale_dashboards = collect_interaction_scope(
        home_data_dir=home_dir,
        workspace_root=ws_root,
    )
    spec_dirs: list[Path] = []
    ref_specs = workspace_root / "data" / "specs"
    if ref_specs.is_dir():
        spec_dirs.append(ref_specs)

    previews = [
        reset_interactions(KnowTreeStore(d), spec_dirs=spec_dirs, dry_run=True)
        for d in data_dirs
    ]
    active_source_dirs = sorted(
        {p.resolve() for p in source_dirs if p.exists() and p.is_dir() and any(p.iterdir())},
        key=str,
    )
    for source_dir in active_source_dirs:
        if _is_unsafe_root(source_dir):
            raise ValueError(f"拒绝清理危险归档目录：{source_dir}")
    has_changes = any(r["changed"] for r in previews) or bool(stale_dashboards) or bool(active_source_dirs)
    if not has_changes:
        output_fn("未发现需要清理的交互痕迹或记录（初始化知识图已处于干净状态）。")
        return 0

    _print_interaction_preview(previews, stale_dashboards, active_source_dirs, output_fn)

    if dry_run:
        output_fn("\n[dry-run] 仅预览模式，未修改或删除任何文件。")
        return 0

    if not yes:
        answer = (
            input_fn("\n确认清理以上交互痕迹并还原至初始化知识图？[y/N]: ")
            .strip()
            .lower()
        )
        if answer not in {"y", "yes"}:
            output_fn("已取消清理。")
            return 0

    reset_courses_total = 0
    reset_other_total = 0
    removed_changelog_total = 0
    for d, preview in zip(data_dirs, previews):
        if not preview["changed"]:
            continue
        result = reset_interactions(KnowTreeStore(d), spec_dirs=spec_dirs, dry_run=False)
        reset_courses_total += len(result["courses_reset"])
        reset_other_total += len(result["reset_other_courses"])
        removed_changelog_total += int(result["changelog_removed"])

    removed_dashboards = remove_targets(stale_dashboards)
    removed_sources = remove_targets(active_source_dirs)
    parts: list[str] = []
    if reset_courses_total:
        parts.append(f"重置 {reset_courses_total} 门课程")
    if reset_other_total:
        parts.append(f"清空 {reset_other_total} 门其他知识大类课程")
    if removed_changelog_total:
        parts.append(f"移除 {removed_changelog_total} 条交互日志")
    if removed_dashboards:
        parts.append(f"清理 {len(removed_dashboards)} 个旧看板")
    if removed_sources:
        parts.append(f"清理 {len(removed_sources)} 个对话来源归档")
    summary = "、".join(parts) if parts else "无改动"
    output_fn(
        f"\n交互痕迹清理完成：{summary}（已保留初始化知识图、大纲归档与用户配置）。"
    )
    return 0


def run_clean_local_data(
    argv: Sequence[str] | None = None,
    *,
    workspace_root: Path = REPO_ROOT,
    stop_server_fn: Callable[[KnowTreeStore], bool] | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    parser = build_clean_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    home_dir: Path | None = (
        None if args.workspace_only else resolve_data_dir(args.data_dir).resolve()
    )
    ws_root: Path | None = None if args.home_only else workspace_root
    source_dirs: list[Path] = []
    if not args.workspace_only:
        if args.source_dir:
            source_dirs.append(Path(args.source_dir).expanduser().resolve())
        else:
            try:
                source_dirs.append(KnowTreeStore(home_dir).source_dir)
            except (OSError, ValueError, KeyError, TypeError):
                source_dirs.append(home_dir / "chat_file_source")
    if ws_root is not None:
        source_dirs.append(workspace_root / "data" / "chat_file_source")

    targets = collect_targets(
        home_data_dir=home_dir,
        workspace_root=ws_root,
        keep_config=args.keep_config,
        source_dirs=source_dirs,
    )
    briefing_targets = collect_briefing_cache_targets(home_data_dir=home_dir, workspace_root=ws_root)
    mode = _resolve_mode(
        args,
        has_any_data=bool(targets or briefing_targets),
        input_fn=input_fn,
        output_fn=output_fn,
    )
    if mode is None:
        return 0
    if mode == "error":
        return 1

    if mode == MODE_INTERACTIONS:
        return _run_interactions_clean(
            home_dir=home_dir,
            ws_root=ws_root,
            source_dirs=source_dirs,
            workspace_root=workspace_root,
            dry_run=args.dry_run,
            yes=args.yes,
            input_fn=input_fn,
            output_fn=output_fn,
        )

    if mode == MODE_BRIEFINGS:
        return _run_full_clean(targets=briefing_targets, dry_run=args.dry_run, yes=args.yes,
                               input_fn=input_fn, output_fn=output_fn, stop_server_fn=None, data_dirs=())

    data_dirs = tuple(sorted({
        path.resolve()
        for path in (home_dir, ws_root / "data" if ws_root else None)
        if path is not None and path.exists()
    }, key=str))
    return _run_full_clean(
        targets=targets,
        dry_run=args.dry_run,
        yes=args.yes,
        input_fn=input_fn,
        output_fn=output_fn,
        stop_server_fn=stop_server_fn,
        data_dirs=data_dirs,
    )
