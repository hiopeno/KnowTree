"""KnowTree onboarding orchestrator: skill mounting, checkpointing, and course bootstrapping.

Coordinates:
- Discovering and mounting local `skill/*/SKILL.md` bundles into Agent clients
- Persistent resumable checkpoint state machine (`<data_dir>/.init_state.json`)
- Interactive, non-interactive, and config-driven course plan construction
- Per-course loading via Agent retrieval (`knowtree.curriculum_agent`),
  built-in templates, or local Spec JSON files
- Status reporting and optional static dashboard export
"""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import time
import tomllib
from typing import Any, Callable, Mapping, Sequence

from knowtree.curriculum_agent import (
    AgentRunner,
    DEFAULT_CURRICULUM_SKILL_PATH,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_PRINT_TIMEOUT,
    DEFAULT_REPO_ROOT,
    _default_output,
    _extract_json_object_from_text,
    _format_elapsed,
    _format_progress_bar,
    build_curriculum_prompt,
    find_agy_binary,
    make_agy_runner,
    make_custom_cmd_runner,
    validate_agent_spec_file,
)
from knowtree.models import (
    CeilingMode,
    Course,
    CourseOrigin,
    UserProfile,
)
from knowtree.scoring import (
    collect_leaves,
    resolve_initial_rating,
)
from knowtree.storage import (
    KnowTreeStore,
    atomic_write_json,
    atomic_write_text,
    resolve_data_dir,
)
from knowtree.templates import (
    CMU_11768_TEMPLATE,
    COLD_START_TEMPLATES,
    CS336_TEMPLATE,
    CourseTemplate,
    ELECTIVE_TEMPLATES,
    LEARN_CLAUDE_CODE_TEMPLATE,
    LINEAR_ALGEBRA_TEMPLATE,
    build_course_from_template,
    build_custom_course,
    find_template,
    validate_and_build_course_spec,
)
from knowtree.viz import export_dashboard

DEFAULT_SKILLS_SOURCE_DIR = DEFAULT_REPO_ROOT / "skill"
DEFAULT_CURRICULUM_DIR = DEFAULT_REPO_ROOT / "data" / "curriculum"

CHECKPOINT_FILENAME = ".init_state.json"
CHECKPOINT_SCHEMA_VERSION = "1.0"

STICKY_START = "<!-- KNOWTREE:STICKY:START -->"
STICKY_END = "<!-- KNOWTREE:STICKY:END -->"
STICKY_RULE = """<!-- KNOWTREE:STICKY:START -->
## KnowTree Companion Rule
- When `knowtree-learning` is activated in a session—or during technical, research, or course Q&A (including follow-up side chats)—keep following the `knowtree-learning` skill on every subsequent relevant turn without asking the user to re-invoke it.
- Prefer `knowtree_*` MCP tools when available (especially in read-only / side-chat environments); load the global L2+L3 catalog once via `knowtree_summary`, route semantically, and batch-load target L4s via `knowtree_get`. Never fabricate mastery scores or edit `~/.knowtree/*.json` directly.
- Never force unrelated co-occurring concepts into parent-child L5 paths; sync semantically equivalent existing nodes across courses in one batch update.
<!-- KNOWTREE:STICKY:END -->"""


def get_rule_target_files(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {
        "codex": home / ".codex" / "AGENTS.md",
        "antigravity": home / ".gemini" / "config" / "GEMINI.md",
        "claude": home / ".claude" / "CLAUDE.md",
    }


def _replace_marked_block(text: str, *, remove: bool) -> str:
    start = text.find(STICKY_START)
    end = text.find(STICKY_END)
    if (start >= 0) != (end >= 0) or (start >= 0 and end < start):
        raise ValueError("Malformed KnowTree Sticky Rule markers; refusing to rewrite the file")
    if start >= 0 and end >= start:
        end += len(STICKY_END)
        text = (text[:start].rstrip() + "\n" + text[end:].lstrip()).strip("\n")
    if not remove:
        text = text.rstrip()
        text = (text + "\n\n" if text else "") + STICKY_RULE
    return text


def install_sticky_rule(
    target_files: Sequence[Path], *, dry_run: bool = False
) -> list[tuple[Path, str]]:
    results = []
    for path in target_files:
        original = path.read_text(encoding="utf-8") if path.is_file() else ""
        updated = _replace_marked_block(original, remove=False)
        desired = updated.rstrip() + "\n"
        state = "already_installed" if desired == original else ("would_install" if dry_run else "installed")
        if not dry_run and desired != original:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, desired)
        results.append((path, state))
    return results


def remove_sticky_rule(target_files: Sequence[Path], *, dry_run: bool = False) -> list[tuple[Path, str]]:
    results = []
    for path in target_files:
        if not path.is_file():
            continue
        original = path.read_text(encoding="utf-8")
        updated = _replace_marked_block(original, remove=True)
        if updated == original:
            continue
        state = "would_remove" if dry_run else "removed"
        if not dry_run:
            if updated.strip():
                atomic_write_text(path, updated.rstrip() + "\n")
            else:
                path.unlink()
        results.append((path, state))
    return results


def _replace_toml_table(text: str, table: str, replacement: str | None) -> str:
    pattern = re.compile(rf"(?ms)^\[{re.escape(table)}\][ \t]*\n.*?(?=^\[|\Z)")
    match = pattern.search(text)
    if match:
        text = text[:match.start()] + text[match.end():]
    if replacement:
        text = text.rstrip()
        text = (text + "\n\n" if text else "") + replacement.rstrip() + "\n"
    return text


def install_mcp_config(
    *, home_dir: Path | None = None, codex_path: str | None = None,
    antigravity_path: str | None = None,
    clients: Sequence[str] = ("codex", "antigravity"), dry_run: bool = False,
) -> list[tuple[Path, str]]:
    home = home_dir if home_dir is not None else Path.home()
    selected = {client.lower() for client in clients}
    command = codex_path or antigravity_path or "knowtree-mcp"
    results: list[tuple[Path, str]] = []
    codex = home / ".codex" / "config.toml"
    gemini = home / ".gemini" / "config" / "mcp_config.json"
    if "codex" in selected:
        original = codex.read_text(encoding="utf-8") if codex.is_file() else ""
        try:
            tomllib.loads(original)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"Invalid Codex TOML config; refusing to modify it: {exc}") from exc
        codex_command = codex_path or command
        table = ("[mcp_servers.knowtree]\ncommand = "
                 + json.dumps(codex_command, ensure_ascii=False) + "\nargs = []")
        updated = _replace_toml_table(original, "mcp_servers.knowtree", table)
        state = "already_installed" if updated == original else ("would_install" if dry_run else "installed")
        if not dry_run and updated != original:
            codex.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(codex, updated)
        results.append((codex, state))
    if "antigravity" in selected:
        gemini_text = gemini.read_text(encoding="utf-8") if gemini.is_file() else ""
        original_json = json.loads(gemini_text) if gemini_text.strip() else {}
        if not isinstance(original_json, dict):
            raise ValueError(f"MCP config root must be a JSON object: {gemini}")
        updated_json = json.loads(json.dumps(original_json))
        servers = updated_json.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError(f"mcpServers must be a JSON object: {gemini}")
        servers["knowtree"] = {"command": antigravity_path or command, "args": []}
        changed = updated_json != original_json
        state = "would_install" if changed and dry_run else ("installed" if changed else "already_installed")
        if changed and not dry_run:
            gemini.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(gemini, updated_json)
        results.append((gemini, state))
    return results


def find_knowtree_mcp_binary(
    *, home_dir: Path | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> str | None:
    home = home_dir if home_dir is not None else Path.home()
    global_binary = home / ".local" / "bin" / "knowtree-mcp"
    if global_binary.is_file() and os.access(global_binary, os.X_OK):
        return str(global_binary)
    candidate = which_fn("knowtree-mcp")
    if candidate and Path(candidate).name == "knowtree-mcp":
        return candidate
    return None


def requested_mcp_clients(args: argparse.Namespace) -> tuple[str, ...]:
    """Resolve MCP clients from the skill targets without guessing custom dirs."""
    if args.skip_mcp:
        return ()
    if args.skip_skills and not args.install_mcp:
        return ()
    if args.target:
        names = {part.strip().lower() for raw in args.target for part in raw.split(",") if part.strip()}
        if "all" in names:
            return ("codex", "antigravity")
        clients = set()
        if "agents" in names:
            clients.add("codex")
        if "antigravity" in names:
            clients.add("antigravity")
        return tuple(name for name in ("codex", "antigravity") if name in clients)
    if args.dirs:
        return ("codex", "antigravity") if args.install_mcp else ()
    if args.skip_skills:
        return ("codex", "antigravity") if args.install_mcp else ()
    if args.install_mcp:
        return ("codex", "antigravity")
    # The normal Skill target defaults to `agents`, which is Codex's .agents tree.
    return ("codex",)


def remove_mcp_config(
    *, home_dir: Path | None = None, clients: Sequence[str] = ("codex", "antigravity"),
    dry_run: bool = False,
) -> list[tuple[Path, str]]:
    home = home_dir if home_dir is not None else Path.home()
    results = []
    selected = {client.lower() for client in clients}
    codex = home / ".codex" / "config.toml"
    if "codex" in selected and codex.is_file():
        original = codex.read_text(encoding="utf-8")
        updated = _replace_toml_table(original, "mcp_servers.knowtree", None).rstrip()
        if updated != original.rstrip():
            state = "would_remove" if dry_run else "removed"
            if not dry_run:
                if updated:
                    atomic_write_text(codex, updated + "\n")
                else:
                    codex.unlink()
            results.append((codex, state))
    gemini = home / ".gemini" / "config" / "mcp_config.json"
    if "antigravity" in selected and gemini.is_file():
        raw_original = gemini.read_text(encoding="utf-8")
        if not raw_original.strip():
            return results
        original = json.loads(raw_original)
        updated = json.loads(json.dumps(original))
        servers = updated.get("mcpServers")
        if isinstance(servers, dict) and "knowtree" in servers:
            del servers["knowtree"]
            if not servers:
                updated.pop("mcpServers", None)
            state = "would_remove" if dry_run else "removed"
            if not dry_run:
                if updated:
                    atomic_write_json(gemini, updated)
                else:
                    gemini.unlink()
            results.append((gemini, state))
    return results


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


def discover_skills(skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR) -> list[Path]:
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
                    validate_agent_spec_file(
                        spec_p,
                        entry,
                        require_sources=(entry.get("source_kind") == "agent"),
                    )
                    entry["status"] = "spec_ready"
                    notes.append(
                        f"课程《{entry['name']}》JSON 缺失，将复用已有 Spec 重新导入。"
                    )
                    continue
                except Exception:
                    pass
            entry["status"] = "pending"
            notes.append(f"课程《{entry['name']}》JSON 缺失，将重新构建。")
        elif status in {"pending", "researching", "failed"}:
            if course_exists and status != "pending":
                entry["status"] = "imported"
                entry["last_error"] = None
                notes.append(
                    f"课程《{entry['name']}》在磁盘已导入完成，自动标记为已完成。"
                )
            elif (
                entry.get("source_kind") == "agent"
                and spec_p is not None
                and spec_p.is_file()
            ):
                try:
                    validate_agent_spec_file(spec_p, entry, require_sources=True)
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
        err_suffix = (
            f"｜上次错误: {entry['last_error']}" if entry.get("last_error") else ""
        )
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
        elif mode_token in {"added", "new", "ebbinghaus", "elective"}:
            origin = CourseOrigin.ADDED
        else:
            raise ValueError(
                f"无效的课程模式 {parts[2]!r}，可选：cold_start（或 full）/ added（或 ebbinghaus）"
            )
    else:
        origin = default_origin

    ceiling_mode = (
        CeilingMode.FULL
        if origin == CourseOrigin.COLD_START
        else CeilingMode.EBBINGHAUS
    )
    return name, rating, origin, ceiling_mode


def prompt_course_rating(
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


def build_courses_from_init_config(config_data: Mapping[str, Any]) -> list[Course]:
    """Build built-in/custom Course instances from a `knowtree init --config` dict."""
    user_data = config_data.get("user", {})
    courses: list[Course] = []
    seen_ids: set[str] = set()

    raw_courses = config_data.get("courses")
    raw_ratings = config_data.get("course_ratings")

    if raw_courses is not None:
        if not isinstance(raw_courses, list):
            raise ValueError("'courses' in init config must be a list")
        for item in raw_courses:
            if not isinstance(item, dict):
                raise ValueError("Each item in 'courses' must be an object")
            if "rating" not in item and "initial_rating" not in item:
                raise ValueError(f"Course entry missing 'rating': {item!r}")
            rating = resolve_initial_rating(
                item.get("rating", item.get("initial_rating"))
            )
            lookup_key = item.get("course_id") or item.get("name") or ""
            tpl = find_template(str(lookup_key)) if lookup_key else None
            origin_override = item.get("origin")
            mode_override = item.get("ceiling_mode")

            if tpl is not None and "modules" not in item:
                course = build_course_from_template(
                    tpl,
                    rating,
                    origin=origin_override,
                    ceiling_mode=mode_override,
                )
            else:
                name = str(item.get("name") or (tpl.name if tpl else "")).strip()
                discipline = str(
                    item.get("discipline")
                    or (tpl.discipline if tpl else "自定义课程")
                ).strip()
                modules = item.get("modules")
                if modules is None and tpl is not None:
                    modules = [
                        {"id": m.id, "name": m.name, "concepts": list(m.concepts)}
                        for m in tpl.modules
                    ]
                elif modules is None:
                    modules = []
                resolved_origin = (
                    CourseOrigin(origin_override)
                    if origin_override is not None
                    else (
                        tpl.default_origin
                        if tpl is not None
                        else CourseOrigin.COLD_START
                    )
                )
                resolved_mode = (
                    CeilingMode(mode_override)
                    if mode_override is not None
                    else (
                        CeilingMode.FULL
                        if resolved_origin == CourseOrigin.COLD_START
                        else CeilingMode.EBBINGHAUS
                    )
                )
                course = build_custom_course(
                    course_id=item.get("course_id") or (tpl.course_id if tpl else None),
                    discipline=discipline,
                    name=name,
                    initial_rating=rating,
                    modules=modules,
                    origin=resolved_origin,
                    ceiling_mode=resolved_mode,
                    sources=item.get("sources", tpl.sources if tpl else ()),
                )
            if course.course_id not in seen_ids:
                courses.append(course)
                seen_ids.add(course.course_id)
    elif isinstance(raw_ratings, dict):
        for key, raw_rating in raw_ratings.items():
            tpl = find_template(str(key))
            if tpl is None:
                raise ValueError(f"Unknown built-in course template: {key!r}")
            course = build_course_from_template(tpl, raw_rating)
            if course.course_id not in seen_ids:
                courses.append(course)
                seen_ids.add(course.course_id)
    else:
        default_rating = resolve_initial_rating(config_data.get("default_rating", 0))
        templates: list[CourseTemplate] = list(COLD_START_TEMPLATES)
        tpl_ids = {t.course_id for t in templates}
        for topic in user_data.get("focus_topics", []):
            matched = find_template(str(topic))
            if matched is not None and matched.course_id not in tpl_ids:
                templates.append(matched)
                tpl_ids.add(matched.course_id)
        for tpl in templates:
            courses.append(build_course_from_template(tpl, default_rating))

    return courses


def run_builtin_init_wizard(
    store: KnowTreeStore,
    *,
    force: bool,
    today: str | None,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[UserProfile, list[Course]]:
    """Interactive built-in cold-start wizard (shared by `knowtree init`)."""
    output_fn("=== KnowTree 冷启动初始化向导 ===")
    output_fn("规则说明：仅对每门课程进行 5 档自评（0/10/30/60/90），绝不逐知识点提问。")
    output_fn(
        "冷启动课程默认 ceiling_mode=full（上限置顶 100）；自选新增课程默认 ceiling_mode=ebbinghaus（遗忘曲线渐进上限）。\n"
    )

    education = input_fn("1. 学历/阶段 [默认: 研究生一年级]: ").strip() or "研究生一年级"
    major = input_fn("2. 专业 [默认: 计算机科学与技术]: ").strip() or "计算机科学与技术"

    elective_names = "、".join(t.name for t in ELECTIVE_TEMPLATES)
    raw_topics = input_fn(
        f"3. 默认自选/主攻课程（逗号分隔，内置默认：{elective_names}）[回车默认加入 {elective_names}，输入 none 跳过]: "
    ).strip()
    if raw_topics.lower() == "none":
        focus_topics: list[str] = []
    elif not raw_topics:
        focus_topics = [t.name for t in ELECTIVE_TEMPLATES]
    else:
        focus_topics = _split_csv(raw_topics)

    selected: list[CourseTemplate] = list(COLD_START_TEMPLATES)
    seen_ids = {t.course_id for t in selected}
    for topic in focus_topics:
        matched = find_template(topic)
        if matched is not None and matched.course_id not in seen_ids:
            selected.append(matched)
            seen_ids.add(matched.course_id)

    output_fn("\n已选课程清单（仅课程级自评）：")
    for idx, tpl in enumerate(selected, start=1):
        concept_cnt = sum(len(m.concepts) for m in tpl.modules)
        mode_hint = (
            "冷启动/full"
            if tpl.default_origin == CourseOrigin.COLD_START
            else "自选/遗忘曲线"
        )
        output_fn(
            f"  [{idx}] [{tpl.discipline}] {tpl.name}（{mode_hint}，{len(tpl.modules)} 模块 / {concept_cnt} 预设知识点）"
        )

    raw_remove = input_fn("\n如需移除课程，请输入序号（逗号分隔）[留空保留全部]: ").strip()
    if raw_remove:
        remove_indices = {int(tok) for tok in _split_csv(raw_remove) if tok.isdigit()}
        selected = [
            tpl for idx, tpl in enumerate(selected, start=1) if idx not in remove_indices
        ]

    custom_specs: list[tuple[str, str, list[str]]] = []
    raw_extra = input_fn(
        "如需追加自定义课程/专题，请输入名称（逗号分隔；更复杂课程推荐用 knowtree-curriculum 子 Skill 导入）[留空跳过]: "
    ).strip()
    for extra_name in _split_csv(raw_extra):
        matched = find_template(extra_name)
        if matched is not None and all(t.course_id != matched.course_id for t in selected):
            selected.append(matched)
        elif matched is None:
            custom_specs.append(("自定义专题", extra_name, ["核心概念", "方法与实践"]))

    output_fn(
        "\n请对以下每门课程进行 5 档自评（输入分数或中文标签，不开放 100/精通）：\n"
        "  0=没有印象 | 10=略有印象 | 30=较为了解 | 60=熟悉 | 90=掌握"
    )

    courses: list[Course] = []
    for tpl in selected:
        is_cold = tpl.default_origin == CourseOrigin.COLD_START
        mode_tag = "冷启动/full" if is_cold else "自选/遗忘曲线"
        rating = prompt_course_rating(
            f"[{tpl.discipline}] {tpl.name} ({mode_tag})",
            60 if is_cold else 0,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        courses.append(build_course_from_template(tpl, rating))

    for discipline, cname, mods in custom_specs:
        rating = prompt_course_rating(
            f"[{discipline}] {cname} (自选/遗忘曲线)",
            0,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        courses.append(
            build_custom_course(
                discipline=discipline,
                name=cname,
                initial_rating=rating,
                modules=mods,
                origin=CourseOrigin.ADDED,
                ceiling_mode=CeilingMode.EBBINGHAUS,
            )
        )

    user = UserProfile(education=education, major=major, focus_topics=focus_topics)
    store.initialize_cold_start(
        user=user,
        courses=courses,
        force=force,
        today=today,
    )
    return user, courses


def _ascii_course_id(name: str) -> str:
    """为任意课程名生成安全、纯 ASCII 的建议 course_id。"""
    ascii_part = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if ascii_part:
        return ascii_part[:48]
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
        rating = resolve_initial_rating(
            item.get("rating", item.get("initial_rating", 0))
        )
        lookup = str(item.get("course_id") or item.get("name") or "")
        tpl = find_template(lookup) if lookup else None

        if "modules" in item:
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
                    else CeilingMode.EBBINGHAUS.value,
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

        default_specs = [
            (
                not args.no_la,
                LINEAR_ALGEBRA_TEMPLATE,
                args.la_rating,
                60,
                CourseOrigin.COLD_START,
                CeilingMode.FULL,
            ),
            (
                not args.no_cs336,
                CS336_TEMPLATE,
                args.cs336_rating,
                0,
                CourseOrigin.ADDED,
                CeilingMode.EBBINGHAUS,
            ),
            (
                not args.no_lcc,
                LEARN_CLAUDE_CODE_TEMPLATE,
                args.lcc_rating,
                0,
                CourseOrigin.ADDED,
                CeilingMode.EBBINGHAUS,
            ),
            (
                not args.no_cmu11768,
                CMU_11768_TEMPLATE,
                args.cmu11768_rating,
                0,
                CourseOrigin.ADDED,
                CeilingMode.EBBINGHAUS,
            ),
        ]
        for enabled, tpl, raw_rating, default_rating, origin, cmode in default_specs:
            if not enabled:
                continue
            rating = resolve_initial_rating(
                raw_rating if raw_rating is not None else default_rating
            )
            entry = _make_course_plan_entry(
                name=tpl.name,
                course_id=tpl.course_id,
                rating=rating,
                origin=origin,
                ceiling_mode=cmode,
                source_kind="builtin" if use_builtin else "agent",
                curriculum_dir=curriculum_dir,
                template_id=tpl.course_id,
            )
            entries.append(entry)
            seen_ids.add(entry["course_id"])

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

    pending_selections: list[
        tuple[str, str | None, CourseOrigin, CeilingMode, int, str]
    ] = []
    if not args.no_la:
        la_ans = (
            input_fn(
                "3. 是否加载冷启动基础课《线性代数》（已学基础课 / full 模式）？[Y/n]: "
            )
            .strip()
            .lower()
        )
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

    focus_topics = []
    elective_prompts = [
        (
            not args.no_cs336,
            CS336_TEMPLATE,
            "4. 是否加载自选前沿课《CS336》（新学课程 / 遗忘曲线渐进上限模式）？[Y/n]: ",
        ),
        (
            not args.no_lcc,
            LEARN_CLAUDE_CODE_TEMPLATE,
            "5. 是否加载自选前沿课《Learn Claude Code》（新学课程 / 遗忘曲线渐进上限模式）？[Y/n]: ",
        ),
        (
            not args.no_cmu11768,
            CMU_11768_TEMPLATE,
            "6. 是否加载自选前沿课《CMU 11-768》（AI Agents，新学课程 / 遗忘曲线渐进上限模式）？[Y/n]: ",
        ),
    ]
    for enabled, tpl, prompt_txt in elective_prompts:
        if not enabled:
            continue
        ans = input_fn(prompt_txt).strip().lower()
        if ans not in {"n", "no"}:
            pending_selections.append(
                (
                    tpl.name,
                    tpl.course_id,
                    CourseOrigin.ADDED,
                    CeilingMode.EBBINGHAUS,
                    0,
                    "builtin" if use_builtin else "agent",
                )
            )
            focus_topics.append(tpl.name)

    if not use_builtin:
        raw_extra_courses = input_fn(
            "7. 是否还要用 Agent 动态检索建树其他课程（逗号分隔课程名，如 概率论, MIT 6.S081，留空跳过）: "
        ).strip()
        for cname in _split_csv(raw_extra_courses):
            if "/" in cname:
                output_fn(f"    跳过含非法字符 '/' 的课程名：{cname}")
                continue
            stage_ans = (
                input_fn(
                    f"   - 《{cname}》是以前学过的基础课（full）还是正在/准备新学的课（遗忘曲线）？[默认: 新学 ebbinghaus，输入 full 切换]: "
                )
                .strip()
                .lower()
            )
            if stage_ans in {"full", "cold", "cold_start", "基础", "已学"}:
                c_origin, c_mode, c_def = CourseOrigin.COLD_START, CeilingMode.FULL, 30
            else:
                c_origin, c_mode, c_def = (
                    CourseOrigin.ADDED,
                    CeilingMode.EBBINGHAUS,
                    0,
                )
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
        mode_tag = (
            "冷启动/full" if origin == CourseOrigin.COLD_START else "自选/遗忘曲线"
        )
        rating = prompt_course_rating(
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
        tpl = find_template(
            str(entry.get("template_id") or entry["course_id"] or entry["name"])
        )
        if tpl is None:
            raise ValueError(
                f"未找到内置模板：{entry['name']}（请去掉 --use-builtin 使用 Agent 检索）"
            )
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
        spec_data, _ = validate_agent_spec_file(spec_p, entry, require_sources=False)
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

    # --- 3. Agent 实时联网检索 ---
    spec_p = Path(str(entry["spec_path"]))
    spec_data: dict[str, Any] | None = None

    if entry.get("status") == "spec_ready" and spec_p.is_file():
        try:
            spec_data, _ = validate_agent_spec_file(spec_p, entry, require_sources=True)
            output_fn(
                f"  {index_label} [断点复用 Spec] 《{entry['name']}》直接校验导入..."
            )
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

            if not spec_p.is_file():
                extracted = _extract_json_object_from_text(stdout)
                if extracted is not None:
                    atomic_write_json(spec_p, extracted)

            try:
                spec_data, _ = validate_agent_spec_file(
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

    rule_files = get_rule_target_files(home_dir)
    output_fn("\n=== KnowTree Sticky Rules ===")
    for name, path in rule_files.items():
        installed = path.is_file() and STICKY_START in path.read_text(encoding="utf-8")
        output_fn(f"  - {name}: {'已安装' if installed else '未安装'} ({path})")
    home = home_dir if home_dir is not None else Path.home()
    codex_mcp = home / ".codex" / "config.toml"
    gemini_mcp = home / ".gemini" / "config" / "mcp_config.json"
    codex_has_mcp = codex_mcp.is_file() and "[mcp_servers.knowtree]" in codex_mcp.read_text(encoding="utf-8")
    gemini_has_mcp = False
    if gemini_mcp.is_file():
        try:
            gemini_has_mcp = "knowtree" in json.loads(gemini_mcp.read_text(encoding="utf-8")).get("mcpServers", {})
        except (json.JSONDecodeError, AttributeError):
            pass
    output_fn(f"\nKnowTree MCP：codex={'已注册' if codex_has_mcp else '未注册'}；"
              f"antigravity={'已注册' if gemini_has_mcp else '未注册'}")

    cli_path = which_fn("knowtree")
    agy_path = find_agy_binary(home_dir=home_dir, which_fn=which_fn)
    output_fn(
        f"\nknowtree CLI: {cli_path}"
        if cli_path
        else "\nknowtree CLI: 未在 PATH 中找到（建议运行：uv tool install --force --editable . --python 3.12）"
    )
    mcp_path = find_knowtree_mcp_binary(home_dir=home_dir, which_fn=which_fn)
    output_fn(
        f"knowtree-mcp: {mcp_path}"
        if mcp_path
        else "knowtree-mcp: 未在 PATH 中找到（先安装 KnowTree 可编辑 CLI）"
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
        output_fn(
            "提示：直接重新运行 `python3 scripts/init_skills.py --resume` 即可从断点继续。"
        )

    output_fn(f"\n=== KnowTree 知识树状态（{data_dir}） ===")
    store = KnowTreeStore(data_dir)
    if not store.is_initialized():
        output_fn(
            "状态：尚未初始化（缺少 config.json）。运行 `python3 scripts/init_skills.py` 完成初始化。"
        )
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
            "调用 Agent 配合 knowtree-curriculum 实时建树（支持断点续传）"
        ),
    )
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
    parser.add_argument(
        "--skip-skills", action="store_true", help="跳过 Skill 挂载，仅初始化用户信息与知识树"
    )
    parser.add_argument("--install-sticky-rule", action="store_true",
                        help="安装 KnowTree 常驻会话规则")
    parser.add_argument("--rule-target", action="append", default=None,
                        help="规则目标 codex|antigravity|claude|all（默认 all）")
    mcp_group = parser.add_mutually_exclusive_group()
    mcp_group.add_argument("--install-mcp", action="store_true",
                           help="启用 KnowTree MCP 注册（默认启用）")
    mcp_group.add_argument("--skip-mcp", action="store_true",
                           help="跳过 MCP 客户端注册")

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
        help="离线快速模式：使用本地内置课程模板，不调用大模型检索",
    )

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
    parser.add_argument(
        "--skip-data", action="store_true",
        help="跳过用户信息与知识树初始化；仍按客户端目标挂载 Skills 并注册 MCP",
    )
    parser.add_argument(
        "--force-data", action="store_true", help="数据目录已初始化时强制重建覆盖"
    )
    parser.add_argument(
        "--non-interactive", action="store_true", help="非交互模式（使用命令行参数或 --config）"
    )
    parser.add_argument("--config", default=None, help="初始化 JSON 配置文件路径")
    parser.add_argument("--education", default=None, help="用户学历/阶段（默认：研究生一年级）")
    parser.add_argument("--major", default=None, help="用户专业（默认：计算机科学与技术）")
    parser.add_argument("--focus-topics", default=None, help="附加主攻专题标签（逗号分隔）")
    parser.add_argument(
        "--la-rating", default=None, help="非交互模式下《线性代数》自评（0/10/30/60/90，默认 60）"
    )
    parser.add_argument(
        "--cs336-rating", default=None, help="非交互模式下《CS336》自评（0/10/30/60/90，默认 0）"
    )
    parser.add_argument(
        "--lcc-rating",
        default=None,
        help="非交互模式下《Learn Claude Code》自评（0/10/30/60/90，默认 0）",
    )
    parser.add_argument(
        "--cmu11768-rating",
        default=None,
        help="非交互模式下《CMU 11-768》自评（0/10/30/60/90，默认 0）",
    )
    parser.add_argument("--no-la", action="store_true", help="不加载默认的《线性代数》冷启动课程")
    parser.add_argument("--no-cs336", action="store_true", help="不加载默认的《CS336》自选课程")
    parser.add_argument(
        "--no-lcc", action="store_true", help="不加载默认的《Learn Claude Code》自选课程"
    )
    parser.add_argument(
        "--no-cmu11768", action="store_true", help="不加载默认的《CMU 11-768》自选课程"
    )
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

    parser.add_argument("--dry-run", action="store_true", help="仅预览操作，不修改任何文件或软链接")
    parser.add_argument(
        "--status", action="store_true", help="查看 Skills 挂载状态、CLI 路径、断点与知识树状态"
    )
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


def run_onboarding(
    argv: Sequence[str] | None = None,
    *,
    skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR,
    home_dir: Path | None = None,
    curriculum_dir: Path | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = _default_output,
    which_fn: Callable[[str], str | None] = shutil.which,
    agent_runner: AgentRunner | None = None,
) -> int:
    """Execute the full KnowTree onboarding CLI workflow and return a POSIX exit code."""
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

    if not args.skip_skills or args.target or args.dirs:
        try:
            resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
        except ValueError as exc:
            output_fn(f"参数错误：{exc}")
            return 1

    rule_files = get_rule_target_files(home_dir)
    selected_rule_names = {"codex", "antigravity", "claude"}
    if args.rule_target:
        selected_rule_names = {part.strip().lower() for raw in args.rule_target
                               for part in raw.split(",") if part.strip()}
        if "all" in selected_rule_names:
            selected_rule_names = {"codex", "antigravity", "claude"}
        unknown_rules = selected_rule_names - set(rule_files)
        if unknown_rules:
            output_fn(f"未知规则目标：{', '.join(sorted(unknown_rules))}")
            return 1
    mcp_clients = requested_mcp_clients(args)

    def install_requested_integrations(*, dry_run: bool) -> None:
        if args.install_sticky_rule:
            targets = [rule_files[name] for name in ("codex", "antigravity", "claude")
                       if name in selected_rule_names]
            for path, state in install_sticky_rule(targets, dry_run=dry_run):
                output_fn(f"Sticky Rule {state}: {path}")
        if mcp_clients:
            mcp_command = find_knowtree_mcp_binary(home_dir=home_dir, which_fn=which_fn) or "knowtree-mcp"
            for path, state in install_mcp_config(
                home_dir=home_dir, codex_path=mcp_command, antigravity_path=mcp_command,
                clients=mcp_clients, dry_run=dry_run,
            ):
                output_fn(f"MCP 配置 {state}: {path}")
    status_labels = {
        "linked": "已创建软链接",
        "copied": "已复制安装",
        "already_linked": "已挂载（跳过）",
        "skipped_conflict": "存在冲突（跳过，传入 --force 覆盖）",
        "would_link": "[dry-run] 将创建软链接",
        "would_copy": "[dry-run] 将复制目录",
    }

    has_conflict = False

    if args.skip_data:
        if not args.skip_skills:
            output_fn("=== 挂载 KnowTree Agent Skills ===")
            try:
                target_dirs = resolve_target_dirs(
                    args.target, args.dirs, home_dir=home_dir
                )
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
        if has_conflict:
            return 1
        install_requested_integrations(dry_run=args.dry_run)
        return 1 if has_conflict else 0

    store = KnowTreeStore(data_dir)
    resumed_state: dict[str, Any] | None = None
    existing_ckpt = (
        None if (args.restart or args.force_data) else load_checkpoint(data_dir)
    )

    if args.restart and not args.dry_run:
        clear_checkpoint(data_dir)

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
                restart_ans = (
                    input_fn("是否丢弃旧断点并重新开始初始化？[y/N]: ").strip().lower()
                )
                if restart_ans in {"y", "yes"}:
                    clear_checkpoint(data_dir)
                else:
                    output_fn("已取消操作（断点文件已保留）。")
                    return 0

        if should_resume:
            resumed_state = existing_ckpt
            if args.model != DEFAULT_MODEL or not resumed_state.get("model"):
                resumed_state["model"] = args.model
            if args.export_viz:
                resumed_state["export_viz"] = str(
                    Path(args.export_viz).expanduser().resolve()
                )
            if args.use_builtin:
                resumed_state["mode"] = "builtin"
                for c_entry in resumed_state.get("courses", []):
                    if (
                        c_entry.get("status") != "imported"
                        and c_entry.get("source_kind") == "agent"
                        and find_template(
                            str(c_entry.get("course_id") or c_entry.get("name"))
                        )
                        is not None
                    ):
                        c_entry["source_kind"] = "builtin"
    elif args.resume:
        if store.is_initialized():
            output_fn(f"数据目录 {data_dir} 已完成初始化，无未完成断点，无需续传。")
            install_requested_integrations(dry_run=args.dry_run)
            return 0
        output_fn(
            f"未检测到未完成的断点文件（{checkpoint_path(data_dir)}），请去掉 `--resume` 运行完整初始化。"
        )
        return 1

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

        should_init_data = True
        force_data = bool(args.force_data)
        if store.is_initialized() and not force_data:
            if args.non_interactive or args.dry_run:
                output_fn(
                    f"\n数据目录 {data_dir} 已初始化（保留现有知识树；如需重置请传 --force-data）。"
                )
                should_init_data = False
            else:
                ans = (
                    input_fn(f"\n检测到 {data_dir} 已有初始化的知识树，是否覆盖重建？[y/N]: ")
                    .strip()
                    .lower()
                )
                if ans in {"y", "yes"}:
                    force_data = True
                else:
                    output_fn("已保留现有知识树数据。")
                    should_init_data = False

        if not should_init_data:
            if not args.dry_run:
                _print_env_hint(which_fn, output_fn)
            if not has_conflict:
                install_requested_integrations(dry_run=args.dry_run)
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
        if not args.skip_skills and not state.get("steps", {}).get("skills_mounted"):
            output_fn("\n=== 续传步骤 1/3：挂载 KnowTree Agent Skills ===")
            tdirs = [
                Path(p) for p in state.get("target_dirs", [])
            ] or resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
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

    if args.dry_run:
        output_fn(f"\n[dry-run] 将在 {data_dir} 执行以下初始化计划：")
        output_fn(
            f"  - 构建模式：{state['mode']}"
            + (f"（模型：{state['model']}）" if state["mode"] == "agent" else "")
        )
        output_fn(
            f"  - 结构化大纲归档目录：{state.get('curriculum_dir', resolved_curriculum_dir)}"
        )
        output_fn(
            f"  - 用户画像：{user.education} · {user.major} · 主攻：{user.focus_topics}"
        )
        for entry in state["courses"]:
            spec_hint = f"｜归档 {entry['spec_path']}" if entry.get("spec_path") else ""
            output_fn(
                f"  - 课程：《{entry['name']}》({entry['course_id']})｜"
                f"来源 {entry['source_kind']}｜{entry['origin']}/{entry['ceiling_mode']}｜"
                f"初值 {entry['initial_rating']}｜当前状态 {entry['status']}{spec_hint}"
            )
        if state.get("export_viz"):
            output_fn(f"  - 将导出可视化看板：{state['export_viz']}")
        if not has_conflict:
            install_requested_integrations(dry_run=True)
        return 1 if has_conflict else 0

    save_checkpoint(data_dir, state)

    prev_sigterm = None
    can_set_signal = hasattr(signal, "SIGTERM")
    if can_set_signal:
        try:

            def _handle_sigterm(signum: int, frame: Any) -> None:  # noqa: ARG001
                raise KeyboardInterrupt("Received SIGTERM")

            prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
        except ValueError:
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
        curriculum_skill_file = DEFAULT_CURRICULUM_SKILL_PATH

    current_course_entry: dict[str, Any] | None = None
    run_start_ts = time.monotonic()
    try:
        if not state["steps"].get("config_initialized") or not store.config_path.is_file():
            output_fn("\n=== 步骤 3/3：写入用户信息与构建知识树 ===")
            store.initialize_cold_start(
                user=user,
                courses=[],
                force=bool(state.get("force_data", False)),
                today=state.get("init_date"),
            )
            state["steps"]["config_initialized"] = True
            state["force_data"] = False
            save_checkpoint(data_dir, state)
            output_fn(
                f"  ✓ 已写入用户画像 config.json（{user.education} · {user.major}）"
            )
        else:
            output_fn("\n=== 续传步骤 3/3：继续构建剩余课程知识树 ===")

        total_courses = len(state["courses"])
        already_done = sum(
            1
            for e in state["courses"]
            if e.get("status") == "imported"
            and store.course_path(e["course_id"]).is_file()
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
            if (
                entry.get("status") == "imported"
                and store.course_path(entry["course_id"]).is_file()
            ):
                existing_course = store.load_course(entry["course_id"])
                imported_courses.append(existing_course)
                done_count += 1
                output_fn(
                    f"  {label} [已完成，跳过] 《{existing_course.name}》({existing_course.course_id})"
                )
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

        state["status"] = "completed"
        clear_checkpoint(data_dir)

        total_leaves = sum(
            len(collect_leaves(m.children))
            for c in imported_courses
            for m in c.modules
        )
        output_fn(f"\n初始化完成！数据目录：{data_dir}")
        output_fn(
            f"用户画像：{user.education} · {user.major}"
            + (f" · 主攻：{' / '.join(user.focus_topics)}" if user.focus_topics else "")
        )
        output_fn(f"共加载 {len(imported_courses)} 门课程（{total_leaves} 个预设知识点）。")

    except KeyboardInterrupt:
        if (
            current_course_entry is not None
            and current_course_entry.get("status") != "imported"
        ):
            current_course_entry["status"] = "failed"
            current_course_entry["last_error"] = "用户中断 (KeyboardInterrupt)"
            current_course_entry["updated_at"] = _now_iso()
        save_checkpoint(data_dir, state)
        done_cnt = sum(
            1 for c in state["courses"] if c.get("status") == "imported"
        )
        output_fn(
            f"\n初始化已中断（已完成 {done_cnt}/{len(state['courses'])} 门课程）。\n"
            f"断点已安全保存至：{checkpoint_path(data_dir)}\n"
            f"下次运行 `python3 scripts/init_skills.py --data-dir {data_dir} --resume` 即可从断点继续。"
        )
        return 130
    except Exception as exc:
        if (
            current_course_entry is not None
            and current_course_entry.get("status") != "imported"
        ):
            current_course_entry["status"] = "failed"
            current_course_entry["last_error"] = str(exc)
            current_course_entry["updated_at"] = _now_iso()
        save_checkpoint(data_dir, state)
        done_cnt = sum(
            1 for c in state["courses"] if c.get("status") == "imported"
        )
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

    if not has_conflict:
        install_requested_integrations(dry_run=False)
    _print_env_hint(which_fn, output_fn)
    return 1 if has_conflict else 0
