#!/usr/bin/env python3
"""前沿简报订阅源配置脚本（支持交互式菜单与命令行管理 GitHub、arXiv 与 X）。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from knowtree import DEFAULT_RSSHUB_DIR  # noqa: E402
from knowtree.briefing.sources import (
    DEFAULT_RSSHUB_URL, FeedConfig, build_feed_from_spec,
    has_github_access_token, has_twitter_auth_token,
)
from knowtree.briefing.feeds import init_feeds, save_feeds_config  # noqa: E402
from knowtree.core.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.core.utils import split_csv_tokens  # noqa: E402

def _upsert_feed(feeds: list[FeedConfig], new_feed: FeedConfig) -> tuple[list[FeedConfig], str]:
    updated = list(feeds)
    for idx, current in enumerate(updated):
        if current.id == new_feed.id or current.url == new_feed.url:
            updated[idx] = new_feed
            return updated, "更新"
    updated.append(new_feed)
    return updated, "新增"


def _warn_github_api_token(feeds: Sequence[FeedConfig], rsshub_dir: Path,
                           output_fn: Callable[[str], None]) -> None:
    if any(feed.url.startswith(DEFAULT_RSSHUB_URL) and "/github/" in feed.url for feed in feeds) and not has_github_access_token(rsshub_dir):
        output_fn("提示：RSSHub/.env 尚未配置 GITHUB_ACCESS_TOKEN，GitHub API 匿名请求可能受限。")


def _parse_github_cli_spec(raw: str, *, state: str = "", labels: Sequence[str] = (),
                          category: str = "", limit: int = 10) -> dict[str, object]:
    repo, separator, kind = raw.rpartition(":")
    if not separator or ("://" in raw and kind not in {"releases", "issues", "pulls", "discussions"}):
        repo, kind = raw, "releases"
    return {"repo": repo, "kind": kind, "state": state, "labels": list(labels), "category": category, "limit": limit}


def _format_feeds_lines(feeds: Sequence[FeedConfig]) -> list[str]:
    if not feeds:
        return ["当前订阅列表为空。"]
    lines = [f"当前共 {len(feeds)} 路前沿简报订阅："]
    for idx, feed in enumerate(feeds, start=1):
        state = "启用" if feed.enabled else "停用"
        lines.append(
            f"  {idx}. [{state}] {feed.id} ({feed.channel}) · {feed.name} · limit={feed.limit}\n"
            f"     {feed.url}"
        )
    return lines


def _prompt_arxiv_feed(
    feeds: list[FeedConfig],
    *,
    base_url: str,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> list[FeedConfig]:
    name = input_fn("订阅名称（例如 arXiv · 强化学习）：").strip()
    keywords = split_csv_tokens(input_fn("主检索关键词（建议英文，逗号分隔，多个词按 OR 匹配）："))
    must_match = split_csv_tokens(input_fn("附加必含词（可选，如 agent,LLM，直接回车跳过）："))
    categories = split_csv_tokens(input_fn("arXiv 分类过滤（可选，如 cs.AI,cs.CL，直接回车跳过）："))
    raw_limit = input_fn("每次最多拉取条数（默认 10）：").strip()
    limit = int(raw_limit) if raw_limit else 10
    existing = next((f for f in feeds if f.name == " ".join(name.split())), None)
    spec = {"name": name, "keywords": keywords, "must_match": must_match,
            "categories": categories, "limit": limit, "id": existing.id if existing else None}
    feed = build_feed_from_spec("arxiv", spec, rsshub_base_url=base_url,
                                existing_ids=[f.id for f in feeds])
    updated, verb = _upsert_feed(feeds, feed)
    output_fn(f"已{verb}订阅 [{feed.id}]：{feed.url}")
    return updated


def _run_interactive(
    briefings_dir: Path,
    *,
    base_url: str,
    rsshub_dir: Path,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> int:
    feeds = init_feeds(briefings_dir)
    for line in _format_feeds_lines(feeds):
        output_fn(line)

    while True:
        output_fn(
            "\n请选择操作："
            "\n  1. 新增/更新 arXiv 关键词订阅"
            "\n  2. 新增 X (Twitter) 关注用户"
            "\n  3. 启用 / 停用订阅"
            "\n  4. 删除订阅"
            "\n  5. 恢复默认订阅"
            "\n  6. 新增 GitHub 仓库订阅"
            "\n  0. 退出"
        )
        choice = input_fn("输入选项编号 [0-6]：").strip()
        try:
            if choice == "0":
                output_fn(f"配置已保存在：{briefings_dir / 'feeds.json'}")
                return 0
            if choice == "1":
                feeds = _prompt_arxiv_feed(feeds, base_url=base_url, input_fn=input_fn, output_fn=output_fn)
                feeds = save_feeds_config(briefings_dir, feeds)
            elif choice == "2":
                handles = split_csv_tokens(input_fn("输入 X 用户 ID 或 List（支持 `@id`、主页 URL 或 `https://x.com/i/lists/<id>`，多个用逗号分隔）："))
                raw_limit = input_fn("每次最多拉取条数（默认 10）：").strip()
                limit = int(raw_limit) if raw_limit else 10
                if not handles:
                    raise ValueError("请至少输入 1 个 X 用户 ID")
                for raw_handle in handles:
                    feed = build_feed_from_spec("x", {"target": raw_handle, "limit": limit},
                                                rsshub_base_url=base_url, existing_ids=[f.id for f in feeds])
                    feeds, verb = _upsert_feed(feeds, feed)
                    output_fn(f"已{verb}订阅 [{feed.id}]：{feed.url}")
                feeds = save_feeds_config(briefings_dir, feeds)
                if not has_twitter_auth_token(rsshub_dir):
                    output_fn("提示：RSSHub/.env 尚未配置 TWITTER_AUTH_TOKEN，X 未登录抓取可能间歇受限。")
            elif choice == "3":
                for line in _format_feeds_lines(feeds):
                    output_fn(line)
                target = input_fn("输入要切换启用/停用的订阅编号或 ID：").strip()
                feeds = _toggle_or_set_feed(feeds, target, enabled=None, output_fn=output_fn)
                feeds = save_feeds_config(briefings_dir, feeds)
            elif choice == "4":
                for line in _format_feeds_lines(feeds):
                    output_fn(line)
                target = input_fn("输入要删除的订阅编号或 ID：").strip()
                feeds = _delete_feed(feeds, target, output_fn=output_fn)
                feeds = save_feeds_config(briefings_dir, feeds)
            elif choice == "5":
                feeds = init_feeds(briefings_dir, force=True)
                output_fn("已恢复默认十路订阅（OpenHands / Codex / SWE-bench / MCP / RSI / X）。")
            elif choice == "6":
                spec = input_fn("GitHub owner/repo[:releases|issues|pulls|discussions]：").strip()
                state = input_fn("状态 open/closed/all（回车使用默认）：").strip()
                labels = split_csv_tokens(input_fn("标签或讨论分类（逗号分隔，可空）："))
                feed = build_feed_from_spec("github", _parse_github_cli_spec(spec, state=state, labels=labels,
                    category=labels[0] if labels else ""), rsshub_base_url=base_url)
                feeds, verb = _upsert_feed(feeds, feed)
                feeds = save_feeds_config(briefings_dir, feeds)
                output_fn(f"已{verb} GitHub 订阅 [{feed.id}]")
                _warn_github_api_token([feed], rsshub_dir, output_fn)
            else:
                output_fn("无效选项，请输入 0~6。")
        except (ValueError, TypeError) as exc:
            output_fn(f"操作未执行：{exc}")


def _resolve_target_index(feeds: Sequence[FeedConfig], target: str) -> int:
    if target.isdigit():
        idx = int(target) - 1
        if 0 <= idx < len(feeds):
            return idx
    for idx, feed in enumerate(feeds):
        if feed.id == target:
            return idx
    raise ValueError(f"未找到订阅源：{target!r}")


def _toggle_or_set_feed(
    feeds: list[FeedConfig],
    target: str,
    *,
    enabled: bool | None,
    output_fn: Callable[[str], None],
) -> list[FeedConfig]:
    idx = _resolve_target_index(feeds, target)
    cur = feeds[idx]
    new_enabled = (not cur.enabled) if enabled is None else enabled
    updated = list(feeds)
    updated[idx] = FeedConfig(
        id=cur.id,
        name=cur.name,
        channel=cur.channel,
        url=cur.url,
        enabled=new_enabled,
        limit=cur.limit,
        tags=list(cur.tags),
    )
    output_fn(f"已{'启用' if new_enabled else '停用'} [{cur.id}]。")
    return updated


def _delete_feed(
    feeds: list[FeedConfig],
    target: str,
    *,
    output_fn: Callable[[str], None],
) -> list[FeedConfig]:
    idx = _resolve_target_index(feeds, target)
    removed = feeds[idx]
    updated = [feed for i, feed in enumerate(feeds) if i != idx]
    output_fn(f"已删除订阅 [{removed.id}]。")
    return updated


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="configure_briefing.py", description="配置前沿简报 GitHub、arXiv 与 X 订阅源")
    parser.add_argument("--data-dir", default=None, help="覆盖 KnowTree 数据目录")
    parser.add_argument("--rsshub-dir", default=str(DEFAULT_RSSHUB_DIR), help="RSSHub 目录（用于检查 X Cookie 状态）")
    parser.add_argument("--rsshub-url", default=DEFAULT_RSSHUB_URL, help="RSSHub 服务地址（默认 http://localhost:1200）")
    parser.add_argument("--list", action="store_true", help="查看当前订阅源列表")
    parser.add_argument("--add-arxiv-name", default=None, help="新增或更新的 arXiv 订阅名称")
    parser.add_argument("--arxiv-keywords", default=None, help="arXiv 主检索关键词（逗号分隔，OR 组合）")
    parser.add_argument("--arxiv-and", default="", help="arXiv 附加必含关键词（逗号分隔，AND 组合）")
    parser.add_argument("--arxiv-cats", default="", help="arXiv 分类过滤（逗号分隔，如 cs.AI,cs.CL）")
    parser.add_argument("--arxiv-raw-query", default="", help="直接传入完整 arXiv search_query 表达式")
    parser.add_argument("--feed-id", default=None, help="显式指定或覆盖更新的订阅 ID")
    parser.add_argument("--limit", type=int, default=10, help="每次抓取最大条目数（默认 10）")
    parser.add_argument("--add-github", action="append", default=[], help="owner/repo[:releases|issues|pulls|discussions]，可重复")
    parser.add_argument("--github-state", default="")
    parser.add_argument("--github-labels", default="")
    parser.add_argument("--github-category", default="")
    parser.add_argument("--add-x", action="append", default=[], help="新增 X 关注用户 ID 或 List URL（可重复或逗号分隔）")
    parser.add_argument("--add-blog", action="append", default=[], help="新增 Blog RSS URL、RSSHub 路由或首页（可重复）")
    parser.add_argument("--add-telegram", action="append", default=[], help="新增 Telegram 频道（可重复或逗号分隔）")
    parser.add_argument("--enable", action="append", default=[], help="启用指定订阅 ID")
    parser.add_argument("--disable", action="append", default=[], help="停用指定订阅 ID")
    parser.add_argument("--remove", action="append", default=[], help="删除指定订阅 ID")
    parser.add_argument("--reset-default", action="store_true", help="恢复默认十路订阅配置")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    briefings_dir = store.briefings_dir
    rsshub_dir = Path(args.rsshub_dir).expanduser()

    has_arxiv_action = any(
        (args.add_arxiv_name is not None, args.arxiv_keywords is not None, bool(args.arxiv_raw_query.strip()))
    )
    has_cli_action = any(
        (args.list, has_arxiv_action, args.add_x, args.add_github, args.add_blog, args.add_telegram,
         args.enable, args.disable, args.remove, args.reset_default)
    )

    if not has_cli_action:
        return _run_interactive(
            briefings_dir,
            base_url=args.rsshub_url,
            rsshub_dir=rsshub_dir,
            input_fn=input_fn,
            output_fn=output_fn,
        )

    try:
        if args.reset_default:
            feeds = init_feeds(briefings_dir, force=True)
            output_fn("已恢复默认十路订阅（OpenHands / Codex / SWE-bench / MCP / RSI / X）。")
        else:
            feeds = init_feeds(briefings_dir)

        changed = False
        added_github: list[FeedConfig] = []
        for spec in args.add_github:
            feed = build_feed_from_spec("github", _parse_github_cli_spec(spec, state=args.github_state, labels=split_csv_tokens(args.github_labels),
            category=args.github_category, limit=args.limit),
                                        rsshub_base_url=args.rsshub_url, existing_ids=[f.id for f in feeds])
            feeds, verb = _upsert_feed(feeds, feed)
            output_fn(f"已{verb} GitHub 订阅 [{feed.id}]：{feed.url}")
            added_github.append(feed)
            changed = True
        if has_arxiv_action:
            if not args.add_arxiv_name:
                raise ValueError("添加 arXiv 订阅时必须指定 `--add-arxiv-name`")
            keywords = split_csv_tokens(args.arxiv_keywords or "")
            if not keywords and not args.arxiv_raw_query.strip():
                raise ValueError("请通过 `--arxiv-keywords` 或 `--arxiv-raw-query` 提供检索条件")
            existing = next(
                (
                    f for f in feeds
                    if (args.feed_id and f.id == args.feed_id)
                    or f.name == " ".join(args.add_arxiv_name.strip().split())
                ),
                None,
            )
            spec = {"name": args.add_arxiv_name, "keywords": keywords,
                    "must_match": split_csv_tokens(args.arxiv_and),
                    "categories": split_csv_tokens(args.arxiv_cats), "raw_query": args.arxiv_raw_query,
                    "limit": args.limit, "id": args.feed_id or (existing.id if existing else None)}
            feed = build_feed_from_spec("arxiv", spec, rsshub_base_url=args.rsshub_url,
                                        existing_ids=[f.id for f in feeds])
            feeds, verb = _upsert_feed(feeds, feed)
            output_fn(f"已{verb} arXiv 订阅 [{feed.id}]：{feed.url}")
            changed = True

        for raw in args.add_blog:
            feed = build_feed_from_spec("blog", {"url_or_route": raw, "limit": args.limit},
                                        rsshub_base_url=args.rsshub_url, existing_ids=[f.id for f in feeds])
            feeds, verb = _upsert_feed(feeds, feed)
            output_fn(f"已{verb} Blog 订阅 [{feed.id}]：{feed.url}")
            changed = True
        for raw in args.add_telegram:
            for target in split_csv_tokens(raw):
                feed = build_feed_from_spec("telegram", {"target": target, "limit": args.limit},
                                            rsshub_base_url=args.rsshub_url, existing_ids=[f.id for f in feeds])
                feeds, verb = _upsert_feed(feeds, feed)
                output_fn(f"已{verb} Telegram 订阅 [{feed.id}]：{feed.url}")
                changed = True

        added_x = False
        for raw_item in args.add_x:
            for handle in split_csv_tokens(raw_item):
                feed = build_feed_from_spec("x", {"target": handle, "limit": args.limit},
                                            rsshub_base_url=args.rsshub_url,
                                            existing_ids=[f.id for f in feeds])
                feeds, verb = _upsert_feed(feeds, feed)
                output_fn(f"已{verb} X 订阅 [{feed.id}]：{feed.url}")
                changed = True
                added_x = True

        if added_x and not has_twitter_auth_token(rsshub_dir):
            output_fn("提示：RSSHub/.env 尚未配置 TWITTER_AUTH_TOKEN，X 未登录抓取可能间歇受限。")

        for feed_id in args.enable:
            feeds = _toggle_or_set_feed(feeds, feed_id, enabled=True, output_fn=output_fn)
            changed = True
        for feed_id in args.disable:
            feeds = _toggle_or_set_feed(feeds, feed_id, enabled=False, output_fn=output_fn)
            changed = True
        for feed_id in args.remove:
            feeds = _delete_feed(feeds, feed_id, output_fn=output_fn)
            changed = True

        if changed:
            feeds = save_feeds_config(briefings_dir, feeds)
        _warn_github_api_token(added_github, rsshub_dir, output_fn)
        if args.list:
            for line in _format_feeds_lines(feeds):
                output_fn(line)
        return 0
    except (ValueError, TypeError) as exc:
        output_fn(f"配置失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
