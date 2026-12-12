#!/usr/bin/env python3
"""KnowTree 一体化初始化入口脚本（薄包装层）。

核心实现已模块化拆分至：
- `knowtree.curriculum_agent`：`agy` 调用、stream-json 实时进度流、防漂移 Prompt 与 Spec 校验
- `knowtree.onboarding`：Skill 挂载、`.init_state.json` 断点续传状态机与课程初始化编排

常用示例：
  python3 scripts/init_skills.py
  python3 scripts/init_skills.py --non-interactive --use-builtin --la-rating 60 --cs336-rating 0
  python3 scripts/init_skills.py --resume
  python3 scripts/init_skills.py --status
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SKILLS_SOURCE_DIR = REPO_ROOT / "skill"
CURRICULUM_SKILL_PATH = SKILLS_SOURCE_DIR / "knowtree-curriculum" / "SKILL.md"
DEFAULT_CURRICULUM_DIR = REPO_ROOT / "data" / "curriculum"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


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


from knowtree.curriculum_agent import (  # noqa: E402, F401
    AgentRunner,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_PRINT_TIMEOUT,
    _format_elapsed,
    _format_progress_bar,
    _run_subprocess_streaming,
    build_curriculum_prompt,
    find_agy_binary,
    format_stream_event,
    make_agy_runner,
    make_custom_cmd_runner,
    validate_agent_spec_file,
)
from knowtree.onboarding import (  # noqa: E402, F401
    CHECKPOINT_FILENAME,
    CHECKPOINT_SCHEMA_VERSION,
    build_parser,
    checkpoint_path,
    clear_checkpoint,
    collect_init_plan,
    discover_skills,
    format_checkpoint_summary,
    get_preset_targets,
    install_skill,
    load_checkpoint,
    reconcile_checkpoint_state,
    resolve_target_dirs,
    run_onboarding as main,
    save_checkpoint,
)


if __name__ == "__main__":
    raise SystemExit(main())
