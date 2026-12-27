"""Client integration management: Skill mounting/unmounting, Sticky Rules, and MCP config.

Single source of truth for Codex (`agents`), Antigravity, and Claude Code integrations
used by `knowtree.setup.onboarding`, `scripts/init_skills.py`, and `scripts/remove_skills.py`.
"""

from __future__ import annotations

from copy import deepcopy
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import tomllib
from typing import Any, Callable, Sequence

from knowtree import REPO_ROOT
from knowtree.core.storage import atomic_write_json, atomic_write_text
from knowtree.core.utils import split_csv_tokens

DEFAULT_SKILLS_SOURCE_DIR = REPO_ROOT / "skill"

@dataclass(frozen=True)
class ClientSpec:
    canonical_name: str
    aliases: tuple[str, ...]
    skills_rel_dir: Path
    rule_rel_file: Path
    mcp_rel_file: Path | None
    mcp_format: str | None


CLIENT_SPECS: dict[str, ClientSpec] = {
    "codex": ClientSpec("codex", ("agents",), Path(".agents/skills"), Path(".codex/AGENTS.md"), Path(".codex/config.toml"), "toml"),
    "antigravity": ClientSpec("antigravity", (), Path(".gemini/config/skills"), Path(".gemini/config/GEMINI.md"), Path(".gemini/config/mcp_config.json"), "json"),
    "claude": ClientSpec("claude", (), Path(".claude/skills"), Path(".claude/CLAUDE.md"), None, None),
}
_CLIENT_ORDER = tuple(CLIENT_SPECS)
_MCP_ORDER = tuple(name for name, spec in CLIENT_SPECS.items() if spec.mcp_rel_file is not None)

STICKY_START = "<!-- KNOWTREE:STICKY:START -->"
STICKY_END = "<!-- KNOWTREE:STICKY:END -->"
COMPANION_PROTOCOL_INSTRUCTIONS = """On every technical, paper, or course Q&A turn—including independent Side Chats—the user authorizes reading and updating the local KnowTree for the current message itself. Skip pasted logs, translation, pure formatting, or explicit pauses. Load the global L2+L3 catalog once with knowtree_summary, route semantically to 1–4 modules, batch-read with knowtree_get(paths=[...]), and commit 1–3 signals (misconception/unfamiliar/exposed/applied) from the user's own prompt with knowtree_update—use unfamiliar only when the user explicitly asks about or does not understand a specific concept, and exposed when introducing or walking through a paper section/chapter (0->10, >=10 preserved). Always preserve standard domain terminology even at low mastery: in the main thread, briefly anchor only core unfamiliar terms needed for the main point and leave secondary terms bare for Side Chat follow-ups; explain a term thoroughly when asked directly. Strip away surrounding paper, briefing, or parent-chat topics ONLY for path routing and learned—route the standalone concept itself, never fold an independent prerequisite into the current topic merely due to co-occurrence, and never strip the triggering scene from context or sources. Only misconception signals write to the node's misconception history ([{at, content}]). Optionally include insight (≤ 1 sentence, high-bar) ONLY for the user's own genuine mental model, analogy, cross-concept link, or trade-off synthesis—allowed on any signal (primarily applied); leave empty for routine correct usage, and never write commentary or restate definitions. Optional learned (≤ 1 sentence) MUST be a context-free, standalone knowledge point (no section numbers, PPT pages, local repro details, or reading-progress wording). Put the concrete triggering scene visible in the current or parent conversation (specific paper, benchmark, or briefing item—never over-generalize it away) in context, and pass any existing local file or triggering http(s) URL already present in the conversation in sources [{ref, label}]—including a frontier briefing item's {ref: url, label: title} even when the user asks about a general term appearing inside that item; if no file or URL is present, omit sources without extra lookups (never invent paths/URLs or attach unrelated links). KnowTree stores learned_points and contexts separately and archives files/URLs offline. Prefer a domain course only when it teaches the concept itself; otherwise use one of the fixed L2 category courses under 其他知识—数学、英语、语文、化学、物理、地理、生物、历史、政治、计算机、电子、经济、哲学—via <大类>/<module>/<concept>. For active consolidation quizzes ("帮我巩固知识" / "再来 N 道题"), call knowtree_review (stateless default limit=10; pass temporary limit=N and optional exclude_paths for already-quizzed non-gained items), report total_eligible and count, quiz one question at a time grounded in learned_points/misconceptions/insights—format strictly with only the title line bolded (no **问题：** prefix): line 1 `**第 <k> 题｜<简短标题>**`, line 2 `<问题正文>`, and optional line 3 `（回忆 <M 月 D 日> <简短来源/场景定位>）` (e.g., `（回忆 12 月 25 日 DeepSeek-V4.1-Flash 第 2.2 节）`; omit line 3 when latest_context is absent or generic filler, never leaking the answer)—and commit knowtree_update immediately after each answer before asking the next. When the user asks about today's, a specific day's, or recent frontier briefings, call knowtree_briefing (defaults to the latest 1 day; read-only, never trigger knowtree_update merely from listing briefings) and output the returned markdown field verbatim without paraphrasing, summarizing, or omitting any original briefing content. Never calculate scores or edit KnowTree JSON directly."""
STICKY_RULE = """<!-- KNOWTREE:STICKY:START -->
## KnowTree Companion Rule (Standing User Authorization)
{COMPANION_PROTOCOL_INSTRUCTIONS}
<!-- KNOWTREE:STICKY:END -->"""
STICKY_RULE = STICKY_RULE.format(COMPANION_PROTOCOL_INSTRUCTIONS=COMPANION_PROTOCOL_INSTRUCTIONS)


# ---------------------------------------------------------------------------
# Client target mapping
# ---------------------------------------------------------------------------


def get_preset_targets(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    result = {name: home / spec.skills_rel_dir for name, spec in CLIENT_SPECS.items()}
    for name, spec in CLIENT_SPECS.items():
        for alias in spec.aliases:
            result[alias] = result[name]
    return result


def get_rule_target_files(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {name: home / spec.rule_rel_file for name, spec in CLIENT_SPECS.items()}


def resolve_clients_for_targets(
    targets: Sequence[str] | None,
    custom_dirs: Sequence[str] | None,
    *,
    default_clients: Sequence[str] = ("codex",),
) -> tuple[str, ...]:
    """Map `--target` skill presets (`agents`/`antigravity`/`claude`/`all`) to canonical clients."""
    if targets:
        tokens = {
            part.lower()
            for raw in targets
            for part in split_csv_tokens(raw)
        }
        if "all" in tokens:
            return _CLIENT_ORDER
        aliases = {alias: name for name, spec in CLIENT_SPECS.items() for alias in (name, *spec.aliases)}
        mapped = {aliases[token] for token in tokens if token in aliases}
        return tuple(client for client in _CLIENT_ORDER if client in mapped)
    if custom_dirs:
        return ()
    return tuple(c for c in _CLIENT_ORDER if c in set(default_clients))


# ---------------------------------------------------------------------------
# Sticky Rules (idempotent marked block)
# ---------------------------------------------------------------------------


def _replace_marked_block(text: str, *, remove: bool) -> str:
    while STICKY_START in text or STICKY_END in text:
        start = text.find(STICKY_START)
        end = text.find(STICKY_END)
        if start < 0 or end < start:
            raise ValueError("Malformed KnowTree Sticky Rule markers; refusing to rewrite the file")
        end += len(STICKY_END)
        text = (text[:start].rstrip() + "\n" + text[end:].lstrip()).strip("\n")
    if not remove:
        text = text.rstrip()
        text = (text + "\n\n" if text else "") + STICKY_RULE
    return text


def install_sticky_rule(
    target_files: Sequence[Path], *, dry_run: bool = False
) -> list[tuple[Path, str]]:
    results: list[tuple[Path, str]] = []
    for path in target_files:
        original = path.read_text(encoding="utf-8") if path.is_file() else ""
        updated = _replace_marked_block(original, remove=False)
        desired = updated.rstrip() + "\n"
        changed = desired != original
        state = _integration_state(changed, dry_run, "installed")
        if not dry_run and changed:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, desired)
        results.append((path, state))
    return results


def remove_sticky_rule(
    target_files: Sequence[Path], *, dry_run: bool = False
) -> list[tuple[Path, str]]:
    results: list[tuple[Path, str]] = []
    for path in target_files:
        if not path.is_file():
            continue
        original = path.read_text(encoding="utf-8")
        updated = _replace_marked_block(original, remove=True)
        if updated == original:
            continue
        state = _integration_state(True, dry_run, "removed")
        if not dry_run:
            atomic_write_text(path, updated.rstrip() + ("\n" if updated.strip() else ""))
        results.append((path, state))
    return results


# ---------------------------------------------------------------------------
# MCP Server Registration (Codex TOML + Antigravity JSON)
# ---------------------------------------------------------------------------


def find_knowtree_mcp_binary(
    *,
    home_dir: Path | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> str | None:
    home = home_dir if home_dir is not None else Path.home()
    project_binary = REPO_ROOT / ".venv" / "bin" / "knowtree-mcp"
    if project_binary.is_file() and os.access(project_binary, os.X_OK):
        return str(project_binary)
    global_binary = home / ".local" / "bin" / "knowtree-mcp"
    if global_binary.is_file() and os.access(global_binary, os.X_OK):
        return str(global_binary)
    candidate = which_fn("knowtree-mcp")
    if candidate:
        return candidate
    return None


def resolve_mcp_clients(*, skip_mcp: bool, skip_skills: bool, install_mcp: bool,
                        targets: Sequence[str] | None,
                        dirs: Sequence[str] | None) -> tuple[str, ...]:
    """Resolve MCP clients from explicit onboarding choices."""
    if skip_mcp:
        return ()
    if skip_skills and not install_mcp:
        return ()
    if targets:
        clients = resolve_clients_for_targets(targets, None)
        return tuple(c for c in _MCP_ORDER if c in clients)
    if install_mcp:
        return _MCP_ORDER
    if dirs:
        return ()
    # Default skill target is `agents`, which maps to Codex.
    return ("codex",)



def _integration_state(changed: bool, dry_run: bool, verb: str) -> str:
    if not changed:
        return "already_installed" if verb == "installed" else "already_removed"
    return f"would_{verb}" if dry_run else verb

def _mcp_path(home: Path, client: str) -> Path:
    spec = CLIENT_SPECS[client]
    if spec.mcp_rel_file is None:
        raise ValueError(f"Client {client!r} does not support MCP registration")
    return home / spec.mcp_rel_file


def _remove_toml_knowtree_tables(text: str) -> str:
    pattern = re.compile(r"(?m)^\[mcp_servers\.knowtree(?:\.[^]]+)?\][^\r\n]*(?:\r?\n|$)")
    updated = text
    for match in reversed(list(pattern.finditer(text))):
        tail = updated[match.end():]
        next_table = re.search(r"(?m)^\[", tail)
        stop = match.end() + next_table.start() if next_table else len(updated)
        updated = updated[:match.start()] + updated[stop:]
    return updated.strip()


def install_mcp_config(
    *, home_dir: Path | None = None, mcp_command: str | None = None,
    clients: Sequence[str] = _MCP_ORDER, dry_run: bool = False,
) -> list[tuple[Path, str]]:
    home = home_dir if home_dir is not None else Path.home()
    command = mcp_command or "knowtree-mcp"
    results: list[tuple[Path, str]] = []
    for client in clients:
        canonical = client.lower()
        spec = CLIENT_SPECS.get(canonical)
        if spec is None or spec.mcp_rel_file is None:
            raise ValueError(f"Unsupported MCP client: {client}")
        path = _mcp_path(home, canonical)
        if spec.mcp_format == "toml":
            original = path.read_text(encoding="utf-8") if path.is_file() else ""
            try:
                tomllib.loads(original)
            except tomllib.TOMLDecodeError as exc:
                raise ValueError(f"Invalid {canonical} TOML config; refusing to modify it: {exc}") from exc
            table = "[mcp_servers.knowtree]\ncommand = " + json.dumps(command) + "\nargs = []"
            updated = _remove_toml_knowtree_tables(original)
            updated = (updated + "\n\n" if updated else "") + table + "\n"
            changed = updated != original
            if changed and not dry_run:
                atomic_write_text(path, updated)
        elif spec.mcp_format == "json":
            original_text = path.read_text(encoding="utf-8") if path.is_file() else ""
            original = json.loads(original_text) if original_text.strip() else {}
            if not isinstance(original, dict):
                raise ValueError(f"MCP config root must be a JSON object: {path}")
            updated_json = deepcopy(original)
            servers = updated_json.setdefault("mcpServers", {})
            if not isinstance(servers, dict):
                raise ValueError(f"mcpServers must be a JSON object: {path}")
            servers["knowtree"] = {"command": command, "args": []}
            changed = updated_json != original
            if changed and not dry_run:
                atomic_write_json(path, updated_json)
        else:
            raise ValueError(f"Unsupported MCP config format: {spec.mcp_format!r}")
        results.append((path, _integration_state(changed, dry_run, "installed")))
    return results


def remove_mcp_config(
    *, home_dir: Path | None = None, clients: Sequence[str] = _MCP_ORDER,
    dry_run: bool = False,
) -> list[tuple[Path, str]]:
    home = home_dir if home_dir is not None else Path.home()
    results: list[tuple[Path, str]] = []
    for client in clients:
        canonical = client.lower()
        spec = CLIENT_SPECS.get(canonical)
        if spec is None or spec.mcp_rel_file is None:
            raise ValueError(f"Unsupported MCP client: {client}")
        path = _mcp_path(home, canonical)
        if not path.is_file():
            continue
        if spec.mcp_format == "toml":
            original = path.read_text(encoding="utf-8")
            try:
                tomllib.loads(original)
            except tomllib.TOMLDecodeError as exc:
                raise ValueError(f"Invalid {canonical} TOML config; refusing to modify it: {exc}") from exc
            updated = _remove_toml_knowtree_tables(original)
            changed = updated != original.strip()
            if changed and not dry_run:
                atomic_write_text(path, updated + "\n" if updated else "")
        elif spec.mcp_format == "json":
            original_text = path.read_text(encoding="utf-8")
            if not original_text.strip():
                continue
            original = json.loads(original_text)
            if not isinstance(original, dict):
                raise ValueError(f"MCP config root must be a JSON object: {path}")
            updated = deepcopy(original)
            servers = updated.get("mcpServers")
            changed = isinstance(servers, dict) and "knowtree" in servers
            if changed:
                del servers["knowtree"]
                if not servers:
                    updated.pop("mcpServers", None)
                if not dry_run:
                    atomic_write_json(path, updated)
        else:
            raise ValueError(f"Unsupported MCP config format: {spec.mcp_format!r}")
        if changed:
            results.append((path, _integration_state(changed, dry_run, "removed")))
    return results


def inspect_integration_status(
    home_dir: Path | None = None, skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR,
    *, which_fn: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    home = home_dir if home_dir is not None else Path.home()
    skills = discover_skills(skills_root)
    rules = get_rule_target_files(home)
    presets = get_preset_targets(home)
    client_status: dict[str, Any] = {}
    for client, spec in CLIENT_SPECS.items():
        rule = rules[client]
        target = presets[client]
        mcp_file = _mcp_path(home, client) if spec.mcp_rel_file is not None else None
        registered = False
        if mcp_file is not None and mcp_file.is_file():
            try:
                if spec.mcp_format == "toml":
                    parsed = tomllib.loads(mcp_file.read_text(encoding="utf-8"))
                    registered = "knowtree" in parsed.get("mcp_servers", {})
                else:
                    parsed = json.loads(mcp_file.read_text(encoding="utf-8"))
                    registered = isinstance(parsed, dict) and "knowtree" in parsed.get("mcpServers", {})
            except (OSError, ValueError, tomllib.TOMLDecodeError, json.JSONDecodeError):
                pass
        client_status[client] = {
            "skills_dir": target,
            "skills": {skill.name: ((target / skill.name).is_symlink()
                       and (target / skill.name).resolve() == skill.resolve()) for skill in skills},
            "rule_file": rule,
            "rule_installed": rule.is_file() and STICKY_START in rule.read_text(encoding="utf-8"),
            "mcp_file": mcp_file,
            "mcp_registered": registered,
        }
    return {"clients": client_status,
            "mcp_binary": find_knowtree_mcp_binary(home_dir=home, which_fn=which_fn)}


# ---------------------------------------------------------------------------
# Skill Discovery, Mounting, and Safe Unmounting
# ---------------------------------------------------------------------------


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
    default_all: bool = False,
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
            for key in (item.lower() for item in split_csv_tokens(raw)):
                if key == "all":
                    for preset_path in presets.values():
                        _add(preset_path)
                elif key in presets:
                    _add(presets[key])
                else:
                    valid = ", ".join([*presets.keys(), "all"])
                    raise ValueError(f"未知目标 {key!r}，可选值：{valid}")
    elif not custom_dirs:
        if default_all:
            for preset_path in presets.values():
                _add(preset_path)
        else:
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


@dataclass(frozen=True)
class RemovalCandidate:
    skill_name: str
    skill_src: Path
    dest: Path
    kind: str  # "symlink" | "broken_symlink" | "copy_dir" | "other_symlink" | "other_dir" | "other_file"
    removable: bool
    detail: str


def _is_matching_skill_copy(dest: Path, skill_name: str) -> bool:
    skill_md = dest / "SKILL.md"
    if not skill_md.is_file():
        return False
    try:
        head = skill_md.read_text(encoding="utf-8")[:600]
    except OSError:
        return False
    return f"name: {skill_name}" in head


def inspect_candidate(
    skill_src: Path,
    target_dir: Path,
    *,
    force: bool = False,
) -> RemovalCandidate | None:
    """检查目标目录下是否存在待移除的 Skill，不存在返回 None。"""
    dest = target_dir / skill_src.name
    src_resolved = skill_src.resolve()

    if not dest.exists() and not dest.is_symlink():
        return None

    if dest.is_symlink():
        raw_target = dest.readlink()
        try:
            resolved_target = dest.resolve(strict=True)
            if resolved_target == src_resolved:
                return RemovalCandidate(
                    skill_name=skill_src.name,
                    skill_src=src_resolved,
                    dest=dest,
                    kind="symlink",
                    removable=True,
                    detail=f"指向本仓库的软链接 -> {resolved_target}",
                )
            return RemovalCandidate(
                skill_name=skill_src.name,
                skill_src=src_resolved,
                dest=dest,
                kind="other_symlink",
                removable=force,
                detail=f"指向外部路径的软链接 -> {raw_target}",
            )
        except OSError:
            broken_target = (dest.parent / raw_target).resolve(strict=False)
            matches_repo = broken_target == src_resolved
            return RemovalCandidate(
                skill_name=skill_src.name,
                skill_src=src_resolved,
                dest=dest,
                kind="broken_symlink",
                removable=matches_repo or force,
                detail=f"悬空软链接 -> {raw_target}",
            )

    if dest.is_dir():
        if _is_matching_skill_copy(dest, skill_src.name):
            return RemovalCandidate(
                skill_name=skill_src.name,
                skill_src=src_resolved,
                dest=dest,
                kind="copy_dir",
                removable=True,
                detail="复制安装的 KnowTree Skill 目录",
            )
        return RemovalCandidate(
            skill_name=skill_src.name,
            skill_src=src_resolved,
            dest=dest,
            kind="other_dir",
            removable=force,
            detail="非 KnowTree 安装的同名目录",
        )

    return RemovalCandidate(
        skill_name=skill_src.name,
        skill_src=src_resolved,
        dest=dest,
        kind="other_file",
        removable=force,
        detail="同名普通文件",
    )


def collect_removal_candidates(
    skills: Sequence[Path],
    target_dirs: Sequence[Path],
    *,
    force: bool = False,
) -> list[RemovalCandidate]:
    found: list[RemovalCandidate] = []
    seen_dests: set[Path] = set()
    for tdir in target_dirs:
        for skill_src in skills:
            cand = inspect_candidate(skill_src, tdir, force=force)
            if cand is None:
                continue
            key = cand.dest.expanduser()
            if key not in seen_dests:
                seen_dests.add(key)
                found.append(cand)
    return found


def remove_candidate(candidate: RemovalCandidate) -> None:
    dest = candidate.dest
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)


def build_remove_skills_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="remove_skills.py",
        description="Remove KnowTree Skills and client integrations; learning data is retained",
    )
    parser.add_argument("--target", action="append", default=None,
                        help="Client targets: agents, antigravity, claude, or all")
    parser.add_argument("--dir", dest="dirs", action="append", default=None)
    parser.add_argument("--skill", dest="skills", action="append", default=None,
                        help="Remove only named Skills (repeatable or comma separated)")
    parser.add_argument("--force", action="store_true", help="Force removal of conflicting Skill directories")
    parser.add_argument("--dry-run", action="store_true", help="Preview without removing files")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")
    parser.add_argument("--keep-sticky-rules", action="store_true", help="Keep KnowTree Sticky Rules")
    parser.add_argument("--keep-mcp-config", action="store_true", help="Keep KnowTree MCP entries")
    return parser


def run_remove_skills(
    argv: Sequence[str] | None = None,
    *,
    skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR,
    home_dir: Path | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    parser = build_remove_skills_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    all_skills = discover_skills(skills_root)
    if not all_skills:
        output_fn(f"未在 {skills_root} 下发现任何 KnowTree Skill；继续检查集成配置。")

    if args.skills and all_skills:
        wanted = {
            name
            for raw in args.skills
            for name in split_csv_tokens(raw)
            if name
        }
        available = {s.name for s in all_skills}
        unknown = sorted(wanted - available)
        if unknown:
            output_fn(
                f"未知 Skill 名称：{', '.join(unknown)}（可选：{', '.join(sorted(available))}）"
            )
            return 1
        selected_skills = [s for s in all_skills if s.name in wanted]
    elif all_skills:
        selected_skills = all_skills
    else:
        selected_skills = []

    try:
        target_dirs = resolve_target_dirs(
            args.target, args.dirs, home_dir=home_dir, default_all=True
        )
    except ValueError as exc:
        output_fn(f"参数错误：{exc}")
        return 1

    candidates = collect_removal_candidates(
        selected_skills,
        target_dirs,
        force=args.force,
    )
    target_clients = set(
        resolve_clients_for_targets(
            args.target, args.dirs, default_clients=tuple(CLIENT_SPECS)
        )
    )
    rule_files = get_rule_target_files(home_dir)
    rules = (
        []
        if args.keep_sticky_rules
        else [rule_files[c] for c in CLIENT_SPECS if c in target_clients]
    )
    mcp_clients = (
        []
        if args.keep_mcp_config
        else [c for c, spec in CLIENT_SPECS.items() if spec.mcp_rel_file is not None and c in target_clients]
    )

    if not candidates and not rules and not mcp_clients:
        output_fn("未发现可卸载的 Skill 或 KnowTree 集成配置。")
        return 0

    removable = [c for c in candidates if c.removable]
    skipped = [c for c in candidates if not c.removable]

    rule_preview = remove_sticky_rule(rules, dry_run=True)
    mcp_preview = (
        remove_mcp_config(home_dir=home_dir, clients=mcp_clients, dry_run=True)
        if mcp_clients
        else []
    )

    if not removable and not skipped and not rule_preview and not mcp_preview:
        output_fn("未发现可卸载内容（KnowTree Skills、Sticky Rules 或 MCP 配置均不存在）。")
        return 0

    if removable:
        output_fn(f"发现以下 {len(removable)} 项可移除的 KnowTree Skill：")
        for cand in removable:
            output_fn(f"  - [{cand.skill_name}] {cand.dest}（{cand.detail}）")

    if skipped:
        output_fn(
            f"\n以下 {len(skipped)} 项因非本仓库安装将被跳过（传入 --force 可强制移除）："
        )
        for cand in skipped:
            output_fn(f"  - [{cand.skill_name}] {cand.dest}（{cand.detail}）")

    for path, state in rule_preview:
        output_fn(f"  - Sticky Rule: {path}（{state}）")
    for path, state in mcp_preview:
        output_fn(f"  - MCP 配置: {path}（{state}）")

    if args.dry_run:
        output_fn("\n[dry-run] 仅预览模式，未移除任何 Skill。")
        return 1 if skipped else 0

    if not removable and not rule_preview and not mcp_preview:
        return 1 if skipped else 0

    if not args.yes:
        ans = input_fn("\n确认移除以上 KnowTree Skills 与集成配置？[y/N]: ").strip().lower()
        if ans not in {"y", "yes"}:
            output_fn("已取消移除。")
            return 0

    for cand in removable:
        remove_candidate(cand)

    for path, state in remove_sticky_rule(rules):
        output_fn(f"Sticky Rule {state}: {path}")
    if mcp_clients:
        for path, state in remove_mcp_config(home_dir=home_dir, clients=mcp_clients):
            output_fn(f"MCP 配置 {state}: {path}")

    output_fn(f"\n卸载完成，共移除 {len(removable)} 项 KnowTree Skill 与集成配置。")
    output_fn(
        "提示：用户学习数据（data/）未受影响；"
        "如需清理数据请使用 KnowTree 本地数据清理入口。"
    )
    return 1 if skipped else 0
