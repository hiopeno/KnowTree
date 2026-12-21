"""KnowTree onboarding orchestrator: skill mounting and course bootstrapping.

Coordinates:
- Discovering and mounting local `skill/*/SKILL.md` bundles into Agent clients
- Idempotent course imports based on files already present on disk
- Interactive, non-interactive, and config-driven course plan construction
- Per-course loading via Agent retrieval (`knowtree.agent_runner`),
  built-in templates, or local Spec JSON files
- Status reporting and optional static dashboard export
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from typing import Any, Callable, Mapping, Sequence

from knowtree.agent_runner import (
    AgentRunner,
    DEFAULT_MAX_RETRIES,
    DEFAULT_PRINT_TIMEOUT,
    DEFAULT_REPO_ROOT,
    default_output,
    extract_json_object_from_text,
    find_agy_binary,
    make_agy_runner,
    make_custom_cmd_runner,
    resolve_default_model,
)
from knowtree.setup.integrations import (
    CLIENT_SPECS,
    DEFAULT_SKILLS_SOURCE_DIR,
    discover_skills,
    find_knowtree_mcp_binary,
    get_rule_target_files,
    inspect_integration_status,
    install_mcp_config,
    install_skill,
    install_sticky_rule,
    resolve_mcp_clients,
    resolve_target_dirs,
)
from knowtree.setup.curriculum import build_curriculum_prompt
from knowtree.core.models import (
    CeilingMode,
    Course,
    CourseOrigin,
    UserProfile,
)
from knowtree.core.scoring import (
    collect_leaves,
    resolve_initial_rating,
)
from knowtree.core.storage import (
    KnowTreeStore,
    atomic_write_json,
    resolve_data_dir,
)
from knowtree.core.templates import (
    CourseTemplate,
    OTHER_KNOWLEDGE_TEMPLATES,
    build_course_from_template,
    default_ceiling_mode,
    find_template,
    is_other_knowledge_course,
    list_builtin_templates,
    validate_and_build_course_spec,
)
from knowtree.core.utils import normalize_key, resolve_date_and_timestamp, slugify_id, split_csv_tokens
from knowtree.dashboard.render import export_dashboard

DEFAULT_SPECS_DIR = DEFAULT_REPO_ROOT / "data" / "specs"
DEFAULT_SOURCE_DIR = DEFAULT_REPO_ROOT / "data" / "chat_file_source"

# ---------------------------------------------------------------------------
# 课程计划收集（交互 / 非交互 / 配置文件）
# ---------------------------------------------------------------------------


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

    ceiling_mode = default_ceiling_mode(origin)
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


def _make_course_plan_entry(
    *,
    name: str,
    rating: int,
    origin: CourseOrigin,
    ceiling_mode: CeilingMode,
    source_kind: str,
    specs_dir: Path,
    course_id: str | None = None,
    spec_path: Path | None = None,
    template_id: str | None = None,
) -> dict[str, Any]:
    tpl = find_template(course_id or name)
    resolved_cid = (
        course_id
        or (tpl.course_id if tpl is not None else slugify_id(name, prefix="course"))
    )
    resolved_spec = (
        str(spec_path.expanduser().resolve())
        if spec_path is not None
        else (
            str((specs_dir / f"{resolved_cid}.json").resolve())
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
    }


def _other_knowledge_entries(specs_dir: Path) -> list[dict[str, Any]]:
    return [
        _make_course_plan_entry(
            name=tpl.name,
            course_id=tpl.course_id,
            rating=0,
            origin=tpl.default_origin,
            ceiling_mode=default_ceiling_mode(tpl.default_origin),
            source_kind="builtin",
            specs_dir=specs_dir,
            template_id=tpl.course_id,
        )
        for tpl in OTHER_KNOWLEDGE_TEMPLATES
    ]


def _collect_extra_spec_entries(
    spec_paths: Sequence[str],
    *,
    specs_dir: Path,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw_path in spec_paths:
        spec_p = Path(raw_path).expanduser().resolve()
        if not spec_p.is_file():
            raise ValueError(f"课程 Spec 文件不存在：{spec_p}")
        spec_data = json.loads(spec_p.read_text(encoding="utf-8"))
        course = validate_and_build_course_spec(spec_data)
        entry = _make_course_plan_entry(
                name=course.name,
                course_id=course.course_id,
                rating=course.initial_rating,
                origin=course.origin,
                ceiling_mode=course.ceiling_mode,
                source_kind="extra_spec",
                specs_dir=specs_dir,
                spec_path=spec_p,
            )
        entry["course"] = course
        entries.append(entry)
    return entries


def _append_unique_entry(
    entries: list[dict[str, Any]], seen_ids: set[str], entry: dict[str, Any]
) -> None:
    course_id = entry["course_id"]
    if course_id not in seen_ids:
        entries.append(entry)
        seen_ids.add(course_id)


def _append_extra_specs_and_inbox(
    entries: list[dict[str, Any]],
    seen_ids: set[str],
    *,
    spec_paths: Sequence[str],
    specs_dir: Path,
) -> None:
    for entry in _collect_extra_spec_entries(spec_paths, specs_dir=specs_dir):
        _append_unique_entry(entries, seen_ids, entry)
    for entry in _other_knowledge_entries(specs_dir):
        _append_unique_entry(entries, seen_ids, entry)


def _build_plan_from_config_file(
    cfg_path: Path,
    *,
    specs_dir: Path,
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
            entry = _make_course_plan_entry(
                name=course.name,
                course_id=course.course_id,
                rating=course.initial_rating,
                origin=course.origin,
                ceiling_mode=course.ceiling_mode,
                source_kind="config_spec",
                specs_dir=specs_dir,
            )
            entry["course"] = course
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
                    default_ceiling_mode(origin).value,
                )
            )
            source_kind = (
                "builtin"
                if (tpl is not None and (use_builtin or is_other_knowledge_course(tpl)))
                else "agent"
            )
            entry = _make_course_plan_entry(
                name=name,
                course_id=item.get("course_id") or (tpl.course_id if tpl else None),
                rating=rating,
                origin=origin,
                ceiling_mode=ceiling_mode,
                source_kind=source_kind,
                specs_dir=specs_dir,
                template_id=tpl.course_id if tpl else None,
            )

        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])

    _append_extra_specs_and_inbox(
        entries, seen_ids, spec_paths=raw.get("extra_specs", []),
        specs_dir=specs_dir,
    )

    return user, entries


def _resolve_skipped_course_keys(raw_skips: Sequence[str] | None) -> set[str]:
    skipped: set[str] = set()
    for raw in raw_skips or []:
        for token in split_csv_tokens(raw):
            tpl = find_template(token)
            if tpl is not None:
                skipped.add(tpl.course_id)
                skipped.add(normalize_key(tpl.name))
            else:
                skipped.add(normalize_key(token))
    return skipped


def _is_template_skipped(tpl: CourseTemplate, skipped_keys: set[str]) -> bool:
    return tpl.course_id in skipped_keys or normalize_key(tpl.name) in skipped_keys


def collect_init_plan(
    args: argparse.Namespace,
    *,
    specs_dir: Path,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    existing_user: UserProfile | None = None,
    existing_course_ids: set[str] | None = None,
) -> tuple[UserProfile, list[dict[str, Any]]]:
    """收集用户画像与待构建课程计划列表（支持配置文件、非交互参数或交互向导）。"""
    use_builtin = bool(args.use_builtin)
    skipped_keys = _resolve_skipped_course_keys(getattr(args, "skip_courses", None))
    default_templates = sorted(
        list_builtin_templates(),
        key=lambda template: template.default_origin != CourseOrigin.COLD_START,
    )
    if args.config:
        return _collect_config_plan(args, specs_dir, use_builtin, skipped_keys)
    if args.non_interactive:
        return _collect_noninteractive_plan(
            args, specs_dir, use_builtin, skipped_keys, default_templates,
        )
    return _collect_interactive_plan(
        args, specs_dir, use_builtin, skipped_keys, default_templates,
        input_fn, output_fn, existing_user, existing_course_ids,
    )


def _collect_config_plan(args: argparse.Namespace, specs_dir: Path,
                         use_builtin: bool, skipped_keys: set[str]) -> tuple[UserProfile, list[dict[str, Any]]]:
    user, entries = _build_plan_from_config_file(
        Path(args.config).expanduser(),
        specs_dir=specs_dir,
        use_builtin=use_builtin,
    )
    seen_ids = {e["course_id"] for e in entries}
    for raw_c in args.courses or []:
        c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
        tpl = find_template(c_name)
        entry = _make_course_plan_entry(
            name=tpl.name if tpl is not None else c_name,
            course_id=tpl.course_id if tpl is not None else None,
            rating=c_rating,
            origin=c_origin,
            ceiling_mode=c_mode,
            source_kind="builtin" if (use_builtin and tpl is not None) else "agent",
            specs_dir=specs_dir,
        )
        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])
    _append_extra_specs_and_inbox(
        entries, seen_ids, spec_paths=args.extra_specs or [],
        specs_dir=specs_dir,
    )
    return user, entries


def _collect_noninteractive_plan(args: argparse.Namespace, specs_dir: Path,
                                 use_builtin: bool, skipped_keys: set[str],
                                 default_templates: Sequence[CourseTemplate]) -> tuple[UserProfile, list[dict[str, Any]]]:
    # Parse `--course` entries: matching a default template overrides its rating/mode
    template_overrides: dict[str, tuple[int, CourseOrigin, CeilingMode]] = {}
    extra_courses: list[tuple[str, int, CourseOrigin, CeilingMode]] = []
    for raw_c in args.courses or []:
        c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
        tpl = find_template(c_name)
        if tpl is not None and any(t.course_id == tpl.course_id for t in default_templates):
            template_overrides[tpl.course_id] = (c_rating, c_origin, c_mode)
        else:
            extra_courses.append((c_name, c_rating, c_origin, c_mode))

    focus_topics: list[str] = []
    entries = []
    seen_ids = set()

    for tpl in default_templates:
        if _is_template_skipped(tpl, skipped_keys):
            continue
        if tpl.course_id in template_overrides:
            rating, origin, cmode = template_overrides[tpl.course_id]
        else:
            default_rating = 60 if tpl.default_origin == CourseOrigin.COLD_START else 0
            rating = default_rating
            origin = tpl.default_origin
            cmode = tpl.default_ceiling_mode
        if origin == CourseOrigin.ADDED:
            focus_topics.append(tpl.name)
        entry = _make_course_plan_entry(
            name=tpl.name,
            course_id=tpl.course_id,
            rating=rating,
            origin=origin,
            ceiling_mode=cmode,
            source_kind="builtin" if use_builtin else "agent",
            specs_dir=specs_dir,
            template_id=tpl.course_id,
        )
        entries.append(entry)
        seen_ids.add(entry["course_id"])

    for c_name, c_rating, c_origin, c_mode in extra_courses:
        tpl = find_template(c_name)
        if tpl is not None and is_other_knowledge_course(tpl):
            continue
        entry = _make_course_plan_entry(
            name=c_name,
            rating=c_rating,
            origin=c_origin,
            ceiling_mode=c_mode,
            source_kind="builtin" if (use_builtin and tpl is not None) else "agent",
            specs_dir=specs_dir,
        )
        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])

    _append_extra_specs_and_inbox(
        entries, seen_ids, spec_paths=args.extra_specs or [],
        specs_dir=specs_dir,
    )

    if args.focus_topics:
        for t in split_csv_tokens(args.focus_topics):
            if t not in focus_topics:
                focus_topics.append(t)

    user = UserProfile(
        education=(args.education or "研究生一年级").strip(),
        major=(args.major or "计算机科学与技术").strip(),
        focus_topics=focus_topics,
    )
    return user, entries


def _collect_interactive_plan(args: argparse.Namespace, specs_dir: Path,
                              use_builtin: bool, skipped_keys: set[str],
                              default_templates: Sequence[CourseTemplate],
                              input_fn: Callable[[str], str], output_fn: Callable[[str], None],
                              existing_user: UserProfile | None,
                              existing_course_ids: set[str] | None = None) -> tuple[UserProfile, list[dict[str, Any]]]:
    mode_desc = (
        "离线内置预设模板模式"
        if use_builtin
        else f"Agent 实时联网检索建树模式（模型：{args.model} + knowtree-curriculum）"
    )
    output_fn(f"\n=== 步骤 2/3：用户信息记录与课程选择（{mode_desc}） ===")
    education = existing_user.education if existing_user else (
        input_fn(f"1. 学历/阶段 [默认: {args.education or '研究生一年级'}]: ").strip()
        or (args.education or "研究生一年级")
    )
    major = existing_user.major if existing_user else (
        input_fn(f"2. 专业/方向 [默认: {args.major or '计算机科学与技术'}]: ").strip()
        or (args.major or "计算机科学与技术")
    )

    existing_ids = existing_course_ids or set()
    pending_selections: list[
        tuple[str, str | None, CourseOrigin, CeilingMode, int, str]
    ] = []
    focus_topics = list(existing_user.focus_topics) if existing_user else []
    step_no = 3
    for tpl in default_templates:
        if _is_template_skipped(tpl, skipped_keys):
            continue
        if tpl.course_id in existing_ids:
            output_fn(f"    已存在，跳过默认课《{tpl.name}》")
            continue
        if tpl.default_origin == CourseOrigin.COLD_START:
            prompt_txt = f"{step_no}. 是否加载冷启动基础课《{tpl.name}》（已学基础课 / full 模式）？[Y/n]: "
            default_score = 60
        else:
            prompt_txt = f"{step_no}. 是否加载自选前沿课《{tpl.name}》（新学课程 / 遗忘曲线渐进上限模式）？[Y/n]: "
            default_score = 0
        step_no += 1
        ans = input_fn(prompt_txt).strip().lower()
        if ans not in {"n", "no"}:
            pending_selections.append(
                (
                    tpl.name,
                    tpl.course_id,
                    tpl.default_origin,
                    tpl.default_ceiling_mode,
                    default_score,
                    "builtin" if use_builtin else "agent",
                )
            )
            if tpl.default_origin == CourseOrigin.ADDED:
                focus_topics.append(tpl.name)

    if not use_builtin:
        raw_extra_courses = input_fn(
            f"{step_no}. 是否还要用 Agent 动态检索建树其他课程（逗号分隔课程名，如 概率论, MIT 6.S081，留空跳过）: "
        ).strip()
        step_no += 1
        for cname in split_csv_tokens(raw_extra_courses):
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
                c_origin = CourseOrigin.COLD_START
                c_mode, c_def = default_ceiling_mode(c_origin), 30
            else:
                c_origin = CourseOrigin.ADDED
                c_mode, c_def = default_ceiling_mode(c_origin), 0
            pending_selections.append((cname, None, c_origin, c_mode, c_def, "agent"))

    for raw_c in args.courses or []:
        c_name, c_rating, c_origin, c_mode = _parse_course_arg(raw_c)
        tpl = find_template(c_name)
        if tpl is not None and is_other_knowledge_course(tpl):
            continue
        pending_selections.append(
            (
                tpl.name if tpl is not None else c_name,
                tpl.course_id if tpl else None,
                c_origin,
                c_mode,
                c_rating,
                "builtin" if (use_builtin and tpl is not None) else "agent",
            )
        )

    if existing_user is None:
        raw_topics = input_fn(
            f"{step_no}. 其他关注专题标签（逗号分隔，仅记录于用户画像，留空跳过）: "
        ).strip()
        for t in split_csv_tokens(raw_topics):
            if t not in focus_topics:
                focus_topics.append(t)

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
            specs_dir=specs_dir,
        )
        if entry["course_id"] not in seen_ids:
            entries.append(entry)
            seen_ids.add(entry["course_id"])

    _append_extra_specs_and_inbox(
        entries, seen_ids, spec_paths=args.extra_specs or [],
        specs_dir=specs_dir,
    )

    user = UserProfile(education=education, major=major, focus_topics=focus_topics)
    return user, entries

# ---------------------------------------------------------------------------
# 单门课程构建与导入执行器（支持自动重试与归档复用）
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
    output_fn: Callable[[str], None],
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
        course = build_course_from_template(
            tpl, rating, origin=origin, ceiling_mode=ceiling_mode,
        )
        course = store.persist_course(
            course, force=True, today=init_date, now_iso=None,
            note="导入内置课程模板",
        )
        entry["course_id"] = course.course_id
        return course

    # --- Config-inline Spec ---
    if source_kind == "config_spec":
        return store.persist_course(entry["course"], force=True, today=init_date,
                                    now_iso=None, note="导入配置课程大纲")

    # --- 2. 外部 Spec 文件 ---
    if source_kind == "extra_spec":
        spec_p = Path(str(entry["spec_path"]))
        output_fn(f"  {index_label} [Spec 导入] 正在导入《{entry['name']}》({spec_p})...")
        return store.persist_course(entry["course"], force=True, today=init_date,
                                    now_iso=None, note="导入课程 Spec")

    # --- 3. Agent 实时联网检索 ---
    spec_p = Path(str(entry["spec_path"]))
    spec_data: dict[str, Any] | None = None
    course: Course | None = None

    if spec_p.is_file() and not entry.get("refresh_curriculum", False):
        try:
            spec_data = json.loads(spec_p.read_text(encoding="utf-8"))
            course = validate_and_build_course_spec(
                spec_data, rating_override=rating, origin_override=origin,
                ceiling_mode_override=ceiling_mode, require_sources=True,
            )
            output_fn(f"  {index_label} [归档复用] 《{entry['name']}》直接导入...")
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            spec_data = None
            course = None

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
            retry_tag = f"（第 {attempt}/{total_attempts} 次尝试）" if attempt > 1 else ""
            output_fn(
                f"  {index_label} [Agent:{model}] 正在配合 knowtree-curriculum 检索并构建《{entry['name']}》{retry_tag}..."
            )
            prompt = build_curriculum_prompt(
                course_entry=entry,
                spec_path=spec_p,
                user=user,
                existing_disciplines=existing_disciplines,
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
                if attempt < total_attempts:
                    output_fn(f"    ! {last_err}，准备自动重试...")
                    continue
                raise RuntimeError(last_err)

            if not spec_p.is_file():
                extracted = extract_json_object_from_text(stdout)
                if extracted is not None:
                    atomic_write_json(spec_p, extracted)

            try:
                spec_data = json.loads(spec_p.read_text(encoding="utf-8"))
                course = validate_and_build_course_spec(
                    spec_data, rating_override=rating, origin_override=origin,
                    ceiling_mode_override=ceiling_mode, require_sources=True,
                )
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                last_err = f"Spec 校验失败：{exc}"
                if attempt < total_attempts:
                    output_fn(f"    ! {last_err}，将携带报错反馈给 {model} 自动修复...")
                    continue
                raise ValueError(last_err) from exc

            break

    assert spec_data is not None and course is not None
    course = store.persist_course(course, force=True, today=init_date,
                                  now_iso=None, note="导入 Agent 课程大纲")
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
    return course


# ---------------------------------------------------------------------------
# 状态报告
# ---------------------------------------------------------------------------


def _render_status(
    skills: Sequence[Path],
    *,
    home_dir: Path | None,
    skills_root: Path,
    data_dir: Path,
    specs_dir: Path,
    output_fn: Callable[[str], None],
    which_fn: Callable[[str], str | None],
) -> int:
    status = inspect_integration_status(home_dir, skills_root=skills_root, which_fn=which_fn)
    output_fn("=== KnowTree Skills 挂载状态 ===")
    output_fn(f"本地仓库 Skill（{len(skills)} 个）：" + ", ".join(s.name for s in skills))
    for client, entry in status["clients"].items():
        output_fn(f"\n[{client}] {entry['skills_dir']}")
        for skill_name, aligned in entry["skills"].items():
            label = "已软链（指向当前仓库）" if aligned else "未挂载或不是当前仓库软链"
            output_fn(f"  - {skill_name}: {label}")

    output_fn("\n=== KnowTree Sticky Rules ===")
    for client, entry in status["clients"].items():
        label = "已安装" if entry["rule_installed"] else "未安装"
        output_fn(f"  - {client}: {label} ({entry['rule_file']})")
    output_fn("\nKnowTree MCP：" + "；".join(
        f"{client}={'已注册' if entry['mcp_registered'] else '未注册'}"
        for client, entry in status["clients"].items() if entry["mcp_file"] is not None
    ))

    cli_path = which_fn("knowtree")
    agy_path = find_agy_binary(home_dir=home_dir, which_fn=which_fn)
    output_fn(
        f"\nknowtree CLI: {cli_path}"
        if cli_path
        else "\nknowtree CLI: 未在 PATH 中找到（建议运行：uv tool install --force --editable . --python 3.12）"
    )
    mcp_path = status["mcp_binary"]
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
        sorted(specs_dir.glob("*.json")) if specs_dir.is_dir() else []
    )
    output_fn(
        f"结构化课程大纲归档目录：{specs_dir}（共 {len(archived_curricula)} 份 JSON）"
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
        description="KnowTree 一体化初始化：挂载 Skills、记录用户信息并构建课程知识树",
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

    default_model = resolve_default_model()
    parser.add_argument(
        "--model",
        default=default_model,
        help=f"调用 Antigravity CLI 时使用的模型 ID（默认：{default_model}，可用 KNOWTREE_MODEL 覆盖）",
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
        "--agent-timeout",
        dest="agent_timeout",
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

    parser.add_argument(
        "--data-dir",
        default=None,
        help="KnowTree 数据目录（默认 $KNOWTREE_HOME 或仓库 data/）",
    )
    parser.add_argument(
        "--specs-dir",
        default=None,
        help=f"联网检索生成的结构化课程大纲归档目录（默认：{DEFAULT_SPECS_DIR}）",
    )
    parser.add_argument(
        "--source-dir",
        default=None,
        help=f"对话附件归档目录（默认：{DEFAULT_SOURCE_DIR.resolve()}）",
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
        "--course",
        dest="courses",
        action="append",
        default=None,
        help=(
            "覆盖默认课程自评或额外添加课程，格式：'课程名[:评分[:cold_start|added]]'"
            "（如 '线性代数:60'、'CS336:10'、'概率论:30:cold_start'，可重复）"
        ),
    )
    parser.add_argument(
        "--skip-course",
        dest="skip_courses",
        action="append",
        default=None,
        help="跳过默认课程（支持课程名、course_id 或别名，可逗号分隔或重复指定）",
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
    parser.add_argument("--refresh-curriculum", action="store_true", help="忽略有效归档大纲并重新检索")

    parser.add_argument("--dry-run", action="store_true", help="仅预览操作，不修改任何文件或软链接")
    parser.add_argument(
        "--status", action="store_true", help="查看 Skills 挂载状态、CLI 路径、课程大纲归档与知识树状态"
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
            print_timeout=args.agent_timeout,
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
            print_timeout=args.agent_timeout,
            output_fn=output_fn,
        )
    return None


def _apply_integrations(args: argparse.Namespace, *, skills: Sequence[Path],
                        skills_root: Path, home_dir: Path | None,
                        which_fn: Callable[[str], str | None],
                        output_fn: Callable[[str], None]) -> bool:
    conflict = False
    target_dirs = [] if args.skip_skills else resolve_target_dirs(args.target, args.dirs, home_dir=home_dir)
    labels = {"linked": "已创建软链接", "copied": "已复制", "already_linked": "已挂载（跳过）",
              "skipped_conflict": "存在冲突", "would_link": "[dry-run] 将创建软链接",
              "would_copy": "[dry-run] 将复制"}
    for target in target_dirs:
        for skill in skills:
            state, dest = install_skill(skill, target, copy_mode=args.copy,
                                        force=args.force, dry_run=args.dry_run)
            conflict |= state == "skipped_conflict"
            output_fn(f"{skill.name}: {labels.get(state, state)} ({dest})")
    rule_files = get_rule_target_files(home_dir)
    rule_names = set(CLIENT_SPECS) if not args.rule_target else {
        token.lower() for raw in args.rule_target for token in split_csv_tokens(raw)
    }
    if "all" in rule_names:
        rule_names = set(CLIENT_SPECS)
    unknown = rule_names - set(CLIENT_SPECS)
    if unknown:
        raise ValueError(f"未知规则目标：{', '.join(sorted(unknown))}")
    if args.install_sticky_rule:
        for path, state in install_sticky_rule(
            [rule_files[name] for name in CLIENT_SPECS if name in rule_names], dry_run=args.dry_run
        ):
            output_fn(f"Sticky Rule {state}: {path}")
    clients = resolve_mcp_clients(skip_mcp=args.skip_mcp, skip_skills=args.skip_skills,
                                  install_mcp=args.install_mcp, targets=args.target, dirs=args.dirs)
    if clients:
        command = find_knowtree_mcp_binary(home_dir=home_dir, which_fn=which_fn) or "knowtree-mcp"
        for path, state in install_mcp_config(home_dir=home_dir, mcp_command=command,
                                               clients=clients, dry_run=args.dry_run):
            output_fn(f"MCP {state}: {path}")
    return conflict


def _execute_imports(entries: list[dict[str, Any]], *, store: KnowTreeStore,
                     user: UserProfile, args: argparse.Namespace,
                     runner: AgentRunner | None, output_fn: Callable[[str], None]) -> list[Course]:
    courses: list[Course] = []
    total = len(entries)
    for index, entry in enumerate(entries, 1):
        cid = entry["course_id"]
        target = store.course_path(cid)
        if target.is_file() and not args.force_data:
            course = store.load_course(cid)
            output_fn(f"[{index}/{total}] 已导入，跳过《{course.name}》")
            courses.append(course)
            continue
        entry["refresh_curriculum"] = args.refresh_curriculum
        if args.use_builtin and entry.get("source_kind") == "agent" and find_template(cid):
            entry["source_kind"] = "builtin"
        course = _import_single_course(
            entry, store=store, user=user, model=args.model, init_date=args.date,
            max_retries=max(0, args.max_retries), agent_runner=runner,
            output_fn=output_fn,
            index_label=f"[{index}/{total}]",
        )
        courses.append(course)
    return courses


def run_onboarding(argv: Sequence[str] | None = None, *,
                   skills_root: Path = DEFAULT_SKILLS_SOURCE_DIR,
                   home_dir: Path | None = None, specs_dir: Path | None = None,
                   input_fn: Callable[[str], str] = input,
                   output_fn: Callable[[str], None] = default_output,
                   which_fn: Callable[[str], str | None] = shutil.which,
                   agent_runner: AgentRunner | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else (
        home_dir / ".knowtree" if home_dir else resolve_data_dir(None))
    curr_dir = Path(args.specs_dir).expanduser().resolve() if args.specs_dir else (
        specs_dir.resolve() if specs_dir else
        ((data_dir / "specs").resolve() if home_dir else DEFAULT_SPECS_DIR.resolve()))
    skills = discover_skills(skills_root)
    if args.status:
        return _render_status(skills, home_dir=home_dir, skills_root=skills_root,
                              data_dir=data_dir, specs_dir=curr_dir,
                              output_fn=output_fn, which_fn=which_fn)
    if not skills and not args.skip_skills:
        output_fn(f"未发现 Skill 文件：{skills_root}")
        return 1
    if args.skip_data:
        try:
            return 1 if _apply_integrations(
                args, skills=skills, skills_root=skills_root, home_dir=home_dir,
                which_fn=which_fn, output_fn=output_fn,
            ) else 0
        except ValueError as exc:
            output_fn(f"参数错误：{exc}")
            return 1
    source_dir = Path(args.source_dir).expanduser().resolve() if args.source_dir else DEFAULT_SOURCE_DIR.resolve()
    store = KnowTreeStore(data_dir, source_dir=source_dir)
    initialized = store.is_initialized()
    if initialized and not args.source_dir:
        configured_source_dir = store.load_config().source_dir
        if configured_source_dir:
            source_dir = Path(configured_source_dir).expanduser().resolve()
            store = KnowTreeStore(data_dir, source_dir=source_dir)
    try:
        if initialized and not args.force_data:
            user = store.load_config().user
            output_fn("保留现有知识树；已存在的课程会自动跳过。")
            if args.config or args.non_interactive:
                output_fn(f"复用已有用户画像：{user.education} · {user.major}")
            _, entries = collect_init_plan(
                args, specs_dir=curr_dir, input_fn=input_fn,
                output_fn=output_fn, existing_user=user,
                existing_course_ids={c.course_id for c in store.list_courses()},
            )
        else:
            user, entries = collect_init_plan(
                args, specs_dir=curr_dir, input_fn=input_fn, output_fn=output_fn,
            )
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        output_fn(f"初始化参数错误：{exc}")
        return 1

    try:
        runner = None if args.use_builtin else _resolve_agent_runner(
            args, home_dir=home_dir, which_fn=which_fn,
            output_fn=output_fn, injected_runner=agent_runner,
        )
    except (ValueError, TypeError) as exc:
        output_fn(f"Agent 参数错误：{exc}")
        return 1

    try:
        conflict = _apply_integrations(
            args, skills=skills, skills_root=skills_root, home_dir=home_dir,
            which_fn=which_fn, output_fn=output_fn,
        )
    except ValueError as exc:
        output_fn(f"参数错误：{exc}")
        return 1
    if conflict:
        return 1

    if args.dry_run:
        output_fn(f"[dry-run] 将处理 {len(entries)} 门课程；数据目录：{data_dir}")
        return 0
    if initialized and not args.force_data:
        config = store.load_config()
        if config.source_dir is None or args.source_dir:
            config.source_dir = str(source_dir)
            _, _, config.updated_at = resolve_date_and_timestamp(args.date, None)
            store.save_config(config)
    if not initialized or args.force_data:
        store.initialize_cold_start(user, [], force=args.force_data, today=args.date,
                                    source_dir=source_dir)
    try:
        courses = _execute_imports(entries, store=store, user=user, args=args,
                                   runner=runner, output_fn=output_fn)
        if args.export_viz:
            path, _ = export_dashboard(store, args.export_viz, today=args.date)
            output_fn(f"看板已导出：{path.resolve()}")
        output_fn(f"初始化完成：{len(courses)} 门课程，数据目录 {data_dir}")
        return 0
    except KeyboardInterrupt:
        output_fn("初始化已中断；再次运行时会跳过已导入课程并复用有效的大纲文件。")
        return 130
    except Exception as exc:
        output_fn(f"初始化失败：{exc}")
        return 1
