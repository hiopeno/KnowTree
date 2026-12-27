"""RSS/Atom briefing inbox, isolated from knowledge trees and learning history."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen
import xml.etree.ElementTree as ET

from knowtree.core.storage import atomic_write_json


def _text(value: Any, name: str, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    result = value.strip()
    if required and not result:
        raise ValueError(f"{name} cannot be empty")
    return result


def _integer(value: Any, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def _strings(value: Any, name: str) -> list[str]:
    if not isinstance(value, list):
        raise TypeError(f"{name} must be a list of strings")
    return [_text(item, name) for item in value]


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected a JSON object")
    _no_floats(value)
    return value


def _no_floats(value: Any) -> None:
    if isinstance(value, float):
        raise ValueError("briefings cannot contain floating-point values")
    if isinstance(value, dict):
        for item in value.values():
            _no_floats(item)
    elif isinstance(value, list):
        for item in value:
            _no_floats(item)


def sanitize_http_url(url: str) -> str:
    if not isinstance(url, str):
        return ""
    value = url.strip()
    if any(ord(c) < 32 or c.isspace() for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
            return ""
        return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        return ""


@dataclass
class FeedConfig:
    id: str
    name: str
    channel: str
    url: str
    enabled: bool = True
    limit: int = 10
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        for key in ("id", "name", "channel", "url"):
            setattr(self, key, _text(getattr(self, key), key, required=True))
        self.url = sanitize_http_url(self.url)
        if not self.url:
            raise ValueError("feed URL must use http(s) with a host")
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be a bool")
        _integer(self.limit, "limit", minimum=1)
        self.tags = _strings(self.tags, "tags")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FeedConfig:
        return cls(**_object(data))


@dataclass
class FeedFetchStatus:
    feed_id: str
    feed_name: str
    channel: str
    ok: bool
    fetched_count: int = 0
    new_count: int = 0
    error: str = ""

    def __post_init__(self) -> None:
        for key in ("feed_id", "feed_name", "channel"):
            setattr(self, key, _text(getattr(self, key), key, required=True))
        if not isinstance(self.ok, bool):
            raise TypeError("ok must be a bool")
        _integer(self.fetched_count, "fetched_count")
        _integer(self.new_count, "new_count")
        self.error = _text(self.error, "error")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FeedFetchStatus:
        return cls(**_object(data))


@dataclass
class BriefingItem:
    id: str
    feed_id: str
    feed_name: str
    channel: str
    title: str
    url: str = ""
    author: str = ""
    published_at: str = ""
    summary: str = ""
    takeaway: str = ""
    tags: list[str] = field(default_factory=list)
    related_modules: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        for key in ("id", "feed_id", "feed_name", "channel", "title"):
            setattr(self, key, _text(getattr(self, key), key, required=True))
        for key in ("url", "author", "published_at", "summary", "takeaway"):
            setattr(self, key, _text(getattr(self, key), key))
        self.url = sanitize_http_url(self.url)
        self.tags = _strings(self.tags, "tags")
        self.related_modules = _strings(self.related_modules, "related_modules")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BriefingItem:
        return cls(**_object(data))


@dataclass
class BriefingReport:
    date: str
    generated_at: str
    mode: str = "raw"
    overview: str = ""
    sources_status: list[FeedFetchStatus] = field(default_factory=list)
    items: list[BriefingItem] = field(default_factory=list)
    schema_version: int = 1

    def __post_init__(self) -> None:
        self.date = _date(self.date)
        self.generated_at = _text(self.generated_at, "generated_at", required=True)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", self.generated_at):
            raise ValueError("generated_at must be YYYY-MM-DD HH:MM")
        datetime.strptime(self.generated_at, "%Y-%m-%d %H:%M")
        if self.mode not in {"raw", "curated"}:
            raise ValueError("mode must be raw or curated")
        self.overview = _text(self.overview, "overview")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("schema_version must be 1")
        if not isinstance(self.items, list) or not isinstance(self.sources_status, list):
            raise TypeError("items and sources_status must be arrays")
        self.items = [item if isinstance(item, BriefingItem) else BriefingItem.from_dict(item) for item in self.items]
        self.sources_status = [s if isinstance(s, FeedFetchStatus) else FeedFetchStatus.from_dict(s) for s in self.sources_status]
        self.items = list({item.id: item for item in self.items}.values())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BriefingReport:
        return cls(**_object(data))


def _date(value: str) -> str:
    value = _text(value, "date", required=True)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("date must be YYYY-MM-DD")
    date.fromisoformat(value)
    return value


DEFAULT_FETCH_TIMEOUT = 30
DEFAULT_PER_CHANNEL_CONCURRENCY = 2
SEEN_RETENTION_DAYS = 90
MAX_BRIEFING_QUERY_DAYS = 14
BRIEFING_CHANNELS: tuple[str, ...] = ("github", "arxiv", "x", "blog", "telegram")
BRIEFING_PERSPECTIVE_PREFIXES: dict[str, str] = {
    "design": "【设计取舍】",
    "boundary": "【踩坑与边界】",
}
CHANNEL_MAX_CONCURRENCY: dict[str, int] = {
    # arXiv API rate-limits concurrent requests with HTTP 429.
    "arxiv": 1,
}
CHANNEL_MIN_INTERVAL_SECONDS: dict[str, int] = {
    # arXiv API guidance recommends spacing sequential requests by >= 3s.
    "arxiv": 3,
}
CHANNEL_MIN_SINCE_HOURS: dict[str, int] = {
    # arXiv API `published` reflects submission time rather than announcement time
    # (review + weekend delay typically lags 24–85h); `seen.json` handles dedup.
    "arxiv": 96,
}
GITHUB_RATE_LIMIT_MESSAGE = "GitHub API 匿名请求限流（可在 RSSHub/.env 配置可选的 GITHUB_ACCESS_TOKEN 将限额从 60 次/小时提升至 5000 次/小时）"

DEFAULT_FEEDS = (
    FeedConfig("arxiv-agent-context-compression", "arXiv · Agent 上下文压缩", "arxiv",
               'http://localhost:1200/arxiv/search_query=all:(%22context+compression%22+OR+%22context+management%22+OR+%22memory+compression%22)+AND+all:(agent+OR+LLM)&sortBy=submittedDate&sortOrder=descending&max_results=10',
               tags=["Agent", "上下文压缩"]),
    FeedConfig("x-elonmusk", "X · @elonmusk", "x", "http://localhost:1200/twitter/user/elonmusk", tags=["X", "elonmusk"]),
    FeedConfig("github-openhands-sdk-releases", "GitHub · OpenHands SDK Releases", "github",
               "https://github.com/OpenHands/software-agent-sdk/releases.atom", tags=["Harness", "OpenHands"]),
    FeedConfig("github-openhands-sdk-pulls", "GitHub · OpenHands SDK Closed PRs", "github",
               "http://localhost:1200/github/pull/OpenHands/software-agent-sdk/closed", tags=["Harness", "OpenHands"]),
    FeedConfig("github-openhands-benchmarks-issues", "GitHub · OpenHands Benchmarks Issues", "github",
               "http://localhost:1200/github/issue/OpenHands/benchmarks/open", tags=["Harness", "评测"]),
    FeedConfig("arxiv-rsi", "arXiv · 递归自我改进 (RSI)", "arxiv",
               'http://localhost:1200/arxiv/search_query=all:(%22recursive+self-improvement%22+OR+%22self-improving+agent%22+OR+%22self-evolving+agent%22+OR+%22self-play+agent%22)&sortBy=submittedDate&sortOrder=descending&max_results=10',
               tags=["RSI", "Agent"]),
    FeedConfig("github-openai-codex-releases", "GitHub · OpenAI Codex Releases", "github",
               "https://github.com/openai/codex/releases.atom", tags=["Harness", "Codex"]),
    FeedConfig("github-swe-bench-swe-bench-releases", "GitHub · SWE-bench Releases", "github",
               "https://github.com/SWE-bench/SWE-bench/releases.atom", tags=["Harness", "评测", "SWE-bench"]),
    FeedConfig("github-swe-bench-swe-bench-issues", "GitHub · SWE-bench Issues", "github",
               "http://localhost:1200/github/issue/SWE-bench/SWE-bench/open", tags=["Harness", "评测", "SWE-bench"]),
    FeedConfig("github-modelcontextprotocol-releases", "GitHub · MCP Spec Releases", "github",
               "https://github.com/modelcontextprotocol/modelcontextprotocol/releases.atom", tags=["Harness", "MCP", "协议"]),
)


def fetch_feed_bytes(url: str, *, timeout: int = DEFAULT_FETCH_TIMEOUT) -> bytes:
    _integer(timeout, "timeout", minimum=1)
    url = sanitize_http_url(url)
    if not url:
        raise ValueError("feed URL must use http(s)")
    request = Request(url, headers={"User-Agent": "KnowTree-Briefing/1.0"})
    if urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}:
        open_url = build_opener(ProxyHandler({})).open
    else:
        open_url = urlopen
    with open_url(request, timeout=timeout) as response:
        return response.read()


class _PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "li", "div"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "li", "div"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def clean_html(value: str) -> str:
    parser = _PlainText()
    parser.feed(value)
    parser.close()
    return " ".join(unescape("".join(parser.parts)).split())


def parse_feed_time(value: str) -> str:
    if not value:
        return ""
    for parse in (lambda v: datetime.fromisoformat(v.replace("Z", "+00:00")), parsedate_to_datetime):
        try:
            return parse(value).astimezone().strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError, OverflowError):
            pass
    return value[:16]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node: ET.Element, *names: str) -> str:
    for name in names:
        for child in node:
            if _local(child.tag) == name:
                value = "".join(child.itertext()).strip()
                if value:
                    return value
    return ""


def _diagnose_error(text: str, feed: FeedConfig | None = None) -> str:
    lowered = text.lower()
    if feed is not None and feed.channel == "github" and "rate limit" in lowered:
        return GITHUB_RATE_LIMIT_MESSAGE
    if "logged-out visitors no posts" in lowered or (
        feed is not None and feed.channel == "x"
        and any(token in lowered for token in ("x.com", "twitter"))
    ):
        return "X 路由未登录被拒或受限（可在 RSSHub/.env 填入 TWITTER_AUTH_TOKEN 并重启 RSSHub）"
    message = clean_html(text)
    if "Error Message" in message:
        message = message.split("Error Message", 1)[1].strip(" :：")
    return "信源返回无效 RSS/Atom 内容：" + message[:180]


def parse_feed(data: bytes, feed: FeedConfig, *, max_summary_chars: int = 280) -> list[BriefingItem]:
    _integer(max_summary_chars, "max_summary_chars", minimum=1)
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(_diagnose_error(data.decode("utf-8", errors="replace"), feed)) from exc
    kind = _local(root.tag)
    if kind not in {"rss", "feed"}:
        raise ValueError(_diagnose_error(data.decode("utf-8", errors="replace"), feed))
    entries = [node for node in root.iter() if _local(node.tag) == ("entry" if kind == "feed" else "item")]
    result: dict[str, BriefingItem] = {}
    for entry in entries:
        title = clean_html(_child_text(entry, "title")) or "无标题"
        links = [child for child in entry if _local(child.tag) == "link"]
        if kind == "feed":
            link = next((node.get("href", "") for node in links if node.get("rel", "alternate") == "alternate"), "")
            if not link and links:
                link = links[0].get("href", "")
        else:
            link = _child_text(entry, "link")
        url = sanitize_http_url(link)
        guid = _child_text(entry, "guid", "id")
        stable_id = hashlib.sha256((guid or url or f"{feed.id}:{title}").encode()).hexdigest()[:16]
        summary = clean_html(_child_text(entry, "description", "summary", "encoded", "content"))
        if len(summary) > max_summary_chars:
            summary = (summary[:max_summary_chars - 3] + "..."
                       if max_summary_chars > 3 else summary[:max_summary_chars])
        authors = [clean_html("".join(node.itertext())) for node in entry if _local(node.tag) in {"creator", "author"}]
        tags = list(feed.tags)
        for child in entry:
            if _local(child.tag) == "category":
                tag = child.get("term") or "".join(child.itertext()).strip()
                if tag and tag not in tags:
                    tags.append(tag)
        result[stable_id] = BriefingItem(
            stable_id, feed.id, feed.name, feed.channel, title, url,
            ", ".join(authors), parse_feed_time(_child_text(entry, "pubDate", "published", "updated")), summary, tags=tags,
        )
        if len(result) >= feed.limit:
            break
    return list(result.values())


def init_feeds(briefings_dir: Path, *, force: bool = False) -> list[FeedConfig]:
    path = Path(briefings_dir) / "feeds.json"
    if force or not path.exists():
        save_feeds_config(briefings_dir, DEFAULT_FEEDS)
    return load_feeds(briefings_dir)


def load_feeds(briefings_dir: Path) -> list[FeedConfig]:
    data = _object(json.loads((Path(briefings_dir) / "feeds.json").read_text(encoding="utf-8")))
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or not isinstance(data.get("feeds"), list):
        raise ValueError("invalid feed configuration")
    feeds = [FeedConfig.from_dict(raw) for raw in data["feeds"]]
    if len({feed.id for feed in feeds}) != len(feeds):
        raise ValueError("duplicate feed IDs")
    return feeds


def save_feeds_config(briefings_dir: Path, feeds: Sequence[FeedConfig]) -> list[FeedConfig]:
    validated = [FeedConfig.from_dict(feed.to_dict()) for feed in feeds]
    if len({feed.id for feed in validated}) != len(validated):
        raise ValueError("duplicate feed IDs")
    atomic_write_json(Path(briefings_dir) / "feeds.json", {
        "schema_version": 1,
        "feeds": [feed.to_dict() for feed in validated],
    })
    return validated


def load_seen(briefings_dir: Path) -> dict[str, Any]:
    path = Path(briefings_dir) / "seen.json"
    if not path.exists():
        return {"schema_version": 1, "items": {}}
    data = _object(json.loads(path.read_text(encoding="utf-8")))
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or not isinstance(data.get("items"), dict):
        raise ValueError("invalid seen index")
    return data


def save_seen(briefings_dir: Path, seen: dict[str, Any]) -> None:
    _object(seen)
    if type(seen.get("schema_version")) is not int or seen["schema_version"] != 1 or not isinstance(seen.get("items"), dict):
        raise ValueError("invalid seen index")
    atomic_write_json(Path(briefings_dir) / "seen.json", seen)


def _register_items(seen: dict[str, Any], items: Sequence[BriefingItem], day: str) -> None:
    for item in items:
        seen["items"].setdefault(item.id, {
            "feed_id": item.feed_id, "title": item.title, "url": item.url, "first_seen_date": day,
        })


def _is_within_hours(published_at: str, *, cutoff: datetime) -> bool:
    if not published_at:
        return True
    try:
        parsed = datetime.strptime(published_at, "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return parsed >= cutoff


def _channel_cutoff(channel: str, *, anchor: datetime, since_hours: int | None) -> datetime | None:
    if not since_hours:
        return None
    effective_hours = max(since_hours, CHANNEL_MIN_SINCE_HOURS.get(channel, 0))
    return (anchor - timedelta(hours=effective_hours)).replace(tzinfo=None)


def fetch_briefings(briefings_dir: Path, *, feed_id: str | None = None, save: bool = False,
                    include_seen: bool = False, timeout: int = DEFAULT_FETCH_TIMEOUT, date: str | None = None,
                    fetch_fn: Callable[..., bytes] | None = None,
                    max_summary_chars: int = 280,
                    since_hours: int | None = None,
                    per_channel_concurrency: int = DEFAULT_PER_CHANNEL_CONCURRENCY,
                    progress_fn: Callable[[dict[str, Any]], None] | None = None,
                    now: datetime | None = None) -> BriefingReport:
    _integer(timeout, "timeout", minimum=1)
    _integer(max_summary_chars, "max_summary_chars", minimum=1)
    _integer(per_channel_concurrency, "per_channel_concurrency", minimum=1)
    if since_hours is not None:
        _integer(since_hours, "since_hours", minimum=0)
    anchor = (now or datetime.now().astimezone()).astimezone()
    day = _date(date or anchor.strftime("%Y-%m-%d"))
    feeds = init_feeds(briefings_dir)
    if feed_id is not None and feed_id not in {feed.id for feed in feeds}:
        raise ValueError(f"unknown feed: {feed_id}")
    seen = load_seen(briefings_dir)
    target_feeds = [feed for feed in feeds if feed.enabled and (feed_id is None or feed.id == feed_id)]
    seen_ids = frozenset(seen["items"])
    fetch = fetch_fn or fetch_feed_bytes
    total = len(target_feeds)
    channels = list(dict.fromkeys(feed.channel for feed in target_feeds))
    channel_sems = {
        channel: threading.Semaphore(max(1, min(per_channel_concurrency, CHANNEL_MAX_CONCURRENCY.get(channel, per_channel_concurrency))))
        for channel in channels
    }
    channel_last_done: dict[str, float] = {}
    apply_pacing = fetch_fn is None
    progress_lock = threading.Lock()
    completed = ok_count = fail_count = fetched_total = new_total = 0
    fetch_started = time.monotonic()
    if progress_fn:
        progress_fn({"event":"fetch_start", "total":total, "channels":channels,
                     "since_hours":since_hours})

    def fetch_one(index: int, feed: FeedConfig) -> tuple[int, FeedFetchStatus, list[BriefingItem]]:
        nonlocal completed, ok_count, fail_count, fetched_total, new_total
        status: FeedFetchStatus
        kept_items: list[BriefingItem] = []
        with channel_sems[feed.channel]:
            min_interval = CHANNEL_MIN_INTERVAL_SECONDS.get(feed.channel, 0) if apply_pacing else 0
            if min_interval > 0:
                last_done = channel_last_done.get(feed.channel)
                if last_done is not None:
                    remaining = min_interval - (time.monotonic() - last_done)
                    if remaining > 0:
                        time.sleep(remaining)
            started = time.monotonic()
            if progress_fn:
                with progress_lock:
                    progress_fn({"event":"feed_start", "feed_id":feed.id, "feed_name":feed.name,
                                 "channel":feed.channel, "index":index + 1, "total":total})
            try:
                parsed = parse_feed(fetch(feed.url, timeout=timeout), feed, max_summary_chars=max_summary_chars)
                feed_cutoff = _channel_cutoff(feed.channel, anchor=anchor, since_hours=since_hours)
                in_window = [item for item in parsed if feed_cutoff is None or _is_within_hours(item.published_at, cutoff=feed_cutoff)]
                fresh = [item for item in in_window if item.id not in seen_ids]
                status = FeedFetchStatus(feed.id, feed.name, feed.channel, True, len(in_window), len(fresh))
                kept_items = in_window if include_seen else fresh
            except (URLError, TimeoutError, OSError, ValueError) as exc:
                if isinstance(exc, HTTPError):
                    try:
                        body = exc.read().decode("utf-8", errors="replace")
                    except OSError:
                        body = ""
                    finally:
                        exc.close()
                    if feed.channel == "github" and exc.code in {403, 429}:
                        error = GITHUB_RATE_LIMIT_MESSAGE
                    else:
                        error = _diagnose_error(body, feed) if body else f"HTTP {exc.code}：{exc.reason}"
                elif isinstance(exc, TimeoutError) or (
                    isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
                ):
                    error = f"请求超时（超过 {timeout}s）：{exc}；上游可能正在重试或网络较慢，可重跑或调大 --timeout"
                elif isinstance(exc, (URLError, OSError)):
                    error = f"抓取失败：{exc}；请确认本地 RSSHub 是否已启动 http://localhost:1200"
                else:
                    error = str(exc)
                status = FeedFetchStatus(feed.id, feed.name, feed.channel, False, error=error)
            finally:
                if min_interval > 0:
                    channel_last_done[feed.channel] = time.monotonic()
        duration_ms = int((time.monotonic() - started) * 1000)
        with progress_lock:
            completed += 1
            if status.ok:
                ok_count += 1
                fetched_total += status.fetched_count
                new_total += status.new_count
            else:
                fail_count += 1
            if progress_fn:
                progress_fn({"event":"feed_done", "feed_id":feed.id, "feed_name":feed.name,
                    "channel":feed.channel, "index":index + 1, "completed":completed,
                    "total":total, "ok":status.ok, "fetched_count":status.fetched_count,
                    "new_count":status.new_count, "error":status.error, "duration_ms":duration_ms})
        return index, status, kept_items

    results: list[tuple[FeedFetchStatus, list[BriefingItem]] | None] = [None] * total
    if len(target_feeds) > 1 and per_channel_concurrency > 0:
        workers = min(len(target_feeds), max(1, len(channel_sems) * per_channel_concurrency))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch_one, index, feed): index
                       for index, feed in enumerate(target_feeds)}
            for future in as_completed(futures):
                index, status, kept_items = future.result()
                results[index] = (status, kept_items)
    else:
        for index, feed in enumerate(target_feeds):
            _, status, kept_items = fetch_one(index, feed)
            results[index] = (status, kept_items)

    statuses: list[FeedFetchStatus] = []
    items: dict[str, BriefingItem] = {}
    for result in results:
        assert result is not None
        status, kept_items = result
        statuses.append(status)
        for item in kept_items:
            items.setdefault(item.id, item)
    if progress_fn:
        progress_fn({"event":"fetch_done", "total":total, "ok_count":ok_count,
                     "fail_count":fail_count, "fetched_total":fetched_total,
                     "new_total":new_total,
                     "duration_ms":int((time.monotonic() - fetch_started) * 1000)})
    report = BriefingReport(day, datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"), sources_status=statuses, items=list(items.values()))
    return save_raw_briefing(briefings_dir, report) if save else report


def _active_feed_ids(briefings_dir: Path) -> set[str] | None:
    if not (Path(briefings_dir) / "feeds.json").exists():
        return None
    try:
        return {feed.id for feed in load_feeds(briefings_dir) if feed.enabled}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _merge_sources_status(
    old_statuses: Sequence[FeedFetchStatus],
    new_statuses: Sequence[FeedFetchStatus],
    *,
    active_feed_ids: set[str] | None = None,
) -> list[FeedFetchStatus]:
    merged = {
        status.feed_id: status for status in old_statuses
        if active_feed_ids is None or status.feed_id in active_feed_ids
    }
    merged.update({status.feed_id: status for status in new_statuses})
    return list(merged.values())


def save_raw_briefing(briefings_dir: Path, report: BriefingReport) -> BriefingReport:
    """Merge an already fetched report without fetching again or replacing curated items."""
    report = BriefingReport.from_dict(report.to_dict())
    target = Path(briefings_dir) / f"{report.date}.json"
    if target.exists():
        old = BriefingReport.from_dict(json.loads(target.read_text(encoding="utf-8")))
        report.sources_status = _merge_sources_status(
            old.sources_status, report.sources_status, active_feed_ids=_active_feed_ids(briefings_dir),
        )
        old_ids = {item.id for item in old.items}
        new_only = [item for item in report.items if item.id not in old_ids]
        report.items = [*new_only, *old.items]
        if old.mode == "curated":
            report.mode = old.mode
            report.overview = old.overview
    seen = load_seen(briefings_dir)
    _register_items(seen, report.items, report.date)
    prune_seen(seen, anchor_date=report.date)
    atomic_write_json(target, report.to_dict())
    save_seen(briefings_dir, seen)
    return report


_EMPTY_CURATED_OVERVIEW = "本期未抓取到新的未读前沿条目。"


def save_curated_briefing(briefings_dir: Path, payload: dict[str, Any], *, date: str | None = None,
                           extra_seen_items: Sequence[BriefingItem] = (),
                           merge_existing: bool = False) -> BriefingReport:
    data = dict(_object(payload))
    data["date"] = _date(date or data.get("date") or datetime.now().astimezone().strftime("%Y-%m-%d"))
    data["mode"] = "curated"
    data.setdefault("generated_at", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"))
    report = BriefingReport.from_dict(data)
    target = Path(briefings_dir) / f"{report.date}.json"
    if merge_existing and target.exists():
        try:
            old = BriefingReport.from_dict(json.loads(target.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError):
            old = None
        if old is not None:
            report.sources_status = _merge_sources_status(
                old.sources_status, report.sources_status, active_feed_ids=_active_feed_ids(briefings_dir),
            )
            if not report.items and old.items:
                report.items = list(old.items)
                report.overview = old.overview
                report.mode = old.mode
                report.generated_at = old.generated_at
            elif report.items and old.mode == "curated" and old.items:
                new_ids = {item.id for item in report.items}
                report.items = [*report.items, *(item for item in old.items if item.id not in new_ids)]
                if old.overview and old.overview != _EMPTY_CURATED_OVERVIEW and old.overview != report.overview:
                    report.overview = f"{report.overview}\n{old.overview}" if report.overview else old.overview
    seen = load_seen(briefings_dir)
    _register_items(seen, [*extra_seen_items, *report.items], report.date)
    prune_seen(seen, anchor_date=report.date)
    atomic_write_json(target, report.to_dict())
    save_seen(briefings_dir, seen)
    return report


def load_recent_briefings(briefings_dir: Path, *, limit: int = 30) -> list[dict[str, Any]]:
    _integer(limit, "limit", minimum=1)
    reports: list[dict[str, Any]] = []
    for path in sorted(Path(briefings_dir).glob("????-??-??.json"), reverse=True):
        try:
            report = BriefingReport.from_dict(json.loads(path.read_text(encoding="utf-8")))
            if path.stem != report.date:
                continue
            reports.append(report.to_dict())
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if len(reports) >= limit:
            break
    return reports


def load_briefing_by_date(briefings_dir: Path, target_date: str) -> dict[str, Any] | None:
    """Read and validate a single YYYY-MM-DD briefing snapshot without creating directories."""
    day = _date(target_date)
    path = Path(briefings_dir) / f"{day}.json"
    if not path.is_file():
        return None
    report = BriefingReport.from_dict(json.loads(path.read_text(encoding="utf-8")))
    if report.date != day:
        raise ValueError(f"briefing snapshot date mismatch: expected {day}, got {report.date}")
    return report.to_dict()


def list_briefing_dates(briefings_dir: Path, *, limit: int = 30) -> list[str]:
    """Return available valid briefing dates in newest-first order."""
    _integer(limit, "limit", minimum=1)
    return [report["date"] for report in load_recent_briefings(briefings_dir, limit=limit)]


def _summarize_sources_status(statuses: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ok_count = fetched_total = new_total = 0
    failed_feeds: list[dict[str, str]] = []
    for status in statuses:
        if status.get("ok") is True:
            ok_count += 1
            fetched_total += int(status.get("fetched_count", 0))
            new_total += int(status.get("new_total", status.get("new_count", 0)))
        else:
            failed_feeds.append({
                "feed_id": str(status.get("feed_id", "")),
                "feed_name": str(status.get("feed_name", "")),
                "channel": str(status.get("channel", "")),
                "error": str(status.get("error", "")),
            })
    return {
        "total": len(statuses),
        "ok": ok_count,
        "failed": len(failed_feeds),
        "fetched_total": fetched_total,
        "new_total": new_total,
        "failed_feeds": failed_feeds,
    }


def _briefing_item_matches(
    item: Mapping[str, Any],
    *,
    channel: str | None,
    perspective_prefix: str | None,
    keyword_lower: str | None,
) -> bool:
    if channel is not None and str(item.get("channel", "")).lower() != channel:
        return False
    if perspective_prefix is not None:
        takeaway = str(item.get("takeaway", "")).strip()
        if not takeaway.startswith(perspective_prefix):
            return False
    if keyword_lower is not None:
        haystacks = [
            item.get("title", ""),
            item.get("summary", ""),
            item.get("takeaway", ""),
            item.get("author", ""),
            item.get("feed_name", ""),
            *(item.get("tags") or []),
            *(item.get("related_modules") or []),
        ]
        if not any(keyword_lower in str(value or "").lower() for value in haystacks):
            return False
    return True


def _split_takeaway_label(takeaway: str) -> tuple[str, str]:
    text = takeaway.strip()
    for prefix in BRIEFING_PERSPECTIVE_PREFIXES.values():
        if text.startswith(prefix):
            body = text[len(prefix):].lstrip(" ：:")
            if body:
                return prefix.strip("【】"), body
    return "核心洞察", text


def render_briefing_markdown(payload: Mapping[str, Any]) -> str:
    """Render a fixed, lossless Markdown view of a briefing query payload."""
    if not payload.get("found"):
        avail = "、".join(payload.get("available_dates", [])[:10]) or "无"
        if payload.get("requested_date"):
            return f"未找到 {payload['requested_date']} 的前沿简报快照；本地可用日期：{avail}"
        return f"本地暂无前沿简报快照；可用日期：{avail}"

    blocks: list[str] = []
    for report in payload["reports"]:
        mode = report["mode"]
        mode_label = "精选" if mode == "curated" else ("原始" if mode == "raw" else mode)
        lines = [
            f"## 前沿简报 · {report['date']}（{mode_label} · {report['item_count']}/{report['total_item_count']} 条）",
            "",
        ]
        s = report["sources_summary"]
        status_line = f"{s['ok']}/{s['total']} 正常（新增 {s['new_total']} / 抓取 {s['fetched_total']}）"
        if s["failed"]:
            failed_parts = [
                f"{item['feed_name']}（{item['error']}）" if item.get("error") else item["feed_name"]
                for item in s["failed_feeds"]
            ]
            status_line += f" · {s['failed']} 路异常：{'、'.join(failed_parts)}"
        meta_parts: list[str] = []
        if report.get("generated_at"):
            meta_parts.append(f"**生成时间**：{report['generated_at']}")
        meta_parts.append(f"**信源状态**：{status_line}")
        lines.append("> " + " ｜ ".join(meta_parts))
        if report.get("overview"):
            lines.append(">")
            lines.append(f"> **本期总览**：{report['overview']}")

        if not report["items"]:
            lines.extend(["", "（当前筛选条件下暂无条目）"])
        else:
            for idx, item in enumerate(report["items"], start=1):
                lines.extend(["", f"### {idx}. {item['title']}"])
                if item.get("summary"):
                    lines.append(f"- **内容摘要**：{item['summary']}")
                if item.get("takeaway"):
                    label, body = _split_takeaway_label(item["takeaway"])
                    lines.append(f"- **{label}**：{body}")
                origin = (
                    f"{item['feed_name']}（`{item['channel']}`）"
                    if item.get("feed_name")
                    else f"`{item['channel']}`"
                )
                source_parts = [origin]
                if item.get("author"):
                    source_parts.append(f"**作者**：{item['author']}")
                if item.get("published_at"):
                    source_parts.append(f"**时间**：{item['published_at']}")
                if item.get("url"):
                    source_parts.append(f"[原文链接]({item['url']})")
                lines.append("- **来源**：" + "｜".join(source_parts))
                if item.get("tags"):
                    lines.append("- **标签**：" + " · ".join(f"`{tag}`" for tag in item["tags"]))
                if item.get("related_modules"):
                    lines.append(
                        "- **关联模块**：" + " · ".join(f"`{mod}`" for mod in item["related_modules"])
                    )

        if report.get("sources_status"):
            lines.extend(["", "### 信源抓取明细"])
            for detail in report["sources_status"]:
                if detail["ok"]:
                    lines.append(
                        f"- [OK] {detail['feed_name']}：新增 {detail['new_count']} / 抓取 {detail['fetched_count']}"
                    )
                else:
                    lines.append(f"- [异常] {detail['feed_name']}：{detail['error']}")
        blocks.append("\n".join(lines))

    return "\n\n---\n\n".join(blocks)


def build_briefing_payload(
    briefings_dir: Path,
    *,
    date: str | None = None,
    days: int | None = None,
    channel: str | None = None,
    perspective: str | None = None,
    keyword: str | None = None,
    include_sources_status: bool = False,
) -> dict[str, Any]:
    """Build a compact, pure-integer read-only payload for CLI and MCP briefing queries."""
    if date is not None and days is not None:
        raise ValueError("date and days cannot be used together")
    requested_date = _date(date) if date is not None else None
    if days is not None:
        _integer(days, "days", minimum=1)
        if days > MAX_BRIEFING_QUERY_DAYS:
            raise ValueError(f"days must be between 1 and {MAX_BRIEFING_QUERY_DAYS}")
    normalized_channel: str | None = None
    if channel is not None:
        normalized_channel = _text(channel, "channel", required=True).lower()
        if normalized_channel not in BRIEFING_CHANNELS:
            raise ValueError(f"channel must be one of {', '.join(BRIEFING_CHANNELS)}")
    perspective_prefix: str | None = None
    if perspective is not None:
        normalized_perspective = _text(perspective, "perspective", required=True).lower()
        if normalized_perspective not in BRIEFING_PERSPECTIVE_PREFIXES:
            raise ValueError(f"perspective must be one of {', '.join(BRIEFING_PERSPECTIVE_PREFIXES)}")
        perspective_prefix = BRIEFING_PERSPECTIVE_PREFIXES[normalized_perspective]
    keyword_lower: str | None = None
    if keyword is not None:
        if not isinstance(keyword, str):
            raise TypeError("keyword must be a string")
        cleaned = keyword.strip()
        keyword_lower = cleaned.lower() if cleaned else None
    if not isinstance(include_sources_status, bool):
        raise TypeError("include_sources_status must be a boolean")

    available_dates = list_briefing_dates(briefings_dir, limit=30)
    if requested_date is not None:
        single = load_briefing_by_date(briefings_dir, requested_date)
        selected = [single] if single is not None else []
    else:
        selected = load_recent_briefings(briefings_dir, limit=days if days is not None else 1)

    reports_out: list[dict[str, Any]] = []
    total_items = 0
    for report in selected:
        all_items = list(report.get("items", []))
        filtered_items = [
            item for item in all_items
            if _briefing_item_matches(
                item,
                channel=normalized_channel,
                perspective_prefix=perspective_prefix,
                keyword_lower=keyword_lower,
            )
        ]
        total_items += len(filtered_items)
        statuses = list(report.get("sources_status", []))
        entry: dict[str, Any] = {
            "date": report["date"],
            "generated_at": report["generated_at"],
            "mode": report["mode"],
            "overview": report.get("overview", ""),
            "sources_summary": _summarize_sources_status(statuses),
            "total_item_count": len(all_items),
            "item_count": len(filtered_items),
            "items": filtered_items,
        }
        if include_sources_status:
            entry["sources_status"] = statuses
        reports_out.append(entry)

    payload: dict[str, Any] = {
        "ok": True,
        "found": bool(selected),
        "requested_date": requested_date,
        "available_dates": available_dates,
        "count": len(reports_out),
        "total_items": total_items,
        "reports": reports_out,
    }
    payload["markdown"] = render_briefing_markdown(payload)
    return payload


def prune_seen(seen: dict[str, Any], *, anchor_date: str | date,
               retention_days: int = SEEN_RETENTION_DAYS) -> int:
    """Remove valid seen records older than the rolling retention window in place."""
    _integer(retention_days, "retention_days", minimum=1)
    if isinstance(anchor_date, str):
        anchor = date.fromisoformat(_date(anchor_date))
    elif isinstance(anchor_date, datetime):
        anchor = anchor_date.date()
    elif isinstance(anchor_date, date):
        anchor = anchor_date
    else:
        raise TypeError("anchor_date must be an ISO date string or date")
    items = seen.get("items", {})
    if not isinstance(items, dict):
        return 0
    cutoff = anchor - timedelta(days=retention_days)
    stale: list[str] = []
    for item_id, record in items.items():
        if not isinstance(record, dict) or not isinstance(record.get("first_seen_date"), str):
            continue
        try:
            first_seen = date.fromisoformat(record["first_seen_date"])
        except ValueError:
            continue
        if first_seen < cutoff:
            stale.append(item_id)
    for item_id in stale:
        del items[item_id]
    return len(stale)


def compute_feed_health(reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Derive recent success/failure streaks from newest-first reports."""
    health: dict[str, dict[str, Any]] = {}
    streak_stopped: set[str] = set()
    for report in reports:
        report_date = str(report.get("date", ""))
        statuses = report.get("sources_status", [])
        if not isinstance(statuses, list):
            continue
        for status in statuses:
            if not isinstance(status, Mapping):
                continue
            feed_id = status.get("feed_id")
            if not isinstance(feed_id, str) or not feed_id:
                continue
            entry = health.setdefault(feed_id, {
                "consecutive_failures": 0, "last_error": "", "last_error_date": "", "last_ok_date": "",
            })
            ok = status.get("ok") is True
            if ok:
                if not entry["last_ok_date"]:
                    entry["last_ok_date"] = report_date
                streak_stopped.add(feed_id)
            else:
                if not entry["last_error_date"]:
                    entry["last_error_date"] = report_date
                    entry["last_error"] = str(status.get("error", ""))
                if feed_id not in streak_stopped:
                    entry["consecutive_failures"] += 1
    return health
