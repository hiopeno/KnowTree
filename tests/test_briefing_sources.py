from __future__ import annotations

from pathlib import Path
import socket

import pytest

from knowtree.briefing.sources import (
    SUPPORTED_CHANNELS, build_feed_from_spec, discover_rss_url_from_html, extract_x_list_id,
    has_github_access_token, has_twitter_auth_token, list_rsshub_namespaces,
    normalize_github_repo, normalize_x_handle, probe_feed, validate_probe_url,
)
from knowtree.core.utils import split_csv_tokens

RSS = b'<rss><channel><item><guid>one</guid><title>Safe sample</title><link>https://public.example/item</link><pubDate>Mon, 21 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>'


def resolver_public(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def resolver_private(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]


def test_five_channel_spec_construction_and_validation():
    assert SUPPORTED_CHANNELS == ("github", "arxiv", "x", "blog", "telegram")
    assert split_csv_tokens(" agent   runtime；KV  cache, agent runtime; GPU") == [
        "agent runtime", "KV cache", "GPU",
    ]
    github = build_feed_from_spec("github", {"repo":"openai/codex", "kind":"discussions", "category":"Ideas"})
    assert github.url.endswith("/github/discussion/openai/codex/open/Ideas")
    for state in ("open", "closed", "answered", "unanswered", "locked", "unlocked", "all"):
        assert f"/{state}" in build_feed_from_spec("github", {"repo":"openai/codex", "kind":"discussions", "state":state}).url
    assert build_feed_from_spec("github", {"repo":"openai/codex"}).url == "https://github.com/openai/codex/releases.atom"
    arxiv = build_feed_from_spec("arxiv", {"name":"RLVR", "keywords":["reinforcement learning"], "must_match":["agent"]})
    assert 'all:(%22reinforcement+learning%22)' in arxiv.url and "all:(agent)" in arxiv.url
    arxiv_csv = build_feed_from_spec("arxiv", {
        "name":"Quoted search", "id":"custom-arxiv-id", "keywords":"\"context compression\"；KV   cache",
        "must_match":"agent, LLM", "categories":"cs.AI；cs.CL", "limit":15,
    })
    assert arxiv_csv.id == "custom-arxiv-id"
    assert 'all:(%22context+compression%22+OR+%22KV+cache%22)' in arxiv_csv.url
    assert "(cat:cs.AI+OR+cat:cs.CL)" in arxiv_csv.url and "max_results=15" in arxiv_csv.url
    assert arxiv_csv.tags == ["context compression", "KV cache", "agent", "LLM", "cs.AI", "cs.CL"]
    assert build_feed_from_spec("x", {"target":"@OpenAI"}).url.endswith("/twitter/user/OpenAI")
    assert build_feed_from_spec("x", {"target":"https://x.com/OpenAI"}).url.endswith("/twitter/user/OpenAI")
    assert build_feed_from_spec("x", {"target":"https://x.com/i/lists/123"}).url.endswith("/twitter/list/123")
    local_blog = build_feed_from_spec("blog", {"url_or_route":"/cursor/blog"})
    assert local_blog.url == "http://localhost:1200/cursor/blog"
    assert local_blog.id == "blog-cursor-blog"
    full_local_blog = build_feed_from_spec("blog", {"url_or_route":"http://localhost:1200/hackernews/new"})
    assert full_local_blog.url.endswith("/hackernews/new") and full_local_blog.id == "blog-hackernews-new"
    assert build_feed_from_spec("telegram", {"target":"https://t.me/know_tree"}).url.endswith("/telegram/channel/know_tree")
    with pytest.raises(ValueError): build_feed_from_spec("telegram", {"target":"x"})
    with pytest.raises(ValueError): build_feed_from_spec("github", {"repo":"https://evil.test/x/y"})
    with pytest.raises(ValueError): build_feed_from_spec("x", {"target":"https://evil.test/a"})
    with pytest.raises(ValueError): build_feed_from_spec("blog", {"url_or_route":"http://public.example/rss"})
    assert normalize_github_repo("https://github.com/OpenHands/software-agent-sdk.git") == (
        "OpenHands", "software-agent-sdk",
    )
    for invalid in ("OpenHands", "OpenHands/sdk/issues", "a/..", "-a/repo", "a--b/repo",
                    "https://evil.org/OpenHands/sdk", "https://github.com/a/b?x=1"):
        with pytest.raises(ValueError):
            normalize_github_repo(invalid)
    assert normalize_x_handle("https://x.com/karpathy/status/123") == "karpathy"
    assert normalize_x_handle("@OpenAI") == "OpenAI"
    with pytest.raises(ValueError):
        normalize_x_handle("bad handle!")
    assert extract_x_list_id("list:12345") == "12345"
    assert extract_x_list_id("https://x.com/i/lists/12345") == "12345"
    with pytest.raises(ValueError):
        extract_x_list_id("https://x.com/i/lists/not-a-number")


def test_ssrf_rejects_non_https_credentials_and_nonpublic_addresses():
    for url in ("file:///etc/passwd", "http://public.example/rss", "https://user:pass@public.example/rss"):
        with pytest.raises(ValueError): validate_probe_url(url, resolver_fn=resolver_public)
    for host in ("localhost", "127.0.0.1", "10.0.0.2", "169.254.169.254"):
        with pytest.raises(ValueError): validate_probe_url(f"https://{host}/rss", resolver_fn=resolver_private)
    assert validate_probe_url("http://localhost:1200/arxiv/rss") == "http://localhost:1200/arxiv/rss"
    assert validate_probe_url("https://public.example/rss", resolver_fn=resolver_public) == "https://public.example/rss"


def test_blog_html_rss_sniff_and_single_probe_resolves_url():
    html = '<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head></html>'
    assert discover_rss_url_from_html(html, "https://public.example/blog", resolver_fn=resolver_public) == "https://public.example/feed.xml"
    multi = ('<link rel="alternate" type="application/rss+xml" href="http://127.0.0.1/private">'
             '<link rel="alternate" type="application/atom+xml" href="/safe.atom">')
    assert discover_rss_url_from_html(multi, "https://public.example/blog", resolver_fn=resolver_public) == "https://public.example/safe.atom"
    feed = build_feed_from_spec("blog", {"url_or_route":"https://public.example/blog"})
    calls = []
    def fetch(url, *, timeout):
        calls.append(url)
        return html.encode() if url.endswith("/blog") else RSS
    result = probe_feed(feed, fetch_fn=fetch, resolver_fn=resolver_public)
    assert result["ok"] and result["item_count"] == 1
    assert result["sample_titles"] == ["Safe sample"]
    assert result["resolved_url"] == "https://public.example/feed.xml"
    assert calls == ["https://public.example/blog", "https://public.example/feed.xml"]
    assert type(result["item_count"]) is int


def test_redirect_hop_revalidates_destination():
    from knowtree.briefing.sources import _CheckedRedirectHandler
    handler = _CheckedRedirectHandler(base_url="http://localhost:1200", resolver_fn=resolver_private)
    with pytest.raises(ValueError, match="非公网"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://redirect.example/private")


def test_rsshub_namespaces_and_token_booleans_without_secret_exposure(tmp_path: Path):
    rsshub = tmp_path / "RSSHub"
    assert list_rsshub_namespaces(rsshub) == []
    routes = rsshub / "lib" / "routes"
    (routes / "github").mkdir(parents=True)
    (routes / "arxiv").mkdir()
    (routes / "README.md").write_text("", encoding="utf-8")
    assert list_rsshub_namespaces(rsshub) == ["arxiv", "github"]
    env = rsshub / ".env"
    env.write_text("# GITHUB_ACCESS_TOKEN=secret\nTWITTER_AUTH_TOKEN=\"  \"\n", encoding="utf-8")
    assert not has_github_access_token(rsshub) and not has_twitter_auth_token(rsshub)
    env.write_text("GITHUB_ACCESS_TOKEN=secret-github\nTWITTER_AUTH_TOKEN='secret-twitter'\n", encoding="utf-8")
    assert has_github_access_token(rsshub) and has_twitter_auth_token(rsshub)
    assert "secret" not in repr((has_github_access_token(rsshub), has_twitter_auth_token(rsshub)))


def test_token_detection_ignores_comments_empty_values_and_similar_names(tmp_path: Path) -> None:
    rsshub = tmp_path / "RSSHub"
    rsshub.mkdir()
    env = rsshub / ".env"
    for text in ("# TWITTER_AUTH_TOKEN=commented\n", "TWITTER_AUTH_TOKEN=\n",
                 "TWITTER_AUTH_TOKEN= # comment\n", "GITHUB_ACCESS_TOKEN=secret\n"):
        env.write_text(text, encoding="utf-8")
        assert not has_twitter_auth_token(rsshub)
    env.write_text("OTHER_GITHUB_ACCESS_TOKEN=wrong\n", encoding="utf-8")
    assert not has_github_access_token(rsshub)


def test_external_probe_keeps_default_proxy_but_loopback_disables_it(monkeypatch):
    import knowtree.briefing.sources as sources
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return RSS
    seen = []
    class FakeOpener:
        def open(self, request, *, timeout): return Response()
    def build(*handlers):
        seen.append(handlers)
        return FakeOpener()
    monkeypatch.setattr(sources, "build_opener", build)
    sources._fetch_safe("https://public.example/rss", timeout=3,
                        base_url="http://localhost:1200", resolver_fn=resolver_public)
    assert not any(isinstance(handler, sources.ProxyHandler) for handler in seen[-1])
    sources._fetch_safe("http://localhost:1200/rss", timeout=3,
                        base_url="http://localhost:1200", resolver_fn=resolver_public)
    proxy = next(handler for handler in seen[-1] if isinstance(handler, sources.ProxyHandler))
    assert proxy.proxies == {}
