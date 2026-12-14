#!/usr/bin/env python3
"""Generate and open the KnowTree dashboard."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from knowtree.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.viz import export_dashboard, open_in_browser  # noqa: E402

DEFAULT_OUTPUT_PATH = REPO_ROOT / "dashboard.html"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="open_dashboard.py", description="生成并打开 KnowTree 看板")
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT_PATH))
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--date", default=None)
    parser.add_argument("--no-open", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None, *, output_fn: Callable[[str], None] = print,
         open_fn: Callable[[Path], bool] = open_in_browser) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    if not store.is_initialized():
        output_fn("数据目录尚未初始化，请先运行 python3 scripts/init_skills.py。")
        return 1
    try:
        path, payload = export_dashboard(store, Path(args.output).expanduser(), today=args.date)
    except Exception as exc:
        output_fn(f"导出看板失败：{exc}")
        return 1
    stats = payload.get("stats", {})
    output_fn(f"已生成可视化知识树：{path.resolve()}")
    output_fn(
        f"数据概览：{stats.get('course_count', 0)} 门课程｜"
        f"已实测 {stats.get('measured_leaf_count', 0)}/{stats.get('total_leaf_count', 0)} 个知识点｜"
        f"综合掌握度 {stats.get('average_mastery', 0)}"
    )
    if args.no_open:
        return 0
    if open_fn(path):
        output_fn("已在默认浏览器中打开看板。")
        return 0
    output_fn(f"未能自动打开浏览器，请手动打开：{path.resolve()}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
