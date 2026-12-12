#!/usr/bin/env python3
"""一键生成并打开 KnowTree 可视化知识树静态看板（dashboard.html）。

无论在仓库根目录还是 `scripts/` 子目录下运行，默认均输出到仓库根目录的
`<repo>/dashboard.html`（已配置 `.gitignore`，不会污染源码目录），
并自动调用系统默认浏览器打开。

常用示例：
  python3 scripts/open_dashboard.py
  ./scripts/open_dashboard.py --no-open
  ./scripts/open_dashboard.py --output /tmp/my_knowtree.html
  ./scripts/open_dashboard.py --data-dir ~/.knowtree
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
from typing import Callable, Sequence
import webbrowser

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "dashboard.html"


def _ensure_python311_and_src_path() -> None:
    """若通过系统旧版 Python (<3.11) 直接运行，自动切换至项目 .venv/bin/python。"""
    if sys.version_info < (3, 11) and VENV_PYTHON.exists():
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))


if __name__ == "__main__":
    _ensure_python311_and_src_path()
elif str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


from knowtree.storage import (  # noqa: E402
    ConfigNotFoundError,
    KnowTreeStore,
    resolve_data_dir,
)
from knowtree.viz import export_dashboard  # noqa: E402


def open_in_browser(path: Path) -> bool:
    """使用系统默认浏览器打开本地 HTML 文件。"""
    resolved = path.resolve()
    if sys.platform == "darwin":
        res = subprocess.run(["open", str(resolved)], check=False)
        if res.returncode == 0:
            return True
    elif sys.platform.startswith("linux"):
        res = subprocess.run(["xdg-open", str(resolved)], check=False)
        if res.returncode == 0:
            return True
    return bool(webbrowser.open(resolved.as_uri()))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="open_dashboard.py",
        description="生成 KnowTree 静态可视化知识树看板并自动在浏览器中打开",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help=f"输出 HTML 文件路径（默认：{DEFAULT_OUTPUT_PATH}）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="KnowTree 数据目录（默认 $KNOWTREE_HOME 或 ~/.knowtree）",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="覆盖统计基准日期（YYYY-MM-DD）",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="仅生成/刷新 HTML 文件，不自动打开浏览器",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    default_output: Path = DEFAULT_OUTPUT_PATH,
    output_fn: Callable[[str], None] = print,
    open_fn: Callable[[Path], bool] = open_in_browser,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    data_dir = resolve_data_dir(args.data_dir)
    out_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else default_output.expanduser().resolve()
    )

    store = KnowTreeStore(data_dir)
    if not store.is_initialized():
        output_fn(
            f"错误：数据目录 {data_dir} 尚未初始化（缺少 config.json）。\n"
            "请先运行 `python3 scripts/init_skills.py` 或 `knowtree init` 完成初始化。"
        )
        return 1

    try:
        viz_path, payload = export_dashboard(
            store,
            output_path=out_path,
            today=args.date,
        )
    except ConfigNotFoundError:
        output_fn(
            f"错误：数据目录 {data_dir} 尚未初始化（缺少 config.json）。\n"
            "请先运行 `python3 scripts/init_skills.py` 或 `knowtree init` 完成初始化。"
        )
        return 1
    except Exception as exc:
        output_fn(f"导出可视化知识树失败：{exc}")
        return 1

    stats = payload.get("stats") or {}
    tree = payload.get("tree") or []
    total_courses = stats.get("course_count", 0)
    total_modules = sum(
        len(c.get("modules") or [])
        for disc in tree
        for c in (disc.get("courses") or [])
    )
    total_leaves = stats.get("total_leaf_count", 0)
    measured_leaves = stats.get("measured_leaf_count", 0)
    avg_mastery = stats.get("average_mastery", 0)

    output_fn(f"已生成可视化知识树：{viz_path.resolve()}")
    output_fn(
        f"数据概览：{total_courses} 门课程｜{total_modules} 个模块｜"
        f"已实测 {measured_leaves}/{total_leaves} 个知识点｜综合掌握度 {avg_mastery}"
    )

    if args.no_open:
        return 0

    opened = open_fn(viz_path.resolve())
    if opened:
        output_fn("已在默认浏览器中打开看板。")
        return 0

    output_fn(f"未能自动唤起浏览器，请手动双击打开：{viz_path.resolve()}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
