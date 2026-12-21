#!/usr/bin/env python3
"""Unified entry point for the local KnowTree dashboard service."""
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


def main(argv: Sequence[str] | None = None, *, output_fn: Callable[[str], None] = print) -> int:
    _bootstrap()
    from knowtree.dashboard.server import run_open_dashboard_cli
    return run_open_dashboard_cli(list(argv) if argv is not None else None, output_fn=output_fn)


if __name__ == "__main__":
    raise SystemExit(main())
