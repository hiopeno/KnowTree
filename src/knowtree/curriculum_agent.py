"""Antigravity CLI (`agy`) curriculum agent runner & stream-json progress engine.

Encapsulates:
- Locating the local `agy` binary (`find_agy_binary`)
- Building drift-proof, course-faithful curriculum prompts (`build_curriculum_prompt`)
- Streaming subprocess execution with NDJSON `stream-json` progress formatting
  and TTY spinner / non-TTY heartbeat (`format_stream_event`, `_run_subprocess_streaming`)
- Runner factories for `agy` (`make_agy_runner`) and custom shell templates
  (`make_custom_cmd_runner`)
- Strict deterministic Spec validation (`validate_agent_spec_file`)
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from knowtree.models import Course, CourseOrigin, UserProfile
from knowtree.templates import validate_and_build_course_spec

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CURRICULUM_SKILL_PATH = (
    DEFAULT_REPO_ROOT / "skill" / "knowtree-curriculum" / "SKILL.md"
)

ENV_KNOWTREE_MODEL = "KNOWTREE_MODEL"
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_PRINT_TIMEOUT = "15m"
DEFAULT_MAX_RETRIES = 2


def resolve_default_model() -> str:
    """Resolve default curriculum agent model (env `KNOWTREE_MODEL` overrides fallback)."""
    return os.environ.get(ENV_KNOWTREE_MODEL, "").strip() or DEFAULT_MODEL

# AgentRunner signature:
#   (prompt, spec_path, course_entry, model, data_dir) -> tuple[int, str, str]
AgentRunner = Callable[[str, Path, Mapping[str, Any], str, Path], tuple[int, str, str]]

_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def default_output(msg: str) -> None:
    print(msg, flush=True)


def format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_progress_bar(done: int, total: int, width: int = 10) -> str:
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


def _load_skill_rules(skill_path: Path) -> str:
    """Extract non-interactive curriculum research, structuring, and schema rules from `SKILL.md`.

    Intentionally excludes interactive-only sections (`Step 1` / `Step 4` human-in-the-loop
    preview and `Step 5`'s manual `knowtree import-course` command) so automated prompts stay
    single-source-of-truth without internal instruction conflicts.
    """
    if not skill_path.is_file():
        return ""
    text = skill_path.read_text(encoding="utf-8").strip()
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2].strip()

    sections: list[tuple[str, str]] = []
    current_heading = ""
    current_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current_heading or current_lines:
                sections.append((current_heading, "\n".join(current_lines).strip()))
            current_heading = line
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_heading or current_lines:
        sections.append((current_heading, "\n".join(current_lines).strip()))

    selected: list[str] = []
    for heading, body in sections:
        if heading.startswith("## Step 2:") or heading.startswith("## Step 3:"):
            selected.append(body)
        elif heading.startswith("## Step 5:"):
            schema_match = re.search(
                r"\*\*Required Spec JSON Schema\*\*:\s*```json.*?```",
                body,
                flags=re.DOTALL,
            )
            if schema_match:
                selected.append(schema_match.group(0).strip())

    return "\n\n".join(selected) if selected else text


def build_curriculum_prompt(
    *,
    course_entry: Mapping[str, Any],
    spec_path: Path,
    user: UserProfile,
    existing_disciplines: Sequence[str],
    skill_path: Path = DEFAULT_CURRICULUM_SKILL_PATH,
    today_date: str | None = None,
    previous_error: str | None = None,
) -> str:
    """构造非交互式课程检索与防漂移建树 Prompt（研究与建树规则直接提取自 `SKILL.md`）。"""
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
        else "正在/准备新学的课程（遗忘曲线渐进上限模式：origin='added', ceiling_mode='ebbinghaus'）"
    )

    lines = [
        "你正在执行 KnowTree 的自动化课程大纲检索与建树任务（非交互模式，请勿向用户提问或停下来等待确认）。",
        "",
        f"1. 唯一规范来源：`{skill_path}`（下方已自动摘录研究、目录建树与 JSON Schema 约束，已剔除人工交互预览与手动 CLI 导入步骤）。",
        "2. 课程目标与已由用户确认的锁定参数：",
        f"   - 课程名称：`{course_entry['name']}`",
        f"   - 建议 course_id：`{course_entry['course_id']}`（仅限小写 ASCII、数字与下划线）",
        f"   - 课程级 5 档初始自评（已锁定）：`{course_entry['initial_rating']}`",
        f"   - 学习阶段与模式（已锁定）：{stage_desc}",
        f"   - 学习者画像：{user.education} · {user.major}",
        f"   - 当前知识树已有学科分类（优先复用）：{disciplines_hint}",
        f"   - 当前日期：`{resolved_today}`（{current_year} 年）",
        "3. 非交互执行约定：",
        f"   - 直接按以上锁定参数与最新一期（{current_year} 年优先）权威官方目录输出结构化 Spec JSON 到：`{spec_path}`（UTF-8，自动创建父目录）。",
        "   - **不要**向用户提问，**不要**手动编辑 `courses/*.json`，也**不要**运行导入命令——调用脚本会在你写完 Spec JSON 后自动执行确定性校验与原子导入。",
        "   - 写入完成后，简短回复确认所采用的最新学期/版本、写入的文件路径与模块/知识点数量即可。",
    ]

    skill_rules = _load_skill_rules(skill_path)
    if skill_rules:
        lines.extend(["", "---", "## 检索、建树与 Schema 约束（摘自 knowtree-curriculum/SKILL.md）", "", skill_rules])

    if previous_error:
        lines.extend(
            [
                "",
                "【上一次生成的 Spec 未通过 Python 确定性校验，请直接修复以下错误并覆盖写入同一文件】",
                f"校验报错：{previous_error}",
            ]
        )

    return "\n".join(lines)


def extract_json_object_from_text(text: str) -> dict[str, Any] | None:
    """当 Agent 未写文件而是将 Spec JSON 直接输出到 stdout 时的兜底提取器。"""
    stripped = text.strip()
    if not stripped:
        return None
    for match in re.finditer(
        r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL
    ):
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict) and "modules" in obj:
                return obj
        except json.JSONDecodeError:
            continue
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
    ts = format_elapsed(elapsed_sec)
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
                dur_txt = (
                    f"（{float(dur):.1f}s）" if isinstance(dur, (int, float)) else ""
                )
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
        line = f"    {frame} [{format_elapsed(elapsed)}] {current_phase}"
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
                    _emit_line(f"    [{format_elapsed(elapsed)}] ⏳ {current_phase}")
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
    cwd: Path = DEFAULT_REPO_ROOT,
    output_fn: Callable[[str], None] = default_output,
    use_tty_spinner: bool | None = None,
) -> AgentRunner:
    """构造基于 Antigravity CLI (`agy`) 的默认 AgentRunner（支持实时 stream-json 进度流）。"""
    timeout_sec = _parse_timeout_seconds(print_timeout)
    hard_timeout = (timeout_sec + 30.0) if timeout_sec is not None else None
    tty_enabled = (
        (output_fn is default_output and sys.stdout.isatty())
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
    cwd: Path = DEFAULT_REPO_ROOT,
    output_fn: Callable[[str], None] = default_output,
    use_tty_spinner: bool | None = None,
) -> AgentRunner:
    """构造基于自定义命令模板（`--agent-cmd`）的 AgentRunner。

    支持占位符：`{model}`, `{prompt_file}`, `{spec_path}`, `{course_name}`, `{course_id}`, `{data_dir}`。
    """
    timeout_sec = _parse_timeout_seconds(print_timeout)
    tty_enabled = (
        (output_fn is default_output and sys.stdout.isatty())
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


def validate_agent_spec_file(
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
