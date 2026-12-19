#!/usr/bin/env python3
"""前沿简报一键拉取执行脚本（按需自动拉起本地 RSSHub、默认 Codex 精炼并刷新看板）。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = Path(__file__).resolve().parent
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
for extra_dir in (SRC_DIR, SCRIPTS_DIR):
    if str(extra_dir) not in sys.path:
        sys.path.insert(0, str(extra_dir))

from knowtree.briefings import (FeedConfig, fetch_briefings, init_feeds, load_briefing_focus_topics,
                               save_curated_briefing, save_raw_briefing)  # noqa: E402
from knowtree.briefing_curator import curate_briefing  # noqa: E402
from knowtree.curriculum_agent import DEFAULT_PRINT_TIMEOUT  # noqa: E402
from knowtree.utils import split_csv_tokens  # noqa: E402
from knowtree.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.viz import export_dashboard, open_in_browser  # noqa: E402
from rsshub_start import DEFAULT_RSSHUB_DIR, ensure_rsshub_running  # noqa: E402

DEFAULT_OUTPUT_PATH = REPO_ROOT / "dashboard.html"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _extract_local_ports(feeds: Sequence[FeedConfig]) -> list[int]:
    ports: list[int] = []
    for feed in feeds:
        parsed = urlsplit(feed.url)
        if parsed.hostname not in _LOOPBACK_HOSTS:
            continue
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port not in ports:
            ports.append(port)
    return ports


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_briefing.py", description="拉取前沿简报（默认 Codex 精炼）并更新 KnowTree 看板")
    parser.add_argument("--data-dir", default=None, help="覆盖 KnowTree 数据目录")
    parser.add_argument("--feed", default=None, help="仅抓取指定订阅 ID")
    parser.add_argument("--date", default=None, help="指定简报日期 YYYY-MM-DD（默认当天）")
    parser.add_argument("--timeout", type=int, default=15, help="单源请求超时秒数（默认 15）")
    parser.add_argument("--include-seen", action="store_true", help="包含历史已读条目（便于调试查看）")
    parser.add_argument("--since-hours", type=int, default=24, help="仅保留过去 N 小时内发布的内容（默认 24，传 0 不限时间）")
    parser.add_argument("--raw", action="store_true", help="跳过 AI 精炼，直接保存原始抓取结果")
    parser.add_argument("--max-items", type=int, default=8)
    parser.add_argument("--focus", help="逗号分隔的关注主题")
    parser.add_argument("--model")
    parser.add_argument("--agent-cmd")
    parser.add_argument("--agent-timeout", default=DEFAULT_PRINT_TIMEOUT)
    parser.add_argument("--fallback-raw", action="store_true", help="精炼失败时保存本次原始抓取结果")
    parser.add_argument("--dry-run", action="store_true", help="仅抓取预览，不写快照/去重索引/看板")
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT_PATH), help="导出的 dashboard.html 路径")
    parser.add_argument("--no-export", action="store_true", help="跳过导出 dashboard.html")
    parser.add_argument("--open", action="store_true", help="导出后在默认浏览器打开看板")
    parser.add_argument("--no-auto-start", action="store_true", help="不自动拉起本地 RSSHub")
    parser.add_argument("--rsshub-dir", default=str(DEFAULT_RSSHUB_DIR), help="RSSHub 目录路径")
    parser.add_argument("--json", action="store_true", help="输出纯 JSON 结果")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    output_fn: Callable[[str], None] = print,
    fetch_fn: Callable[..., bytes] | None = None,
    ensure_rsshub_fn: Callable[..., int] = ensure_rsshub_running,
    open_fn: Callable[[Path], bool] = open_in_browser,
) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    feeds = init_feeds(store.briefings_dir)

    if args.feed is not None and args.feed not in {feed.id for feed in feeds}:
        msg = f"未知订阅 ID：{args.feed}"
        output_fn(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if args.json else msg)
        return 1

    target_feeds = [feed for feed in feeds if feed.enabled and (args.feed is None or feed.id == args.feed)]
    if not target_feeds:
        msg = "当前没有启用的前沿简报订阅源，可运行 `python3 scripts/configure_briefing.py` 添加或启用。"
        output_fn(json.dumps({"ok": True, "dry_run": args.dry_run, "items": [], "sources_status": []}, ensure_ascii=False) if args.json else msg)
        return 0

    local_ports = _extract_local_ports(target_feeds)
    if local_ports and not args.no_auto_start:
        rsshub_dir = Path(args.rsshub_dir).expanduser()
        log_sink = (lambda _line: None) if args.json else output_fn
        for port in local_ports:
            ensure_rsshub_fn(rsshub_dir, port=port, daemon=True, output_fn=log_sink)

    use_curation = not args.raw
    try:
        report = fetch_briefings(
            store.briefings_dir,
            feed_id=args.feed,
            save=not args.dry_run and not use_curation,
            include_seen=args.include_seen,
            timeout=args.timeout,
            date=args.date,
            fetch_fn=fetch_fn,
            max_summary_chars=1600 if use_curation else 280,
            since_hours=None if args.since_hours == 0 else args.since_hours,
        )
    except (ValueError, TypeError) as exc:
        output_fn(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) if args.json else f"拉取失败：{exc}")
        return 1

    curation_error = ""
    retained_existing = False
    all_failed = bool(report.sources_status) and all(not status.ok for status in report.sources_status)
    if use_curation:
        if all_failed:
            message = "全部目标信源抓取失败，未执行精炼"
            output_fn(json.dumps({"ok": False, "error": message, **report.to_dict()}, ensure_ascii=False)
                      if args.json else message)
            return 1
        raw_report = report
        try:
            topics = split_csv_tokens(args.focus) if args.focus is not None else load_briefing_focus_topics(store.briefings_dir)
            report = curate_briefing(
                store, raw_report, focus_topics=topics, max_items=args.max_items,
                model=args.model, agent_cmd=args.agent_cmd, agent_timeout=args.agent_timeout,
                output_fn=(lambda _line: None) if args.json else output_fn,
            )
        except (ValueError, TypeError, OSError, TimeoutError) as exc:
            curation_error = str(exc)
            if not args.fallback_raw:
                output_fn(json.dumps({"ok": False, "error": curation_error}, ensure_ascii=False)
                          if args.json else f"精炼失败：{curation_error}")
                return 1
            report = raw_report
        if not args.dry_run:
            if curation_error:
                report = save_raw_briefing(store.briefings_dir, report)
            else:
                report = save_curated_briefing(
                    store.briefings_dir, report.to_dict(), date=args.date,
                    extra_seen_items=raw_report.items, merge_existing=not args.include_seen,
                )
            retained_existing = not raw_report.items and bool(report.items)

    exported_path: Path | None = None
    opened: bool | None = None
    if not args.dry_run and not args.no_export:
        target_html = Path(args.output).expanduser()
        exported_path, _ = export_dashboard(store, target_html, today=args.date)
        if args.open:
            opened = bool(open_fn(exported_path))

    payload: dict[str, Any] = {
        "ok": not all_failed,
        "dry_run": bool(args.dry_run),
        **report.to_dict(),
    }
    if curation_error:
        payload["curation_error"] = curation_error
    if exported_path is not None:
        payload["output"] = str(exported_path.resolve())
    if opened is not None:
        payload["opened"] = opened

    if args.json:
        output_fn(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        if curation_error:
            output_fn(f"精炼失败，已回退原始结果：{curation_error}")
        if retained_existing:
            output_fn(f"本期无新增未读条目，已保留当日既有简报（共 {len(report.items)} 条；如需对已抓内容重新精炼请加 --include-seen）")
        prefix = "[演练未落盘] " if args.dry_run else ""
        output_fn(f"{prefix}前沿简报 {report.date} · {len(report.items)} 条")
        for status in report.sources_status:
            if status.ok:
                output_fn(f"  - [OK] {status.feed_name}：新增 {status.new_count} / 抓取 {status.fetched_count}")
            else:
                output_fn(f"  - [失败] {status.feed_name}：{status.error}")
        for item in report.items:
            output_fn(f"  * {item.title} {item.url}")
        if exported_path is not None:
            output_fn(f"已刷新看板：{exported_path.resolve()}")
        if opened is True:
            output_fn("已在默认浏览器打开看板。")

    return 1 if all_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
