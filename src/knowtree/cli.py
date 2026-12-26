"""Command-line interface (`knowtree`) for KnowTree.

Provides learning commands and the independent `briefing` RSS/Atom inbox.
All mastery inputs/outputs are strictly `0 ~ 100` integers.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Callable, Sequence

from knowtree.core.models import (
    CeilingMode,
    ChangeSource,
    CourseOrigin,
    ERR_INVALID_ARGUMENT,
    NonLeafPolicy,
    Signal,
    UpdateStatus,
)
from knowtree.core.attachments import normalize_source_inputs
from knowtree.briefing.feeds import (
    BRIEFING_CHANNELS, BRIEFING_PERSPECTIVE_PREFIXES, BriefingReport, DEFAULT_FETCH_TIMEOUT,
    build_briefing_payload, fetch_briefings, init_feeds, load_recent_briefings,
    save_curated_briefing,
)
from knowtree.briefing.curator import build_briefing_curation_prompt, run_briefing_pipeline
from knowtree.agent_runner import DEFAULT_PRINT_TIMEOUT
from knowtree.core.review import DEFAULT_REVIEW_LIMIT, build_store_review_report
from knowtree.core.scoring import (
    collect_leaves,
)
from knowtree.core.storage import (
    KnowTreeError,
    KnowTreeStore,
    UpdateOutcome,
)
from knowtree.core.templates import build_course_from_template, find_template
from knowtree.dashboard.render import export_dashboard, open_in_browser
from knowtree.core.utils import format_timestamp_minute
from knowtree.core.queries import (
    build_get_payload,
    build_history_payload,
    build_search_payload,
    build_summary_payload,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dump_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _parse_int_strict(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected integer, got {raw!r}") from exc


# ---------------------------------------------------------------------------
# Subcommand 2: `summary`
# ---------------------------------------------------------------------------


def _cmd_summary(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    payload = build_summary_payload(
        store, today=args.date,
    )
    if args.json:
        output_fn(_dump_json(payload))
        return 0

    user = payload["user"]
    edu = user.get("education", "")
    major = user.get("major", "")
    topics = user.get("focus_topics") or []
    lines = [
        f"用户画像：{edu} · {major}" + (f" · 主攻：{' / '.join(topics)}" if topics else ""),
        "学科总览："
        + "｜".join(f"{disc} {score}" for disc, score in payload["disciplines"].items()),
    ]
    lines.append("课程概览：")
    for course in payload["courses"]:
        lines.append(
            f"  - {course['name']} ({course['ceiling_mode']}): {course['mastery']} "
            f"({course['measured']}/{course['total']}叶)"
        )
        for module in course["modules"]:
            lines.append(f"    - {module['name']}: {module['mastery']} "
                         f"({module['measured']}/{module['total']})")

    if payload["weak_nodes"]:
        weak_str = "；".join(
            f"{w['path']}({w['mastery']})"
            + (f"[误区：{w['misconception']}]" if w.get("misconception") else "")
            for w in payload["weak_nodes"]
        )
        lines.append(f"近期薄弱/误区：{weak_str}")
    if payload["review_due"]:
        due_str = "；".join(
            f"{d['path']}({d['mastery']}"
            + (f"→{d['target_mastery']}" if "target_mastery" in d else "")
            + ")"
            for d in payload["review_due"]
        )
        lines.append(f"今日可涨分：{due_str}")

    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: `get`
# ---------------------------------------------------------------------------


def _render_get_text(data: dict[str, Any], indent: int = 0) -> list[str]:
    if "items" in data and isinstance(data["items"], list):
        lines: list[str] = []
        for item in data["items"]:
            lines.extend(_render_get_text(item, indent))
        for err in data.get("errors", []):
            lines.append(f"[错误] {err['path']} ({err['code']}): {err['message']}")
        return lines

    prefix = "  " * indent
    kind = data.get("node_kind", "leaf")
    name = data.get("name") or str(data.get("path", "")).rsplit("/", 1)[-1]
    lines = []
    if kind == "course":
        lines.append(
            f"{prefix}[课程] {data['name']} ({data['course_id']}) — "
            f"{data['mastery']} ({data['label']}) | "
            f"ceiling_mode={data['ceiling_mode']}"
        )
        for mod in data.get("modules", []):
            lines.extend(_render_get_text(mod, indent + 1))
    elif kind == "module":
        count_hint = f", 共 {data['children_count']} 项" if "children_count" in data else ""
        lines.append(f"{prefix}[模块] {name} — {data['mastery']} "
                     f"({data['label']}, 实测 {data['measured']}/{data['total']}{count_hint})")
        for child in data.get("children", []):
            lines.extend(_render_get_text(child, indent + 1))
    elif kind == "group":
        lines.append(f"{prefix}[分组] {name} — {data['mastery']} ({data['label']})")
        for child in data.get("children", []):
            lines.extend(_render_get_text(child, indent + 1))
    else:
        extras = [f"ceiling={data.get('ceiling', 100)}"]
        if "stage" in data:
            extras.append(f"stage={data['stage']}")
        if data.get("next_eligible_date"):
            extras.append(f"next_eligible={data['next_eligible_date']}")
        if data.get("cooldown_ready"):
            extras.append("可解锁+10")
        lines.append(
            f"{prefix}- {name} — {data['mastery']} ({data['label']}; {', '.join(extras)})"
        )
        for misconception in data.get("misconceptions", []):
            lines.append(f"{prefix}    误区 [{misconception['at']}]：{misconception['content']}")
        for insight in data.get("insights", []):
            lines.append(f"{prefix}    感悟 [{insight['at']}]：{insight['content']}")
        for point in data.get("learned_points", []):
            lines.append(f"{prefix}    要点 [{point['at']}]：{point['content']}")
        for entry in data.get("contexts", []):
            if entry.get("context"):
                lines.append(f"{prefix}    背景 [{entry['at']}]：{entry['context']}")
            else:
                lines.append(f"{prefix}    来源 [{entry['at']}]")
            for source in entry.get("sources", []):
                lines.append(f"{prefix}      来源：{source['label']} ({source['ref']})")
    return lines


def _cmd_get(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    payload = build_get_payload(store, args.paths, depth=args.depth,
                                full=args.full, today=args.date)

    if args.json:
        output_fn(_dump_json(payload))
    else:
        output_fn("\n".join(_render_get_text(payload)))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: `search`
# ---------------------------------------------------------------------------


def _cmd_search(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    payload = build_search_payload(store, args.keywords, limit=args.limit)
    results = payload["results"]
    if args.json:
        output_fn(_dump_json(payload))
        return 0

    if not results:
        output_fn(f"未找到与 {' / '.join(args.keywords)!r} 匹配的知识点。")
        return 0

    lines = [f"检索 {' / '.join(args.keywords)!r}（共 {len(results)} 条）："]
    for item in results:
        note_hint = ""
        if item["misconceptions"]:
            note_hint = f" | 误区：{item['misconceptions'][-1]['content']}"
        elif item["insights"]:
            note_hint = f" | 感悟：{item['insights'][-1]['content']}"
        elif item["learned_points"]:
            note_hint = f" | 要点：{item['learned_points'][-1]['content']}"
        elif item["contexts"]:
            latest = item["contexts"][-1]
            parts: list[str] = []
            if latest.get("context"):
                parts.append(f"背景：{latest['context']}")
            if latest.get("sources"):
                parts.append("来源：" + "、".join(source["label"] for source in latest["sources"]))
            if parts:
                note_hint = " | " + "；".join(parts)
        lines.append(
            f"  - [{item['node_kind']}] {item['path']} — {item['mastery']} "
            f"({item['label']}, mode={item['ceiling_mode']}){note_hint}"
        )
    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 5 & 6: `update` & `set`
# ---------------------------------------------------------------------------


def _format_outcome_echo(outcome: UpdateOutcome) -> str:
    t = outcome.transition
    path_text = outcome.resolved_path
    redir = (
        f" [redirected from {outcome.redirected_from}]"
        if outcome.redirected_from
        else ""
    )
    if t.status == UpdateStatus.SKIPPED:
        reason = t.skip_reason.value if t.skip_reason else "skipped"
        extra = f", next={t.next_eligible_date}" if t.next_eligible_date else ""
        return f"`{path_text}` `{t.before}`（跳过：{reason}{extra}）{redir}"
    tag = (
        t.signal.value
        if t.signal is not None
        else ("手动纠偏" if t.source == ChangeSource.MANUAL else t.source.value)
    )
    note_part = f"，{t.note}" if t.note else ""
    return f"`{path_text}` `{t.before} → {t.after}`（{tag}{note_part}）{redir}"


def _load_batch_events(raw_batch: str) -> list[dict[str, Any]]:
    text = raw_batch.strip()
    if text.startswith("@"):
        text = Path(text[1:]).expanduser().read_text(encoding="utf-8")
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        parsed = [parsed]
    if isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                raise ValueError("Each item in --batch-json must be a JSON object")
            if not isinstance(item.get("path"), str) or item.get("signal") not in {s.value for s in Signal}:
                raise ValueError("Each batch item requires a string path and valid signal")
            for field in ("note", "insight", "learned", "context"):
                if item.get(field) is not None and not isinstance(item[field], str):
                    raise TypeError(f"{field} must be a string")
            if "sources" in item:
                item["sources"] = normalize_source_inputs(item["sources"])
        return parsed
    raise ValueError("--batch-json must decode to a JSON array or object")


def _cmd_update(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    has_batch = args.batch_json is not None
    has_single = args.path is not None or args.signal is not None
    if has_batch and has_single:
        raise ValueError("Specify either --batch-json OR (--path and --signal), not both")
    if not has_batch and (args.path is None or args.signal is None):
        raise ValueError("Must specify --batch-json OR both --path and --signal")

    if has_batch:
        events = _load_batch_events(args.batch_json)
        if not events:
            raise ValueError("--batch-json cannot be empty")
        outcomes = store.update_batch(
            events,
            default_non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
            default_allow_new_module=args.allow_new_module,
            today=args.date,
        )
    else:
        outcomes = [
            store.update_node(
                path=args.path,
                signal=Signal(args.signal),
                note=args.note,
                insight=args.insight,
                learned=args.learned,
                context=args.context,
                sources=normalize_source_inputs([{"ref": ref} for ref in (args.source or [])]),
                non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
                allow_new_module=args.allow_new_module,
                today=args.date,
            )
        ]

    payload = {
        "ok": True,
        "count": len(outcomes),
        "updates": [o.to_dict() for o in outcomes],
    }
    if args.json:
        output_fn(_dump_json(payload))
    else:
        summary_line = "｜".join(_format_outcome_echo(o) for o in outcomes)
        output_fn(f"知识树更新：{summary_line}")
    return 0


def _cmd_set(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    outcome = store.set_node(
        path=args.path,
        value=args.value,
        note=args.note,
        non_leaf_policy=NonLeafPolicy(args.non_leaf_policy),
        allow_new_module=args.allow_new_module,
        today=args.date,
    )
    payload = {
        "ok": True,
        "update": outcome.to_dict(),
    }
    if args.json:
        output_fn(_dump_json(payload))
    else:
        output_fn(f"知识树更新：{_format_outcome_echo(outcome)}")
    return 0


def _cmd_import_course(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    if args.builtin:
        template = find_template(args.builtin)
        if template is None:
            raise ValueError(f"Unknown built-in course: {args.builtin!r}")
        course = build_course_from_template(
            template, args.rating if args.rating is not None else 0, origin=args.origin,
            ceiling_mode=args.ceiling_mode,
        )
        course = store.persist_course(
            course, force=args.force, today=args.date, now_iso=None,
            note="导入内置课程大纲",
        )
    else:
        if args.spec == "-":
            raw_text = sys.stdin.read()
        else:
            spec_path = Path(args.spec).expanduser()
            if not spec_path.exists():
                raise ValueError(f"Course spec file not found: {spec_path}")
            raw_text = spec_path.read_text(encoding="utf-8")
        course = store.import_course_spec(
            json.loads(raw_text), rating_override=args.rating,
            origin_override=args.origin, ceiling_mode_override=args.ceiling_mode,
            force=args.force, today=args.date,
        )
    leaf_cnt = sum(len(collect_leaves(m.children)) for m in course.modules)
    payload = {
        "ok": True,
        "course": course.to_dict(),
        "module_count": len(course.modules),
        "preset_leaf_count": leaf_cnt,
    }
    if args.json:
        output_fn(_dump_json(payload))
    else:
        output_fn(
            f"已导入课程大纲：{course.name} ({course.course_id})｜学科：{course.discipline}｜"
            f"初始分：{course.initial_rating}｜模式：{course.origin.value}/{course.ceiling_mode.value}｜"
            f"模块：{len(course.modules)}｜预设知识点：{leaf_cnt}"
        )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 8: `review`
# ---------------------------------------------------------------------------


_GAIN_REASON_LABELS = {
    "cooldown_ready": "遗忘曲线到期",
    "recovery": "掉分恢复期",
    "full_mode": "可巩固涨分",
}


def _cmd_review(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    report = build_store_review_report(
        store,
        today=args.date,
        course_filter=args.course,
        limit=args.limit,
        exclude_paths=args.exclude_paths,
    )
    if args.json:
        output_fn(_dump_json(report.to_dict()))
    else:
        lines = [
            f"# KnowTree 今日可巩固涨分清单（{report.as_of_date}）", "",
            f"> 今日共可涨分：**{report.total_eligible}** 项｜本次按最近变更展示：**{len(report.items)}** 项", "",
        ]
        if not report.items:
            lines.append("今日暂无符合条件的待巩固涨分节点，继续按节奏学习即可！")
        else:
            for item in report.items:
                reason_label = _GAIN_REASON_LABELS.get(item.gain_reason, item.gain_reason)
                seen = (
                    format_timestamp_minute(item.last_seen_at, report.as_of_date)
                    if item.last_seen_at
                    else "-"
                )
                note = f" — 历史误区：{item.misconceptions[-1]['content']}" if item.misconceptions else ""
                lines.append(f"- [ ] `{item.path}`：`{item.mastery}`（{item.label}，"
                             f"{reason_label}，今日答对可升至 `{item.target_mastery}`，"
                             f"最近变更 `{seen}`）{note}")
        output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 9: `history`
# ---------------------------------------------------------------------------


def _cmd_history(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    payload = build_history_payload(store, days=args.days, date=args.date,
                                    filter_date=args.filter_date, course=args.course)
    timeline = payload["timeline"]
    if args.json:
        output_fn(_dump_json(payload))
        return 0

    if not timeline:
        output_fn("所选时间范围内暂无知识树变更记录。")
        return 0

    s = payload["summary"]
    lines = [
        f"历史变更统计（共 {s['event_count']} 条｜新增节点 {s['created_nodes']}｜"
        f"提分 {s['applied_gains']}｜涉猎 {s['exposures']}｜误区 {s['misconceptions']}｜陌生 {s['unfamiliars']}｜"
        f"手动纠偏 {s['manual_sets']}｜跳过 {s['skipped']}｜净变化 {s['net_delta']:+d}）"
    ]
    daily_by_date = {item["date"]: item for item in payload["daily"]}
    for day in timeline:
        day_stat = daily_by_date.get(day["date"])
        if day_stat is not None:
            lines.append(
                f"\n[{day_stat['date']}] 事件 {day_stat['event_count']} | "
                f"新增 {day_stat['created_nodes']} | 提分 {day_stat['applied_gains']} | "
                f"涉猎 {day_stat['exposures']} | 误区 {day_stat['misconceptions']} | 陌生 {day_stat['unfamiliars']} | "
                f"净变化 {day_stat['net_delta']:+d}"
            )
        for entry in day["entries"]:
            status_tag = (f"skipped:{entry.get('skip_reason')}"
                          if entry.get("status") == "skipped" and entry.get("skip_reason")
                          else (entry.get("signal") or entry.get("source")))
            redir = f" (from {entry.get('redirected_from')})" if entry.get("redirected_from") else ""
            note = f" — {entry.get('note')}" if entry.get("note") else ""
            time = format_timestamp_minute(entry.get("timestamp"), entry.get("date", ""))
            insight = f" 感悟：{entry['insight']}" if entry.get("insight") else ""
            learned = f" 新学内容：{entry['learned']}" if entry.get("learned") else ""
            context = f" 背景：{entry['context']}" if entry.get("context") else ""
            sources = entry.get("sources", [])
            source_text = " 来源：" + "、".join(source["label"] for source in sources) if sources else ""
            lines.append(
                f"  - {time} {entry.get('resolved_path')}: {entry.get('before')} → {entry.get('after')} "
                f"({status_tag}){redir}{insight}{learned}{context}{source_text}{note}"
            )
    output_fn("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 9: `export-viz`
# ---------------------------------------------------------------------------


def _cmd_export_viz(
    args: argparse.Namespace,
    store: KnowTreeStore,
    *,
    output_fn: Callable[[str], None],
) -> int:
    out_path, data = export_dashboard(
        store,
        output_path=args.output,
        today=args.date,
    )
    opened = open_in_browser(out_path) if args.open else None
    payload = {
        "ok": True,
        "output": str(out_path.resolve()),
        "stats": data["stats"],
    }
    if args.json:
        if args.open:
            payload["opened"] = bool(opened)
        output_fn(_dump_json(payload))
    else:
        s = data["stats"]
        output_fn(
            f"已导出本地可视化看板：{out_path.resolve()} "
            f"（学科 {s['discipline_count']}｜课程 {s['course_count']}｜"
            f"实测叶 {s['measured_leaf_count']}｜平均分 {s['average_mastery']}｜"
            f"今日可涨分 {s['gainable_count']}）"
        )
    return 0


# ---------------------------------------------------------------------------
# Argument Parser & Entry Point
# ---------------------------------------------------------------------------


def _curate_briefing_command(args: argparse.Namespace, store: KnowTreeStore) -> dict[str, Any]:
    if args.export_viz and (args.prompt_only or args.dry_run):
        raise ValueError("--export-viz requires a saved curation (no --prompt-only/--dry-run)")
    provided_report = None
    if args.input:
        try:
            text = sys.stdin.read() if args.input == "-" else Path(args.input).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"无法读取简报输入：{exc}") from exc
        data = json.loads(text)
        if isinstance(data, dict):
            data.pop("ok", None)  # CLI fetch envelope, not part of BriefingReport.
            if args.date:
                data["date"] = args.date
        provided_report = BriefingReport.from_dict(data)
    result = run_briefing_pipeline(
        store, raw_report=provided_report, feed_id=args.feed, date=args.date,
        timeout=args.timeout, include_seen=args.include_seen,
        since_hours=args.since_hours, prompt_only=args.prompt_only, dry_run=args.dry_run,
        max_items=args.max_items, model=args.model, agent_cmd=args.agent_cmd,
        agent_timeout=args.agent_timeout,
    )
    if args.prompt_only:
        return {"ok": True, "prompt": build_briefing_curation_prompt(
            result.raw_report, store, max_items=args.max_items)}
    return {"ok": True, **result.report.to_dict()}


def _render_briefing_get_text(payload: dict[str, Any]) -> str:
    if not payload["found"]:
        avail = "、".join(payload["available_dates"][:10]) if payload["available_dates"] else "无"
        if payload["requested_date"]:
            return f"未找到 {payload['requested_date']} 的前沿简报快照；本地可用日期：{avail}"
        return f"本地暂无前沿简报快照；可用日期：{avail}"
    lines: list[str] = []
    for report in payload["reports"]:
        s = report["sources_summary"]
        lines.append(
            f"# 前沿简报 {report['date']} · {report['mode']} · "
            f"{report['item_count']}/{report['total_item_count']} 条"
        )
        if report["overview"]:
            lines.append(report["overview"])
        status_line = f"信源状态：{s['ok']}/{s['total']} 正常（新增 {s['new_total']} / 抓取 {s['fetched_total']}）"
        if s["failed"]:
            names = "、".join(item["feed_name"] for item in s["failed_feeds"])
            status_line += f" · {s['failed']} 路异常：{names}"
        lines.append(status_line)
        for detail in report.get("sources_status", []):
            if detail["ok"]:
                lines.append(f"  [OK] {detail['feed_name']}：新增 {detail['new_count']} / 抓取 {detail['fetched_count']}")
            else:
                lines.append(f"  [异常] {detail['feed_name']}：{detail['error']}")
        if not report["items"]:
            lines.append("（当前筛选条件下暂无条目）")
        for item in report["items"]:
            title = f"[{item['channel']}] {item['title']}"
            if item.get("url"):
                title += f" {item['url']}"
            lines.append(f"- {title}")
            if item.get("takeaway"):
                lines.append(f"  {item['takeaway']}")
            if item.get("summary"):
                lines.append(f"  {item['summary']}")
            if item.get("related_modules"):
                lines.append("  关联模块：" + "、".join(item["related_modules"]))
    return "\n".join(lines)


def _cmd_briefing(args: argparse.Namespace, store: KnowTreeStore, *,
                  output_fn: Callable[[str], None]) -> int:
    directory = store.briefings_dir
    if args.briefing_action == "init":
        payload = {"ok": True, "feeds": [feed.to_dict() for feed in init_feeds(directory, force=args.force)]}
    elif args.briefing_action == "get":
        payload = build_briefing_payload(
            directory,
            date=args.date,
            days=args.days,
            channel=args.channel,
            perspective=args.perspective,
            keyword=args.keyword,
            include_sources_status=args.include_sources_status,
        )
        output_fn(_dump_json(payload) if args.json else _render_briefing_get_text(payload))
        return 0
    elif args.briefing_action == "list":
        reports = load_recent_briefings(directory, limit=args.limit)
        payload = {"ok": True, "count": len(reports), "briefings": [
            {"date": report["date"], "mode": report["mode"], "item_count": len(report["items"]),
             "sources_status": report["sources_status"]} for report in reports
        ]}
    else:
        if args.briefing_action == "curate":
            payload = _curate_briefing_command(args, store)
            if args.prompt_only:
                output_fn(_dump_json(payload) if args.json else payload["prompt"])
                return 0
        elif args.briefing_action == "fetch":
            if args.export_viz and not args.save:
                raise ValueError("--export-viz requires --save when fetching")
            report = fetch_briefings(directory, feed_id=args.feed, save=args.save,
                                     include_seen=args.include_seen, timeout=args.timeout, date=args.date,
                                     since_hours=None if args.since_hours == 0 else args.since_hours)
        else:
            try:
                raw = sys.stdin.read() if args.input == "-" else Path(args.input).expanduser().read_text(encoding="utf-8")
            except OSError as exc:
                raise ValueError(f"无法读取简报输入：{exc}") from exc
            report = save_curated_briefing(directory, json.loads(raw), date=args.date)
        if args.briefing_action != "curate":
            payload = {"ok": True, **report.to_dict()}
        if args.export_viz:
            path, _ = export_dashboard(store, args.export_viz, today=args.date)
            payload["output"] = str(path.resolve())
    if args.json:
        output_fn(_dump_json(payload))
    elif args.briefing_action == "init":
        output_fn(f"已初始化 {len(payload['feeds'])} 路简报订阅：{directory / 'feeds.json'}")
    elif args.briefing_action == "list":
        lines = [f"前沿简报：最近 {payload['count']} 期"]
        for report in payload["briefings"]:
            failed = sum(not status["ok"] for status in report["sources_status"])
            lines.append(f"{report['date']} · {report['mode']} · {report['item_count']} 条 · {failed} 路异常信源")
        output_fn("\n".join(lines))
    else:
        lines = [f"前沿简报 {payload['date']} · {payload['mode']} · {len(payload['items'])} 条"]
        if payload["overview"]:
            lines.append(payload["overview"])
        for status in payload["sources_status"]:
            lines.append(f"{status['feed_name']}：新增 {status['new_count']} / 抓取 {status['fetched_count']}" if status["ok"]
                         else f"{status['feed_name']}：{status['error']}")
        for item in payload["items"]:
            lines.append(f"- {item['title']} {item['url']}\n  {item['summary']}")
        output_fn("\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="knowtree",
        description="KnowTree: personal dynamic knowledge tree and companion learning CLI",
    )
    parser.add_argument("--data-dir", default=None,
                        help="Override KnowTree data directory (default: KNOWTREE_HOME or repo data/)")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str, handler: Callable[..., int]) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--data-dir", default=argparse.SUPPRESS)
        sub.set_defaults(handler=handler)
        return sub

    summary = add("summary", "Read the global L2+L3 course catalog", _cmd_summary)
    summary.add_argument("--json", action="store_true")
    summary.add_argument("--date")

    get = add("get", "Read one or more knowledge paths", _cmd_get)
    get.add_argument("paths", nargs="+")
    get.add_argument("--depth", type=_parse_int_strict)
    get.add_argument("--full", action="store_true")
    get.add_argument("--date")
    get.add_argument("--json", action="store_true")

    search = add("search", "Search names, IDs, misconceptions, insights, learned content, and contexts", _cmd_search)
    search.add_argument("keywords", nargs="+")
    search.add_argument("--limit", type=_parse_int_strict, default=10)
    search.add_argument("--json", action="store_true")

    update = add("update", "Apply one or more cognitive signals", _cmd_update)
    update.add_argument("--path")
    update.add_argument("--signal", choices=[signal.value for signal in Signal])
    update.add_argument("--note")
    update.add_argument("--insight")
    update.add_argument("--learned")
    update.add_argument("--context")
    update.add_argument("--source", action="append", help="本地文件路径或 http(s) URL，可重复")
    update.add_argument("--batch-json")
    update.add_argument("--non-leaf-policy", choices=[p.value for p in NonLeafPolicy], default="fallback")
    update.add_argument("--allow-new-module", action="store_true")
    update.add_argument("--date")
    update.add_argument("--json", action="store_true")

    set_cmd = add("set", "Manually set a node's mastery", _cmd_set)
    set_cmd.add_argument("--path", required=True)
    set_cmd.add_argument("--value", required=True, type=_parse_int_strict)
    set_cmd.add_argument("--note")
    set_cmd.add_argument("--non-leaf-policy", choices=[p.value for p in NonLeafPolicy], default="fallback")
    set_cmd.add_argument("--allow-new-module", action="store_true")
    set_cmd.add_argument("--date")
    set_cmd.add_argument("--json", action="store_true")

    imp = add("import-course", "Validate and import a curriculum spec or built-in course", _cmd_import_course)
    source = imp.add_mutually_exclusive_group(required=True)
    source.add_argument("--spec")
    source.add_argument("--builtin")
    imp.add_argument("--rating", default=None)
    imp.add_argument("--origin", choices=[o.value for o in CourseOrigin])
    imp.add_argument("--ceiling-mode", choices=[m.value for m in CeilingMode])
    imp.add_argument("--force", action="store_true")
    imp.add_argument("--date")
    imp.add_argument("--json", action="store_true")

    review = add("review", "List today's gainable consolidation items", _cmd_review)
    review.add_argument("--course")
    review.add_argument("--date")
    review.add_argument("--limit", type=_parse_int_strict, default=DEFAULT_REVIEW_LIMIT)
    review.add_argument("--exclude-path", dest="exclude_paths", action="append", default=None)
    review.add_argument("--json", action="store_true")

    history = add("history", "Read daily change history", _cmd_history)
    history.add_argument("--days", type=_parse_int_strict, default=7)
    history.add_argument("--date", help="Reference date for the requested day range")
    history.add_argument("--filter-date", help="Filter exactly one log date")
    history.add_argument("--course")
    history.add_argument("--json", action="store_true")

    viz = add("export-viz", "Export a static dashboard", _cmd_export_viz)
    viz.add_argument("--output", default="dashboard.html")
    viz.add_argument("--date")
    viz.add_argument("--open", action="store_true")
    viz.add_argument("--json", action="store_true")

    briefing = add("briefing", "Manage the independent frontier briefing inbox", _cmd_briefing)
    actions = briefing.add_subparsers(dest="briefing_action", required=True)
    for action in ("init", "get", "fetch", "save", "list", "curate"):
        sub = actions.add_parser(action)
        sub.add_argument("--data-dir", default=argparse.SUPPRESS)
        sub.add_argument("--json", action="store_true")
        if action == "init":
            sub.add_argument("--force", action="store_true")
        elif action == "get":
            sub.add_argument("--date", help="Exact briefing date (YYYY-MM-DD)")
            sub.add_argument("--days", type=_parse_int_strict, help="Latest N days (1..14, mutually exclusive with --date)")
            sub.add_argument("--channel", choices=list(BRIEFING_CHANNELS))
            sub.add_argument("--perspective", choices=list(BRIEFING_PERSPECTIVE_PREFIXES))
            sub.add_argument("--keyword")
            sub.add_argument("--include-sources-status", action="store_true")
        elif action == "list":
            sub.add_argument("--limit", type=_parse_int_strict, default=30)
        else:
            sub.add_argument("--date")
            sub.add_argument("--export-viz")
            if action in {"fetch", "curate"}:
                sub.add_argument("--feed")
                if action == "fetch":
                    sub.add_argument("--save", action="store_true")
                sub.add_argument("--include-seen", action="store_true")
                sub.add_argument("--since-hours", type=_parse_int_strict, default=None,
                                 help="仅保留过去 N 小时内发布的内容（0 表示不限）")
                sub.add_argument("--timeout", type=_parse_int_strict, default=DEFAULT_FETCH_TIMEOUT)
                if action == "curate":
                    sub.add_argument("--input")
                    sub.add_argument("--max-items", type=_parse_int_strict, default=8)
                    sub.add_argument("--model")
                    sub.add_argument("--agent-cmd")
                    sub.add_argument("--agent-timeout", default=DEFAULT_PRINT_TIMEOUT)
                    sub.add_argument("--prompt-only", action="store_true")
                    sub.add_argument("--dry-run", action="store_true")
            else:
                sub.add_argument("--input", required=True)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    output_fn: Callable[[str], None] | None = None,
    error_fn: Callable[[str], None] | None = None,
) -> int:
    out = output_fn if output_fn is not None else print
    err = error_fn if error_fn is not None else (lambda msg: print(msg, file=sys.stderr))
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(args.data_dir)
    try:
        return args.handler(args, store, output_fn=out)
    except KnowTreeError as exc:
        payload = {"ok": False, "error": {"code": exc.code, "message": str(exc), "details": exc.details}}
        err(_dump_json(payload) if getattr(args, "json", False) else f"Error [{exc.code}]: {exc}")
        return 1
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        payload = {"ok": False, "error": {"code": ERR_INVALID_ARGUMENT, "message": str(exc), "details": {}}}
        err(_dump_json(payload) if getattr(args, "json", False) else f"Error [{ERR_INVALID_ARGUMENT}]: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
