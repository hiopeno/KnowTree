#!/usr/bin/env python3
"""移除（卸载）已挂载到各 Agent 客户端目录的 KnowTree Skills。

默认会自动扫描以下 3 个主流客户端目录中的 KnowTree Skills（`knowtree-learning`、
`knowtree-curriculum` 等所有 `skill/*/SKILL.md`）：
  - agents      : `~/.agents/skills`
  - antigravity : `~/.gemini/config/skills`
  - claude      : `~/.claude/skills`

安全特性：
  - 仅移除指向本仓库的软链接或本仓库安装/复制的 Skill 目录，不会误删第三方同名 Skill（如需强制移除请传 `--force`）；
  - 绝不会删除用户学习数据（`~/.knowtree/` 或仓库 `data/`；如需清理学习数据请使用 `scripts/clean_local_data.py`）；
  - 默认执行前打印清单并交互确认，传入 `-y/--yes` 可直接执行；支持 `--dry-run` 预演。

常用示例：
  python3 scripts/remove_skills.py --dry-run
  python3 scripts/remove_skills.py --yes
  python3 scripts/remove_skills.py --target agents --yes
  python3 scripts/remove_skills.py --skill knowtree-curriculum --yes
  python3 scripts/remove_skills.py --dir /path/to/project/.agents/skills --yes
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import shutil
from typing import Callable, Sequence
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_SOURCE_DIR = REPO_ROOT / "skill"
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from knowtree.onboarding import (  # noqa: E402
    get_rule_target_files,
    remove_mcp_config,
    remove_sticky_rule,
)


def get_preset_targets(home_dir: Path | None = None) -> dict[str, Path]:
    home = home_dir if home_dir is not None else Path.home()
    return {
        "agents": home / ".agents" / "skills",
        "antigravity": home / ".gemini" / "config" / "skills",
        "claude": home / ".claude" / "skills",
    }


def discover_skills(skills_root: Path = SKILLS_SOURCE_DIR) -> list[Path]:
    """自动发现仓库内 `skill/*/SKILL.md` 对应的全部 Skill 目录。"""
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
        # 卸载默认扫描全部预设客户端目录，确保不遗漏
        for preset_path in presets.values():
            _add(preset_path)

    return resolved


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
            # 悬空软链接：若原始指向为本仓库路径也允许安全清理
            points_to_repo = str(raw_target).startswith(str(src_resolved.parent))
            return RemovalCandidate(
                skill_name=skill_src.name,
                skill_src=src_resolved,
                dest=dest,
                kind="broken_symlink",
                removable=points_to_repo or force,
                detail=f"失效软链接 -> {raw_target}",
            )

    if dest.is_dir() and _is_matching_skill_copy(dest, skill_src.name):
        return RemovalCandidate(
            skill_name=skill_src.name,
            skill_src=src_resolved,
            dest=dest,
            kind="copy_dir",
            removable=True,
            detail="已复制安装的 KnowTree Skill 目录",
        )

    return RemovalCandidate(
        skill_name=skill_src.name,
        skill_src=src_resolved,
        dest=dest,
        kind="other_dir",
        removable=force,
        detail="非本仓库 Skill 目录/文件（传入 --force 强制移除）",
    )


def collect_removal_candidates(
    skills: Sequence[Path],
    target_dirs: Sequence[Path],
    *,
    force: bool = False,
) -> list[RemovalCandidate]:
    candidates: list[RemovalCandidate] = []
    for tdir in target_dirs:
        for skill_src in skills:
            cand = inspect_candidate(skill_src, tdir, force=force)
            if cand is not None:
                candidates.append(cand)
    return candidates


def remove_candidate(cand: RemovalCandidate) -> None:
    dest = cand.dest
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="remove_skills.py",
        description="卸载 KnowTree Skills、对应 Sticky Rules 与 MCP 注册（不删除学习数据）",
    )
    parser.add_argument(
        "--target",
        action="append",
        default=None,
        help="目标客户端：agents（Codex）| antigravity | claude | all（默认 all；同步卸载对应配置）",
    )
    parser.add_argument(
        "--dir",
        dest="dirs",
        action="append",
        default=None,
        help="自定义 Skill 目录（如 /path/to/project/.agents/skills，可重复）",
    )
    parser.add_argument(
        "--skill",
        dest="skills",
        action="append",
        default=None,
        help="仅移除指定名称的 KnowTree Skill（可重复，如 --skill knowtree-curriculum）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="冲突项（指向其他路径的软链接或非本仓库目录）也强制移除",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅预览将移除的 Skill 路径，不执行实际删除",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="跳过交互确认，直接执行卸载",
    )
    parser.add_argument("--keep-sticky-rules", action="store_true",
                        help="卸载 Skills 时保留已安装的 KnowTree Sticky Rules")
    parser.add_argument("--keep-mcp-config", action="store_true",
                        help="卸载 Skills 时保留 KnowTree MCP 注册")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    skills_root: Path = SKILLS_SOURCE_DIR,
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
        wanted = {name.strip() for raw in args.skills for name in raw.split(",") if name.strip()}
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
        target_dirs = resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
    except ValueError as exc:
        output_fn(f"参数错误：{exc}")
        return 1

    candidates = collect_removal_candidates(
        selected_skills,
        target_dirs,
        force=args.force,
    )
    target_names: set[str]
    if args.target:
        raw_targets = {item.strip().lower() for raw in args.target for item in raw.split(",")}
        if "all" in raw_targets:
            target_names = {"codex", "antigravity", "claude"}
        else:
            target_names = set(raw_targets) & {"antigravity", "claude"}
            if "agents" in raw_targets:
                target_names.add("codex")
    elif not args.dirs:
        target_names = {"codex", "antigravity", "claude"}
    else:
        # A custom skills directory does not identify a global client config.
        target_names = set()
    rule_files = get_rule_target_files(home_dir)
    rules = ([] if args.keep_sticky_rules else
             [rule_files[name] for name in ("codex", "antigravity", "claude")
              if name in target_names])
    mcp_clients = ([] if args.keep_mcp_config else
                   [name for name in ("codex", "antigravity") if name in target_names])

    if not candidates and not rules and not mcp_clients:
        output_fn("未发现可卸载的 Skill 或 KnowTree 集成配置。")
        return 0

    removable = [c for c in candidates if c.removable]
    skipped = [c for c in candidates if not c.removable]

    rule_preview = remove_sticky_rule(rules, dry_run=True)
    mcp_preview = remove_mcp_config(
        home_dir=home_dir, clients=mcp_clients, dry_run=True
    ) if mcp_clients else []

    if not removable and not skipped and not rule_preview and not mcp_preview:
        output_fn("未发现可卸载内容（KnowTree Skills、Sticky Rules 或 MCP 配置均不存在）。")
        return 0

    if removable:
        output_fn(f"发现以下 {len(removable)} 项可移除的 KnowTree Skill：")
        for cand in removable:
            output_fn(f"  - [{cand.skill_name}] {cand.dest}（{cand.detail}）")

    if skipped:
        output_fn(f"\n以下 {len(skipped)} 项因非本仓库安装将被跳过（传入 --force 可强制移除）：")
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
    output_fn("提示：用户学习数据（~/.knowtree 与 data/）未受影响；如需清理数据请运行 `python3 scripts/clean_local_data.py`。")
    return 1 if skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
