#!/usr/bin/env python3
"""清理 KnowTree 本地加载的课程、知识树、变更日志与导出的可视化看板。

默认会同时检查并清理：
1. 当前生效的 KnowTree 数据目录（优先级：`--data-dir` > `$KNOWTREE_HOME` > `~/.knowtree`）
2. 仓库本地测试数据目录（`<repo>/data/`）与根目录导出的 `<repo>/dashboard.html`

安全特性：
- 仅清理 KnowTree 已知产物（`courses/`、`curriculum/`、`changelog.jsonl`、`config.json`、`specs/`、`dashboard.html`、`.init_state.json`），绝不会误删用户主目录或其他无关文件；
- 支持 `--dry-run` 预演查看将清理的路径；
- 默认需要交互确认，传入 `-y/--yes` 可直接执行；
- 支持 `--workspace-only`、`--home-only`、`--data-dir <path>` 与 `--keep-config`。

使用示例：
  python3 scripts/clean_local_data.py --dry-run
  python3 scripts/clean_local_data.py --yes
  python3 scripts/clean_local_data.py --workspace-only --yes
  python3 scripts/clean_local_data.py --home-only --keep-config --yes
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
from typing import Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_KNOWTREE_HOME = "KNOWTREE_HOME"

# 仅允许在数据目录内清理的 KnowTree 已知产物名称
KNOWN_DATA_FILES: tuple[str, ...] = (
    "config.json",
    "changelog.jsonl",
    "dashboard.html",
    ".init_state.json",
)
KNOWN_DATA_DIRS: tuple[str, ...] = (
    "courses",
    "course",
    "curriculum",
    "specs",
)


def resolve_home_data_dir(explicit_dir: str | None) -> Path:
    if explicit_dir:
        return Path(explicit_dir).expanduser().resolve()
    env_home = os.environ.get(ENV_KNOWTREE_HOME, "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".knowtree").resolve()


def _is_unsafe_root(path: Path) -> bool:
    resolved = path.resolve()
    return resolved == resolved.parent or resolved == Path.home().resolve()


def collect_targets(
    *,
    home_data_dir: Path | None,
    workspace_root: Path | None,
    keep_config: bool = False,
) -> list[Path]:
    """收集所有待清理的 KnowTree 已知文件与子目录（去重并排序）。"""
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

    targets.sort(key=lambda p: str(p))
    return targets


def remove_targets(targets: Sequence[Path]) -> list[Path]:
    """执行实际清理并返回已删除路径列表。"""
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clean_local_data.py",
        description="清理 KnowTree 本地加载的课程 JSON、知识树、日志与可视化看板",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--workspace-only",
        action="store_true",
        help="仅清理当前仓库下的 data/ 与 dashboard.html（保留 ~/.knowtree）",
    )
    scope.add_argument(
        "--home-only",
        action="store_true",
        help="仅清理全局数据目录（$KNOWTREE_HOME 或 ~/.knowtree，保留仓库 data/）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="指定要清理的 KnowTree 数据目录（覆盖 $KNOWTREE_HOME / ~/.knowtree）",
    )
    parser.add_argument(
        "--keep-config",
        action="store_true",
        help="保留 config.json（仅清理课程树、curriculum、变更日志、specs 与看板）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅预览将要清理的文件和目录，不执行实际删除",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="跳过交互确认，直接执行清理",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    workspace_root: Path = REPO_ROOT,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    home_dir: Path | None = (
        None if args.workspace_only else resolve_home_data_dir(args.data_dir)
    )
    ws_root: Path | None = None if args.home_only else workspace_root

    targets = collect_targets(
        home_data_dir=home_dir,
        workspace_root=ws_root,
        keep_config=args.keep_config,
    )

    if not targets:
        output_fn("未发现需要清理的本地 KnowTree 课程或知识图谱数据。")
        return 0

    output_fn(f"发现以下 {len(targets)} 项待清理内容：")
    for item in targets:
        kind = "目录" if item.is_dir() else "文件"
        output_fn(f"  - [{kind}] {item}")

    if args.dry_run:
        output_fn("\n[dry-run] 仅预览模式，未删除任何文件。")
        return 0

    if not args.yes:
        answer = input_fn("\n确认永久删除以上所有内容？[y/N]: ").strip().lower()
        if answer not in {"y", "yes"}:
            output_fn("已取消清理。")
            return 0

    removed = remove_targets(targets)
    output_fn(f"\n清理完成，共删除 {len(removed)} 项。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
