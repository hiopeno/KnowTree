"""Offline briefing protocol, parsing, persistence, and CLI regressions."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import threading
import time
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError

import pytest

from knowtree.briefing import feeds as b
from knowtree.cli import main
from knowtree.core.storage import KnowTreeStore, atomic_write_json

RSS = b'''<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><item><title>Context &amp; Memory</title><guid>paper-1</guid><link>https://example.org/1</link>
<description><![CDATA[<p>Useful &amp; clear<br>summary</p><script>bad()</script>]]></description>
<pubDate>Thu, 17 Dec 2026 11:55:00 +0000</pubDate><dc:creator>Alice</dc:creator><category>Memory</category></item>
<item><title>Second paper</title><link>https://example.org/2</link><content:encoded><![CDATA[<b>Content</b> only]]></content:encoded></item>
<item><title>Unsafe URL</title><link>javascript:alert(1)</link></item></channel></rss>'''
ATOM = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>atom-1</id><title>Atom paper</title>
<link rel="self" href="https://example.org/self"/><link rel="alternate" href="https://example.org/paper"/>
<content type="html">&lt;p&gt;Atom &amp;amp; clean&lt;/p&gt;</content><updated>2026-12-17T11:55:00Z</updated>
<author><name>Bob</name></author><category term="Agent"/></entry></feed>'''


@pytest.fixture(autouse=True)
def prevent_real_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("briefing tests must never access the network")
    monkeypatch.setattr(b, "urlopen", blocked)
    monkeypatch.setattr(b, "build_opener", blocked)


def assert_no_floats(value):
    assert not isinstance(value, float)
    if isinstance(value, dict):
        for item in value.values():
            assert_no_floats(item)
    elif isinstance(value, list):
        for item in value:
            assert_no_floats(item)


def test_fetch_briefings_applies_96h_floor_for_arxiv_only(tmp_path: Path) -> None:
    from datetime import timedelta, timezone
    from email.utils import format_datetime

    directory = tmp_path / "briefings"
    feeds = [
        b.FeedConfig("arxiv-1", "arXiv Test", "arxiv", "https://example.test/arxiv"),
        b.FeedConfig("github-1", "GitHub Test", "github", "https://example.test/github"),
    ]
    b.save_feeds_config(directory, feeds)
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    pub_50h = format_datetime(now - timedelta(hours=50))
    pub_120h = format_datetime(now - timedelta(hours=120))

    def fetch(url: str, *, timeout: int) -> bytes:
        tag = "arxiv" if "arxiv" in url else "github"
        return (
            f"<rss><channel>"
            f"<item><guid>{tag}-50</guid><title>{tag} 50h</title><pubDate>{pub_50h}</pubDate></item>"
            f"<item><guid>{tag}-120</guid><title>{tag} 120h</title><pubDate>{pub_120h}</pubDate></item>"
            f"</channel></rss>"
        ).encode()

    report_24h = b.fetch_briefings(directory, fetch_fn=fetch, since_hours=24, now=now)
    assert [item.title for item in report_24h.items] == ["arxiv 50h"]
    status_by_id = {s.feed_id: s for s in report_24h.sources_status}
    assert status_by_id["arxiv-1"].fetched_count == 1
    assert status_by_id["github-1"].fetched_count == 0

    report_all = b.fetch_briefings(directory, fetch_fn=fetch, since_hours=0, now=now)
    assert [item.title for item in report_all.items] == ["arxiv 50h", "arxiv 120h", "github 50h", "github 120h"]


def test_fetch_briefings_concurrent_per_channel_limit_order_and_progress_events(tmp_path: Path) -> None:
    directory = tmp_path / "briefings"
    feeds = [b.FeedConfig(f"g{i}", f"GitHub {i}", "github", f"https://example.test/g{i}")
             for i in range(4)]
    feeds.extend(b.FeedConfig(channel, f"{channel} feed", channel, f"https://example.test/{channel}")
                 for channel in ("arxiv", "x", "blog", "telegram"))
    b.save_feeds_config(directory, feeds)
    lock = threading.Lock()
    active_by_channel: dict[str, int] = {}
    max_by_channel: dict[str, int] = {}
    max_global = 0
    events: list[dict] = []
    completion_order: list[str] = []

    def fetch(url: str, *, timeout: int) -> bytes:
        nonlocal max_global
        feed_key = url.rsplit("/", 1)[-1]
        channel = "github" if feed_key.startswith("g") else feed_key
        with lock:
            active_by_channel[channel] = active_by_channel.get(channel, 0) + 1
            max_by_channel[channel] = max(max_by_channel.get(channel, 0), active_by_channel[channel])
            max_global = max(max_global, sum(active_by_channel.values()))
        time.sleep(0.08 if feed_key in {"g0", "g2"} else 0.01)
        body = f"<rss><channel><item><guid>{feed_key}</guid><title>{feed_key}</title></item></channel></rss>".encode()
        with lock:
            active_by_channel[channel] -= 1
            completion_order.append(feed_key)
        return body

    report = b.fetch_briefings(directory, fetch_fn=fetch, per_channel_concurrency=2,
                               progress_fn=events.append)
    assert max_by_channel["github"] <= 2
    assert max_global > 2
    assert completion_order.index("g1") < completion_order.index("g0")
    assert [status.feed_id for status in report.sources_status] == [feed.id for feed in feeds]
    expected_ids = [hashlib.sha256(value.encode()).hexdigest()[:16]
                    for value in ("g0", "g1", "g2", "g3", "arxiv", "x", "blog", "telegram")]
    assert [item.id for item in report.items] == expected_ids
    assert [event["event"] for event in events].count("fetch_start") == 1
    assert [event["event"] for event in events].count("feed_start") == len(feeds)
    done = [event for event in events if event["event"] == "feed_done"]
    assert sorted(event["completed"] for event in done) == list(range(1, len(feeds) + 1))
    assert events[-1]["event"] == "fetch_done" and events[-1]["ok_count"] == len(feeds)
    for event in events:
        assert_no_floats(event)


def report_payload(day="2026-12-17"):
    return {
        "date": day, "generated_at": day + " 20:00", "mode": "curated", "overview": "今日概览",
        "items": [{"id": "curated-id", "feed_id": "arxiv", "feed_name": "arXiv", "channel": "arxiv",
                   "title": "精炼内容", "url": "https://example.org/paper", "summary": "一句话摘要"}],
        "sources_status": [{"feed_id": "arxiv", "feed_name": "arXiv", "channel": "arxiv", "ok": True,
                            "fetched_count": 3, "new_count": 1}],
    }


def test_models_roundtrip_and_strict_types():
    for model in (b.DEFAULT_FEEDS[0], b.FeedFetchStatus("a", "A", "arxiv", True, 2, 1),
                  b.BriefingItem("id", "a", "A", "arxiv", "title"),
                  b.BriefingReport.from_dict(report_payload())):
        assert type(model).from_dict(model.to_dict()).to_dict() == model.to_dict()
        assert_no_floats(model.to_dict())
    for invalid in (True, 0, 1.5, "10"):
        with pytest.raises((TypeError, ValueError)):
            replace(b.DEFAULT_FEEDS[0], limit=invalid)
    for changes in ({"enabled": 1}, {"tags": [3]}, {"url": "file:///tmp/feed"}):
        with pytest.raises((ValueError, TypeError)):
            replace(b.DEFAULT_FEEDS[0], **changes)
    with pytest.raises(ValueError):
        b.BriefingReport.from_dict(dict(report_payload(), unknown=1.5))
    with pytest.raises(ValueError):
        b.FeedFetchStatus("a", "A", "x", True, fetched_count=True)


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,bad", "file:///tmp/a", "//example.org", "https:///nohost", ""])
def test_url_safety(url):
    assert b.sanitize_http_url(url) == ""


def test_parsers_rss_atom_html_dates_and_stable_ids():
    feed = replace(b.DEFAULT_FEEDS[0], limit=10)
    rss = b.parse_feed(RSS, feed)
    assert len(rss) == 3
    assert rss[0].id == hashlib.sha256(b"paper-1").hexdigest()[:16]
    assert rss[1].id == hashlib.sha256(b"https://example.org/2").hexdigest()[:16]
    assert rss[2].id == hashlib.sha256((feed.id + ":Unsafe URL").encode()).hexdigest()[:16]
    assert rss[0].summary == "Useful & clear summary"
    assert rss[1].summary == "Content only"
    assert rss[0].author == "Alice" and "Memory" in rss[0].tags
    assert rss[2].url == ""
    assert rss[0].published_at == datetime.fromisoformat("2026-12-17T11:55:00+00:00").astimezone().strftime("%Y-%m-%d %H:%M")
    atom = b.parse_feed(ATOM, feed)[0]
    assert atom.url == "https://example.org/paper"
    assert atom.author == "Bob" and atom.summary == "Atom & clean" and "Agent" in atom.tags
    assert b.parse_feed_time("invalid date") == "invalid date"
    assert b.parse_feed_time("") == ""
    long_rss = RSS.replace(b"Useful &amp; clear<br>summary", b"x" * 400)
    assert len(b.parse_feed(long_rss, feed)[0].summary) == 280
    assert b.parse_feed(long_rss, feed)[0].summary.endswith("...")
    assert len(b.parse_feed(RSS, replace(feed, limit=1))) == 1
    assert b.sanitize_http_url(" HTTPS://example.org/a ") == "https://example.org/a"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_loopback_bypasses_system_proxy(monkeypatch, host):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = RSS
    opener = MagicMock()
    opener.open.return_value = response
    build = MagicMock(return_value=opener)
    public = MagicMock(side_effect=AssertionError("loopback must bypass default proxy"))
    monkeypatch.setattr(b, "build_opener", build)
    monkeypatch.setattr(b, "urlopen", public)
    assert b.fetch_feed_bytes(f"http://{host}:1200/rss", timeout=9) == RSS
    assert build.call_args.args[0].proxies == {}
    request = opener.open.call_args.args[0]
    assert request.get_header("User-agent") == "KnowTree-Briefing/1.0"
    assert opener.open.call_args.kwargs["timeout"] == 9


def test_public_feed_uses_default_opener(monkeypatch):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = ATOM
    public = MagicMock(return_value=response)
    monkeypatch.setattr(b, "urlopen", public)
    monkeypatch.setattr(b, "build_opener", MagicMock(side_effect=AssertionError("no proxy override")))
    assert b.fetch_feed_bytes("https://example.org/rss") == ATOM
    assert public.call_args.kwargs["timeout"] == b.DEFAULT_FETCH_TIMEOUT


def test_fetch_source_isolation_dedup_append_and_seen(tmp_path):
    directory = tmp_path / "briefings"
    b.save_feeds_config(directory, b.DEFAULT_FEEDS[:2])
    def fetch(url, **kwargs):
        if "twitter" in url:
            raise HTTPError(url, 503, "Unavailable", {}, BytesIO(b"<html>Error Message: x.com shows logged-out visitors no posts</html>"))
        return RSS
    first = b.fetch_briefings(directory, fetch_fn=fetch, date="2026-12-17")
    assert len(first.items) == 3
    assert first.sources_status[0].ok and not first.sources_status[1].ok
    assert "TWITTER_AUTH_TOKEN" in first.sources_status[1].error
    assert not (directory / "seen.json").exists()
    saved = b.fetch_briefings(directory, fetch_fn=fetch, save=True, date="2026-12-17")
    assert len(b.load_seen(directory)["items"]) == 3
    again = b.fetch_briefings(directory, fetch_fn=fetch, save=True, date="2026-12-17")
    assert len(again.items) == 3 and again.sources_status[0].new_count == 0
    assert not b.fetch_briefings(directory, fetch_fn=fetch, date="2026-12-18").items
    assert len(b.fetch_briefings(directory, fetch_fn=fetch, include_seen=True, date="2026-12-18").items) == 3
    assert saved.to_dict()["mode"] == "raw"
    assert_no_floats(saved.to_dict())
    changed = RSS.replace(b"paper-1", b"paper-4")
    appended = b.fetch_briefings(directory, fetch_fn=lambda *a, **kw: changed, feed_id=b.DEFAULT_FEEDS[0].id,
                                  save=True, date="2026-12-17")
    assert len(appended.items) == 4


def test_same_day_single_feed_fetch_preserves_other_status_and_prepends_new_items(tmp_path):
    first = b.fetch_briefings(tmp_path, fetch_fn=lambda *a, **kw: RSS, save=True, date="2026-12-17")
    old_x = next(status.to_dict() for status in first.sources_status if status.channel == "x")
    updated = b.fetch_briefings(
        tmp_path, feed_id=b.DEFAULT_FEEDS[0].id, save=True, date="2026-12-17",
        fetch_fn=lambda *a, **kw: RSS.replace(b"paper-1", b"paper-new"),
    )
    assert next(status.to_dict() for status in updated.sources_status if status.channel == "x") == old_x
    assert next(status for status in updated.sources_status if status.channel == "arxiv").new_count == 1
    assert updated.items[0].id == hashlib.sha256(b"paper-new").hexdigest()[:16]
    assert [item.to_dict() for item in updated.items[1:]] == [item.to_dict() for item in first.items]
    assert b.load_recent_briefings(tmp_path)[0] == updated.to_dict()


def test_fetch_include_seen_preserves_curated_mode_overview_and_item_content(tmp_path):
    original = b.parse_feed(RSS, b.DEFAULT_FEEDS[0])[0]
    edited = replace(original, title="精炼标题", summary="人工精炼摘要", takeaway="重要看点")
    curated = b.save_curated_briefing(tmp_path, {
        "date": "2026-12-17", "generated_at": "2026-12-17 09:00", "overview": "已精炼总览",
        "items": [edited.to_dict()],
    })
    merged = b.fetch_briefings(tmp_path, feed_id=b.DEFAULT_FEEDS[0].id, save=True,
                               include_seen=True, date="2026-12-17", fetch_fn=lambda *a, **kw: RSS)
    assert merged.mode == "curated" and merged.overview == "已精炼总览"
    assert [item.id for item in merged.items] == [
        item.id for item in b.parse_feed(RSS, b.DEFAULT_FEEDS[0])[1:]
    ] + [edited.id]
    assert merged.items[-1].to_dict() == curated.items[0].to_dict()
    assert b.load_recent_briefings(tmp_path)[0] == merged.to_dict()


@pytest.mark.parametrize("http_error", [False, True])
def test_non_x_error_footer_does_not_trigger_x_auth_diagnosis(tmp_path, http_error):
    body = b'<html><body>Error Message: upstream unavailable<footer><a href="https://twitter.com/rsshub">Twitter</a></footer></body></html>'
    def fetch(url, **kwargs):
        if http_error:
            raise HTTPError(url, 503, "Unavailable", {}, BytesIO(body))
        return body
    report = b.fetch_briefings(tmp_path, feed_id=b.DEFAULT_FEEDS[0].id, fetch_fn=fetch)
    status = report.sources_status[0]
    assert status.ok is False
    assert "upstream unavailable" in status.error
    assert "TWITTER_AUTH_TOKEN" not in status.error
    assert "TWITTER_AUTH_TOKEN" in b._diagnose_error(body.decode(), b.DEFAULT_FEEDS[1])
    assert "TWITTER_AUTH_TOKEN" in b._diagnose_error("logged-out visitors no posts")


def test_cli_fetch_export_requires_save_before_fetching(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **kw: pytest.fail("must reject before fetching"))
    out, err = [], []
    code = main(["briefing", "fetch", "--data-dir", str(tmp_path / "data"),
                 "--export-viz", str(tmp_path / "dashboard.html"), "--json"],
                output_fn=out.append, error_fn=err.append)
    assert code == 1 and not out
    assert json.loads(err[0])["error"] == {
        "code": "ERR_INVALID_ARGUMENT", "message": "--export-viz requires --save when fetching", "details": {},
    }
    assert not (tmp_path / "data").exists()


def test_cli_fetch_text_omits_empty_overview_line_and_exports_requested_date(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **kw: RSS)
    out, err = [], []
    dashboard = tmp_path / "dashboard.html"
    code = main(["briefing", "fetch", "--data-dir", str(tmp_path / "data"), "--save",
                 "--date", "2026-12-12", "--export-viz", str(dashboard)],
                output_fn=out.append, error_fn=err.append)
    assert code == 0, err
    assert out[0].splitlines()[1].startswith("arXiv")
    assert "\n\n" not in out[0]
    assert '"as_of_date":"2026-12-12"' in dashboard.read_text(encoding="utf-8")


@pytest.mark.parametrize("failure", [URLError("Connection refused"), TimeoutError("timeout"),
                                      ValueError("bad xml")])
def test_feed_errors_are_independent(tmp_path, failure):
    def fail(*args, **kwargs):
        raise failure
    result = b.fetch_briefings(tmp_path, fetch_fn=fail)
    assert all(not status.ok for status in result.sources_status)
    assert all(status.error for status in result.sources_status)
    with pytest.raises(ValueError, match="unknown feed"):
        b.fetch_briefings(tmp_path, feed_id="missing", fetch_fn=fail)
    with pytest.raises(ValueError, match="无效 RSS/Atom"):
        b.parse_feed(b"<html><body>Error Message: broken feed</body></html>", b.DEFAULT_FEEDS[0])


def test_curated_overwrite_corrupt_snapshots_and_no_floats(tmp_path):
    directory = tmp_path / "briefings"
    report = b.save_curated_briefing(directory, report_payload())
    assert report.mode == "curated"
    assert b.load_seen(directory)["items"]["curated-id"]["first_seen_date"] == "2026-12-17"
    replacement = dict(report_payload(), overview="更新", items=[])
    assert not b.save_curated_briefing(directory, replacement).items
    b.save_curated_briefing(directory, report_payload("2026-12-16"))
    (directory / "2026-12-19.json").write_text("not json")
    (directory / "2026-12-18.json").write_text('{"date":"2026-12-18","generated_at":"bad"}')
    assert [report["date"] for report in b.load_recent_briefings(directory)] == ["2026-12-17", "2026-12-16"]
    assert len(b.load_recent_briefings(directory, limit=1)) == 1
    bad = report_payload()
    bad["items"][0]["score"] = 0.7
    with pytest.raises(ValueError):
        b.save_curated_briefing(directory, bad)
    assert b.load_recent_briefings(directory)[0]["overview"] == "更新"


def test_config_init_force_disabled_feeds_and_validation(tmp_path):
    feeds = b.init_feeds(tmp_path)
    assert len(feeds) == 10
    modified = replace(feeds[0], enabled=False)
    atomic_write_json(tmp_path / "feeds.json", {"schema_version": 1, "feeds": [modified.to_dict()]})
    assert b.init_feeds(tmp_path)[0].enabled is False
    report = b.fetch_briefings(tmp_path, fetch_fn=lambda *a, **k: pytest.fail("disabled feed was fetched"))
    assert not report.items and not report.sources_status
    assert len(b.init_feeds(tmp_path, force=True)) == 10
    with pytest.raises(ValueError):
        b.load_recent_briefings(tmp_path, limit=True)
    with pytest.raises(ValueError):
        b.save_curated_briefing(tmp_path, dict(report_payload(), date="../escape"))
    with pytest.raises(ValueError):
        b.save_curated_briefing(tmp_path, dict(report_payload(), generated_at="2026-12-17 1:2"))
    with pytest.raises((ValueError, TypeError)):
        b.save_curated_briefing(tmp_path, dict(report_payload(), items=[{"id": 1}]))
    assert not list(tmp_path.glob("????-??-??.json"))


def test_cli_briefings_never_mutate_learning_data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    store = KnowTreeStore(data)
    store.trees_dir.mkdir(parents=True)
    tree = store.trees_dir / "sentinel.json"
    tree.write_text('{"sentinel": true}')
    store.changelog_path.write_text("existing history\n")
    before = {p: p.read_bytes() for p in (tree, store.changelog_path)}
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **kw: RSS)
    def run(*args):
        out, err = [], []
        code = main(["briefing", *args, "--data-dir", str(data), "--json"], output_fn=out.append, error_fn=err.append)
        assert code == 0, err
        result = json.loads(out[0])
        assert result["ok"] is True
        assert_no_floats(result)
        return result
    run("init")
    run("fetch", "--save", "--date", "2026-12-17")
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(report_payload())))
    run("save", "--input", "-")
    assert run("list", "--limit", "1")["count"] == 1
    for path, content in before.items():
        assert path.read_bytes() == content
    assert sorted(p.name for p in data.iterdir()) == ["briefings", "changelog.jsonl", "trees"]
    empty = tmp_path / "uninitialized"
    assert main(["briefing", "init", "--data-dir", str(empty)], output_fn=lambda _: None) == 0
    assert [p.name for p in empty.iterdir()] == ["briefings"]


def test_cli_save_file_export_and_invalid_json_leave_tree_untouched(tmp_path, monkeypatch):
    data = tmp_path / "data"
    source = tmp_path / "curated.json"
    source.write_text(json.dumps(report_payload(), ensure_ascii=False), encoding="utf-8")
    out, err = [], []
    dashboard = tmp_path / "dashboard.html"
    code = main(["briefing", "save", "--input", str(source), "--data-dir", str(data),
                 "--date", "2026-12-18", "--export-viz", str(dashboard), "--json"],
                output_fn=out.append, error_fn=err.append)
    assert code == 0, err
    assert json.loads(out[0])["date"] == "2026-12-18"
    assert dashboard.is_file() and "精炼内容" in dashboard.read_text(encoding="utf-8")
    assert '"as_of_date":"2026-12-18"' in dashboard.read_text(encoding="utf-8")
    assert [p.name for p in data.iterdir()] == ["briefings"]
    source.write_text('{"overview": 0.1}', encoding="utf-8")
    assert main(["briefing", "save", "--input", str(source), "--data-dir", str(data), "--json"],
                output_fn=out.append, error_fn=err.append) == 1
    assert json.loads(err[-1])["error"]["code"] == "ERR_INVALID_ARGUMENT"
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **kw: ATOM)
    assert main(["briefing", "fetch", "--data-dir", str(data), "--save", "--export-viz", str(dashboard), "--json"],
                output_fn=out.append, error_fn=err.append) == 0
    assert_no_floats(json.loads(out[-1]))
    assert [p.name for p in data.iterdir()] == ["briefings"]


def test_openhands_defaults_and_feed_config_validation(tmp_path):
    feeds = b.init_feeds(tmp_path)
    by_id = {f.id: f for f in feeds}
    assert len(feeds) == 10
    assert by_id["github-openhands-sdk-releases"].url == "https://github.com/OpenHands/software-agent-sdk/releases.atom"
    assert by_id["github-openhands-sdk-pulls"].url.endswith("/github/pull/OpenHands/software-agent-sdk/closed")
    assert by_id["github-openhands-benchmarks-issues"].url.endswith("/github/issue/OpenHands/benchmarks/open")
    assert "recursive+self-improvement" in by_id["arxiv-rsi"].url
    assert "self-play+agent" in by_id["arxiv-rsi"].url
    assert {f.channel for f in feeds} == {"github", "arxiv", "x"}
    assert "focus_topics" not in json.loads((tmp_path / "feeds.json").read_text(encoding="utf-8"))
    b.save_feeds_config(tmp_path, feeds[:1])
    assert "focus_topics" not in json.loads((tmp_path / "feeds.json").read_text(encoding="utf-8"))
    assert len(b.init_feeds(tmp_path)) == 1  # Never overwrite an existing user's subscriptions.
    before = (tmp_path / "feeds.json").read_bytes()
    with pytest.raises(ValueError, match="duplicate"):
        b.save_feeds_config(tmp_path, [feeds[0], feeds[0]])
    assert (tmp_path / "feeds.json").read_bytes() == before


@pytest.mark.parametrize("limit", [1, 3, 280, 1600])
def test_parameterized_summary_length_and_fetch(tmp_path, limit):
    rss = RSS.replace(b"Useful &amp; clear<br>summary", b"a" * 2000)
    assert len(b.parse_feed(rss, b.DEFAULT_FEEDS[0], max_summary_chars=limit)[0].summary) == limit
    report = b.fetch_briefings(tmp_path, feed_id=b.DEFAULT_FEEDS[0].id, max_summary_chars=limit,
                               fetch_fn=lambda *a, **kw: rss)
    assert len(report.items[0].summary) == limit
    assert_no_floats(report.to_dict())


@pytest.mark.parametrize("limit", [True, 0, -1, 1.5, "280"])
def test_invalid_summary_lengths_rejected_before_network(tmp_path, limit):
    with pytest.raises(ValueError):
        b.parse_feed(RSS, b.DEFAULT_FEEDS[0], max_summary_chars=limit)
    with pytest.raises(ValueError):
        b.fetch_briefings(tmp_path, max_summary_chars=limit, fetch_fn=lambda *a, **k: pytest.fail("network"))
    assert not (tmp_path / "feeds.json").exists()


@pytest.mark.parametrize("code", [403, 429, 503, None])
def test_github_rate_limit_diagnosis_is_channel_specific(tmp_path, code):
    feed = next(f for f in b.DEFAULT_FEEDS if f.channel == "github")
    b.save_feeds_config(tmp_path, [feed])
    body = b"<html>Error Message: rate limit exceeded</html>"
    def fetch(url, **kwargs):
        if code is not None:
            raise HTTPError(url, code, "Unavailable", {}, BytesIO(body if code == 503 else b""))
        return body
    report = b.fetch_briefings(tmp_path, fetch_fn=fetch)
    assert not report.sources_status[0].ok
    assert "GITHUB_ACCESS_TOKEN" in report.sources_status[0].error
    assert "60 次/小时" in report.sources_status[0].error
    assert "GITHUB_ACCESS_TOKEN" not in b._diagnose_error(body.decode(), b.DEFAULT_FEEDS[0])


def test_curated_extra_candidates_mark_noise_seen_without_learning_writes(tmp_path):
    directory = tmp_path / "briefings"
    raw = b.parse_feed(RSS, b.DEFAULT_FEEDS[0])
    report = b.save_curated_briefing(directory, dict(report_payload(), items=[raw[0].to_dict()]),
                                    extra_seen_items=raw)
    assert len(report.items) == 1
    assert set(b.load_seen(directory)["items"]) == {item.id for item in raw}
    assert not b.fetch_briefings(directory, feed_id=b.DEFAULT_FEEDS[0].id,
                                 fetch_fn=lambda *a, **kw: RSS).items
    assert sorted(p.name for p in tmp_path.iterdir()) == ["briefings"]


def test_save_curated_merge_existing_preserves_and_merges_without_wiping(tmp_path):
    directory = tmp_path / "briefings"
    # 1. Seed a curated report with 1 item and 2 sources
    first = b.save_curated_briefing(directory, report_payload("2026-12-19"))
    assert first.mode == "curated" and len(first.items) == 1

    # 2. Empty rerun (0 new unread) with merge_existing=True preserves items/overview/generated_at and merges sources_status
    empty_rerun = {
        "date": "2026-12-19",
        "generated_at": "2026-12-19 18:00",
        "mode": "curated",
        "overview": "本期未抓取到新的未读前沿条目。",
        "sources_status": [
            {"feed_id": "arxiv", "feed_name": "arXiv", "channel": "arxiv", "ok": True, "fetched_count": 3, "new_count": 0},
            {"feed_id": "x-elonmusk", "feed_name": "X", "channel": "x", "ok": False, "error": "auth"},
        ],
        "items": [],
    }
    kept = b.save_curated_briefing(directory, empty_rerun, merge_existing=True)
    assert [i.id for i in kept.items] == ["curated-id"]
    assert kept.overview == first.overview and kept.generated_at == first.generated_at
    assert {s.feed_id: (s.ok, s.new_count) for s in kept.sources_status} == {"arxiv": (True, 0), "x-elonmusk": (False, 0)}

    # 3. Incremental all-noise batch keeps existing items while registering filtered noise in seen.json
    noise = b.BriefingItem("noise-1", "arxiv", "arXiv", "arxiv", "Noise")
    kept_after_noise = b.save_curated_briefing(
        directory, dict(empty_rerun, overview="增量全是噪音"),
        extra_seen_items=[noise], merge_existing=True,
    )
    assert [i.id for i in kept_after_noise.items] == ["curated-id"]
    assert "noise-1" in b.load_seen(directory)["items"]

    # 4. Incremental new curated item prepends and merges overview cleanly
    second_payload = {
        "date": "2026-12-19",
        "generated_at": "2026-12-19 19:00",
        "overview": "晚间新增一条",
        "sources_status": [{"feed_id": "arxiv", "feed_name": "arXiv", "channel": "arxiv", "ok": True, "fetched_count": 4, "new_count": 1}],
        "items": [{"id": "new-id", "feed_id": "arxiv", "feed_name": "arXiv", "channel": "arxiv", "title": "新条目", "summary": "摘要"}],
    }
    merged = b.save_curated_briefing(directory, second_payload, merge_existing=True)
    assert [i.id for i in merged.items] == ["new-id", "curated-id"]
    assert "晚间新增一条" in merged.overview and first.overview in merged.overview

    # 5. Default merge_existing=False still overwrites completely
    replaced = b.save_curated_briefing(directory, empty_rerun)
    assert replaced.items == [] and replaced.overview == "本期未抓取到新的未读前沿条目。"

    # 6. Preserves existing raw snapshot when merge_existing=True and rerun has 0 new items
    raw_dir = tmp_path / "raw_briefings"
    raw_item = b.BriefingItem("raw-1", "arxiv", "arXiv", "arxiv", "Raw Title")
    b.save_raw_briefing(raw_dir, b.BriefingReport("2026-12-19", "2026-12-19 10:00", items=[raw_item]))
    kept_raw = b.save_curated_briefing(raw_dir, empty_rerun, merge_existing=True)
    assert kept_raw.mode == "raw" and [i.id for i in kept_raw.items] == ["raw-1"]

    # 7. Stale status from a newly disabled feed is dropped on merge
    disabled_dir = tmp_path / "disabled_status"
    disabled_feed = replace(b.DEFAULT_FEEDS[1], enabled=False)
    b.save_feeds_config(disabled_dir, [b.DEFAULT_FEEDS[0], disabled_feed])
    b.save_curated_briefing(disabled_dir, {
        "date": "2026-12-19", "generated_at": "2026-12-19 10:00", "overview": "old",
        "sources_status": [
            {"feed_id": b.DEFAULT_FEEDS[0].id, "feed_name": "arXiv", "channel": "arxiv", "ok": True, "fetched_count": 1, "new_count": 1},
            {"feed_id": disabled_feed.id, "feed_name": "X", "channel": "x", "ok": False, "error": "auth"},
        ],
        "items": [{"id": "keep", "feed_id": b.DEFAULT_FEEDS[0].id, "feed_name": "arXiv", "channel": "arxiv", "title": "Keep"}],
    })
    updated = b.save_curated_briefing(disabled_dir, {
        "date": "2026-12-19", "generated_at": "2026-12-19 12:00", "overview": "本期未抓取到新的未读前沿条目。",
        "sources_status": [{"feed_id": b.DEFAULT_FEEDS[0].id, "feed_name": "arXiv", "channel": "arxiv", "ok": True, "fetched_count": 1, "new_count": 0}],
        "items": [],
    }, merge_existing=True)
    assert [s.feed_id for s in updated.sources_status] == [b.DEFAULT_FEEDS[0].id]


def test_fetch_briefings_since_hours_filters_old_items_and_keeps_undated(tmp_path):
    from datetime import timezone
    directory = tmp_path / "briefings"
    b.save_feeds_config(directory, b.DEFAULT_FEEDS[2:3])
    xml = (
        b'<rss version="2.0"><channel>'
        b'<item><guid>recent</guid><title>Recent</title><pubDate>Sat, 19 Dec 2026 04:00:00 +0000</pubDate></item>'
        b'<item><guid>old</guid><title>Old</title><pubDate>Thu, 17 Dec 2026 04:00:00 +0000</pubDate></item>'
        b'<item><guid>undated</guid><title>Undated</title></item>'
        b'</channel></rss>'
    )
    now = datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc)
    recent_only = b.fetch_briefings(directory, fetch_fn=lambda *a, **k: xml, since_hours=24, now=now)
    assert [item.title for item in recent_only.items] == ["Recent", "Undated"]
    assert recent_only.sources_status[0].fetched_count == 2
    assert recent_only.sources_status[0].new_count == 2
    unlimited = b.fetch_briefings(directory, fetch_fn=lambda *a, **k: xml, since_hours=0, now=now)
    assert len(unlimited.items) == 3
    for bad in (-1, True, 1.5):
        with pytest.raises(ValueError):
            b.fetch_briefings(directory, fetch_fn=lambda *a, **k: xml, since_hours=bad, now=now)


def test_ten_default_sources_ids_urls_tags_and_safe_roundtrip():
    expected = {
        "arxiv-agent-context-compression": (b.DEFAULT_FEEDS[0].url, ["Agent", "上下文压缩"]),
        "x-elonmusk": ("http://localhost:1200/twitter/user/elonmusk", ["X", "elonmusk"]),
        "github-openhands-sdk-releases": ("https://github.com/OpenHands/software-agent-sdk/releases.atom", ["Harness", "OpenHands"]),
        "github-openhands-sdk-pulls": ("http://localhost:1200/github/pull/OpenHands/software-agent-sdk/closed", ["Harness", "OpenHands"]),
        "github-openhands-benchmarks-issues": ("http://localhost:1200/github/issue/OpenHands/benchmarks/open", ["Harness", "评测"]),
        "arxiv-rsi": ('http://localhost:1200/arxiv/search_query=all:(%22recursive+self-improvement%22+OR+%22self-improving+agent%22+OR+%22self-evolving+agent%22+OR+%22self-play+agent%22)&sortBy=submittedDate&sortOrder=descending&max_results=10', ["RSI", "Agent"]),
        "github-openai-codex-releases": ("https://github.com/openai/codex/releases.atom", ["Harness", "Codex"]),
        "github-swe-bench-swe-bench-releases": ("https://github.com/SWE-bench/SWE-bench/releases.atom", ["Harness", "评测", "SWE-bench"]),
        "github-swe-bench-swe-bench-issues": ("http://localhost:1200/github/issue/SWE-bench/SWE-bench/open", ["Harness", "评测", "SWE-bench"]),
        "github-modelcontextprotocol-releases": ("https://github.com/modelcontextprotocol/modelcontextprotocol/releases.atom", ["Harness", "MCP", "协议"]),
    }
    assert len(b.DEFAULT_FEEDS) == len({f.id for f in b.DEFAULT_FEEDS}) == 10
    assert {feed.id for feed in b.DEFAULT_FEEDS} == set(expected)
    for feed in b.DEFAULT_FEEDS:
        assert (feed.url, feed.tags) == expected[feed.id]
        assert b.sanitize_http_url(feed.url) == feed.url
        assert b.FeedConfig.from_dict(feed.to_dict()).to_dict() == feed.to_dict()
        if feed.id.startswith("github-"):
            assert feed.channel == "github"
        assert_no_floats(feed.to_dict())
    assert not any("/github/pull/openai/codex" in f.url.lower() for f in b.DEFAULT_FEEDS)


def test_curation_prompt_is_topic_agnostic_and_read_only(tmp_path):
    from knowtree.briefing.curator import build_briefing_curation_prompt
    prompt = build_briefing_curation_prompt(
        b.BriefingReport("2026-12-19", "2026-12-19 10:00"), KnowTreeStore(tmp_path / "data"),
    )
    for text in ("不需要额外按兴趣主题筛选", "【设计取舍】", "【踩坑与边界】", "评测漏洞", "免责套话"):
        assert text in prompt
    for removed in ("OpenHands SDK 容器事件流/Condenser", "OpenAI Codex 本地沙箱/工具策略", "MCP 协议规范权衡",
                    "SWE-bench / OpenHands Benchmarks"):
        assert removed not in prompt
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("exc", [TimeoutError("timed out"), URLError(TimeoutError("timed out"))])
def test_fetch_timeout_reports_timeout_hint_instead_of_down_service(tmp_path, exc):
    assert b.DEFAULT_FETCH_TIMEOUT == 30
    feed = b.DEFAULT_FEEDS[0]
    b.save_feeds_config(tmp_path, [feed])

    def slow_fetch(url, **kwargs):
        assert kwargs["timeout"] == 30
        raise exc

    report = b.fetch_briefings(tmp_path, fetch_fn=slow_fetch)
    status = report.sources_status[0]
    assert not status.ok
    assert "请求超时（超过 30s）" in status.error
    assert "--timeout" in status.error
    assert "是否已启动" not in status.error


def test_fetch_briefings_limits_arxiv_concurrency_to_one(tmp_path: Path) -> None:
    directory = tmp_path / "briefings"
    feeds = [
        b.FeedConfig("arxiv-1", "arXiv 1", "arxiv", "https://example.test/arxiv/1"),
        b.FeedConfig("arxiv-2", "arXiv 2", "arxiv", "https://example.test/arxiv/2"),
        b.FeedConfig("github-1", "GH 1", "github", "https://example.test/github/1"),
        b.FeedConfig("github-2", "GH 2", "github", "https://example.test/github/2"),
    ]
    b.save_feeds_config(directory, feeds)
    lock = threading.Lock()
    active: dict[str, int] = {}
    max_active: dict[str, int] = {}

    def fetch(url: str, *, timeout: int) -> bytes:
        channel = "arxiv" if "/arxiv/" in url else "github"
        with lock:
            active[channel] = active.get(channel, 0) + 1
            max_active[channel] = max(max_active.get(channel, 0), active[channel])
        time.sleep(0.05)
        with lock:
            active[channel] -= 1
        key = url.rsplit("/", 1)[-1]
        return f"<rss><channel><item><guid>{channel}-{key}</guid><title>{channel}-{key}</title></item></channel></rss>".encode()

    report = b.fetch_briefings(directory, fetch_fn=fetch, per_channel_concurrency=2)
    assert max_active["arxiv"] == 1
    assert max_active["github"] == 2
    assert len(report.items) == 4


def test_save_curated_briefing_prefers_raw_title_in_seen(tmp_path: Path) -> None:
    raw_item = b.BriefingItem("item-1", "feed-1", "Feed 1", "x", "Original Raw Title", "https://x.com/a/1")
    curated_payload = {
        "date": "2026-12-26",
        "overview": "本轮入选一条真实内容。",
        "items": [{
            "id": "item-1", "feed_id": "feed-1", "feed_name": "Feed 1", "channel": "x",
            "title": "精炼后的中文标题", "url": "https://x.com/a/1",
            "takeaway": "【踩坑与边界】明确说明了失效条件与防护措施。",
        }],
        "sources_status": [],
    }
    b.save_curated_briefing(tmp_path, curated_payload, date="2026-12-26", extra_seen_items=[raw_item])
    seen = b.load_seen(tmp_path)
    assert seen["items"]["item-1"]["title"] == "Original Raw Title"


def test_seen_retention_prunes_only_parseable_old_dates_and_saves_automatically(tmp_path: Path) -> None:
    seen = {"schema_version": 1, "items": {
        "old": {"first_seen_date": "2026-09-26"},
        "edge": {"first_seen_date": "2026-09-27"},
        "bad": {"first_seen_date": "unknown"},
        "missing": {},
    }}
    assert b.prune_seen(seen, anchor_date="2026-12-26") == 1
    assert set(seen["items"]) == {"edge", "bad", "missing"}
    with pytest.raises(ValueError):
        b.prune_seen(seen, anchor_date="2026-12-26", retention_days=0)

    b.save_seen(tmp_path, {"schema_version": 1, "items": {
        "old": {"first_seen_date": "2026-09-26"},
        "bad": {"first_seen_date": "unknown"},
    }})
    b.save_curated_briefing(tmp_path, {"date":"2026-12-26", "overview":"本期无入选内容。", "items":[]},
                            date="2026-12-26")
    assert set(b.load_seen(tmp_path)["items"]) == {"bad"}
    raw_dir = tmp_path / "raw"
    b.save_seen(raw_dir, {"schema_version":1, "items":{"old":{"first_seen_date":"2026-09-26"}}})
    b.save_raw_briefing(raw_dir, b.BriefingReport("2026-12-26", "2026-12-26 10:00"))
    assert b.load_seen(raw_dir)["items"] == {}


def test_compute_feed_health_counts_newest_failure_streaks() -> None:
    reports = [
        {"date":"2026-12-26", "sources_status":[
            {"feed_id":"broken", "ok":False, "error":"latest"},
            {"feed_id":"healthy", "ok":True, "error":""},
        ]},
        {"date":"2026-12-25", "sources_status":[
            {"feed_id":"broken", "ok":False, "error":"prior"},
            {"feed_id":"healthy", "ok":False, "error":"recovered"},
        ]},
        {"date":"2026-12-24", "sources_status":[
            {"feed_id":"broken", "ok":False, "error":"old"},
        ]},
    ]
    health = b.compute_feed_health(reports)
    assert health["broken"] == {"consecutive_failures":3, "last_error":"latest",
                                 "last_error_date":"2026-12-26", "last_ok_date":""}
    assert health["healthy"]["consecutive_failures"] == 0
    assert health["healthy"]["last_ok_date"] == "2026-12-26"


def test_build_briefing_payload_and_cli_get_contract(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    briefings_dir = data_dir / "briefings"

    # Empty/missing directory returns found=False without creating folders.
    empty = b.build_briefing_payload(briefings_dir)
    assert empty == {
        "ok": True, "found": False, "requested_date": None,
        "available_dates": [], "count": 0, "total_items": 0, "reports": [],
        "markdown": "本地暂无前沿简报快照；可用日期：无",
    }
    assert not briefings_dir.exists()

    b.save_curated_briefing(briefings_dir, {
        "date": "2026-12-25",
        "overview": "昨日概况",
        "sources_status": [
            {"feed_id": "gh-1", "feed_name": "GH 1", "channel": "github", "ok": True, "fetched_count": 3, "new_count": 2},
        ],
        "items": [{
            "id": "i-25", "feed_id": "gh-1", "feed_name": "GH 1", "channel": "github",
            "title": "沙箱并发设计", "url": "https://github.com/org/repo/pull/1",
            "summary": "讨论 SandboxWarmPool 并发限制。", "takeaway": "【设计取舍】采用按池独立信号量避免互相饥饿。",
            "tags": ["Harness", "Sandbox"], "related_modules": ["CMU 11-768/运行时"],
        }],
    })
    b.save_curated_briefing(briefings_dir, {
        "date": "2026-12-26",
        "overview": "今日概况",
        "sources_status": [
            {"feed_id": "ax-1", "feed_name": "arXiv 1", "channel": "arxiv", "ok": True, "fetched_count": 5, "new_count": 4},
            {"feed_id": "manus", "feed_name": "Manus Blog", "channel": "blog", "ok": False, "error": "timed out"},
        ],
        "items": [
            {
                "id": "i-26-a", "feed_id": "ax-1", "feed_name": "arXiv 1", "channel": "arxiv",
                "title": "KV Cache 前缀失效分析", "url": "https://arxiv.org/abs/2612.0001",
                "author": "Alice Chen", "published_at": "2026-12-26 09:30",
                "summary": "分析了滑动窗口下的前缀缓存失效边界。", "takeaway": "【踩坑与边界】SWA 窗口淘汰快于全注意力导致复用率骤降。",
                "tags": ["KV", "Context"], "related_modules": ["CS336/推理"],
            },
            {
                "id": "i-26-b", "feed_id": "gh-2", "feed_name": "GH 2", "channel": "github",
                "title": "MCP 无状态握手", "url": "https://github.com/modelcontextprotocol/x/pull/2",
                "summary": "移除会话握手以简化多副本负载。", "takeaway": "【设计取舍】状态显式下放给业务层 Handle。",
                "tags": ["MCP"], "related_modules": [],
            },
        ],
    })

    # Defaults to latest 1 day and omits full sources_status unless requested.
    latest = b.build_briefing_payload(briefings_dir)
    assert_no_floats(latest)
    assert latest["found"] is True and latest["count"] == 1 and latest["total_items"] == 2
    assert latest["available_dates"] == ["2026-12-26", "2026-12-25"]
    rep = latest["reports"][0]
    assert rep["date"] == "2026-12-26" and "sources_status" not in rep
    assert rep["sources_summary"] == {
        "total": 2, "ok": 1, "failed": 1, "fetched_total": 5, "new_total": 4,
        "failed_feeds": [{"feed_id": "manus", "feed_name": "Manus Blog", "channel": "blog", "error": "timed out"}],
    }
    md = latest["markdown"]
    for snippet in (
        "## 前沿简报 · 2026-12-26（精选 · 2/2 条）",
        "**生成时间**：",
        "**信源状态**：1/2 正常（新增 4 / 抓取 5） · 1 路异常：Manus Blog（timed out）",
        "> **本期总览**：今日概况",
        "### 1. KV Cache 前缀失效分析",
        "- **来源**：arXiv 1（`arxiv`）｜**作者**：Alice Chen｜**时间**：2026-12-26 09:30｜[原文链接](https://arxiv.org/abs/2612.0001)",
        "- **内容摘要**：分析了滑动窗口下的前缀缓存失效边界。",
        "- **踩坑与边界**：SWA 窗口淘汰快于全注意力导致复用率骤降。",
        "- **标签**：`KV` · `Context`",
        "- **关联模块**：`CS336/推理`",
        "### 2. MCP 无状态握手",
        "- **内容摘要**：移除会话握手以简化多副本负载。",
        "- **设计取舍**：状态显式下放给业务层 Handle。",
    ):
        assert snippet in md, f"Missing snippet in markdown: {snippet}"
    assert (
        md.index("分析了滑动窗口下的前缀缓存失效边界。")
        < md.index("- **踩坑与边界**：")
        < md.index("- **来源**：arXiv 1")
        < md.index("- **标签**：`KV`")
        < md.index("- **关联模块**：`CS336/推理`")
    )
    second_block = md.split("### 2. MCP 无状态握手", 1)[1]
    assert (
        second_block.index("- **内容摘要**：")
        < second_block.index("- **设计取舍**：")
        < second_block.index("- **来源**：GH 2")
        < second_block.index("- **标签**：`MCP`")
    )
    assert "核心洞察" not in md
    assert "### 信源抓取明细" not in md

    # Exact date, missing date, multi-day window, and filters.
    exact = b.build_briefing_payload(briefings_dir, date="2026-12-25", include_sources_status=True)
    assert exact["found"] is True and exact["reports"][0]["sources_status"][0]["feed_id"] == "gh-1"
    assert "### 信源抓取明细" in exact["markdown"]
    assert "- [OK] GH 1：新增 2 / 抓取 3" in exact["markdown"]
    missing = b.build_briefing_payload(briefings_dir, date="2026-12-20")
    assert missing["found"] is False and missing["requested_date"] == "2026-12-20"
    assert missing["available_dates"] == ["2026-12-26", "2026-12-25"]
    assert "未找到 2026-12-20" in missing["markdown"] and "2026-12-26" in missing["markdown"]
    filtered = b.build_briefing_payload(
        briefings_dir, days=2, channel="arxiv", perspective="boundary", keyword="swa",
    )
    assert filtered["count"] == 2 and filtered["total_items"] == 1
    assert [it["id"] for it in filtered["reports"][0]["items"]] == ["i-26-a"]
    assert filtered["reports"][1]["items"] == []
    assert "\n\n---\n\n" in filtered["markdown"]
    assert "（当前筛选条件下暂无条目）" in filtered["markdown"]

    # Invalid arguments rejected.
    for kwargs in (
        {"date": "2026-12-26", "days": 2},
        {"days": 0},
        {"days": 15},
        {"date": "../feeds"},
        {"channel": "discord"},
        {"perspective": "opinion"},
        {"keyword": 123},
        {"include_sources_status": "yes"},
    ):
        with pytest.raises((ValueError, TypeError)):
            b.build_briefing_payload(briefings_dir, **kwargs)

    # CLI `briefing get` JSON & text modes share the single renderer.
    out: list[str] = []
    assert main(["briefing", "get", "--data-dir", str(data_dir), "--date", "2026-12-26", "--json"],
                output_fn=out.append, error_fn=lambda _: None) == 0
    json_payload = json.loads(out[-1])
    assert json_payload["reports"][0]["date"] == "2026-12-26"
    assert main(["briefing", "get", "--data-dir", str(data_dir), "--date", "2026-12-26"],
                output_fn=out.append, error_fn=lambda _: None) == 0
    assert out[-1] == json_payload["markdown"]
    assert main(["briefing", "get", "--data-dir", str(data_dir), "--days", "2", "--channel", "github",
                 "--perspective", "design", "--include-sources-status"],
                output_fn=out.append, error_fn=lambda _: None) == 0
    text = out[-1]
    assert "## 前沿简报 · 2026-12-26（精选 · 1/2 条）" in text
    assert "\n\n---\n\n" in text
    assert "MCP 无状态握手" in text and "[异常] Manus Blog：timed out" in text
    assert main(["briefing", "get", "--data-dir", str(data_dir), "--date", "2026-12-20"],
                output_fn=out.append, error_fn=lambda _: None) == 0
    assert "未找到 2026-12-20" in out[-1] and "2026-12-26" in out[-1]
