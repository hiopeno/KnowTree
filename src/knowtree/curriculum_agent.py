"""Small stdlib runners for course-curriculum agents."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import subprocess
import time
from tempfile import TemporaryDirectory
from typing import Any, Callable, Mapping, Sequence

from knowtree.models import CourseOrigin, UserProfile
from knowtree.templates import (
    MAX_CONCEPT_NAME_LEN, MAX_CONCEPTS_PER_MODULE, MAX_SPEC_MODULES,
    MAX_TOTAL_CONCEPTS,
)

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_KNOWTREE_MODEL = "KNOWTREE_MODEL"
DEFAULT_MODEL = "gemini-4-neon-high"
DEFAULT_CODEX_MODEL = "gpt-6.1-sol"
DEFAULT_CODEX_REASONING_EFFORT = "high"
DEFAULT_PRINT_TIMEOUT = "15m"
DEFAULT_MAX_RETRIES = 2
AgentRunner = Callable[[str, Path, Mapping[str, Any], str, Path], tuple[int, str, str]]


def resolve_default_model() -> str:
    return os.environ.get(ENV_KNOWTREE_MODEL, "").strip() or DEFAULT_MODEL


def default_output(message: str) -> None:
    print(message, flush=True)


def format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"


def find_agy_binary(explicit_bin: str | None = None, *, home_dir: Path | None = None,
                    which_fn: Callable[[str], str | None] = shutil.which) -> str | None:
    if explicit_bin:
        path = Path(explicit_bin).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return which_fn(explicit_bin)
    env_path = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
    if env_path and home_dir is None:
        path = Path(env_path).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    found = which_fn("agy")
    if found:
        return found
    candidate = (home_dir or Path.home()) / ".gemini" / "bin" / "agy"
    return str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None


def find_codex_binary(explicit_bin: str | None = None, *, home_dir: Path | None = None,
                      which_fn: Callable[[str], str | None] = shutil.which) -> str | None:
    if explicit_bin:
        path = Path(explicit_bin).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return which_fn(explicit_bin)
    env_path = os.environ.get("CODEX_CLI_EXE", "").strip()
    if env_path and home_dir is None:
        path = Path(env_path).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    found = which_fn("codex")
    if found:
        return found
    home = home_dir or Path.home()
    for base in (home / ".vscode" / "extensions", home / ".antigravity" / "extensions"):
        if not base.is_dir():
            continue
        for candidate in sorted(base.glob("openai.chatgpt-*/bin/*/codex"), reverse=True):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def _parse_timeout_seconds(raw: str) -> float:
    text = raw.strip().lower()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(s|m|h)?", text)
    if not match:
        raise ValueError(f"Invalid agent timeout {raw!r}; use a positive duration such as 30s or 15m")
    value = float(match.group(1))
    if value <= 0:
        raise ValueError("Agent timeout must be positive")
    unit = match.group(2) or "s"
    return value * {"s": 1, "m": 60, "h": 3600}[unit]


def build_curriculum_prompt(*, course_entry: Mapping[str, Any], spec_path: Path,
                            user: UserProfile, existing_disciplines: Sequence[str],
                            today_date: str | None = None,
                            previous_error: str | None = None) -> str:
    day = today_date or datetime.now().date().isoformat()
    year = day[:4]
    disciplines = ", ".join(existing_disciplines) or "数学基础、计算机系统、大模型与系统前沿"
    stage = ("cold_start/full" if course_entry["origin"] == CourseOrigin.COLD_START.value
             else "added/ebbinghaus")
    lines = [
        "构建 KnowTree 课程大纲 Spec。直接检索并写入 JSON，不要向用户提问。",
        f"课程：{course_entry['name']}；course_id：{course_entry['course_id']}",
        f"用户已确认评分：{course_entry['initial_rating']}；学习模式：{stage}",
        f"用户：{user.education} · {user.major}；优先复用学科：{disciplines}；日期：{day}。",
        f"优先查找 {year} 年或最新学期的官方课程目录、官方仓库和权威教材。",
        "保留官方章节/单元边界、名称、编号与顺序；只去除日程和行政噪声。",
        "没有明确官方目录时才归纳 5–10 个概念模块。每门课最多 "
        f"{MAX_SPEC_MODULES} 个模块，每个模块 3–{MAX_CONCEPTS_PER_MODULE} 个概念，"
        f"共不超过 {MAX_TOTAL_CONCEPTS} 个；概念名不超过 {MAX_CONCEPT_NAME_LEN} 字符，不能含斜线。",
        "使用可追溯的 1–3 个权威原始 HTTPS 来源。课程字段包括 course_id、discipline、name、origin、ceiling_mode、initial_rating、sources、modules；模块字段包括 id、name、concepts。",
        f"将 UTF-8 JSON 写到 {spec_path}，自动创建父目录。不要导入课程；调用方会校验和保存。",
    ]
    if previous_error:
        lines.extend(["上次 Spec 校验失败，请修正并覆盖同一个文件。", previous_error])
    return "\n".join(lines)


def extract_json_object_from_text(text: str, *, required_key: str | None = "modules") -> dict[str, Any] | None:
    candidates = [match.group(1) for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)]
    candidates.append(text.strip())
    left, right = text.find("{"), text.rfind("}")
    if left >= 0 and right > left:
        candidates.append(text[left:right+1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and (required_key is None or isinstance(parsed.get(required_key), list)):
            return parsed
    return None


_NOISY_PROGRESS_KINDS = frozenset({"step_update", "delta", "content_block_delta", "heartbeat", "ping"})


def _event_summary(event: Mapping[str, Any]) -> tuple[str | None, str | None, dict[str, Any] | None]:
    kind = str(event.get("event", event.get("type", ""))).lower()
    payload = event.get(kind) if isinstance(event.get(kind), dict) else event
    if kind in {"result", "done", "completed"}:
        return "Agent 已完成一轮输出", None, payload if isinstance(payload, dict) else None
    tool = payload.get("tool") or payload.get("tool_name")
    message = payload.get("message") or payload.get("text")
    if tool:
        return f"Agent 工具：{tool}", f"正在执行 {tool}…", None
    if message:
        summary = " ".join(str(message).split())[:180]
        return summary, "Agent 正在整理课程大纲…", None
    if kind and kind not in _NOISY_PROGRESS_KINDS:
        return f"Agent 进度：{kind}", "Agent 正在处理…", None
    return None, None, None


def _run_subprocess_streaming(cmd: Sequence[str], *, cwd: Path, timeout_sec: float | None,
                              course_name: str = "", task_name: str = "",
                              heartbeat_label: str = "正在整理课程大纲…", parse_stream_json: bool,
                              output_fn: Callable[[str], None],
                              heartbeat_interval_sec: float = 15.0) -> tuple[int, str, str]:
    task_name = task_name or course_name
    proc = subprocess.Popen(list(cmd), cwd=str(cwd), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, bufsize=0)
    assert proc.stdout is not None
    selector = selectors.DefaultSelector()
    selector.register(proc.stdout, selectors.EVENT_READ)
    start = time.monotonic()
    heartbeat = start
    lines: list[str] = []
    response: str | None = None
    last_summary: str | None = None
    buffer = bytearray()
    try:
        while proc.poll() is None or selector.get_map():
            elapsed = time.monotonic() - start
            if timeout_sec is not None and elapsed >= timeout_sec:
                proc.kill()
                proc.wait()
                raise TimeoutError(f"Agent timed out after {timeout_sec:.0f}s while processing {task_name}")
            ready = selector.select(min(0.25, max(0.01, timeout_sec-elapsed)) if timeout_sec else 0.25)
            if not ready:
                now = time.monotonic()
                if now - heartbeat >= heartbeat_interval_sec:
                    output_fn(f"[{format_elapsed(now-start)}] Agent {heartbeat_label}《{task_name}》")
                    heartbeat = now
                continue
            block = os.read(proc.stdout.fileno(), 4096)
            if not block:
                selector.unregister(proc.stdout)
                continue
            buffer.extend(block)
            emitted_in_chunk = False
            while b"\n" in buffer:
                raw, _, rest = buffer.partition(b"\n")
                buffer = bytearray(rest)
                line = raw.decode("utf-8", errors="replace")
                if not line:
                    continue
                if parse_stream_json:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        event = None
                    if isinstance(event, dict):
                        summary, _, final = _event_summary(event)
                        if summary and summary != last_summary:
                            now = time.monotonic()
                            output_fn(f"[{format_elapsed(now-start)}] {summary}")
                            last_summary = summary
                            heartbeat = now
                            emitted_in_chunk = True
                        if final and isinstance(final.get("response"), str):
                            response = final["response"]
                        continue
                lines.append(line)
            if parse_stream_json and not emitted_in_chunk:
                now = time.monotonic()
                if now - heartbeat >= heartbeat_interval_sec:
                    output_fn(f"[{format_elapsed(now-start)}] Agent {heartbeat_label}《{task_name}》")
                    heartbeat = now
        rc = proc.wait()
        if buffer:
            lines.append(buffer.decode("utf-8", errors="replace"))
        stdout = response if response is not None else "\n".join(lines)
        return rc, stdout, ""
    except BaseException:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        raise
    finally:
        selector.close()


def run_agent_prompt(prompt: str, *, model: str, data_dir: Path,
                     agent_cmd: str | None = None, agy_bin: str | None = None,
                     codex_bin: str | None = None, backend: str = "agy",
                     reasoning_effort: str | None = None,
                     enable_search: bool = False,
                     print_timeout: str = DEFAULT_PRINT_TIMEOUT,
                     cwd: Path = DEFAULT_REPO_ROOT, task_name: str = "前沿简报",
                     heartbeat_label: str = "正在精炼前沿简报…",
                     output_fn: Callable[[str], None] = default_output,
                     spec_path: Path | None = None,
                     course_entry: Mapping[str, Any] | None = None) -> tuple[int, str, str]:
    """Run a prompt through the shared agy/codex/custom-command execution path."""
    timeout = _parse_timeout_seconds(print_timeout)
    if agent_cmd is None and backend == "codex":
        binary = codex_bin or find_codex_binary()
        if not binary:
            raise ValueError("找不到 codex；请安装 Codex、指定 --agent-cmd 或使用 --prompt-only")
        effort = reasoning_effort or DEFAULT_CODEX_REASONING_EFFORT
        with TemporaryDirectory(prefix="knowtree-codex-") as temp_dir:
            output_file = Path(temp_dir) / "last_message.txt"
            cmd = [
                binary, *(["--search"] if enable_search else []), "exec",
                "--model", model,
                "-c", f"model_reasoning_effort={json.dumps(effort)}",
                "-c", 'approval_policy="never"',
                "-s", "read-only",
                "--ephemeral",
                "--skip-git-repo-check",
                "-C", str(cwd),
                "-o", str(output_file),
                prompt,
            ]
            rc, stdout, stderr = _run_subprocess_streaming(
                cmd, cwd=cwd, timeout_sec=timeout, task_name=task_name,
                heartbeat_label=heartbeat_label, parse_stream_json=False, output_fn=output_fn,
            )
            if rc == 0 and output_file.is_file():
                last_message = output_file.read_text(encoding="utf-8")
                if last_message.strip():
                    stdout = last_message
            return rc, stdout, stderr
    if agent_cmd is None:
        binary = agy_bin or find_agy_binary()
        if not binary:
            raise ValueError("找不到 agy；请安装 agy、指定 --agent-cmd 或使用 --prompt-only")
        cmd = [binary, "--model", model, "--mode", "accept-edits",
               "--dangerously-skip-permissions", "--output-format", "stream-json",
               "--print-timeout", print_timeout]
        directories = [data_dir.resolve()]
        if spec_path is not None:
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            directories.append(spec_path.parent.resolve())
        for directory in dict.fromkeys(directories):
            cmd.extend(["--add-dir", str(directory)])
        cmd.extend(["-p", prompt])
        return _run_subprocess_streaming(
            cmd, cwd=cwd, timeout_sec=timeout + 30, task_name=task_name,
            heartbeat_label=heartbeat_label, parse_stream_json=True, output_fn=output_fn,
        )
    with TemporaryDirectory(prefix="knowtree-agent-") as temp_dir:
        prompt_file = Path(temp_dir) / "prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        values = {"model": model, "prompt_file": prompt_file, "data_dir": data_dir}
        if spec_path is not None and course_entry is not None:
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            values.update(spec_path=spec_path, course_name=course_entry["name"],
                          course_id=course_entry["course_id"])
        cmd = shlex.split(agent_cmd.format(**{k: shlex.quote(str(v)) for k, v in values.items()}))
        if not cmd:
            raise ValueError("agent command cannot be empty")
        return _run_subprocess_streaming(
            cmd, cwd=cwd, timeout_sec=timeout, task_name=task_name,
            heartbeat_label=heartbeat_label, parse_stream_json=False, output_fn=output_fn,
        )


def make_agy_runner(*, agy_bin: str, print_timeout: str = DEFAULT_PRINT_TIMEOUT,
                    cwd: Path = DEFAULT_REPO_ROOT,
                    output_fn: Callable[[str], None] = default_output) -> AgentRunner:
    _parse_timeout_seconds(print_timeout)
    def runner(prompt: str, spec_path: Path, course_entry: Mapping[str, Any],
               model: str, data_dir: Path) -> tuple[int, str, str]:
        return run_agent_prompt(
            prompt, model=model, data_dir=data_dir, agy_bin=agy_bin,
            print_timeout=print_timeout, cwd=cwd, spec_path=spec_path,
            course_entry=course_entry, task_name=str(course_entry["name"]),
            heartbeat_label="正在整理课程大纲…", output_fn=output_fn,
        )
    return runner


def make_custom_cmd_runner(cmd_template: str, *, print_timeout: str = DEFAULT_PRINT_TIMEOUT,
                           cwd: Path = DEFAULT_REPO_ROOT,
                           output_fn: Callable[[str], None] = default_output) -> AgentRunner:
    _parse_timeout_seconds(print_timeout)
    def runner(prompt: str, spec_path: Path, course_entry: Mapping[str, Any],
               model: str, data_dir: Path) -> tuple[int, str, str]:
        return run_agent_prompt(
            prompt, model=model, data_dir=data_dir, agent_cmd=cmd_template,
            print_timeout=print_timeout, cwd=cwd, spec_path=spec_path,
            course_entry=course_entry, task_name=str(course_entry["name"]),
            heartbeat_label="正在整理课程大纲…", output_fn=output_fn,
        )
    return runner
