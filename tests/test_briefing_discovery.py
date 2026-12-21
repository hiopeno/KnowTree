from __future__ import annotations

import json
from pathlib import Path
import socket

from knowtree.briefing.feeds import load_feeds
from knowtree import agent_runner as agent
from knowtree.briefing.discovery import (
    DISCOVERY_PROTOCOL_VERSION, build_discovery_prompt, discover_briefing_feeds,
)
from knowtree.briefing.sources import build_feed_from_spec

RSS = b'<rss><channel><item><title>Real result</title><link>https://public.example/item</link></item></channel></rss>'

def resolver(*args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def test_prompt_contains_existing_real_namespaces_and_does_not_create_feeds(tmp_path: Path):
    briefing = tmp_path / "briefings"
    rsshub = tmp_path / "RSSHub"
    (rsshub / "lib" / "routes" / "github").mkdir(parents=True)
    prompt = build_discovery_prompt("MCP tools", ["github", "blog"], briefing, rsshub_dir=rsshub)
    assert "MCP tools" in prompt and "github, blog" in prompt
    assert '"available": ["github"]' in prompt
    assert '"total_count": 1' in prompt
    assert "联网搜索" in prompt and "避免重复" in prompt
    assert not (briefing / "feeds.json").exists()


def test_discovery_constructs_deduplicates_probes_and_never_persists(tmp_path: Path):
    directory = tmp_path / "briefings"
    calls = []
    progress = []
    payload = {"summary":"两条候选", "candidates":[
        {"channel":"blog", "name":"Example feed", "reason":"长期技术博客", "limit":5,
         "tags":["Harness"], "spec":{"url_or_route":"https://public.example/feed.xml"}},
        {"channel":"blog", "name":"Example archive", "reason":"同域归档 feed", "limit":5,
         "tags":["Harness"], "spec":{"url_or_route":"https://public.example/archive.xml"}},
        {"channel":"blog", "name":"duplicate", "reason":"重复候选", "spec":{"url_or_route":"https://public.example/feed.xml"}},
        {"channel":"bogus", "spec":{}, "reason":"bad"},
        {"channel":"blog", "spec":{"url_or_route":"http://127.0.0.1/admin"}, "reason":"unsafe"},
    ]}
    def runner(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return 0, json.dumps(payload), ""
    def fetch(url, *, timeout): return RSS
    result = discover_briefing_feeds("Harness", ["blog"], directory, data_dir=tmp_path / "data",
        runner_fn=runner, fetch_fn=fetch, resolver_fn=resolver, max_workers=2, progress_fn=progress.append)
    assert calls[0][1]["backend"] == "codex" and calls[0][1]["enable_search"] is True
    assert calls[0][1]["model"] == agent.DEFAULT_CODEX_MODEL
    assert progress == ["正在并发实测 2 路候选源连通性…"]
    assert result["protocol_version"] == DISCOVERY_PROTOCOL_VERSION
    assert len(result["candidates"]) == 2
    assert len({candidate["feed"]["id"] for candidate in result["candidates"]}) == 2
    by_url = {candidate["feed"]["url"]: candidate["probe"] for candidate in result["candidates"]}
    assert set(by_url) == {"https://public.example/feed.xml", "https://public.example/archive.xml"}
    assert all(probe["ok"] and probe["sample_titles"] == ["Real result"] for probe in by_url.values())
    assert not (directory / "feeds.json").exists()


def test_discovery_marks_existing_subscription_and_skips_invalid_specs(tmp_path: Path):
    directory = tmp_path / "briefings"
    feed = build_feed_from_spec("blog", {"url_or_route":"https://public.example/feed.xml"})
    from knowtree.briefing.feeds import save_feeds_config
    save_feeds_config(directory, [feed])
    def runner(prompt, **kwargs):
        return 0, json.dumps({"summary":"ok", "candidates":[
            {"channel":"blog", "name":"Existing", "reason":"same", "spec":{"url_or_route":feed.url}},
            {"channel":"blog", "spec":{"url_or_route":"file:///etc/passwd"}},
        ]}), ""
    result = discover_briefing_feeds("blog", ["blog"], directory, data_dir=tmp_path / "data",
                                     runner_fn=runner, fetch_fn=lambda url, timeout: b"<rss><channel/></rss>",
                                     resolver_fn=resolver)
    assert result["candidates"][0]["already_subscribed"] is True
    assert "1 个无效" in result["summary"]
    assert len(load_feeds(directory)) == 1


def test_discovery_retries_runner_failures_and_keeps_prompt_namespaces_bounded(tmp_path: Path):
    briefing = tmp_path / "briefings"
    routes = tmp_path / "RSSHub" / "lib" / "routes"
    for index in range(250):
        (routes / f"route_{index:03d}").mkdir(parents=True)
    prompt = build_discovery_prompt("route_249", ["blog"], briefing, rsshub_dir=tmp_path / "RSSHub")
    start = prompt.index('本机 RSSHub 一级命名空间')
    end = prompt.index('如无真实存在', start)
    import re
    names = re.findall(r'"route_\d{3}"', prompt[start:end])
    assert len(names) <= 80 and '"total_count": 250' in prompt and '"related_total": 1' in prompt
    attempts = []
    def runner(prompt, **kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise OSError("temporary runner failure")
        return 0, json.dumps({"summary":"ok", "candidates":[]}), ""
    result = discover_briefing_feeds("topic", ["blog"], briefing, data_dir=tmp_path / "data", runner_fn=runner)
    assert result["ok"] and len(attempts) == 2
    assert all(item["model"] == agent.DEFAULT_CODEX_MODEL for item in attempts)
