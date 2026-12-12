#!/usr/bin/env python3
"""KnowTree 一体化初始化脚本（Skill 挂载 + 用户画像 + Neon High 动态课程建树 + 断点续传）。

一次性完成从零上手 KnowTree 的全部本地初始化步骤：
  1. 自动扫描并挂载 `skill/*/SKILL.md`（`knowtree-learning` + `knowtree-curriculum`）
     到目标 Agent 客户端目录（默认 `~/.agents/skills`，支持 `agents`/`antigravity`/`claude`/`all`/`--dir`）；
  2. 记录用户个人画像（学历、专业、主攻方向）到 `config.json`；
  3. 动态加载课程并初始化知识树：
     - **默认模式（Agent 实时检索建树）**：调用本地 Antigravity CLI (`agy`) 配合
       `Gemini 4 Neon (High)`（`--model gemini-4-neon-high`）与仓库本地
       `skill/knowtree-curriculum/SKILL.md`，对选定课程（默认冷启动 `线性代数` +
       自选 `CS336`，及任意额外 `--course` / 交互输入的课程名）联网检索权威大纲、
       生成防漂移 L3/L4 Spec JSON、经 Python 确定性校验（不通过时自动带错重试）
       并原子导入知识树；
     - **离线快速模式（`--use-builtin`）**：直接使用本地内置模板（`线性代数` / `CS336`）
       和可选 `--extra-spec` 完成无网快速初始化；
  4. **全程断点续传（`<data_dir>/.init_state.json`）**：
     - 每个子步骤与每门课程的状态（`pending` → `researching` → `spec_ready` → `imported`）
       均通过原子写入实时落盘；
     - 若执行到一半因 `Ctrl+C`、网络波动、超时或意外崩溃而中断，下一次直接重新运行脚本
       即可自动识别已完成进度并从断点继续（已生成且通过校验的 Spec 甚至无需重新调用模型）；
     - 全部完成后自动清理断点文件；如需放弃旧进度重新开始，可传 `--restart`。

常用示例：
  # 交互式完整初始化（默认调用 Gemini 4 Neon High + knowtree-curriculum 实时建树，支持断点续传）
  python3 scripts/init_skills.py

  # 非交互式：用 Gemini 4 Neon High 实时检索《线性代数》《CS336》与《概率论》并导出看板
  python3 scripts/init_skills.py --non-interactive --target all \\
      --education "研究生一年级" --major "计算机科学与技术" \\
      --la-rating 60 --cs336-rating 0 \\
      --course "概率论与数理统计:30:cold_start" \\
      --export-viz dashboard.html

  # 中断后显式断点续传（或直接重跑同一命令自动续传）
  python3 scripts/init_skills.py --resume

  # 离线快速模式（使用内置预设模板，不调用大模型）
  python3 scripts/init_skills.py --non-interactive --use-builtin --la-rating 60 --cs336-rating 0

  # 预演 / 查看完整状态（含未完成断点进度） / 卸载 Skills
  python3 scripts/init_skills.py --non-interactive --dry-run
  python3 scripts/init_skills.py --status
  python3 scripts/init_skills.py --uninstall
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SKILLS_SOURCE_DIR = REPO_ROOT / "skill"
CURRICULUM_SKILL_PATH = SKILLS_SOURCE_DIR / "knowtree-curriculum" / "SKILL.md"
DEFAULT_CURRICULUM_DIR = REPO_ROOT / "data" / "curriculum"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"

CHECKPOINT_FILENAME = ".init_state.json"
CHECKPOINT_SCHEMA_VERSION = "1.0"
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_PRINT_TIMEOUT = "15m"
DEFAULT_MAX_RETRIES = 2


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


from knowtree.models import (  # noqa: E402
    CeilingMode,
    Course,
    CourseOrigin,
    UserProfile,
)
from knowtree.scoring import (  # noqa: E402
    collect_leaves,
    resolve_initial_rating,
)
from knowtree.storage import (  # noqa: E402
    KnowTreeStore,
    atomic_write_json,
    resolve_data_dir,
)
from knowtree.templates import (  # noqa: E402
    CMU_11768_TEMPLATE,
    CS336_TEMPLATE,
    CourseTemplate,
    LEARN_CLAUDE_CODE_TEMPLATE,
    LINEAR_ALGEBRA_TEMPLATE,
    find_template,
    validate_and_build_course_spec,
)
from knowtree.viz import export_dashboard  # noqa: E402

# AgentRunner signature:
#   (prompt, spec_path, course_entry, model, data_dir) -> tuple[int, str, str]
AgentRunner = Callable[[str, Path, Mapping[str, Any], str, Path], tuple[int, str, str]]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Skill 发现与挂载逻辑
# ---------------------------------------------------------------------------


def get_preset_targets(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {
        "agents": home / ".agents" / "skills",
        "antigravity": home / ".gemini" / "config" / "skills",
        "claude": home / ".claude" / "skills",
    }


def discover_skills(skills_root: Path = SKILLS_SOURCE_DIR) -> list[Path]:
    """自动发现 `skill/*/SKILL.md` 对应的全部 Skill 目录。"""
    if not skills_root.exists():
        return []
    found: list[Path] = []
    for entry in sorted(skills_root.iterdir()):
        if entry.is_dir() and (entry / "SKILL.md").is_file():
            found.append(entry.resolve())
    return found


def resolve_target_dirs(
    targets: Sequence[str] | None,
    custom_dirs: Sequence[str] | None,
    *,
    home_dir: Path | None = None,
) -> list[Path]:
    presets = get_preset_targets(home_dir)
    resolved: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        expanded = p.expanduser()
        if expanded not in seen:
            seen.add(expanded)
            resolved.append(expanded)

    if custom_dirs:
        for raw in custom_dirs:
            _add(Path(raw))

    if targets:
        for raw in targets:
            for item in raw.split(","):
                key = item.strip().lower()
                if not key:
                    continue
                if key == "all":
                    for preset_path in presets.values():
                        _add(preset_path)
                elif key in presets:
                    _add(presets[key])
                else:
                    valid = ", ".join([*presets.keys(), "all"])
                    raise ValueError(f"未知目标 {key!r}，可选值：{valid}")
    elif not custom_dirs:
        _add(presets["agents"])

    return resolved


def install_skill(
    skill_src: Path,
    target_dir: Path,
    *,
    copy_mode: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> tuple[str, Path]:
    dest = target_dir / skill_src.name
    src_resolved = skill_src.resolve()

    if dest.is_symlink():
        try:
            if dest.resolve() == src_resolved and not copy_mode:
                return "already_linked", dest
        except OSError:
            pass
        if not force:
            return "skipped_conflict", dest
        if not dry_run:
            dest.unlink()
    elif dest.exists():
        if not force:
            return "skipped_conflict", dest
        if not dry_run:
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()

    if dry_run:
        return ("would_copy" if copy_mode else "would_link"), dest

    target_dir.mkdir(parents=True, exist_ok=True)
    if copy_mode:
        shutil.copytree(src_resolved, dest)
        return "copied", dest

    dest.symlink_to(src_resolved, target_is_directory=True)
    return "linked", dest


def uninstall_skill(
    skill_src: Path,
    target_dir: Path,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> tuple[str, Path]:
    dest = target_dir / skill_src.name
    src_resolved = skill_src.resolve()

    if not dest.exists() and not dest.is_symlink():
        return "not_found", dest

    if dest.is_symlink():
        points_to_us = False
        try:
            points_to_us = dest.resolve() == src_resolved
        except OSError:
            points_to_us = False
        if not points_to_us and not force:
            return "skipped_other", dest
        if dry_run:
            return "would_remove", dest
        dest.unlink()
        return "removed", dest

    if not force and not (dest / "SKILL.md").is_file():
        return "skipped_other", dest
    if dry_run:
        return "would_remove", dest
    if dest.is_dir():
        shutil.rmtree(dest)
    else:
        dest.unlink()
    return "removed", dest


# ---------------------------------------------------------------------------
# Antigravity CLI (agy) + Gemini 4 Neon (High) 课程大纲构建器
# ---------------------------------------------------------------------------


def find_agy_binary(
    explicit_bin: str | None = None,
    *,
    home_dir: Path | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> str | None:
    """定位本地 Antigravity CLI (`agy`) 可执行文件路径。"""
    if explicit_bin:
        cand = Path(explicit_bin).expanduser()
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
        found = which_fn(explicit_bin)
        if found:
            return found
        return None

    env_exe = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
    if env_exe and home_dir is None:
        cand = Path(env_exe).expanduser()
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)

    in_path = which_fn("agy")
    if in_path:
        return in_path

    home = home_dir if home_dir is not None else Path.home()
    for rel in (
        Path(".gemini") / "bin" / "agy",
        Path(".gemini") / "antigravity" / "bin" / "agy",
        Path(".local") / "bin" / "agy",
    ):
        cand = home / rel
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _parse_timeout_seconds(raw: str) -> float | None:
    text = raw.strip().lower()
    if not text or text in {"0", "0s", "0m"}:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(s|m|h)?", text)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2) or "s"
    if unit == "m":
        return val * 60.0
    if unit == "h":
        return val * 3600.0
    return val


def build_curriculum_prompt(
    *,
    course_entry: Mapping[str, Any],
    spec_path: Path,
    user: UserProfile,
    existing_disciplines: Sequence[str],
    skill_path: Path = CURRICULUM_SKILL_PATH,
    today_date: str | None = None,
    previous_error: str | None = None,
) -> str:
    """构造非交互式课程检索与防漂移建树 Prompt（供 Gemini 4 Neon High 执行）。"""
    resolved_today = today_date or datetime.now().strftime("%Y-%m-%d")
    current_year = resolved_today.split("-")[0]
    disciplines_hint = (
        ", ".join(existing_disciplines)
        if existing_disciplines
        else "数学基础, 计算机系统, 大模型与系统前沿（可按课程学科选用或新建简洁 4~8 字分类）"
    )
    stage_desc = (
        "已学基础课（冷启动置顶模式：origin='cold_start', ceiling_mode='full'）"
        if course_entry["origin"] == CourseOrigin.COLD_START.value
        else "正在/准备新学的课程（A2 遗忘曲线模式：origin='added', ceiling_mode='a2'）"
    )

    lines = [
        "你正在执行 KnowTree 的自动化课程大纲检索与建树任务（非交互模式，请勿向用户提问或停下来等待确认）。",
        "",
        f"1. 请先完整阅读本地 Skill 规范文件：`{skill_path}`，并严格遵守其中的全部防漂移约束。",
        "2. 课程目标与已由用户确认的锁定参数：",
        f"   - 课程名称：`{course_entry['name']}`",
        f"   - 建议 course_id：`{course_entry['course_id']}`（仅限小写 ASCII、数字与下划线）",
        f"   - 课程级 5 档初始自评（已锁定）：`{course_entry['initial_rating']}`",
        f"   - 学习阶段与模式（已锁定）：{stage_desc}",
        f"   - 学习者画像：{user.education} · {user.major}",
        f"   - 当前知识树已有学科分类（优先复用）：{disciplines_hint}",
        f"   - 当前日期：`{resolved_today}`（{current_year} 年）",
        "3. 执行要求：",
        f"   - **最新学期/版本优先（强制）**：必须先显式带上最新年份与 `latest` 关键词联网检索该课程**最新一期/最新年份**的官方主页、最新学期大纲（如 `{course_entry['name']} {current_year} syllabus`、`{course_entry['name']} spring {current_year}` / `fall {current_year}`、官方 GitHub 组织最新仓库或最新版教材目录），核实是否有更新一期课程（例如 CS336 需优先查找 2026 春季等最新学期官方内容，切勿直接停留在 2024/2025 等旧年份归档）；仅当确认最新年份尚未发布新大纲时，才回退到最近一期已发布版本。",
        "   - 在 `sources` 中填入 1~3 个最新一期权威来源的真实原始 `https://...` URL（严禁出现 `grounding-api-redirect` 等跳转链接）。",
        "   - **忠于课程官方目录优先（强制）**：若官网、官方仓库或权威教材有明确的官方章节/分节/主题目录（如 `s00`~`s20`、教材章目录、官方 Syllabus 主题单元），**必须按原课程的官方分节、编号前缀与先后顺序一一映射为 L3 模块**（最高支持 30 个 L3 模块、每模块 3~8 个 / 上限 12 个 L4 原子知识点、总计上限 200 个知识点），**严禁擅自把清晰官方目录强行压缩改写成少数几个 Agent 自行总结的大类**；仅剔除纯行政日程项（`Course Logistics`/`Midterm`/`Final Exam`/`Assignment`），并将纯日历前缀（`Week N`/`Lecture N`）替换为对应官方主题名。**只有在确实找不到明确官方目录时**，才允许由 Agent 自行归纳为 5~10 个概念模块。",
        "   - 所有 L4 知识点须跨模块 MECE 去重，单个知识点 <= 48 字，严禁在 `discipline`、`name`、`module.name`、`concept` 中出现 `/` 字符（`/` 为路径分隔符，请改用 `与`、`、` 或空格）。",
        f"   - 将严格符合 Skill 中 JSON Schema 的结构化课程大纲直接写入文件：`{spec_path}`（确保父目录存在，UTF-8 JSON 格式）。",
        "   - **不要**手动编辑 `courses/*.json` 或运行 `knowtree import-course`——调用脚本会在你写完结构化大纲文件后自动执行确定性校验与原子导入。",
        "   - 写入完成后，简短回复确认所采用的最新学期/版本、写入的文件路径与模块/知识点数量即可。",
    ]

    if previous_error:
        lines.extend(
            [
                "",
                "【上一次生成的 Spec 未通过 Python 确定性校验，请直接修复以下错误并覆盖写入同一文件】",
                f"校验报错：{previous_error}",
            ]
        )

    return "\n".join(lines)


def _extract_json_object_from_text(text: str) -> dict[str, Any] | None:
    """当 Agent 未写文件而是将 Spec JSON 直接输出到 stdout 时的兜底提取器。"""
    stripped = text.strip()
    if not stripped:
        return None
    # 1. 优先尝试 ```json ... ``` 代码块
    for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL):
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict) and "modules" in obj:
                return obj
        except json.JSONDecodeError:
            continue
    # 2. 尝试整体解析或提取首尾大括号
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict) and "modules" in obj:
            return obj
    except json.JSONDecodeError:
        pass
    first = stripped.find("{")
    last = stripped.rfind("}")
    if first != -1 and last > first:
        try:
            obj = json.loads(stripped[first : last + 1])
            if isinstance(obj, dict) and "modules" in obj:
                return obj
        except json.JSONDecodeError:
            return None
    return None


def _default_output(msg: str) -> None:
    print(msg, flush=True)


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _format_progress_bar(done: int, total: int, width: int = 10) -> str:
    if total <= 0:
        return "[" + "█" * width + "] 0/0 (100%)"
    ratio = min(1.0, max(0.0, done / total))
    filled = int(round(ratio * width))
    bar = "█" * filled + "░" * (width - filled)
    pct = int(round(ratio * 100))
    return f"[{bar}] {done}/{total} ({pct}%)"


def _shorten(text: str, limit: int = 58) -> str:
    clean = " ".join(text.strip().split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def format_stream_event(
    event: Mapping[str, Any],
    *,
    elapsed_sec: float,
    stats: dict[str, Any],
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    """解析 `agy --output-format stream-json` 的单条 NDJSON 事件。

    返回 `(permanent_line, next_phase, final_result)`：
    - `permanent_line`: 需要保留打印在终端上的单行中文进度日志（无则为 None）
    - `next_phase`: 更新等待动画（spinner）显示的当前阶段文案
    - `final_result`: 若为 `result` 事件，返回其 payload 字典
    """
    ts = _format_elapsed(elapsed_sec)
    ev_type = str(event.get("event", ""))

    if ev_type == "init":
        init_info = event.get("init") or {}
        model_name = str(init_info.get("model") or "")
        conv_id = str(event.get("conversation_id") or "")
        stats["conversation_id"] = conv_id
        short_id = conv_id[:8] if conv_id else ""
        id_suffix = f"（会话 {short_id}）" if short_id else ""
        return (
            f"    [{ts}] 🚀 已连接模型 {model_name}{id_suffix}",
            "模型正在阅读规范并规划检索...",
            None,
        )

    if ev_type == "step_update":
        upd = event.get("step_update") or {}
        step_type = str(upd.get("step_type") or "")
        state = str(upd.get("state") or "")

        if step_type == "tool":
            tool_name = str(upd.get("tool_name") or "")
            tool_info = upd.get("tool_info") or {}
            params = tool_info.get("parameters") or {}
            if not isinstance(params, Mapping):
                params = {}

            if state == "ACTIVE":
                stats["tool_calls"] = int(stats.get("tool_calls", 0)) + 1
                if tool_name in {"search_web", "web_search"}:
                    stats["searches"] = int(stats.get("searches", 0)) + 1
                    q = _shorten(str(params.get("query") or params.get("Query") or ""))
                    detail = f"：{q}" if q else ""
                    return (
                        f"    [{ts}] 🔎 联网检索{detail}",
                        f"正在检索权威课程大纲{detail}...",
                        None,
                    )
                if tool_name in {"read_file", "view_file"}:
                    raw_p = str(
                        params.get("Path")
                        or params.get("AbsolutePath")
                        or params.get("path")
                        or ""
                    )
                    base = Path(raw_p).name if raw_p else raw_p
                    detail = f"：{base}" if base else ""
                    return (
                        f"    [{ts}] 📖 读取文件{detail}",
                        f"正在阅读{detail or '本地文件'}...",
                        None,
                    )
                if tool_name in {"write_file", "write_to_file"}:
                    raw_p = str(
                        params.get("Path")
                        or params.get("TargetFile")
                        or params.get("path")
                        or ""
                    )
                    base = Path(raw_p).name if raw_p else raw_p
                    detail = f"：{base}" if base else ""
                    return (
                        f"    [{ts}] ✍️ 写入课程大纲 Spec{detail}",
                        f"正在写入{detail or 'Spec 文件'}...",
                        None,
                    )
                if tool_name in {
                    "edit_file",
                    "replace_file_content",
                    "multi_replace_file_content",
                }:
                    raw_p = str(
                        params.get("Path")
                        or params.get("TargetFile")
                        or params.get("path")
                        or ""
                    )
                    base = Path(raw_p).name if raw_p else raw_p
                    detail = f"：{base}" if base else ""
                    return (
                        f"    [{ts}] ✏️ 更新文件{detail}",
                        f"正在更新{detail or '文件'}...",
                        None,
                    )
                if tool_name in {"read_url_content", "open_browser_url"}:
                    url = _shorten(str(params.get("Url") or params.get("url") or ""))
                    detail = f"：{url}" if url else ""
                    return (
                        f"    [{ts}] 🌐 读取网页{detail}",
                        "正在解析权威网页内容...",
                        None,
                    )
                if tool_name == "run_command":
                    summary = _shorten(
                        str(
                            params.get("toolSummary")
                            or params.get("CommandLine")
                            or ""
                        )
                    )
                    detail = f"：{summary}" if summary else ""
                    return (
                        f"    [{ts}] ⚙️ 执行命令{detail}",
                        "正在执行辅助命令...",
                        None,
                    )
                return (
                    f"    [{ts}] 🔧 调用工具：{tool_name}",
                    f"正在执行 {tool_name}...",
                    None,
                )

            if state == "DONE":
                dur = upd.get("duration_seconds")
                dur_txt = f"（{float(dur):.1f}s）" if isinstance(dur, (int, float)) else ""
                if tool_name in {"write_file", "write_to_file"}:
                    return (
                        f"    [{ts}] ✓ Spec 文件已落盘{dur_txt}",
                        "正在收尾汇总...",
                        None,
                    )
                return (None, "正在整理检索结果并思考下一步...", None)

        if step_type == "agent_response" and state == "DONE":
            dur = upd.get("duration_seconds")
            usage = upd.get("usage") or {}
            thinking_tok = usage.get("thinking_tokens")
            if isinstance(dur, (int, float)) and dur >= 1.5:
                stats["turns"] = int(stats.get("turns", 0)) + 1
                tok_part = (
                    f"，思考 {int(thinking_tok):,} tokens"
                    if isinstance(thinking_tok, (int, float)) and thinking_tok > 0
                    else ""
                )
                return (
                    f"    [{ts}] 🧠 第 {stats['turns']} 轮思考完成（{float(dur):.1f}s{tok_part}）",
                    "正在规划下一步动作...",
                    None,
                )
            return (None, "正在生成输出...", None)

    if ev_type == "result":
        res = event.get("result") or {}
        if not isinstance(res, dict):
            res = {}
        dur = res.get("duration_seconds")
        dur_val = float(dur) if isinstance(dur, (int, float)) else elapsed_sec
        usage = res.get("usage") or {}
        parts = [f"耗时 {dur_val:.1f}s"]
        searches = int(stats.get("searches", 0))
        if searches > 0:
            parts.append(f"联网检索 {searches} 次")
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        thk_tok = usage.get("thinking_tokens")
        if isinstance(in_tok, (int, float)) and isinstance(out_tok, (int, float)):
            tok_s = f"输入 {int(in_tok):,} / 输出 {int(out_tok):,}"
            if isinstance(thk_tok, (int, float)) and thk_tok > 0:
                tok_s += f" / 思考 {int(thk_tok):,}"
            parts.append(f"{tok_s} tokens")
        status_str = str(res.get("status") or "SUCCESS")
        icon = "✅" if status_str.upper() == "SUCCESS" else "⚠️"
        return (
            f"    [{ts}] {icon} Agent 完成（{'｜'.join(parts)}）",
            None,
            res,
        )

    return (None, None, None)


_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _run_subprocess_streaming(
    cmd: Sequence[str],
    *,
    cwd: Path,
    timeout_sec: float | None,
    course_name: str,
    parse_stream_json: bool,
    output_fn: Callable[[str], None],
    use_tty_spinner: bool,
    heartbeat_interval_sec: float = 10.0,
) -> tuple[int, str, str]:
    """运行外部 Agent 进程并实时打印进度（支持 stream-json 事件解析 + 耗时动画/心跳）。"""
    proc = subprocess.Popen(
        list(cmd),
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None and proc.stderr is not None

    stdout_queue: queue.Queue[str | None] = queue.Queue()
    stderr_lines: list[str] = []

    def _read_stdout() -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                stdout_queue.put(line)
        finally:
            stdout_queue.put(None)

    def _read_stderr() -> None:
        for line in proc.stderr:  # type: ignore[union-attr]
            stderr_lines.append(line)

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    start_ts = time.monotonic()
    last_heartbeat_ts = start_ts
    spinner_idx = 0
    spinner_visible = False
    current_phase = f"正在启动会话并检索《{course_name}》..."
    raw_stdout_lines: list[str] = []
    final_response_text: str | None = None
    stats: dict[str, Any] = {"searches": 0, "tool_calls": 0, "turns": 0}

    def _clear_spinner() -> None:
        nonlocal spinner_visible
        if use_tty_spinner and spinner_visible:
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()
            spinner_visible = False

    def _emit_line(msg: str) -> None:
        _clear_spinner()
        output_fn(msg)

    def _render_spinner(elapsed: float) -> None:
        nonlocal spinner_idx, spinner_visible
        frame = _SPINNER_FRAMES[spinner_idx % len(_SPINNER_FRAMES)]
        spinner_idx += 1
        line = f"    {frame} [{_format_elapsed(elapsed)}] {current_phase}"
        sys.stdout.write("\r\x1b[2K" + line)
        sys.stdout.flush()
        spinner_visible = True

    try:
        stdout_done = False
        while not stdout_done:
            elapsed = time.monotonic() - start_ts
            if timeout_sec is not None and elapsed > timeout_sec:
                _clear_spinner()
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                raise TimeoutError(
                    f"Agent 执行超时（>{timeout_sec:.0f}s）：{' '.join(cmd[:4])}"
                )

            try:
                item = stdout_queue.get(timeout=0.15)
            except queue.Empty:
                now = time.monotonic()
                elapsed = now - start_ts
                if use_tty_spinner:
                    _render_spinner(elapsed)
                elif now - last_heartbeat_ts >= heartbeat_interval_sec:
                    last_heartbeat_ts = now
                    _emit_line(f"    [{_format_elapsed(elapsed)}] ⏳ {current_phase}")
                continue

            if item is None:
                stdout_done = True
                break

            raw_stdout_lines.append(item)
            if parse_stream_json:
                stripped = item.strip()
                if stripped.startswith("{"):
                    try:
                        event = json.loads(stripped)
                    except json.JSONDecodeError:
                        event = None
                    if isinstance(event, dict) and "event" in event:
                        perm_line, next_phase, res_payload = format_stream_event(
                            event,
                            elapsed_sec=time.monotonic() - start_ts,
                            stats=stats,
                        )
                        if next_phase:
                            current_phase = next_phase
                        if perm_line:
                            last_heartbeat_ts = time.monotonic()
                            _emit_line(perm_line)
                        if res_payload is not None and isinstance(
                            res_payload.get("response"), str
                        ):
                            final_response_text = res_payload["response"]
                        continue

        _clear_spinner()
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        rc = proc.wait()
        stdout_result = (
            final_response_text
            if final_response_text is not None
            else "".join(raw_stdout_lines)
        )
        return rc, stdout_result, "".join(stderr_lines)
    except BaseException:
        _clear_spinner()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise


def make_agy_runner(
    *,
    agy_bin: str,
    print_timeout: str = DEFAULT_PRINT_TIMEOUT,
    cwd: Path = REPO_ROOT,
    output_fn: Callable[[str], None] = _default_output,
    use_tty_spinner: bool | None = None,
) -> AgentRunner:
    """构造基于 Antigravity CLI (`agy`) 的默认 AgentRunner（支持实时 stream-json 进度流）。"""
    timeout_sec = _parse_timeout_seconds(print_timeout)
    # 给 Python subprocess 多留 30 秒缓冲，优先由 agy 自身 --print-timeout 收尾
    hard_timeout = (timeout_sec + 30.0) if timeout_sec is not None else None
    tty_enabled = (
        (output_fn is _default_output and sys.stdout.isatty())
        if use_tty_spinner is None
        else use_tty_spinner
    )

    def _runner(
        prompt: str,
        spec_path: Path,
        course_entry: Mapping[str, Any],
        model: str,
        data_dir: Path,
    ) -> tuple[int, str, str]:
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        add_dirs: list[str] = []
        for d in (data_dir.resolve(), spec_path.parent.resolve()):
            ds = str(d)
            if ds not in add_dirs:
                add_dirs.append(ds)
        cmd = [
            agy_bin,
            "--model",
            model,
            "--mode",
            "accept-edits",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--print-timeout",
            print_timeout,
        ]
        for ds in add_dirs:
            cmd.extend(["--add-dir", ds])
        cmd.extend(["-p", prompt])
        return _run_subprocess_streaming(
            cmd,
            cwd=cwd,
            timeout_sec=hard_timeout,
            course_name=str(course_entry["name"]),
            parse_stream_json=True,
            output_fn=output_fn,
            use_tty_spinner=tty_enabled,
        )

    return _runner


def make_custom_cmd_runner(
    cmd_template: str,
    *,
    print_timeout: str = DEFAULT_PRINT_TIMEOUT,
    cwd: Path = REPO_ROOT,
    output_fn: Callable[[str], None] = _default_output,
    use_tty_spinner: bool | None = None,
) -> AgentRunner:
    """构造基于自定义命令模板（`--agent-cmd`）的 AgentRunner。

    支持占位符：`{model}`, `{prompt_file}`, `{spec_path}`, `{course_name}`, `{course_id}`, `{data_dir}`。
    """
    timeout_sec = _parse_timeout_seconds(print_timeout)
    tty_enabled = (
        (output_fn is _default_output and sys.stdout.isatty())
        if use_tty_spinner is None
        else use_tty_spinner
    )

    def _runner(
        prompt: str,
        spec_path: Path,
        course_entry: Mapping[str, Any],
        model: str,
        data_dir: Path,
    ) -> tuple[int, str, str]:
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_file = spec_path.parent / f".{course_entry['course_id']}_prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        rendered = cmd_template.format(
            model=model,
            prompt_file=str(prompt_file),
            spec_path=str(spec_path),
            course_name=str(course_entry["name"]),
            course_id=str(course_entry["course_id"]),
            data_dir=str(data_dir),
        )
        cmd = shlex.split(rendered)
        try:
            return _run_subprocess_streaming(
                cmd,
                cwd=cwd,
                timeout_sec=timeout_sec,
                course_name=str(course_entry["name"]),
                parse_stream_json=False,
                output_fn=output_fn,
                use_tty_spinner=tty_enabled,
            )
        finally:
            if prompt_file.exists():
                try:
                    prompt_file.unlink()
                except OSError:
                    pass

    return _runner


def _validate_agent_spec_file(
    spec_path: Path,
    course_entry: Mapping[str, Any],
    *,
    require_sources: bool = True,
) -> tuple[dict[str, Any], Course]:
    """加载并严格校验 Spec JSON，返回归一化 dict 与构建后的 Course。"""
    if not spec_path.is_file():
        raise ValueError(f"Spec 文件未生成：{spec_path}")
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Spec JSON 根节点必须是对象")

    course = validate_and_build_course_spec(
        raw,
        rating_override=course_entry["initial_rating"],
        origin_override=course_entry["origin"],
        ceiling_mode_override=course_entry["ceiling_mode"],
    )
    if require_sources and not course.sources:
        raise ValueError(
            "Agent 检索生成的 Spec 必须包含至少 1 条权威参考来源 URL（`sources` 不能为空）"
        )
    return raw, course


# ---------------------------------------------------------------------------
# 断点续传状态机（<data_dir>/.init_state.json）
# ---------------------------------------------------------------------------


def checkpoint_path(data_dir: Path) -> Path:
    return data_dir / CHECKPOINT_FILENAME


def load_checkpoint(data_dir: Path) -> dict[str, Any] | None:
    path = checkpoint_path(data_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("status") == "completed":
        return None
    return data


def save_checkpoint(data_dir: Path, state: dict[str, Any]) -> Path:
    state["updated_at"] = _now_iso()
    path = checkpoint_path(data_dir)
    atomic_write_json(path, state)
    return path


def clear_checkpoint(data_dir: Path) -> None:
    path = checkpoint_path(data_dir)
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def reconcile_checkpoint_state(state: dict[str, Any], store: KnowTreeStore) -> list[str]:
    """将断点记录与磁盘上的真实产物对齐，返回人类可读的对账日志。"""
    notes: list[str] = []
    steps = state.setdefault("steps", {})

    if steps.get("config_initialized") and not store.config_path.is_file():
        steps["config_initialized"] = False
        notes.append("检测到 config.json 缺失，将重新写入用户画像。")

    for entry in state.get("courses", []):
        cid = str(entry.get("course_id", ""))
        status = str(entry.get("status", "pending"))
        spec_str = entry.get("spec_path")
        spec_p = Path(spec_str) if spec_str else None
        course_exists = bool(cid) and store.course_path(cid).is_file()

        if status == "imported" and not course_exists:
            if spec_p and spec_p.is_file():
                try:
                    _validate_agent_spec_file(
                        spec_p,
                        entry,
                        require_sources=(entry.get("source_kind") == "agent"),
                    )
                    entry["status"] = "spec_ready"
                    notes.append(f"课程《{entry['name']}》JSON 缺失，将复用已有 Spec 重新导入。")
                    continue
                except Exception:
                    pass
            entry["status"] = "pending"
            notes.append(f"课程《{entry['name']}》JSON 缺失，将重新构建。")
        elif status in {"pending", "researching", "failed"}:
            if course_exists and status != "pending":
                entry["status"] = "imported"
                entry["last_error"] = None
                notes.append(f"课程《{entry['name']}》在磁盘已导入完成，自动标记为已完成。")
            elif (
                entry.get("source_kind") == "agent"
                and spec_p is not None
                and spec_p.is_file()
            ):
                try:
                    _validate_agent_spec_file(spec_p, entry, require_sources=True)
                    entry["status"] = "spec_ready"
                    entry["last_error"] = None
                    notes.append(
                        f"课程《{entry['name']}》已有校验通过的 Spec 文件，跳过重复模型调用，直接导入。"
                    )
                except Exception:
                    pass

    export_viz = state.get("export_viz")
    if steps.get("viz_exported") and export_viz and not Path(export_viz).is_file():
        steps["viz_exported"] = False
        notes.append("检测到目标看板 HTML 不存在，将重新导出。")

    return notes


def format_checkpoint_summary(state: Mapping[str, Any], data_dir: Path) -> list[str]:
    steps = state.get("steps", {})
    user_raw = state.get("user", {})
    topics = user_raw.get("focus_topics") or []
    topics_txt = " / ".join(topics) if topics else "无"
    lines = [
        f"进度文件：{checkpoint_path(data_dir)}",
        f"构建模式：{state.get('mode', 'agent')}"
        + (f"（模型：{state.get('model')}）" if state.get("mode") == "agent" else ""),
        f"用户画像：{user_raw.get('education', '')} · {user_raw.get('major', '')} · 主攻：{topics_txt}",
        f"  [{'✓' if steps.get('skills_mounted') else ' '}] 挂载 Agent Skills",
        f"  [{'✓' if steps.get('config_initialized') else ' '}] 写入用户画像 config.json",
    ]
    status_icons = {
        "imported": "✓",
        "spec_ready": "◐",
        "researching": "…",
        "failed": "!",
        "pending": " ",
    }
    status_labels = {
        "imported": "已导入知识树",
        "spec_ready": "Spec 已就绪（待导入）",
        "researching": "上次检索中断（将续传）",
        "failed": "上次失败（将重试）",
        "pending": "待处理",
    }
    for entry in state.get("courses", []):
        st = str(entry.get("status", "pending"))
        icon = status_icons.get(st, " ")
        label = status_labels.get(st, st)
        err_suffix = f"｜上次错误: {entry['last_error']}" if entry.get("last_error") else ""
        lines.append(
            f"  [{icon}] 《{entry['name']}》({entry['course_id']}) — {label}{err_suffix}"
        )
    if state.get("export_viz"):
        lines.append(
            f"  [{'✓' if steps.get('viz_exported') else ' '}] 导出可视化看板：{state['export_viz']}"
        )
    return lines


# ---------------------------------------------------------------------------
# 课程计划收集（交互 / 非交互 / 配置文件）
# ---------------------------------------------------------------------------


def _split_csv(raw: str) -> list[str]:
    return [
        part.strip()
        for part in raw.replace("，", ",").split(",")
        if part.strip()
    ]


def _parse_course_arg(raw: str) -> tuple[str, int, CourseOrigin, CeilingMode]:
    """解析 `--course "课程名[:评分[:cold_start|added]]"`。"""
    parts = [p.strip() for p in raw.split(":")]
    name = parts[0]
    if not name:
        raise ValueError(f"无效的 --course 参数：{raw!r}（课程名不能为空）")
    if "/" in name:
        raise ValueError(f"课程名 {name!r} 不能包含 '/'")

    rating = 0
    if len(parts) >= 2 and parts[1]:
        rating = resolve_initial_rating(parts[1])

    tpl = find_template(name)
    default_origin = tpl.default_origin if tpl is not None else CourseOrigin.ADDED
    if len(parts) >= 3 and parts[2]:
        mode_token = parts[2].lower()
        if mode_token in {"cold_start", "cold", "full", "foundation"}:
            origin = CourseOrigin.COLD_START
        elif mode_token in {"added", "new", "a2", "elective"}:
            origin = CourseOrigin.ADDED
        else:
            raise ValueError(
                f"无效的课程模式 {parts[2]!r}，可选：cold_start（或 full）/ added（或 a2）"
            )
    else:
        origin = default_origin

    ceiling_mode = (
        CeilingMode.FULL if origin == CourseOrigin.COLD_START else CeilingMode.A2
    )
    return name, rating, origin, ceiling_mode


def _prompt_rating(
    course_label: str,
    default_score: int,
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> int:
    while True:
        raw = input_fn(
            f"  - {course_label} 课程级自评 [0/10/30/60/90，默认 {default_score}]: "
        ).strip()
        if not raw:
            return default_score
        try:
            return resolve_initial_rating(raw)
        except (ValueError, TypeError):
            output_fn(
                "    无效输入：仅接受 0/10/30/60/90 或 没有印象/略有印象/较为了解/熟悉/掌握（不开放 100/精通）。"
            )


def _ascii_course_id(name: str) -> str:
    """为任意课程名生成安全、纯 ASCII 的建议 course_id（用于 data/curriculum 文件名与初始计划）。"""
    ascii_part = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if ascii_part:
        return ascii_part[:48]
    # 纯中文/非 ASCII 课程名：用稳定短哈希作为占位 ID，Agent 检索后可替换为语义化 ASCII snake_case
    import hashlib

    digest = hashlib.sha1(name.strip().encode("utf-8")).hexdigest()[:8]
    return f"course_{digest}"


def _make_course_plan_entry(
    *,
    name: str,
    rating: int,
    origin: CourseOrigin,
    ceiling_mode: CeilingMode,
    source_kind: str,
    curriculum_dir: Path,
    course_id: str | None = None,
    spec_path: Path | None = None,
    template_id: str | None = None,
) -> dict[str, Any]:
    tpl = find_template(course_id or name)
    resolved_cid = (
        course_id
        or (tpl.course_id if tpl is not None else _ascii_course_id(name))
    )
    resolved_spec = (
        str(spec_path.expanduser().resolve())
        if spec_path is not None
        else (
            str((curriculum_dir / f"{resolved_cid}.json").resolve())
            if source_kind == "agent"
            else None
        )
    )
    return {
        "name": name,
        "course_id": resolved_cid,
        "origin": origin.value,
        "ceiling_mode": ceiling_mode.value,
        "initial_rating": rating,
        "source_kind": source_kind,  # "agent" | "builtin" | "extra_spec"
        "template_id": template_id or (tpl.course_id if tpl is not None else None),
        "spec_path": resolved_spec,
        "status": "pending",
        "attempts": 0,
        "last_error": None,
        "updated_at": _now_iso(),
    }


def _collect_extra_spec_entries(
    spec_paths: Sequence[str],
    *,
    curriculum_dir: Path,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw_path in spec_paths:
        spec_p = Path(raw_path).expanduser().resolve()
        if not spec_p.is_file():
            raise ValueError(f"课程 Spec 文件不存在：{spec_p}")
        spec_data = json.loads(spec_p.read_text(encoding="utf-8"))
        course = validate_and_build_course_spec(spec_data)
        entries.append(
            _make_course_plan_entry(
                name=course.name,
                course_id=course.course_id,
                rating=course.initial_rating,
                origin=course.origin,
                ceiling_mode=course.ceiling_mode,
                source_kind="extra_spec",
                curriculum_dir=curriculum_dir,
                spec_path=spec_p,
            )
        )
    return entries


def _build_plan_from_config_file(
    cfg_path: Path,
    *,
    curriculum_dir: Path,
    use_builtin: bool,
) -> tuple[UserProfile, list[dict[str, Any]]]:
    if not cfg_path.is_file():
        raise ValueError(f"初始化配置文件不存在：{cfg_path}")
    raw: dict[str, Any] = json.loads(cfg_path.read_text(encoding="utf-8"))
    user = UserProfile.from_dict(raw["user"])
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for item in raw.get("courses", []):
        rating = resolve_initial_rating(item.get("rating", item.get("initial_rating", 0)))
        lookup = str(item.get("course_id") or item.get("name") or "")
        tpl = find_template(lookup) if lookup else None

        if "modules" in item:
            # 配置文件内直接带了完整大纲 -> 写入 curriculum/ 后按 extra_spec 校验导入
            course = validate_and_build_course_spec(item, rating_override=rating)
            spec_out = curriculum_dir / f"{course.course_id}.json"
            atomic_write_json(spec_out, item)
            entry = _make_course_plan_entry(
                name=course.name,
                course_id=course.course_id,
                rating=course.initial_rating,
                origin=course.origin,
                ceiling_mode=course.ceiling_mode,
                source_kind="extra_spec",
                curriculum_dir=curriculum_dir,
                spec_path=spec_out,
            )
        else:
            name = str(item.get("name") or (tpl.name if tpl else "")).strip()
            if not name:
                raise ValueError("配置文件中课程项缺少 name")
            origin = CourseOrigin(
                item.get(
                    "origin",
                    tpl.default_origin.value if tpl else CourseOrigin.ADDED.value,
                )
            )
            ceiling_mode = CeilingMode(
                item.get(
                    "ceiling_mode",
                    CeilingMode.FULL.value
                    if origin == CourseOrigin.COLD_START
                    else CeilingMode.A2.value,
                )
            )
            source_kind = "builtin" if (use_builtin and tpl is not None) else "agent"
            entry = _make_course_plan_entry(
                name=name,
                course_id=item.get("course_id") or (tpl.course_id if tpl else None),
                rating=rating,
                origin=origin,
                ceiling_mode=ceiling_mode,
                source_kind=source_kind,
                curriculum_dir=curriculum_dir,
                template_id=tpl.course_id if tpl else None,
            )

        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])

    for extra in _collect_extra_spec_entries(
        raw.get("extra_specs", []), curriculum_dir=curriculum_dir
    ):
        if extra["course_id"] not in seen_ids:
            entries.append(extra)
            seen_ids.add(extra["course_id"])

    return user, entries


def collect_init_plan(
    args: argparse.Namespace,
    *,
    curriculum_dir: Path,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[UserProfile, list[dict[str, Any]]]:
    """收集用户画像与待构建课程计划列表（支持配置文件、非交互参数或交互向导）。"""
    use_builtin = bool(args.use_builtin)

    if args.config:
        user, entries = _build_plan_from_config_file(
            Path(args.config).expanduser(),
            curriculum_dir=curriculum_dir,
            use_builtin=use_builtin,
        )
        seen_ids = {e["course_id"] for e in entries}
        for raw_c in args.courses or []:
            c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
            tpl = find_template(c_name)
            entry = _make_course_plan_entry(
                name=c_name,
                rating=c_rating,
                origin=c_origin,
                ceiling_mode=c_mode,
                source_kind="builtin" if (use_builtin and tpl is not None) else "agent",
                curriculum_dir=curriculum_dir,
            )
            if entry["course_id"] not in seen_ids:
                entries.append(entry)
                seen_ids.add(entry["course_id"])
        for extra in _collect_extra_spec_entries(
            args.extra_specs or [], curriculum_dir=curriculum_dir
        ):
            if extra["course_id"] not in seen_ids:
                entries.append(extra)
                seen_ids.add(extra["course_id"])
        return user, entries

    if args.non_interactive:
        focus_topics: list[str] = []
        if not args.no_cs336:
            focus_topics.append(CS336_TEMPLATE.name)
        if not args.no_lcc:
            focus_topics.append(LEARN_CLAUDE_CODE_TEMPLATE.name)
        if not args.no_cmu11768:
            focus_topics.append(CMU_11768_TEMPLATE.name)
        if args.focus_topics:
            for t in _split_csv(args.focus_topics):
                if t not in focus_topics:
                    focus_topics.append(t)

        user = UserProfile(
            education=(args.education or "研究生一年级").strip(),
            major=(args.major or "计算机科学与技术").strip(),
            focus_topics=focus_topics,
        )
        entries = []
        seen_ids = set()

        if not args.no_la:
            la_rating = resolve_initial_rating(
                args.la_rating if args.la_rating is not None else 60
            )
            e_la = _make_course_plan_entry(
                name=LINEAR_ALGEBRA_TEMPLATE.name,
                course_id=LINEAR_ALGEBRA_TEMPLATE.course_id,
                rating=la_rating,
                origin=CourseOrigin.COLD_START,
                ceiling_mode=CeilingMode.FULL,
                source_kind="builtin" if use_builtin else "agent",
                curriculum_dir=curriculum_dir,
                template_id=LINEAR_ALGEBRA_TEMPLATE.course_id,
            )
            entries.append(e_la)
            seen_ids.add(e_la["course_id"])

        if not args.no_cs336:
            cs_rating = resolve_initial_rating(
                args.cs336_rating if args.cs336_rating is not None else 0
            )
            e_cs = _make_course_plan_entry(
                name=CS336_TEMPLATE.name,
                course_id=CS336_TEMPLATE.course_id,
                rating=cs_rating,
                origin=CourseOrigin.ADDED,
                ceiling_mode=CeilingMode.A2,
                source_kind="builtin" if use_builtin else "agent",
                curriculum_dir=curriculum_dir,
                template_id=CS336_TEMPLATE.course_id,
            )
            entries.append(e_cs)
            seen_ids.add(e_cs["course_id"])

        if not args.no_lcc:
            lcc_rating = resolve_initial_rating(
                args.lcc_rating if args.lcc_rating is not None else 0
            )
            e_lcc = _make_course_plan_entry(
                name=LEARN_CLAUDE_CODE_TEMPLATE.name,
                course_id=LEARN_CLAUDE_CODE_TEMPLATE.course_id,
                rating=lcc_rating,
                origin=CourseOrigin.ADDED,
                ceiling_mode=CeilingMode.A2,
                source_kind="builtin" if use_builtin else "agent",
                curriculum_dir=curriculum_dir,
                template_id=LEARN_CLAUDE_CODE_TEMPLATE.course_id,
            )
            entries.append(e_lcc)
            seen_ids.add(e_lcc["course_id"])

        if not args.no_cmu11768:
            cmu_rating = resolve_initial_rating(
                args.cmu11768_rating if args.cmu11768_rating is not None else 0
            )
            e_cmu = _make_course_plan_entry(
                name=CMU_11768_TEMPLATE.name,
                course_id=CMU_11768_TEMPLATE.course_id,
                rating=cmu_rating,
                origin=CourseOrigin.ADDED,
                ceiling_mode=CeilingMode.A2,
                source_kind="builtin" if use_builtin else "agent",
                curriculum_dir=curriculum_dir,
                template_id=CMU_11768_TEMPLATE.course_id,
            )
            entries.append(e_cmu)
            seen_ids.add(e_cmu["course_id"])

        for raw_c in args.courses or []:
            c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
            tpl = find_template(c_name)
            entry = _make_course_plan_entry(
                name=c_name,
                rating=c_rating,
                origin=c_origin,
                ceiling_mode=c_mode,
                source_kind="builtin" if (use_builtin and tpl is not None) else "agent",
                curriculum_dir=curriculum_dir,
            )
            if entry["course_id"] not in seen_ids:
                entries.append(entry)
                seen_ids.add(entry["course_id"])

        for extra in _collect_extra_spec_entries(
            args.extra_specs or [], curriculum_dir=curriculum_dir
        ):
            if extra["course_id"] not in seen_ids:
                entries.append(extra)
                seen_ids.add(extra["course_id"])

        return user, entries

    # 交互式向导
    mode_desc = (
        "离线内置预设模板模式"
        if use_builtin
        else f"Agent 实时联网检索建树模式（模型：{args.model} + knowtree-curriculum）"
    )
    output_fn(f"\n=== 步骤 2/3：用户信息记录与课程选择（{mode_desc}） ===")
    education = (
        input_fn(f"1. 学历/阶段 [默认: {args.education or '研究生一年级'}]: ").strip()
        or (args.education or "研究生一年级")
    )
    major = (
        input_fn(f"2. 专业/方向 [默认: {args.major or '计算机科学与技术'}]: ").strip()
        or (args.major or "计算机科学与技术")
    )

    pending_selections: list[tuple[str, str | None, CourseOrigin, CeilingMode, int, str]] = []
    if not args.no_la:
        la_ans = input_fn(
            "3. 是否加载冷启动基础课《线性代数》（已学基础课 / full 模式）？[Y/n]: "
        ).strip().lower()
        if la_ans not in {"n", "no"}:
            pending_selections.append(
                (
                    LINEAR_ALGEBRA_TEMPLATE.name,
                    LINEAR_ALGEBRA_TEMPLATE.course_id,
                    CourseOrigin.COLD_START,
                    CeilingMode.FULL,
                    60,
                    "builtin" if use_builtin else "agent",
                )
            )

    focus_topics: list[str] = []
    if not args.no_cs336:
        cs_ans = input_fn(
            "4. 是否加载自选前沿课《CS336》（新学课程 / a2 遗忘曲线模式）？[Y/n]: "
        ).strip().lower()
        if cs_ans not in {"n", "no"}:
            pending_selections.append(
                (
                    CS336_TEMPLATE.name,
                    CS336_TEMPLATE.course_id,
                    CourseOrigin.ADDED,
                    CeilingMode.A2,
                    0,
                    "builtin" if use_builtin else "agent",
                )
            )
            focus_topics.append(CS336_TEMPLATE.name)

    if not args.no_lcc:
        lcc_ans = input_fn(
            "5. 是否加载自选前沿课《Learn Claude Code》（新学课程 / a2 遗忘曲线模式）？[Y/n]: "
        ).strip().lower()
        if lcc_ans not in {"n", "no"}:
            pending_selections.append(
                (
                    LEARN_CLAUDE_CODE_TEMPLATE.name,
                    LEARN_CLAUDE_CODE_TEMPLATE.course_id,
                    CourseOrigin.ADDED,
                    CeilingMode.A2,
                    0,
                    "builtin" if use_builtin else "agent",
                )
            )
            focus_topics.append(LEARN_CLAUDE_CODE_TEMPLATE.name)

    if not args.no_cmu11768:
        cmu_ans = input_fn(
            "6. 是否加载自选前沿课《CMU 11-768》（AI Agents，新学课程 / a2 遗忘曲线模式）？[Y/n]: "
        ).strip().lower()
        if cmu_ans not in {"n", "no"}:
            pending_selections.append(
                (
                    CMU_11768_TEMPLATE.name,
                    CMU_11768_TEMPLATE.course_id,
                    CourseOrigin.ADDED,
                    CeilingMode.A2,
                    0,
                    "builtin" if use_builtin else "agent",
                )
            )
            focus_topics.append(CMU_11768_TEMPLATE.name)

    if not use_builtin:
        raw_extra_courses = input_fn(
            "7. 是否还要用 Neon High 动态检索建树其他课程（逗号分隔课程名，如 概率论, MIT 6.S081，留空跳过）: "
        ).strip()
        for cname in _split_csv(raw_extra_courses):
            if "/" in cname:
                output_fn(f"    跳过含非法字符 '/' 的课程名：{cname}")
                continue
            stage_ans = input_fn(
                f"   - 《{cname}》是以前学过的基础课（full）还是正在/准备新学的课（a2）？[默认: 新学 a2，输入 full 切换]: "
            ).strip().lower()
            if stage_ans in {"full", "cold", "cold_start", "基础", "已学"}:
                c_origin, c_mode, c_def = CourseOrigin.COLD_START, CeilingMode.FULL, 30
            else:
                c_origin, c_mode, c_def = CourseOrigin.ADDED, CeilingMode.A2, 0
            pending_selections.append((cname, None, c_origin, c_mode, c_def, "agent"))

    for raw_c in args.courses or []:
        c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
        tpl = find_template(c_name)
        pending_selections.append(
            (
                c_name,
                tpl.course_id if tpl else None,
                c_origin,
                c_mode,
                c_rating,
                "builtin" if (use_builtin and tpl is not None) else "agent",
            )
        )

    raw_topics = input_fn(
        "8. 其他关注专题标签（逗号分隔，仅记录于用户画像，留空跳过）: "
    ).strip()
    for t in _split_csv(raw_topics):
        if t not in focus_topics:
            focus_topics.append(t)

    extra_entries = _collect_extra_spec_entries(
        args.extra_specs or [], curriculum_dir=curriculum_dir
    )

    entries = []
    seen_ids = set()
    if pending_selections:
        output_fn(
            "\n请对已选课程逐门进行 5 档自评（仅课程级，不开放 100/精通）：\n"
            "  0=没有印象 | 10=略有印象 | 30=较为了解 | 60=熟悉 | 90=掌握"
        )
    for cname, cid, origin, cmode, default_score, src_kind in pending_selections:
        mode_tag = "冷启动/full" if origin == CourseOrigin.COLD_START else "自选/a2"
        rating = _prompt_rating(
            f"《{cname}》({mode_tag})",
            default_score,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        entry = _make_course_plan_entry(
            name=cname,
            course_id=cid,
            rating=rating,
            origin=origin,
            ceiling_mode=cmode,
            source_kind=src_kind,
            curriculum_dir=curriculum_dir,
        )
        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])

    for extra in extra_entries:
        if extra["course_id"] not in seen_ids:
            entries.append(extra)
            seen_ids.add(extra["course_id"])

    user = UserProfile(education=education, major=major, focus_topics=focus_topics)
    return user, entries


# ---------------------------------------------------------------------------
# 单门课程构建与导入执行器（支持自动重试与断点落盘）
# ---------------------------------------------------------------------------


def _import_single_course(
    entry: dict[str, Any],
    *,
    store: KnowTreeStore,
    user: UserProfile,
    model: str,
    init_date: str | None,
    max_retries: int,
    agent_runner: AgentRunner | None,
    skill_path: Path,
    output_fn: Callable[[str], None],
    on_state_change: Callable[[], None],
    index_label: str,
) -> Course:
    """执行单门课程的数据加载/检索、确定性校验与原子入库。"""
    source_kind = str(entry.get("source_kind", "agent"))
    rating = resolve_initial_rating(entry["initial_rating"])
    origin = CourseOrigin(entry["origin"])
    ceiling_mode = CeilingMode(entry["ceiling_mode"])

    # --- 1. 离线内置模板 ---
    if source_kind == "builtin":
        tpl = find_template(str(entry.get("template_id") or entry["course_id"] or entry["name"]))
        if tpl is None:
            raise ValueError(f"未找到内置模板：{entry['name']}（请去掉 --use-builtin 使用 Agent 检索）")
        output_fn(f"  {index_label} [内置模板] 正在导入《{tpl.name}》...")
        course = store.add_course(
            course_id=tpl.course_id,
            discipline=tpl.discipline,
            name=tpl.name,
            initial_rating=rating,
            modules=[
                {"id": m.id, "name": m.name, "concepts": list(m.concepts)}
                for m in tpl.modules
            ],
            origin=origin,
            ceiling_mode=ceiling_mode,
            sources=tpl.sources,
            force=True,
            today=init_date,
        )
        entry["course_id"] = course.course_id
        entry["status"] = "imported"
        entry["last_error"] = None
        entry["updated_at"] = _now_iso()
        on_state_change()
        return course

    # --- 2. 外部 Spec 文件 ---
    if source_kind == "extra_spec":
        spec_p = Path(str(entry["spec_path"]))
        output_fn(f"  {index_label} [Spec 导入] 正在导入《{entry['name']}》({spec_p})...")
        spec_data, _ = _validate_agent_spec_file(spec_p, entry, require_sources=False)
        course = store.import_course_spec(
            spec_data,
            rating_override=rating,
            origin_override=origin,
            ceiling_mode_override=ceiling_mode,
            force=True,
            today=init_date,
        )
        entry["course_id"] = course.course_id
        entry["status"] = "imported"
        entry["last_error"] = None
        entry["updated_at"] = _now_iso()
        on_state_change()
        return course

    # --- 3. Agent 实时联网检索（Gemini 4 Neon High + knowtree-curriculum） ---
    spec_p = Path(str(entry["spec_path"]))
    spec_data: dict[str, Any] | None = None

    # 若断点恢复时 Spec 已就绪并通过校验，直接跳过模型调用进入入库
    if entry.get("status") == "spec_ready" and spec_p.is_file():
        try:
            spec_data, _ = _validate_agent_spec_file(spec_p, entry, require_sources=True)
            output_fn(f"  {index_label} [断点复用 Spec] 《{entry['name']}》直接校验导入...")
        except Exception:
            spec_data = None

    if spec_data is None:
        if agent_runner is None:
            raise RuntimeError(
                "未检测到可用的 Antigravity CLI (`agy`)。请确认已安装 `agy`，"
                "或通过 `--agy-bin` / `--agent-cmd` 指定执行器，或传 `--use-builtin` 切换离线模板模式。"
            )

        existing_disciplines = sorted({c.discipline for c in store.list_courses()})
        total_attempts = max(1, max_retries + 1)
        last_err: str | None = None

        for attempt in range(1, total_attempts + 1):
            entry["status"] = "researching"
            entry["attempts"] = int(entry.get("attempts", 0)) + 1
            entry["updated_at"] = _now_iso()
            on_state_change()

            retry_tag = f"（第 {attempt}/{total_attempts} 次尝试）" if attempt > 1 else ""
            output_fn(
                f"  {index_label} [Agent:{model}] 正在配合 knowtree-curriculum 检索并构建《{entry['name']}》{retry_tag}..."
            )
            prompt = build_curriculum_prompt(
                course_entry=entry,
                spec_path=spec_p,
                user=user,
                existing_disciplines=existing_disciplines,
                skill_path=skill_path,
                today_date=init_date,
                previous_error=last_err,
            )

            exit_code, stdout, stderr = agent_runner(
                prompt, spec_p, entry, model, store.data_dir
            )
            if exit_code != 0:
                snippet = (stderr or stdout).strip().splitlines()
                tail = snippet[-1] if snippet else f"exit code {exit_code}"
                last_err = f"Agent 返回非零退出码 ({exit_code}): {tail}"
                entry["last_error"] = last_err
                entry["updated_at"] = _now_iso()
                on_state_change()
                if attempt < total_attempts:
                    output_fn(f"    ! {last_err}，准备自动重试...")
                    continue
                raise RuntimeError(last_err)

            # 若 Agent 直接把 JSON 输出在 stdout 而未写文件，则兜底提取并落盘
            if not spec_p.is_file():
                extracted = _extract_json_object_from_text(stdout)
                if extracted is not None:
                    atomic_write_json(spec_p, extracted)

            try:
                spec_data, _ = _validate_agent_spec_file(
                    spec_p, entry, require_sources=True
                )
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                last_err = f"Spec 校验失败：{exc}"
                entry["last_error"] = last_err
                entry["updated_at"] = _now_iso()
                on_state_change()
                if attempt < total_attempts:
                    output_fn(f"    ! {last_err}，将携带报错反馈给 {model} 自动修复...")
                    continue
                raise ValueError(last_err) from exc

            # Spec 生成并校验通过，立即落盘 spec_ready 断点！
            entry["status"] = "spec_ready"
            entry["last_error"] = None
            entry["updated_at"] = _now_iso()
            on_state_change()
            break

    assert spec_data is not None
    course = store.import_course_spec(
        spec_data,
        rating_override=rating,
        origin_override=origin,
        ceiling_mode_override=ceiling_mode,
        force=True,
        today=init_date,
    )
    # 若 Agent 优化了最终 course_id，则将归档文件同步规范命名为 <curriculum_dir>/<course_id>.json
    if source_kind == "agent":
        canonical_spec = spec_p.parent / f"{course.course_id}.json"
        if canonical_spec.resolve() != spec_p.resolve():
            atomic_write_json(canonical_spec, spec_data)
            if spec_p.exists():
                try:
                    spec_p.unlink()
                except OSError:
                    pass
            spec_p = canonical_spec
        entry["spec_path"] = str(spec_p.resolve())
        output_fn(f"    ✓ 结构化课程大纲已归档：{spec_p.resolve()}")
    entry["course_id"] = course.course_id
    entry["status"] = "imported"
    entry["last_error"] = None
    entry["updated_at"] = _now_iso()
    on_state_change()
    return course


# ---------------------------------------------------------------------------
# 状态报告
# ---------------------------------------------------------------------------


def _render_status(
    skills: Sequence[Path],
    *,
    home_dir: Path | None,
    data_dir: Path,
    curriculum_dir: Path,
    output_fn: Callable[[str], None],
    which_fn: Callable[[str], str | None],
) -> int:
    presets = get_preset_targets(home_dir)
    output_fn("=== KnowTree Skills 挂载状态 ===")
    output_fn(f"本地仓库 Skill（{len(skills)} 个）：" + ", ".join(s.name for s in skills))
    for label, tdir in presets.items():
        output_fn(f"\n[{label}] {tdir}")
        for skill_src in skills:
            dest = tdir / skill_src.name
            if dest.is_symlink():
                try:
                    aligned = dest.resolve() == skill_src.resolve()
                except OSError:
                    aligned = False
                state = (
                    "已软链（指向当前仓库）"
                    if aligned
                    else f"已软链（指向其他路径: {dest.readlink()}）"
                )
            elif dest.is_dir():
                state = "已存在独立目录（副本或第三方）"
            else:
                state = "未挂载"
            output_fn(f"  - {skill_src.name}: {state}")

    cli_path = which_fn("knowtree")
    agy_path = find_agy_binary(home_dir=home_dir, which_fn=which_fn)
    output_fn(
        f"\nknowtree CLI: {cli_path}"
        if cli_path
        else "\nknowtree CLI: 未在 PATH 中找到（建议运行：uv tool install --force --editable . --python 3.12）"
    )
    output_fn(
        f"Antigravity CLI (agy): {agy_path}"
        if agy_path
        else "Antigravity CLI (agy): 未检测到（可使用 --agy-bin / --agent-cmd 或 --use-builtin）"
    )
    archived_curricula = (
        sorted(curriculum_dir.glob("*.json")) if curriculum_dir.is_dir() else []
    )
    output_fn(
        f"结构化课程大纲归档目录：{curriculum_dir}（共 {len(archived_curricula)} 份 JSON）"
    )

    ckpt = load_checkpoint(data_dir)
    if ckpt is not None:
        output_fn("\n=== 未完成的初始化断点 ===")
        for line in format_checkpoint_summary(ckpt, data_dir):
            output_fn(line)
        output_fn("提示：直接重新运行 `python3 scripts/init_skills.py --resume` 即可从断点继续。")

    output_fn(f"\n=== KnowTree 知识树状态（{data_dir}） ===")
    store = KnowTreeStore(data_dir)
    if not store.is_initialized():
        output_fn("状态：尚未初始化（缺少 config.json）。运行 `python3 scripts/init_skills.py` 完成初始化。")
        return 0

    cfg = store.load_config()
    courses = store.list_courses()
    topics_txt = " / ".join(cfg.user.focus_topics) if cfg.user.focus_topics else "无"
    output_fn(f"用户画像：{cfg.user.education} · {cfg.user.major} · 主攻：{topics_txt}")
    output_fn(f"已加载课程（{len(courses)} 门）：")
    for c in courses:
        leaves = [lf for m in c.modules for lf in collect_leaves(m.children)]
        measured = sum(1 for lf in leaves if lf.is_measured)
        output_fn(
            f"  - [{c.discipline}] {c.name} ({c.course_id})｜"
            f"模式 {c.origin.value}/{c.ceiling_mode.value}｜掌握度 {c.computed_mastery}｜"
            f"{len(c.modules)} 模块｜已实测 {measured}/{len(leaves)} 知识点"
        )
    return 0


# ---------------------------------------------------------------------------
# CLI 参数与主流程
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="init_skills.py",
        description=(
            "KnowTree 一体化初始化：挂载 Skills + 记录用户信息 + "
            "调用 Gemini 4 Neon (High) 配合 knowtree-curriculum 实时建树（支持断点续传）"
        ),
    )
    # Skill 挂载参数
    parser.add_argument(
        "--target",
        action="append",
        default=None,
        help="Skill 挂载目标预设：agents | antigravity | claude | all（可重复或逗号分隔，默认 agents）",
    )
    parser.add_argument(
        "--dir",
        dest="dirs",
        action="append",
        default=None,
        help="自定义 Skill 挂载目录（如 /path/to/project/.agents/skills，可重复）",
    )
    parser.add_argument("--copy", action="store_true", help="以复制目录代替软链接挂载 Skill")
    parser.add_argument("--force", action="store_true", help="Skill 目标冲突时强制覆盖")
    parser.add_argument("--skip-skills", action="store_true", help="跳过 Skill 挂载，仅初始化用户信息与知识树")

    # Agent 模型与动态建树参数
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"调用 Antigravity CLI 时使用的模型 ID（默认：{DEFAULT_MODEL}）",
    )
    parser.add_argument(
        "--agy-bin",
        default=None,
        help="显式指定 `agy` 可执行文件路径（默认自动检测 ~/.gemini/bin/agy 与 PATH）",
    )
    parser.add_argument(
        "--agent-cmd",
        default=None,
        help="自定义外部 Agent 命令模板（支持 {model} {prompt_file} {spec_path} {course_name} {course_id} {data_dir}）",
    )
    parser.add_argument(
        "--print-timeout",
        default=DEFAULT_PRINT_TIMEOUT,
        help=f"单门课程 Agent 检索超时上限（默认：{DEFAULT_PRINT_TIMEOUT}）",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help=f"单门课程 Spec 校验失败后的自动带错重试次数（默认：{DEFAULT_MAX_RETRIES}）",
    )
    parser.add_argument(
        "--use-builtin",
        action="store_true",
        help="离线快速模式：使用本地内置课程模板（线性代数/CS336），不调用大模型检索",
    )

    # 断点续传控制
    resume_group = parser.add_mutually_exclusive_group()
    resume_group.add_argument(
        "--resume",
        action="store_true",
        help="直接从 <data_dir>/.init_state.json 断点继续未完成的初始化",
    )
    resume_group.add_argument(
        "--restart",
        action="store_true",
        help="丢弃已有未完成的断点进度，从头重新规划并初始化",
    )

    # 用户信息 & 课程知识树初始化参数
    parser.add_argument(
        "--data-dir",
        default=None,
        help="KnowTree 数据目录（默认 $KNOWTREE_HOME 或 ~/.knowtree）",
    )
    parser.add_argument(
        "--curriculum-dir",
        default=None,
        help=f"联网检索生成的结构化课程大纲归档目录（默认：{DEFAULT_CURRICULUM_DIR}）",
    )
    parser.add_argument("--skip-data", action="store_true", help="跳过用户信息与知识树初始化，仅挂载 Skills")
    parser.add_argument("--force-data", action="store_true", help="数据目录已初始化时强制重建覆盖")
    parser.add_argument("--non-interactive", action="store_true", help="非交互模式（使用命令行参数或 --config）")
    parser.add_argument("--config", default=None, help="初始化 JSON 配置文件路径")
    parser.add_argument("--education", default=None, help="用户学历/阶段（默认：研究生一年级）")
    parser.add_argument("--major", default=None, help="用户专业（默认：计算机科学与技术）")
    parser.add_argument("--focus-topics", default=None, help="附加主攻专题标签（逗号分隔）")
    parser.add_argument("--la-rating", default=None, help="非交互模式下《线性代数》自评（0/10/30/60/90，默认 60）")
    parser.add_argument("--cs336-rating", default=None, help="非交互模式下《CS336》自评（0/10/30/60/90，默认 0）")
    parser.add_argument("--lcc-rating", default=None, help="非交互模式下《Learn Claude Code》自评（0/10/30/60/90，默认 0）")
    parser.add_argument("--cmu11768-rating", default=None, help="非交互模式下《CMU 11-768》自评（0/10/30/60/90，默认 0）")
    parser.add_argument("--no-la", action="store_true", help="不加载默认的《线性代数》冷启动课程")
    parser.add_argument("--no-cs336", action="store_true", help="不加载默认的《CS336》自选课程")
    parser.add_argument("--no-lcc", action="store_true", help="不加载默认的《Learn Claude Code》自选课程")
    parser.add_argument("--no-cmu11768", action="store_true", help="不加载默认的《CMU 11-768》自选课程")
    parser.add_argument(
        "--course",
        dest="courses",
        action="append",
        default=None,
        help="额外添加要动态检索建树的课程，格式：'课程名[:评分[:cold_start|added]]'（可重复）",
    )
    parser.add_argument(
        "--extra-spec",
        dest="extra_specs",
        action="append",
        default=None,
        help="附加导入的现成课程大纲 Spec JSON 路径（可重复指定）",
    )
    parser.add_argument(
        "--export-viz",
        default=None,
        help="初始化完成后顺便导出静态可视化看板到指定 HTML 路径",
    )
    parser.add_argument("--date", default=None, help="覆盖初始化日期（YYYY-MM-DD）")

    # 通用操作模式
    parser.add_argument("--dry-run", action="store_true", help="仅预览操作，不修改任何文件或软链接")
    parser.add_argument("--uninstall", action="store_true", help="从目标目录卸载 KnowTree Skills（不删除学习数据）")
    parser.add_argument("--status", action="store_true", help="查看 Skills 挂载状态、CLI 路径、断点与知识树状态")
    return parser


def _resolve_agent_runner(
    args: argparse.Namespace,
    *,
    home_dir: Path | None,
    which_fn: Callable[[str], str | None],
    output_fn: Callable[[str], None],
    injected_runner: AgentRunner | None,
) -> AgentRunner | None:
    if injected_runner is not None:
        return injected_runner
    if args.agent_cmd:
        return make_custom_cmd_runner(
            args.agent_cmd,
            print_timeout=args.print_timeout,
            output_fn=output_fn,
        )
    agy_bin = find_agy_binary(
        args.agy_bin,
        home_dir=home_dir,
        which_fn=which_fn,
    )
    if agy_bin:
        return make_agy_runner(
            agy_bin=agy_bin,
            print_timeout=args.print_timeout,
            output_fn=output_fn,
        )
    return None


def main(
    argv: Sequence[str] | None = None,
    *,
    skills_root: Path = SKILLS_SOURCE_DIR,
    home_dir: Path | None = None,
    curriculum_dir: Path | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = _default_output,
    which_fn: Callable[[str], str | None] = shutil.which,
    agent_runner: AgentRunner | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    skills = discover_skills(skills_root)
    if not skills and not args.skip_skills:
        output_fn(f"未在 {skills_root} 下发现任何包含 SKILL.md 的 Skill 目录。")
        return 1

    data_dir = (
        Path(args.data_dir).expanduser()
        if args.data_dir
        else (home_dir / ".knowtree" if home_dir is not None else resolve_data_dir(None))
    )
    if args.curriculum_dir:
        resolved_curriculum_dir = Path(args.curriculum_dir).expanduser().resolve()
    elif curriculum_dir is not None:
        resolved_curriculum_dir = curriculum_dir.expanduser().resolve()
    elif home_dir is not None:
        resolved_curriculum_dir = (data_dir / "curriculum").resolve()
    else:
        resolved_curriculum_dir = DEFAULT_CURRICULUM_DIR.resolve()

    if args.status:
        return _render_status(
            skills,
            home_dir=home_dir,
            data_dir=data_dir,
            curriculum_dir=resolved_curriculum_dir,
            output_fn=output_fn,
            which_fn=which_fn,
        )

    status_labels = {
        "linked": "已创建软链接",
        "copied": "已复制安装",
        "already_linked": "已挂载（跳过）",
        "skipped_conflict": "存在冲突（跳过，传入 --force 覆盖）",
        "would_link": "[dry-run] 将创建软链接",
        "would_copy": "[dry-run] 将复制目录",
        "removed": "已卸载",
        "not_found": "未挂载（跳过）",
        "skipped_other": "非本仓库链接（跳过，传入 --force 强制卸载）",
        "would_remove": "[dry-run] 将卸载",
    }

    has_conflict = False

    # -- 卸载模式（仅卸载 Skills，绝不删用户学习数据） --
    if args.uninstall:
        try:
            target_dirs = resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
        except ValueError as exc:
            output_fn(f"参数错误：{exc}")
            return 1
        for tdir in target_dirs:
            output_fn(f"目标目录：{tdir}")
            for skill_src in skills:
                st, dest = uninstall_skill(
                    skill_src, tdir, force=args.force, dry_run=args.dry_run
                )
                if st == "skipped_other":
                    has_conflict = True
                output_fn(f"  - {skill_src.name}: {status_labels[st]} ({dest})")
        return 1 if has_conflict else 0

    # -- 仅挂载 Skills 模式 --
    if args.skip_data:
        if not args.skip_skills:
            output_fn("=== 挂载 KnowTree Agent Skills ===")
            try:
                target_dirs = resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
            except ValueError as exc:
                output_fn(f"参数错误：{exc}")
                return 1
            for tdir in target_dirs:
                output_fn(f"目标目录：{tdir}")
                for skill_src in skills:
                    st, dest = install_skill(
                        skill_src,
                        tdir,
                        copy_mode=args.copy,
                        force=args.force,
                        dry_run=args.dry_run,
                    )
                    if st == "skipped_conflict":
                        has_conflict = True
                    output_fn(f"  - {skill_src.name}: {status_labels[st]} ({dest})")
        return 1 if has_conflict else 0

    store = KnowTreeStore(data_dir)
    resumed_state: dict[str, Any] | None = None
    existing_ckpt = None if (args.restart or args.force_data) else load_checkpoint(data_dir)

    if args.restart and not args.dry_run:
        clear_checkpoint(data_dir)

    # -- 检测未完成断点 --
    if existing_ckpt is not None:
        reconcile_notes = reconcile_checkpoint_state(existing_ckpt, store)
        output_fn("=== 检测到未完成的初始化进度（断点续传） ===")
        for line in format_checkpoint_summary(existing_ckpt, data_dir):
            output_fn(line)
        for note in reconcile_notes:
            output_fn(f"  [自动对账] {note}")

        should_resume = True
        if not args.resume and not args.non_interactive and not args.dry_run:
            ans = input_fn("\n是否从以上断点继续完成初始化？[Y/n]: ").strip().lower()
            if ans in {"n", "no"}:
                should_resume = False
                restart_ans = input_fn(
                    "是否丢弃旧断点并重新开始初始化？[y/N]: "
                ).strip().lower()
                if restart_ans in {"y", "yes"}:
                    clear_checkpoint(data_dir)
                else:
                    output_fn("已取消操作（断点文件已保留）。")
                    return 0

        if should_resume:
            resumed_state = existing_ckpt
            # 允许在续传时覆盖模型或 export_viz
            if args.model != DEFAULT_MODEL or not resumed_state.get("model"):
                resumed_state["model"] = args.model
            if args.export_viz:
                resumed_state["export_viz"] = str(Path(args.export_viz).expanduser().resolve())
            if args.use_builtin:
                resumed_state["mode"] = "builtin"
                for c_entry in resumed_state.get("courses", []):
                    if (
                        c_entry.get("status") != "imported"
                        and c_entry.get("source_kind") == "agent"
                        and find_template(str(c_entry.get("course_id") or c_entry.get("name")))
                        is not None
                    ):
                        c_entry["source_kind"] = "builtin"
    elif args.resume:
        if store.is_initialized():
            output_fn(f"数据目录 {data_dir} 已完成初始化，无未完成断点，无需续传。")
            return 0
        output_fn(
            f"未检测到未完成的断点文件（{checkpoint_path(data_dir)}），请去掉 `--resume` 运行完整初始化。"
        )
        return 1

    # -- 若非续传：挂载 Skills + 收集用户画像与课程计划 --
    if resumed_state is None:
        try:
            target_dirs = (
                []
                if args.skip_skills
                else resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
            )
        except ValueError as exc:
            output_fn(f"参数错误：{exc}")
            return 1

        # 步骤 1：挂载 Skills
        if not args.skip_skills:
            output_fn("=== 步骤 1/3：挂载 KnowTree Agent Skills ===")
            for tdir in target_dirs:
                output_fn(f"目标目录：{tdir}")
                for skill_src in skills:
                    st, dest = install_skill(
                        skill_src,
                        tdir,
                        copy_mode=args.copy,
                        force=args.force,
                        dry_run=args.dry_run,
                    )
                    if st == "skipped_conflict":
                        has_conflict = True
                    output_fn(f"  - {skill_src.name}: {status_labels[st]} ({dest})")

        # 检查已有完整知识树是否允许覆盖
        should_init_data = True
        force_data = bool(args.force_data)
        if store.is_initialized() and not force_data:
            if args.non_interactive or args.dry_run:
                output_fn(
                    f"\n数据目录 {data_dir} 已初始化（保留现有知识树；如需重置请传 --force-data）。"
                )
                should_init_data = False
            else:
                ans = input_fn(
                    f"\n检测到 {data_dir} 已有初始化的知识树，是否覆盖重建？[y/N]: "
                ).strip().lower()
                if ans in {"y", "yes"}:
                    force_data = True
                else:
                    output_fn("已保留现有知识树数据。")
                    should_init_data = False

        if not should_init_data:
            if not args.dry_run:
                _print_env_hint(which_fn, output_fn)
            return 1 if has_conflict else 0

        try:
            user, course_entries = collect_init_plan(
                args,
                curriculum_dir=resolved_curriculum_dir,
                input_fn=input_fn,
                output_fn=output_fn,
            )
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            output_fn(f"初始化参数错误：{exc}")
            return 1

        state: dict[str, Any] = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "status": "in_progress",
            "mode": "builtin" if args.use_builtin else "agent",
            "model": args.model,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "init_date": args.date,
            "force_data": force_data,
            "curriculum_dir": str(resolved_curriculum_dir),
            "export_viz": (
                str(Path(args.export_viz).expanduser().resolve())
                if args.export_viz
                else None
            ),
            "target_dirs": [str(p) for p in target_dirs],
            "copy_mode": bool(args.copy),
            "user": user.to_dict(),
            "steps": {
                "skills_mounted": True,
                "config_initialized": False,
                "viz_exported": False,
            },
            "courses": course_entries,
        }
    else:
        state = resumed_state
        user = UserProfile.from_dict(state["user"])
        # 若断点中 Skills 尚未挂载，则补挂
        if not args.skip_skills and not state.get("steps", {}).get("skills_mounted"):
            output_fn("\n=== 续传步骤 1/3：挂载 KnowTree Agent Skills ===")
            tdirs = [Path(p) for p in state.get("target_dirs", [])] or resolve_target_dirs(
                args.target, args.dirs, home_dir=home_dir
            )
            for tdir in tdirs:
                output_fn(f"目标目录：{tdir}")
                for skill_src in skills:
                    st, dest = install_skill(
                        skill_src,
                        tdir,
                        copy_mode=bool(state.get("copy_mode", args.copy)),
                        force=args.force,
                        dry_run=args.dry_run,
                    )
                    if st == "skipped_conflict":
                        has_conflict = True
                    output_fn(f"  - {skill_src.name}: {status_labels[st]} ({dest})")
            if not args.dry_run:
                state["steps"]["skills_mounted"] = True
                save_checkpoint(data_dir, state)

    # -- dry-run 预览 --
    if args.dry_run:
        output_fn(f"\n[dry-run] 将在 {data_dir} 执行以下初始化计划：")
        output_fn(f"  - 构建模式：{state['mode']}" + (f"（模型：{state['model']}）" if state["mode"] == "agent" else ""))
        output_fn(f"  - 结构化大纲归档目录：{state.get('curriculum_dir', resolved_curriculum_dir)}")
        output_fn(f"  - 用户画像：{user.education} · {user.major} · 主攻：{user.focus_topics}")
        for entry in state["courses"]:
            spec_hint = f"｜归档 {entry['spec_path']}" if entry.get("spec_path") else ""
            output_fn(
                f"  - 课程：《{entry['name']}》({entry['course_id']})｜"
                f"来源 {entry['source_kind']}｜{entry['origin']}/{entry['ceiling_mode']}｜"
                f"初值 {entry['initial_rating']}｜当前状态 {entry['status']}{spec_hint}"
            )
        if state.get("export_viz"):
            output_fn(f"  - 将导出可视化看板：{state['export_viz']}")
        return 1 if has_conflict else 0

    # -- 立即持久化初始断点（即使马上中断也不丢用户输入） --
    save_checkpoint(data_dir, state)

    # 安装 SIGTERM -> KeyboardInterrupt 转发，确保意外 kill 也能保存断点
    prev_sigterm = None
    can_set_signal = hasattr(signal, "SIGTERM")
    if can_set_signal:
        try:
            def _handle_sigterm(signum: int, frame: Any) -> None:  # noqa: ARG001
                raise KeyboardInterrupt("Received SIGTERM")

            prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
        except ValueError:
            # 非主线程（如某些测试运行器）忽略信号注册
            can_set_signal = False

    runner = _resolve_agent_runner(
        args,
        home_dir=home_dir,
        which_fn=which_fn,
        output_fn=output_fn,
        injected_runner=agent_runner,
    )
    curriculum_skill_file = skills_root / "knowtree-curriculum" / "SKILL.md"
    if not curriculum_skill_file.is_file():
        curriculum_skill_file = CURRICULUM_SKILL_PATH

    current_course_entry: dict[str, Any] | None = None
    run_start_ts = time.monotonic()
    try:
        # -- 步骤 3A：写入用户画像 config.json --
        if not state["steps"].get("config_initialized") or not store.config_path.is_file():
            output_fn("\n=== 步骤 3/3：写入用户信息与构建知识树 ===")
            store.initialize_cold_start(
                user=user,
                courses=[],
                force=bool(state.get("force_data", False)),
                today=state.get("init_date"),
            )
            state["steps"]["config_initialized"] = True
            # force_data 仅首次清空旧数据，续传绝不再清空！
            state["force_data"] = False
            save_checkpoint(data_dir, state)
            output_fn(f"  ✓ 已写入用户画像 config.json（{user.education} · {user.major}）")
        else:
            output_fn("\n=== 续传步骤 3/3：继续构建剩余课程知识树 ===")

        # -- 步骤 3B：逐门课程加载/检索与入库 --
        total_courses = len(state["courses"])
        already_done = sum(
            1
            for e in state["courses"]
            if e.get("status") == "imported" and store.course_path(e["course_id"]).is_file()
        )
        if total_courses > 0:
            hint = (
                "｜联网检索建树每门约需 30~90 秒，按 Ctrl+C 可安全中断并断点续传"
                if any(e.get("source_kind") == "agent" for e in state["courses"])
                else ""
            )
            output_fn(
                f"  总进度：{_format_progress_bar(already_done, total_courses)}{hint}"
            )
        imported_courses: list[Course] = []
        done_count = 0
        for idx, entry in enumerate(state["courses"], start=1):
            label = f"[{idx}/{total_courses}]"
            if entry.get("status") == "imported" and store.course_path(entry["course_id"]).is_file():
                existing_course = store.load_course(entry["course_id"])
                imported_courses.append(existing_course)
                done_count += 1
                output_fn(f"  {label} [已完成，跳过] 《{existing_course.name}》({existing_course.course_id})")
                continue

            current_course_entry = entry
            course = _import_single_course(
                entry,
                store=store,
                user=user,
                model=str(state.get("model") or args.model),
                init_date=state.get("init_date"),
                max_retries=max(0, int(args.max_retries)),
                agent_runner=runner,
                skill_path=curriculum_skill_file,
                output_fn=output_fn,
                on_state_change=lambda: save_checkpoint(data_dir, state),
                index_label=label,
            )
            current_course_entry = None
            imported_courses.append(course)
            done_count += 1
            c_leaves = sum(len(collect_leaves(m.children)) for m in course.modules)
            output_fn(
                f"    ✓ 已入库：[{course.discipline}] {course.name} ({course.course_id})｜"
                f"{course.origin.value}/{course.ceiling_mode.value}｜初始分 {course.initial_rating}｜"
                f"{len(course.modules)} 模块 / {c_leaves} 预设知识点"
            )
            output_fn(
                f"  总进度：{_format_progress_bar(done_count, total_courses)}｜"
                f"累计耗时 {_format_elapsed(time.monotonic() - run_start_ts)}"
            )

        # -- 步骤 3C：导出可视化看板 --
        viz_target = state.get("export_viz")
        if viz_target and not state["steps"].get("viz_exported"):
            viz_path, _ = export_dashboard(
                store,
                output_path=viz_target,
                today=state.get("init_date"),
            )
            state["steps"]["viz_exported"] = True
            save_checkpoint(data_dir, state)
            output_fn(f"已导出初始可视化看板：{viz_path.resolve()}")

        # -- 全部完成：清理断点文件并打印总结 --
        state["status"] = "completed"
        clear_checkpoint(data_dir)

        total_leaves = sum(
            len(collect_leaves(m.children)) for c in imported_courses for m in c.modules
        )
        output_fn(f"\n初始化完成！数据目录：{data_dir}")
        output_fn(
            f"用户画像：{user.education} · {user.major}"
            + (f" · 主攻：{' / '.join(user.focus_topics)}" if user.focus_topics else "")
        )
        output_fn(f"共加载 {len(imported_courses)} 门课程（{total_leaves} 个预设知识点）。")

    except KeyboardInterrupt:
        if current_course_entry is not None and current_course_entry.get("status") != "imported":
            current_course_entry["status"] = "failed"
            current_course_entry["last_error"] = "用户中断 (KeyboardInterrupt)"
            current_course_entry["updated_at"] = _now_iso()
        save_checkpoint(data_dir, state)
        done_cnt = sum(1 for c in state["courses"] if c.get("status") == "imported")
        output_fn(
            f"\n初始化已中断（已完成 {done_cnt}/{len(state['courses'])} 门课程）。\n"
            f"断点已安全保存至：{checkpoint_path(data_dir)}\n"
            f"下次运行 `python3 scripts/init_skills.py --data-dir {data_dir} --resume` 即可从断点继续。"
        )
        return 130
    except Exception as exc:
        if current_course_entry is not None and current_course_entry.get("status") != "imported":
            current_course_entry["status"] = "failed"
            current_course_entry["last_error"] = str(exc)
            current_course_entry["updated_at"] = _now_iso()
        save_checkpoint(data_dir, state)
        done_cnt = sum(1 for c in state["courses"] if c.get("status") == "imported")
        output_fn(
            f"\n初始化在构建过程中中止：{exc}\n"
            f"当前进度：已完成 {done_cnt}/{len(state['courses'])} 门课程，断点已保存至 {checkpoint_path(data_dir)}。\n"
            f"排查后直接运行 `python3 scripts/init_skills.py --data-dir {data_dir} --resume` 即可从断点继续。"
        )
        return 1
    finally:
        if can_set_signal and prev_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except ValueError:
                pass

    _print_env_hint(which_fn, output_fn)
    return 1 if has_conflict else 0


def _print_env_hint(
    which_fn: Callable[[str], str | None],
    output_fn: Callable[[str], None],
) -> None:
    cli_path = which_fn("knowtree")
    if not cli_path:
        output_fn(
            "\n提示：当前 PATH 中未检测到 `knowtree` 可执行文件，建议运行：\n"
            "  uv tool install --force --editable . --python 3.12"
        )
    else:
        output_fn(f"\n环境检查通过：knowtree CLI 位于 {cli_path}")


if __name__ == "__main__":
    raise SystemExit(main())
