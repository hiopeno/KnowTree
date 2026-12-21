#!/usr/bin/env python3
"""Thin CLI entry point for KnowTree client integration removal."""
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


def main(argv: Sequence[str] | None = None, *, skills_root: Path | None = None,
         home_dir: Path | None = None, input_fn: Callable[[str], str] = input,
         output_fn: Callable[[str], None] = print) -> int:
    _bootstrap()
    from knowtree.setup.integrations import DEFAULT_SKILLS_SOURCE_DIR, run_remove_skills
    return run_remove_skills(argv, skills_root=skills_root or DEFAULT_SKILLS_SOURCE_DIR,
                             home_dir=home_dir, input_fn=input_fn, output_fn=output_fn)


if __name__ == "__main__":
    raise SystemExit(main())
