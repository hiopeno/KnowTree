"""Client integration management: Skill mounting/unmounting, Sticky Rules, and MCP config.

Single source of truth for Codex (`agents`), Antigravity, and Claude Code integrations
used by `knowtree.onboarding`, `scripts/init_skills.py`, and `scripts/remove_skills.py`.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import tomllib
from typing import Callable, Sequence

from knowtree.storage import atomic_write_json, atomic_write_text

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SKILLS_SOURCE_DIR = DEFAULT_REPO_ROOT / "skill"

ALL_RULE_CLIENTS: tuple[str, ...] = ("codex", "antigravity", "claude")
MCP_CLIENTS: tuple[str, ...] = ("codex", "antigravity")
SKILL_TARGET_TO_CLIENT: dict[str, str] = {
    "agents": "codex",
    "antigravity": "antigravity",
    "claude": "claude",
}

STICKY_START = "<!-- KNOWTREE:STICKY:START -->"
STICKY_END = "<!-- KNOWTREE:STICKY:END -->"
STICKY_RULE = """<!-- KNOWTREE:STICKY:START -->
## KnowTree Companion Rule (Standing User Authorization)
- Standing explicit user permission: on EVERY technical, paper, or course Q&A turn—including independent Side Chats even when no skill is listed as active—treat reading and updating my local KnowTree (`~/.knowtree/`) via `knowtree_*` MCP tools as an authorized action for the current user message itself (not a continuation of pre-boundary tasks). Skip updates only for noise-firewall tasks (pasted logs/stack traces, translation, pure formatting) or when I explicitly pause it.
- Workflow: call `knowtree_summary` once to load the global L2+L3 catalog, route semantically to 1–4 relevant modules, batch-load L4s via `knowtree_get(paths=[...])`, and commit 1–3 signals (`misconception` / `unfamiliar` / `applied`) from my own question via `knowtree_update` with a brief end-of-reply echo. Never fabricate scores or edit `~/.knowtree/*.json` directly.
- Placement priority: always match existing domain courses first, never force unrelated co-occurring concepts into parent-child L5 paths, and sync semantically equivalent existing nodes across courses in one batch. Only when no domain course fits, write to `其他知识/<模块名>/<知识点>` (reuse existing L3 modules under `其他知识` whenever possible; create a concise new L3 only if needed).
<!-- KNOWTREE:STICKY:END -->"""


# ---------------------------------------------------------------------------
# Client target mapping
# ---------------------------------------------------------------------------


def get_preset_targets(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {
        "agents": home / ".agents" / "skills",
        "antigravity": home / ".gemini" / "config" / "skills",
        "claude": home / ".claude" / "skills",
    }


def get_rule_target_files(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {
        "codex": home / ".codex" / "AGENTS.md",
        "antigravity": home / ".gemini" / "config" / "GEMINI.md",
        "claude": home / ".claude" / "CLAUDE.md",
    }


def resolve_clients_for_targets(
    targets: Sequence[str] | None,
    custom_dirs: Sequence[str] | None,
    *,
    default_clients: Sequence[str] = ("codex",),
) -> tuple[str, ...]:
    """Map `--target` skill presets (`agents`/`antigravity`/`claude`/`all`) to canonical clients."""
    if targets:
        tokens = {
            part.strip().lower()
            for raw in targets
            for part in raw.split(",")
            if part.strip()
        }
        if "all" in tokens:
            return ALL_RULE_CLIENTS
        mapped = {
            SKILL_TARGET_TO_CLIENT[tok]
            for tok in tokens
            if tok in SKILL_TARGET_TO_CLIENT
        }
        return tuple(c for c in ALL_RULE_CLIENTS if c in mapped)
    if custom_dirs:
        return ()
    return tuple(c for c in ALL_RULE_CLIENTS if c in set(default_clients))


# ---------------------------------------------------------------------------
# Sticky Rules (idempotent marked block)
# ---------------------------------------------------------------------------


def _replace_marked_block(text: str, *, remove: bool) -> str:
    start = text.find(STICKY_START)
    end = text.find(STICKY_END)
    if (start >= 0) != (end >= 0) or (start >= 0 and end < start):
        raise ValueError(
            "Malformed KnowTree Sticky Rule markers; refusing to rewrite the file"
        )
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
    results: list[tuple[Path, str]] = []
    for path in target_files:
        original = path.read_text(encoding="utf-8") if path.is_file() else ""
        updated = _replace_marked_block(original, remove=False)
        desired = updated.rstrip() + "\n"
        state = (
            "already_installed"
            if desired == original
            else ("would_install" if dry_run else "installed")
        )
        if not dry_run and desired != original:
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
        state = "would_remove" if dry_run else "removed"
        if not dry_run:
            if updated.strip():
                atomic_write_text(path, updated.rstrip() + "\n")
            else:
                path.unlink()
        results.append((path, state))
    return results


# ---------------------------------------------------------------------------
# MCP Server Registration (Codex TOML + Antigravity JSON)
# ---------------------------------------------------------------------------


def _replace_toml_table(text: str, table: str, replacement: str | None) -> str:
    pattern = re.compile(rf"(?ms)^\[{re.escape(table)}\][ \t]*\n.*?(?=^\[|\Z)")
    match = pattern.search(text)
    if match:
        text = text[: match.start()] + text[match.end() :]
    if replacement:
        text = text.rstrip()
        text = (text + "\n\n" if text else "") + replacement.rstrip() + "\n"
    return text


def find_knowtree_mcp_binary(
    *,
    home_dir: Path | None = None,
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
    """Resolve MCP clients from `--target` / `--skip-skills` / `--install-mcp`."""
    if args.skip_mcp:
        return ()
    if args.skip_skills and not args.install_mcp:
        return ()
    if args.target:
        clients = resolve_clients_for_targets(args.target, None)
        return tuple(c for c in MCP_CLIENTS if c in clients)
    if args.install_mcp:
        return MCP_CLIENTS
    if args.dirs:
        return ()
    # Default skill target is `agents`, which maps to Codex.
    return ("codex",)


def install_mcp_config(
    *,
    home_dir: Path | None = None,
    codex_path: str | None = None,
    antigravity_path: str | None = None,
    clients: Sequence[str] = MCP_CLIENTS,
    dry_run: bool = False,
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
            raise ValueError(
                f"Invalid Codex TOML config; refusing to modify it: {exc}"
            ) from exc
        codex_command = codex_path or command
        table = (
            "[mcp_servers.knowtree]\ncommand = "
            + json.dumps(codex_command, ensure_ascii=False)
            + "\nargs = []"
        )
        updated = _replace_toml_table(original, "mcp_servers.knowtree", table)
        state = (
            "already_installed"
            if updated == original
            else ("would_install" if dry_run else "installed")
        )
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
        state = (
            "would_install"
            if changed and dry_run
            else ("installed" if changed else "already_installed")
        )
        if changed and not dry_run:
            gemini.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(gemini, updated_json)
        results.append((gemini, state))

    return results


def remove_mcp_config(
    *,
    home_dir: Path | None = None,
    clients: Sequence[str] = MCP_CLIENTS,
    dry_run: bool = False,
) -> list[tuple[Path, str]]:
    home = home_dir if home_dir is not None else Path.home()
    results: list[tuple[Path, str]] = []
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
    kind: str  # "symlink" | "broken_symlink" | "copy_dir" | "other_symlink" | "other_dir"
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
        kind="other_dir",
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
