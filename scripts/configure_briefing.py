#!/usr/bin/env python3
"""前沿简报订阅源配置脚本（支持交互式菜单与命令行管理 GitHub、arXiv、X 与精炼焦点）。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys
from typing import Callable, Sequence
from urllib.parse import quote, quote_plus, urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from knowtree.briefings import (FeedConfig, init_feeds, load_briefing_focus_topics,
                               sanitize_http_url, save_feeds_config)  # noqa: E402
from knowtree.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.utils import make_unique_id, slugify_id  # noqa: E402

DEFAULT_RSSHUB_URL = "http://localhost:1200"
DEFAULT_RSSHUB_DIR = REPO_ROOT / "RSSHub"
_X_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_ARXIV_PREFIX_RE = re.compile(r"^(?:all|ti|au|abs|co|jr|cat|rn|id):", re.IGNORECASE)


def split_terms(raw: str) -> list[str]:
    """按中英文逗号或分号切分关键词，去除空白并保序去重。"""
    normalized = raw.replace("，", ",").replace("；", ",").replace(";", ",")
    out: list[str] = []
    for part in normalized.split(","):
        cleaned = " ".join(part.strip().split())
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


_X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}


def extract_x_list_id(raw: str) -> str | None:
    """提取并校验 X List 数字 ID（兼容完整 URL 与 `list:<id>`），非 List 输入返回 None。"""
    text = raw.strip()
    if not text:
        return None
    if text.lower().startswith("list:"):
        list_id = text.split(":", 1)[1].strip()
        if not list_id.isdigit():
            raise ValueError(f"无效的 X List ID：{raw!r}（仅允许纯数字）")
        return list_id
    path = ""
    if "://" in text:
        parsed = urlsplit(text)
        if parsed.hostname not in _X_HOSTS:
            return None
        path = parsed.path
    elif text.lower().startswith(("x.com/", "twitter.com/")):
        path = "/" + text.split("/", 1)[1]
    else:
        return None
    segments = [seg for seg in path.split("/") if seg]
    if len(segments) >= 2 and segments[0].lower() == "i" and segments[1].lower() == "lists":
        if len(segments) != 3 or not segments[2].isdigit():
            raise ValueError(f"无效的 X List 链接：{raw!r}（应形如 https://x.com/i/lists/<数字ID>）")
        return segments[2]
    return None


def normalize_x_handle(raw: str) -> str:
    """清洗并校验 X (Twitter) 用户名（兼容 `@user` 与 `https://x.com/user`）。"""
    text = raw.strip()
    if not text:
        raise ValueError("X 用户 ID 不能为空")
    if "://" in text:
        parsed = urlsplit(text)
        if parsed.hostname not in _X_HOSTS:
            raise ValueError(f"不支持的 X 链接域名：{raw!r}")
        segments = [seg for seg in parsed.path.split("/") if seg]
        text = segments[0] if segments else ""
    elif text.lower().startswith(("x.com/", "twitter.com/")):
        text = text.split("/", 1)[1].split("/", 1)[0]
    handle = text.lstrip("@").strip()
    if not _X_HANDLE_RE.fullmatch(handle):
        raise ValueError(f"无效的 X 用户 ID：{raw!r}（仅允许 1~15 位字母、数字或下划线）")
    return handle


def _encode_arxiv_term(term: str) -> str:
    stripped = term.strip().strip('"').strip("'")
    if not stripped:
        raise ValueError("arXiv 关键词不能为空")
    if " " in stripped:
        return f"%22{quote_plus(stripped)}%22"
    return quote_plus(stripped)


def _encode_raw_arxiv_query(raw_query: str) -> str:
    collapsed = " ".join(raw_query.strip().split())
    if not collapsed:
        raise ValueError("arXiv 原始检索式不能为空")
    return collapsed.replace('"', "%22").replace(" ", "+")


def build_arxiv_url(
    keywords: Sequence[str],
    *,
    must_match: Sequence[str] = (),
    categories: Sequence[str] = (),
    raw_query: str = "",
    limit: int = 10,
    base_url: str = DEFAULT_RSSHUB_URL,
) -> str:
    """生成可直接被 RSSHub `/arxiv/:query` 与 `FeedConfig` 接收的检索链接。"""
    if isinstance(limit, bool) or limit < 1:
        raise ValueError("limit 必须为 >= 1 的整数")
    clean_base = sanitize_http_url(base_url).rstrip("/")
    if not clean_base:
        raise ValueError(f"无效的 RSSHub 基地址：{base_url!r}")

    if raw_query.strip():
        query_expr = _encode_raw_arxiv_query(raw_query)
    else:
        clean_kw = [item.strip() for item in keywords if item.strip()]
        if not clean_kw:
            raise ValueError("至少需要提供 1 个 arXiv 检索关键词")
        if len(clean_kw) == 1 and _ARXIV_PREFIX_RE.match(clean_kw[0]) and not must_match and not categories:
            query_expr = _encode_raw_arxiv_query(clean_kw[0])
        else:
            clauses = [f"all:({'+OR+'.join(_encode_arxiv_term(term) for term in clean_kw)})"]
            clean_must = [item.strip() for item in must_match if item.strip()]
            if clean_must:
                clauses.append(f"all:({'+OR+'.join(_encode_arxiv_term(term) for term in clean_must)})")
            clean_cats = [item.strip() for item in categories if item.strip()]
            if clean_cats:
                cat_clause = "+OR+".join(f"cat:{quote_plus(cat)}" for cat in clean_cats)
                clauses.append(f"({cat_clause})" if len(clean_cats) > 1 else cat_clause)
            query_expr = "+AND+".join(clauses)

    return f"{clean_base}/arxiv/search_query={query_expr}&sortBy=submittedDate&sortOrder=descending&max_results={limit}"


def build_arxiv_feed(
    name: str,
    keywords: Sequence[str],
    *,
    must_match: Sequence[str] = (),
    categories: Sequence[str] = (),
    raw_query: str = "",
    limit: int = 10,
    base_url: str = DEFAULT_RSSHUB_URL,
    feed_id: str | None = None,
    existing_ids: Sequence[str] = (),
) -> FeedConfig:
    """构造 arXiv 主题订阅源配置对象。"""
    clean_name = " ".join(name.strip().split())
    if not clean_name:
        raise ValueError("arXiv 订阅名称不能为空")
    if feed_id:
        resolved_id = feed_id.strip()
    else:
        slug = slugify_id(clean_name, prefix="topic")
        base_id = slug if slug.startswith("arxiv") else f"arxiv-{slug}"
        resolved_id = make_unique_id(base_id, set(existing_ids))
    url = build_arxiv_url(
        keywords,
        must_match=must_match,
        categories=categories,
        raw_query=raw_query,
        limit=limit,
        base_url=base_url,
    )
    tags: list[str] = []
    for tag in [*keywords, *must_match, *categories]:
        cleaned = tag.strip().strip('"').strip("'")
        if cleaned and cleaned not in tags:
            tags.append(cleaned)
    return FeedConfig(
        id=resolved_id,
        name=clean_name,
        channel="arxiv",
        url=url,
        enabled=True,
        limit=limit,
        tags=tags,
    )


def build_x_feed(
    handle: str,
    *,
    limit: int = 10,
    base_url: str = DEFAULT_RSSHUB_URL,
) -> FeedConfig:
    """构造 X (Twitter) 博主或 List 订阅源配置对象。"""
    clean_base = sanitize_http_url(base_url).rstrip("/")
    if not clean_base:
        raise ValueError(f"无效的 RSSHub 基地址：{base_url!r}")
    list_id = extract_x_list_id(handle)
    if list_id is not None:
        return FeedConfig(
            id=f"x-list-{list_id}",
            name=f"X · List {list_id}",
            channel="x",
            url=f"{clean_base}/twitter/list/{list_id}",
            enabled=True,
            limit=limit,
            tags=["X", "List", list_id],
        )
    clean = normalize_x_handle(handle)
    return FeedConfig(
        id=f"x-{clean.lower()}",
        name=f"X · @{clean}",
        channel="x",
        url=f"{clean_base}/twitter/user/{clean}",
        enabled=True,
        limit=limit,
        tags=["X", clean],
    )


def _has_env_token(rsshub_dir: Path, token_name: str) -> bool:
    """Read token presence without exposing values or modifying RSSHub."""
    env_path = Path(rsshub_dir).expanduser() / ".env"
    if not env_path.is_file():
        return False
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() == token_name and val.split("#", 1)[0].strip().strip("'\"").strip():
            return True
    return False


def has_twitter_auth_token(rsshub_dir: Path = DEFAULT_RSSHUB_DIR) -> bool:
    return _has_env_token(rsshub_dir, "TWITTER_AUTH_TOKEN")


def has_github_access_token(rsshub_dir: Path = DEFAULT_RSSHUB_DIR) -> bool:
    return _has_env_token(rsshub_dir, "GITHUB_ACCESS_TOKEN")


def _warn_github_api_token(feeds: Sequence[FeedConfig], rsshub_dir: Path,
                            output_fn: Callable[[str], None]) -> None:
    if (any("/github/issue/" in feed.url or "/github/pull/" in feed.url for feed in feeds)
            and not has_github_access_token(rsshub_dir)):
        output_fn("提示：RSSHub/.env 尚未配置 GITHUB_ACCESS_TOKEN，GitHub API 匿名请求限额为 60 次/小时，可选配置 Token 提升至 5000 次/小时。")


def normalize_github_repo(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if "://" in text:
        parsed = urlsplit(text)
        if (parsed.scheme != "https" or parsed.netloc.lower() != "github.com"
                or parsed.query or parsed.fragment):
            raise ValueError(f"无效的 GitHub 仓库：{raw!r}")
        text = parsed.path.removeprefix("/").removesuffix("/")
    text = text.removesuffix(".git")
    parts = text.split("/")
    if len(parts) != 2:
        raise ValueError("GitHub 仓库格式必须为 owner/repo")
    owner, repo = parts
    if (not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner)
            or "--" in owner or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo)
            or repo in {".", ".."}):
        raise ValueError(f"无效的 GitHub 仓库：{raw!r}")
    return owner, repo


def build_github_feed(repo: str, kind: str = "releases", *, state: str = "",
                      labels: Sequence[str] = (), limit: int = 10,
                      base_url: str = DEFAULT_RSSHUB_URL) -> FeedConfig:
    owner, name = normalize_github_repo(repo)
    if kind not in {"releases", "issues", "pulls"}:
        raise ValueError("GitHub kind 必须为 releases/issues/pulls")
    if state not in {"", "open", "closed", "all"}:
        raise ValueError("GitHub state 必须为 open/closed/all")
    if kind == "releases":
        url = f"https://github.com/{owner}/{name}/releases.atom"
    else:
        base = sanitize_http_url(base_url).rstrip("/")
        if not base:
            raise ValueError("无效的 RSSHub 基地址")
        route = "issue" if kind == "issues" else "pull"
        state = state or ("open" if kind == "issues" else "closed")
        url = f"{base}/github/{route}/{owner}/{name}/{state}"
        if labels:
            if any(not isinstance(label, str) or not label.strip() for label in labels):
                raise ValueError("GitHub labels 必须为非空字符串")
            url += "/" + ",".join(quote(label.strip(), safe="") for label in labels)
    return FeedConfig(f"github-{owner.lower()}-{name.lower()}-{kind}",
                      f"GitHub · {owner}/{name} {kind}", "github", url, limit=limit,
                      tags=["GitHub", owner, name])


def _github_spec(raw: str, **kwargs: object) -> FeedConfig:
    repo, separator, kind = raw.rpartition(":")
    if not separator or ("://" in raw and kind not in {"releases", "issues", "pulls"}):
        repo, kind = raw, "releases"
    return build_github_feed(repo, kind, **kwargs)


def _upsert_feed(feeds: list[FeedConfig], new_feed: FeedConfig) -> tuple[list[FeedConfig], str]:
    updated = list(feeds)
    for idx, existing in enumerate(updated):
        if existing.id == new_feed.id:
            updated[idx] = new_feed
            return updated, "更新"
    updated.append(new_feed)
    return updated, "新增"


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
    keywords = split_terms(input_fn("主检索关键词（逗号分隔，多个词按 OR 匹配）："))
    must_match = split_terms(input_fn("附加必含词（可选，如 agent,LLM，直接回车跳过）："))
    categories = split_terms(input_fn("arXiv 分类过滤（可选，如 cs.AI,cs.CL，直接回车跳过）："))
    raw_limit = input_fn("每次最多拉取条数（默认 10）：").strip()
    limit = int(raw_limit) if raw_limit else 10
    existing = next((f for f in feeds if f.name == " ".join(name.split())), None)
    feed = build_arxiv_feed(
        name,
        keywords,
        must_match=must_match,
        categories=categories,
        limit=limit,
        base_url=base_url,
        feed_id=existing.id if existing else None,
        existing_ids=[f.id for f in feeds],
    )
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
            "\n  7. 设置精炼关注主题"
            "\n  0. 退出"
        )
        choice = input_fn("输入选项编号 [0-7]：").strip()
        try:
            if choice == "0":
                output_fn(f"配置已保存在：{briefings_dir / 'feeds.json'}")
                return 0
            if choice == "1":
                feeds = _prompt_arxiv_feed(feeds, base_url=base_url, input_fn=input_fn, output_fn=output_fn)
                feeds = save_feeds_config(briefings_dir, feeds)
            elif choice == "2":
                handles = split_terms(input_fn("输入 X 用户 ID 或 List（支持 `@id`、主页 URL 或 `https://x.com/i/lists/<id>`，多个用逗号分隔）："))
                raw_limit = input_fn("每次最多拉取条数（默认 10）：").strip()
                limit = int(raw_limit) if raw_limit else 10
                if not handles:
                    raise ValueError("请至少输入 1 个 X 用户 ID")
                for raw_handle in handles:
                    feed = build_x_feed(raw_handle, limit=limit, base_url=base_url)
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
                spec = input_fn("GitHub owner/repo[:releases|issues|pulls]：").strip()
                state = input_fn("状态 open/closed/all（回车使用默认）：").strip()
                labels = split_terms(input_fn("标签（逗号分隔，可空）："))
                feed = _github_spec(spec, state=state, labels=labels, base_url=base_url)
                feeds, verb = _upsert_feed(feeds, feed)
                feeds = save_feeds_config(briefings_dir, feeds)
                output_fn(f"已{verb} GitHub 订阅 [{feed.id}]")
                _warn_github_api_token([feed], rsshub_dir, output_fn)
            elif choice == "7":
                topics = split_terms(input_fn("精炼关注主题（逗号分隔）："))
                if not topics:
                    raise ValueError("关注主题不能为空")
                feeds = save_feeds_config(briefings_dir, feeds, focus_topics=topics)
                output_fn("关注主题：" + " / ".join(topics))
            else:
                output_fn("无效选项，请输入 0~7。")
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
    parser = argparse.ArgumentParser(prog="configure_briefing.py", description="配置前沿简报 GitHub、arXiv、X 与精炼焦点")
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
    parser.add_argument("--add-github", action="append", default=[], help="owner/repo[:releases|issues|pulls]，可重复")
    parser.add_argument("--github-state", default="")
    parser.add_argument("--github-labels", default="")
    parser.add_argument("--set-focus", help="逗号分隔的精炼关注主题")
    parser.add_argument("--add-x", action="append", default=[], help="新增 X 关注用户 ID 或 List URL（可重复或逗号分隔）")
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
        (args.list, has_arxiv_action, args.add_x, args.add_github, args.set_focus is not None,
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
        focus_topics = split_terms(args.set_focus) if args.set_focus is not None else None
        if focus_topics == []:
            raise ValueError("关注主题不能为空")
        if args.reset_default:
            feeds = init_feeds(briefings_dir, force=True)
            output_fn("已恢复默认十路订阅（OpenHands / Codex / SWE-bench / MCP / RSI / X）。")
        else:
            feeds = init_feeds(briefings_dir)

        if focus_topics is None:
            focus_topics = load_briefing_focus_topics(briefings_dir)
        changed = args.set_focus is not None
        added_github: list[FeedConfig] = []
        for spec in args.add_github:
            feed = _github_spec(spec, state=args.github_state, labels=split_terms(args.github_labels),
                                limit=args.limit, base_url=args.rsshub_url)
            feeds, verb = _upsert_feed(feeds, feed)
            output_fn(f"已{verb} GitHub 订阅 [{feed.id}]：{feed.url}")
            added_github.append(feed)
            changed = True
        if has_arxiv_action:
            if not args.add_arxiv_name:
                raise ValueError("添加 arXiv 订阅时必须指定 `--add-arxiv-name`")
            keywords = split_terms(args.arxiv_keywords or "")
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
            feed = build_arxiv_feed(
                args.add_arxiv_name,
                keywords,
                must_match=split_terms(args.arxiv_and),
                categories=split_terms(args.arxiv_cats),
                raw_query=args.arxiv_raw_query,
                limit=args.limit,
                base_url=args.rsshub_url,
                feed_id=args.feed_id or (existing.id if existing else None),
                existing_ids=[f.id for f in feeds],
            )
            feeds, verb = _upsert_feed(feeds, feed)
            output_fn(f"已{verb} arXiv 订阅 [{feed.id}]：{feed.url}")
            changed = True

        added_x = False
        for raw_item in args.add_x:
            for handle in split_terms(raw_item):
                feed = build_x_feed(handle, limit=args.limit, base_url=args.rsshub_url)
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
            feeds = save_feeds_config(briefings_dir, feeds, focus_topics=focus_topics)
        _warn_github_api_token(added_github, rsshub_dir, output_fn)
        if args.list:
            output_fn("精炼关注主题：" + " / ".join(focus_topics))
            for line in _format_feeds_lines(feeds):
                output_fn(line)
        return 0
    except (ValueError, TypeError) as exc:
        output_fn(f"配置失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
