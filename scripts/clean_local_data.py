#!/usr/bin/env python3
"""Thin CLI entry point for safe KnowTree data cleanup."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


def _bootstrap() -> None:
    if sys.version_info < (3, 11) and VENV_PYTHON.exists():
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))


def main(argv: Sequence[str] | None = None, *, workspace_root: Path = REPO_ROOT,
         stop_server_fn=None, input_fn: Callable[[str], str] = input,
         output_fn: Callable[[str], None] = print) -> int:
    _bootstrap()
    from knowtree.core.maintenance import run_clean_local_data
    if stop_server_fn is None:
        from knowtree.dashboard.server import stop_dashboard_server
        stop_server_fn = stop_dashboard_server
    return run_clean_local_data(argv, workspace_root=workspace_root, stop_server_fn=stop_server_fn,
                                input_fn=input_fn, output_fn=output_fn)


if __name__ == "__main__":
    raise SystemExit(main())
