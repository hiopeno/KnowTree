#!/usr/bin/env python3
"""KnowTree 一体化初始化入口脚本（直接调用 `knowtree.onboarding.run_onboarding`）。

常用示例：
  python3 scripts/init_skills.py
  python3 scripts/init_skills.py --non-interactive --use-builtin --course "线性代数:60" --course "CS336:0"
  python3 scripts/init_skills.py --target all                 # 按目标客户端注册对应 MCP
  python3 scripts/init_skills.py --skip-skills --install-mcp   # 仅显式注册 Codex + Antigravity MCP
  python3 scripts/init_skills.py --skip-mcp                    # 跳过 MCP 注册
  python3 scripts/init_skills.py --resume
  python3 scripts/init_skills.py --status

正常初始化会按 --target 注册对应客户端的 MCP；未指定 target 时按默认 agents（Codex）处理。
使用 --skip-skills 时不自动修改全局 MCP 配置，需显式传入 --install-mcp。
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


def _bootstrap() -> None:
    if sys.version_info < (3, 11) and VENV_PYTHON.exists():
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))


if __name__ == "__main__":
    _bootstrap()
    from knowtree.onboarding import run_onboarding

    raise SystemExit(run_onboarding())
