#!/usr/bin/env python3
"""Remove KnowTree Skills, Sticky Rules, and MCP registrations from agent clients."""

from __future__ import annotations

import argparse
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


_bootstrap()

from knowtree.integrations import (  # noqa: E402
    CLIENT_SPECS,
    DEFAULT_SKILLS_SOURCE_DIR,
    collect_removal_candidates,
    discover_skills,
    get_rule_target_files,
    remove_candidate,
    remove_mcp_config,
    remove_sticky_rule,
    resolve_clients_for_targets,
    resolve_target_dirs,
)
from knowtree.utils import split_csv_tokens  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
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


def main(
    argv: Sequence[str] | None = None,
    *,
    skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR,
    home_dir: Path | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    parser = build_parser()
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
        "提示：用户学习数据（~/.knowtree 与 data/）未受影响；"
        "如需清理数据请运行 `python3 scripts/clean_local_data.py`。"
    )
    return 1 if skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
