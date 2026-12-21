"""Safe construction and probing for the five supported briefing source kinds."""
from __future__ import annotations

from html.parser import HTMLParser
import ipaddress
from pathlib import Path
import re
import socket
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import quote, quote_plus, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from knowtree.briefing.feeds import (
    FeedConfig, _diagnose_error, parse_feed, sanitize_http_url,
)
from knowtree.core.utils import make_unique_id, slugify_id

DEFAULT_RSSHUB_URL = "http://localhost:1200"
SUPPORTED_CHANNELS = ("github", "arxiv", "x", "blog", "telegram")
_X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_ARXIV_PREFIX_RE = re.compile(r"^(?:all|ti|au|abs|co|jr|cat|rn|id):", re.I)
_ENV_FILE_NAME = ".env"


def split_terms(raw: str) -> list[str]:
    normalized = raw.replace("，", ",").replace("；", ",").replace(";", ",")
    return list(dict.fromkeys(" ".join(part.strip().split()) for part in normalized.split(",")
                               if " ".join(part.strip().split())))


def normalize_github_repo(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if "://" in text:
        parsed = urlsplit(text)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or parsed.query or parsed.fragment:
            raise ValueError(f"无效的 GitHub 仓库：{raw!r}")
        text = parsed.path.strip("/")
    text = text.removesuffix(".git")
    parts = text.split("/")
    if len(parts) != 2:
        raise ValueError("GitHub 仓库格式必须为 owner/repo")
    owner, repo = parts
    if (not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner)
            or "--" in owner or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo) or repo in {".", ".."}):
        raise ValueError(f"无效的 GitHub 仓库：{raw!r}")
    return owner, repo


def extract_x_list_id(raw: str) -> str | None:
    text = raw.strip()
    if text.lower().startswith("list:"):
        value = text.split(":", 1)[1].strip()
        if not value.isdigit():
            raise ValueError("X List ID 必须为纯数字")
        return value
    parsed = urlsplit(text if "://" in text else "https://" + text if text.lower().startswith(("x.com/", "twitter.com/")) else "")
    if parsed.hostname not in _X_HOSTS:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) >= 2 and parts[:2] == ["i", "lists"]:
        if len(parts) != 3 or not parts[2].isdigit():
            raise ValueError("X List URL 必须形如 https://x.com/i/lists/<数字ID>")
        return parts[2]
    return None


def normalize_x_handle(raw: str) -> str:
    text = raw.strip()
    if "://" in text or text.lower().startswith(("x.com/", "twitter.com/")):
        parsed = urlsplit(text if "://" in text else "https://" + text)
        if parsed.hostname not in _X_HOSTS:
            raise ValueError(f"不支持的 X 链接域名：{raw!r}")
        parts = [part for part in parsed.path.split("/") if part]
        text = parts[0] if parts else ""
    text = text.lstrip("@").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", text):
        raise ValueError(f"无效的 X 用户 ID：{raw!r}")
    return text


def _arxiv_term(term: str) -> str:
    value = term.strip().strip('"').strip("'")
    if not value:
        raise ValueError("arXiv 关键词不能为空")
    return f"%22{quote_plus(value)}%22" if " " in value else quote_plus(value)


def _arxiv_query(spec: Mapping[str, Any]) -> str:
    raw = str(spec.get("raw_query", "")).strip()
    if raw:
        return " ".join(raw.split()).replace('"', "%22").replace(" ", "+")
    keywords = spec.get("keywords", [])
    must = spec.get("must_match", [])
    cats = spec.get("categories", [])
    if not isinstance(keywords, list) or not keywords:
        raise ValueError("arXiv 至少需要一个关键词或 raw_query")
    if len(keywords) == 1 and _ARXIV_PREFIX_RE.match(str(keywords[0])) and not must and not cats:
        return str(keywords[0]).replace('"', "%22").replace(" ", "+")
    clauses = [f"all:({'+OR+'.join(_arxiv_term(str(term)) for term in keywords)})"]
    if must:
        clauses.append(f"all:({'+OR+'.join(_arxiv_term(str(term)) for term in must)})")
    if cats:
        clauses.append("(" + "+OR+".join("cat:" + quote_plus(str(c)) for c in cats) + ")")
    return "+AND+".join(clauses)


def _limit(spec: Mapping[str, Any], default: int) -> int:
    value = spec.get("limit", default)
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("limit 必须为 1..100 的整数")
    return value


def build_feed_from_spec(channel: str, spec: Mapping[str, Any], *,
                         rsshub_base_url: str = DEFAULT_RSSHUB_URL,
                         existing_ids: Sequence[str] = ()) -> FeedConfig:
    if channel not in SUPPORTED_CHANNELS:
        raise ValueError(f"不支持的信源类别：{channel}")
    if not isinstance(spec, Mapping):
        raise TypeError("spec 必须为对象")
    base = sanitize_http_url(rsshub_base_url).rstrip("/")
    if not base:
        raise ValueError("RSSHub 地址无效")
    limit = _limit(spec, 20 if channel == "telegram" else 10)
    name = str(spec.get("name", "")).strip()
    tags_raw = spec.get("tags", [])
    if not isinstance(tags_raw, list) or any(not isinstance(t, str) for t in tags_raw):
        raise TypeError("tags 必须为字符串数组")
    tags = list(dict.fromkeys(t.strip() for t in tags_raw if t.strip()))
    if channel == "github":
        owner, repo = normalize_github_repo(str(spec.get("repo", "")))
        kind = str(spec.get("kind", "releases"))
        if kind not in {"releases", "issues", "pulls", "discussions"}:
            raise ValueError("GitHub 类型必须为 releases/issues/pulls/discussions")
        state = str(spec.get("state", "")) or ({"issues": "open", "pulls": "closed", "discussions": "open"}.get(kind, ""))
        if state not in {"", "open", "closed", "answered", "unanswered", "locked", "unlocked", "all"}:
            raise ValueError("GitHub state 无效")
        if kind == "releases":
            url = f"https://github.com/{owner}/{repo}/releases.atom"
        else:
            route = {"issues": "issue", "pulls": "pull", "discussions": "discussion"}[kind]
            url = f"{base}/github/{route}/{owner}/{repo}/{state}"
            if kind == "discussions" and spec.get("category"):
                url += "/" + quote(str(spec["category"]).strip(), safe="")
            elif kind != "discussions" and spec.get("labels"):
                labels = spec["labels"]
                labels = split_terms(labels) if isinstance(labels, str) else labels
                if not isinstance(labels, list) or any(not isinstance(v, str) or not v.strip() for v in labels):
                    raise ValueError("labels 必须为非空字符串数组")
                if labels:
                    url += "/" + ",".join(quote(v.strip(), safe="") for v in labels)
        name = name or f"GitHub · {owner}/{repo} {kind}"
        tags = tags or ["GitHub", owner, repo]
        owner_slug = re.sub(r"[^a-z0-9]+", "-", owner.lower()).strip("-")
        repo_slug = re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-")
        feed_id = f"github-{owner_slug}-{repo_slug}-{kind}"
    elif channel == "arxiv":
        if not name:
            raise ValueError("arXiv 显示名称不能为空")
        url = f"{base}/arxiv/search_query={_arxiv_query(spec)}&sortBy=submittedDate&sortOrder=descending&max_results={limit}"
        feed_id = spec.get("id") or slugify_id(name, prefix="arxiv")
        tags = tags or [str(v) for v in spec.get("keywords", []) if str(v).strip()]
    elif channel == "x":
        target = str(spec.get("target", ""))
        list_id = extract_x_list_id(target)
        if list_id:
            url = f"{base}/twitter/list/{list_id}"
            default_name = f"X · List {list_id}"
            feed_id = f"x-list-{list_id}"
        else:
            handle = normalize_x_handle(target)
            url = f"{base}/twitter/user/{handle}"
            default_name = f"X · @{handle}"
            feed_id = f"x-{handle.lower()}"
        name = name or default_name
        tags = tags or ["X", target.strip().lstrip("@")]
    elif channel == "blog":
        target = str(spec.get("url_or_route", "")).strip()
        if target.startswith("/"):
            url = base + target
        else:
            url = sanitize_http_url(target)
            if not url:
                raise ValueError("Blog URL 必须为 HTTPS、RSS 路由或完整 RSS 链接")
            parsed = urlsplit(url)
            base_parsed = urlsplit(base)
            same_rsshub = (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)) == (
                base_parsed.scheme, base_parsed.hostname,
                base_parsed.port or (443 if base_parsed.scheme == "https" else 80),
            )
            if not same_rsshub and (parsed.scheme != "https" or parsed.username or parsed.password):
                raise ValueError("Blog 外部 URL 必须为无凭证 HTTPS")
        parsed_url = urlsplit(url)
        same_rsshub = (parsed_url.scheme, parsed_url.hostname, parsed_url.port or (443 if parsed_url.scheme == "https" else 80)) == (
            urlsplit(base).scheme, urlsplit(base).hostname,
            urlsplit(base).port or (443 if urlsplit(base).scheme == "https" else 80),
        )
        name = name or parsed_url.hostname or "Blog"
        if target.startswith("/"):
            id_source = name if spec.get("name") else parsed_url.path
        elif same_rsshub:
            id_source = name if spec.get("name") else parsed_url.path
        else:
            id_source = name if spec.get("name") else parsed_url.hostname or "blog"
        blog_slug = re.sub(r"[^a-z0-9]+", "-", str(id_source).lower()).strip("-")
        feed_id = "blog-" + (blog_slug or "feed")
        tags = tags or ["Blog"]
    else:
        target = str(spec.get("target", "")).strip().removeprefix("@").removeprefix("https://t.me/").removeprefix("https://t.me/s/")
        target = target.split("/", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9_]{4,32}", target):
            raise ValueError("Telegram 用户名须为 4..32 位字母、数字或下划线")
        url = f"{base}/telegram/channel/{target}"
        name = name or f"Telegram · @{target}"
        feed_id = "telegram-" + target.lower()
        tags = tags or ["Telegram", target]
    feed_id = str(feed_id)
    if feed_id in set(existing_ids):
        feed_id = make_unique_id(feed_id, set(existing_ids))
    return FeedConfig(feed_id, name, channel, url, True, limit, tags)


class _RSSLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        values = {key.lower(): value or "" for key, value in attrs}
        rels = set(values.get("rel", "").lower().split())
        kind = values.get("type", "").lower().split(";", 1)[0].strip()
        if "alternate" in rels and kind in {"application/rss+xml", "application/atom+xml"} and values.get("href"):
            self.links.append(values["href"])


def discover_rss_url_from_html(html: str, page_url: str, *, rsshub_base_url: str = DEFAULT_RSSHUB_URL,
                              resolver_fn: Callable[..., Any] = socket.getaddrinfo) -> str | None:
    parser = _RSSLinks()
    parser.feed(html)
    parser.close()
    for href in parser.links:
        try:
            candidate = validate_probe_url(urljoin(page_url, href), rsshub_base_url=rsshub_base_url,
                                           resolver_fn=resolver_fn)
        except ValueError:
            continue
        if candidate:
            return candidate
    return None


def validate_probe_url(url: str, *, rsshub_base_url: str = DEFAULT_RSSHUB_URL,
                        resolver_fn: Callable[..., Any] = socket.getaddrinfo) -> str:
    clean = sanitize_http_url(url)
    if not clean:
        raise ValueError("URL 必须为 http(s)")
    parsed = urlsplit(clean)
    base = urlsplit(sanitize_http_url(rsshub_base_url))
    if (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)) == (
        base.scheme, base.hostname, base.port or (443 if base.scheme == "https" else 80)
    ):
        return clean
    if parsed.scheme != "https" or parsed.username or parsed.password:
        raise ValueError("外部信源仅允许无凭证的 HTTPS URL")
    try:
        records = resolver_fn(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法安全解析信源主机：{exc}") from exc
    addresses = {record[4][0] for record in records}
    if not addresses or any(not ipaddress.ip_address(addr).is_global for addr in addresses):
        raise ValueError("拒绝指向非公网地址的信源 URL")
    return clean


class _CheckedRedirectHandler(HTTPRedirectHandler):
    def __init__(self, *, base_url: str, resolver_fn: Callable[..., Any]) -> None:
        super().__init__()
        self.base_url = base_url
        self.resolver_fn = resolver_fn

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_probe_url(newurl, rsshub_base_url=self.base_url, resolver_fn=self.resolver_fn)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_safe(url: str, *, timeout: int, base_url: str, resolver_fn: Callable[..., Any],
                fetch_fn: Callable[..., Any] | None = None) -> bytes:
    validate_probe_url(url, rsshub_base_url=base_url, resolver_fn=resolver_fn)
    if fetch_fn is not None:
        result = fetch_fn(url, timeout=timeout)
        return result.read() if hasattr(result, "read") else bytes(result)
    host = (urlsplit(url).hostname or "").lower()
    loopback = host in {"localhost", "127.0.0.1", "::1"}
    handlers = [_CheckedRedirectHandler(base_url=base_url, resolver_fn=resolver_fn)]
    if loopback:
        handlers.insert(0, ProxyHandler({}))
    opener = build_opener(*handlers)
    with opener.open(Request(url, headers={"User-Agent": "KnowTree-Briefing/1.0"}), timeout=timeout) as response:
        return response.read()


def list_rsshub_namespaces(rsshub_dir: Path) -> list[str]:
    routes = Path(rsshub_dir) / "lib" / "routes"
    try:
        return sorted(entry.name for entry in routes.iterdir() if entry.is_dir())
    except OSError:
        return []


def _has_env_token(rsshub_dir: Path | None, key: str) -> bool:
    if rsshub_dir is None:
        return False
    path = Path(rsshub_dir) / ".env"
    if not path.is_file():
        return False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key and value.split("#", 1)[0].strip().strip("'\"").strip():
            return True
    return False


def has_github_access_token(rsshub_dir: Path | None = None) -> bool:
    return _has_env_token(rsshub_dir, "GITHUB_ACCESS_TOKEN")


def has_twitter_auth_token(rsshub_dir: Path | None = None) -> bool:
    return _has_env_token(rsshub_dir, "TWITTER_AUTH_TOKEN")


def probe_feed(feed: FeedConfig, *, rsshub_base_url: str = DEFAULT_RSSHUB_URL,
               timeout: int = 15, fetch_fn: Callable[..., Any] | None = None,
               rsshub_dir: Path | None = None,
               resolver_fn: Callable[..., Any] = socket.getaddrinfo) -> dict[str, Any]:
    resolved = feed.url
    try:
        body = _fetch_safe(resolved, timeout=timeout, base_url=rsshub_base_url,
                           resolver_fn=resolver_fn, fetch_fn=fetch_fn)
        if feed.channel == "blog" and body.lstrip().startswith((b"<", b"<!")) and b"<rss" not in body[:500].lower() and b"<feed" not in body[:500].lower():
            parsed = urlsplit(feed.url)
            if parsed.scheme == "https":
                candidate = discover_rss_url_from_html(body.decode("utf-8", "replace"), feed.url,
                                                       rsshub_base_url=rsshub_base_url, resolver_fn=resolver_fn)
                if candidate:
                    body = _fetch_safe(candidate, timeout=timeout, base_url=rsshub_base_url,
                                       resolver_fn=resolver_fn, fetch_fn=fetch_fn)
                    resolved = candidate
        items = parse_feed(body, FeedConfig(feed.id, feed.name, feed.channel, resolved,
                                           feed.enabled, feed.limit, feed.tags))
        needs_token = ""
        if feed.channel == "github" and not has_github_access_token(rsshub_dir) and any(
                token in " ".join(item.title + " " + item.summary for item in items).lower()
                for token in ("rate limit", "api rate limit")):
            needs_token = "GITHUB_ACCESS_TOKEN"
        if feed.channel == "x" and not has_twitter_auth_token(rsshub_dir) and not items:
            needs_token = "TWITTER_AUTH_TOKEN"
        return {"ok": True, "resolved_url": resolved, "item_count": len(items),
                "sample_titles": [item.title for item in items[:3]],
                "latest_published_at": next((item.published_at for item in items if item.published_at), ""),
                "error": "", "needs_token": needs_token}
    except (OSError, ValueError, TypeError, URLError, HTTPError) as exc:
        text = str(exc)
        needs_token = ""
        lowered = text.lower()
        if feed.channel == "github" and any(term in lowered for term in ("403", "429", "rate limit")) and not has_github_access_token(rsshub_dir):
            needs_token = "GITHUB_ACCESS_TOKEN"
        elif feed.channel == "x" and ("logged-out visitors no posts" in lowered or "twitter" in lowered) and not has_twitter_auth_token(rsshub_dir):
            needs_token = "TWITTER_AUTH_TOKEN"
        return {"ok": False, "resolved_url": resolved, "item_count": 0, "sample_titles": [],
                "latest_published_at": "", "error": _diagnose_error(text, feed), "needs_token": needs_token}


def build_arxiv_url(keywords: Sequence[str], *, must_match: Sequence[str] = (),
                    categories: Sequence[str] = (), raw_query: str = "", limit: int = 10,
                    base_url: str = DEFAULT_RSSHUB_URL) -> str:
    spec: dict[str, Any] = {"keywords": list(keywords), "must_match": list(must_match),
                            "categories": list(categories), "raw_query": raw_query}
    value = _arxiv_query(spec)
    if type(limit) is not int or limit < 1:
        raise ValueError("limit 必须为 >= 1 的整数")
    base = sanitize_http_url(base_url).rstrip("/")
    if not base:
        raise ValueError("RSSHub 地址无效")
    return f"{base}/arxiv/search_query={value}&sortBy=submittedDate&sortOrder=descending&max_results={limit}"


def build_arxiv_feed(name: str, keywords: Sequence[str], *, must_match: Sequence[str] = (),
                     categories: Sequence[str] = (), raw_query: str = "", limit: int = 10,
                     base_url: str = DEFAULT_RSSHUB_URL, feed_id: str | None = None,
                     existing_ids: Sequence[str] = ()) -> FeedConfig:
    clean_name = " ".join(name.strip().split())
    if not clean_name:
        raise ValueError("arXiv 订阅名称不能为空")
    resolved_id = feed_id or make_unique_id(slugify_id(clean_name, prefix="arxiv"), set(existing_ids))
    tags = list(dict.fromkeys(str(v).strip().strip('"').strip("'") for v in [*keywords, *must_match, *categories] if str(v).strip()))
    return FeedConfig(resolved_id, clean_name, "arxiv", build_arxiv_url(
        keywords, must_match=must_match, categories=categories, raw_query=raw_query,
        limit=limit, base_url=base_url), limit=limit, tags=tags)


def build_x_feed(handle: str, *, limit: int = 10, base_url: str = DEFAULT_RSSHUB_URL) -> FeedConfig:
    list_id = extract_x_list_id(handle)
    if list_id:
        return build_feed_from_spec("x", {"target": "list:" + list_id, "limit": limit}, rsshub_base_url=base_url)
    clean = normalize_x_handle(handle)
    base = sanitize_http_url(base_url).rstrip("/")
    return FeedConfig(f"x-{clean.lower()}", f"X · @{clean}", "x", f"{base}/twitter/user/{clean}",
                      limit=limit, tags=["X", clean])
