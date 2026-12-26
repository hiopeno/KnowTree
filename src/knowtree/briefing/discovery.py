"""Codex-assisted feed discovery with deterministic construction and concurrent probes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
from typing import Any, Callable, Sequence

from knowtree import DEFAULT_RSSHUB_DIR, agent_runner as agent
from knowtree.briefing.sources import (
    DEFAULT_RSSHUB_URL, SUPPORTED_CHANNELS, build_feed_from_spec, list_rsshub_namespaces, probe_feed,
)
from knowtree.briefing.feeds import FeedConfig, load_feeds

DISCOVERY_PROTOCOL_VERSION = 1


def build_discovery_prompt(query: str, channels: Sequence[str], briefings_dir: Path, *,
                           rsshub_dir: Path = DEFAULT_RSSHUB_DIR,
                           rsshub_base_url: str = DEFAULT_RSSHUB_URL) -> str:
    if not query.strip():
        raise ValueError("发现主题不能为空")
    if not channels or any(channel not in SUPPORTED_CHANNELS for channel in channels):
        raise ValueError("channels 必须为支持的五类信源的非空子集")
    existing = load_feeds(briefings_dir) if (Path(briefings_dir) / "feeds.json").is_file() else []
    namespaces = list_rsshub_namespaces(rsshub_dir)
    related_all = [name for name in namespaces if any(word in name.lower() for word in query.lower().split())]
    common_names = {"github", "arxiv", "twitter", "telegram", "reddit", "youtube", "hackernews",
                    "medium", "substack", "discord", "tiktok", "mastodon", "rss"}
    related = related_all[:40]
    available_capacity = max(0, 80 - len(related))
    selected = list(dict.fromkeys(
        [name for name in namespaces if name.lower() in common_names and name not in related]
        + [name for name in namespaces if name not in related and name.lower() not in common_names]
    ))[:available_capacity]
    return "\n".join([
        "使用联网搜索发现高质量、可验证的简报订阅源。不得访问或修改用户文件，只输出一个 JSON 对象。",
        "Protocol version: " + str(DISCOVERY_PROTOCOL_VERSION),
        "主题：" + query,
        "允许类别：" + ", ".join(channels),
        "已有订阅（避免重复）：" + json.dumps([{"channel": f.channel, "id": f.id, "name": f.name, "url": f.url} for f in existing], ensure_ascii=False),
        "本机 RSSHub 一级命名空间（只能使用存在项构造本地路由；related 为匹配项，available 为常用子集/截断预览）：" +
        json.dumps({"related": related, "related_total": len(related_all), "available": selected,
                    "total_count": len(namespaces), "truncated": len(namespaces) > len(selected)}, ensure_ascii=False),
        "如无真实存在的 RSSHub 路由，优先联网核实 HTTPS 原生 RSS/Atom。arXiv 中文需求要翻成精准英文布尔检索式。",
        "各渠道建议 1~3 个，最多 12 个；reason 中文一句。spec 必须符合所选类别的确定性构造字段。",
        'JSON schema: {"summary":"简要说明","candidates":[{"channel":"blog","name":"显示名","reason":"推荐原因","limit":10,"tags":["Harness"],"spec":{"url_or_route":"https://example.org/feed.xml"}}]}',
    ])


def validate_discovery_payload(payload: dict[str, Any], *, channels: Sequence[str]) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        raise TypeError("发现结果必须为 JSON 对象")
    summary = payload.get("summary", "")
    candidates = payload.get("candidates")
    if not isinstance(summary, str) or not isinstance(candidates, list):
        raise ValueError("发现结果需包含 summary 字符串与 candidates 数组")
    return summary, [entry for entry in candidates[:12]
                     if isinstance(entry, dict) and entry.get("channel") in channels
                     and isinstance(entry.get("spec"), dict)]


def discover_briefing_feeds(query: str, channels: Sequence[str], briefings_dir: Path, *,
                            data_dir: Path, rsshub_dir: Path = DEFAULT_RSSHUB_DIR,
                            rsshub_base_url: str = DEFAULT_RSSHUB_URL,
                            model: str | None = None, reasoning_effort: str = "medium",
                            agent_timeout: str = "3m", max_workers: int = 6,
                            runner_fn: Callable[..., tuple[int, str, str]] | None = None,
                            fetch_fn: Callable[..., Any] | None = None,
                            progress_fn: Callable[[str], None] | None = None,
                            ensure_rsshub_fn: Callable[..., Any] | None = None,
                            resolver_fn: Callable[..., Any] | None = None) -> dict[str, Any]:
    if not query.strip():
        raise ValueError("发现主题不能为空")
    channels = list(dict.fromkeys(channels))
    if not channels or any(ch not in SUPPORTED_CHANNELS for ch in channels):
        raise ValueError("channels 必须为支持的五类信源的非空子集")
    if type(max_workers) is not int or max_workers < 1:
        raise ValueError("max_workers 必须是正整数")
    prompt = build_discovery_prompt(query, channels, briefings_dir, rsshub_dir=rsshub_dir,
                                    rsshub_base_url=rsshub_base_url)
    run = runner_fn or agent.run_agent_prompt
    error = ""
    parsed: dict[str, Any] | None = None
    for attempt in range(2):
        try:
            rc, stdout, stderr = run(prompt if not attempt else prompt + "\n修正上次错误：" + error,
                                     model=model or os.environ.get(agent.ENV_KNOWTREE_MODEL, "").strip() or agent.DEFAULT_CODEX_MODEL,
                                     data_dir=data_dir, backend="codex", reasoning_effort=reasoning_effort,
                                     enable_search=True, print_timeout=agent_timeout,
                                     isolate_cwd=True,
                                     task_name="订阅源发现", heartbeat_label="Codex 正在联网检索候选源…",
                                     output_fn=progress_fn or (lambda _line: None))
            if rc:
                raise ValueError(stderr or f"Codex 退出码 {rc}")
            parsed = agent.extract_json_object_from_text(stdout, required_key="candidates")
            if parsed is None:
                raise ValueError("Codex 未返回 candidates JSON")
            break
        except (ValueError, TypeError, KeyError, OSError, TimeoutError) as exc:
            error = str(exc)
    if parsed is None:
        raise ValueError("联网发现失败：" + error)
    summary, proposed = validate_discovery_payload(parsed, channels=channels)
    current = load_feeds(briefings_dir) if (Path(briefings_dir) / "feeds.json").exists() else []
    existing_urls = {_normalize_url(feed.url) for feed in current}
    built: list[tuple[FeedConfig, str, bool]] = []
    invalid_count = 0
    seen_urls: set[str] = set()
    used_ids = {feed.id for feed in current}
    for entry in proposed:
        try:
            feed = build_feed_from_spec(entry["channel"], {**entry["spec"], "name": entry.get("name", ""),
                                          "limit": entry.get("limit", 10), "tags": entry.get("tags", [])},
                                        rsshub_base_url=rsshub_base_url,
                                        existing_ids=used_ids)
            used_ids.add(feed.id)
            key = _normalize_url(feed.url)
            if key in seen_urls:
                continue
            seen_urls.add(key)
            built.append((feed, str(entry.get("reason", "")), key in existing_urls))
        except (ValueError, TypeError, KeyError):
            invalid_count += 1
    if any(feed.url.startswith(rsshub_base_url) for feed, _, _ in built) and ensure_rsshub_fn:
        ensure_rsshub_fn(rsshub_dir)
    def inspect(feed: FeedConfig):
        kwargs: dict[str, Any] = {"rsshub_base_url": rsshub_base_url, "fetch_fn": fetch_fn, "rsshub_dir": rsshub_dir}
        if resolver_fn is not None:
            kwargs["resolver_fn"] = resolver_fn
        return probe_feed(feed, **kwargs)
    if progress_fn is not None:
        progress_fn(f"正在并发实测 {len(built)} 路候选源连通性…")
    probes: dict[int, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(inspect, feed): index for index, (feed, _, _) in enumerate(built)}
        for future in as_completed(futures):
            index = futures[future]
            try:
                probes[index] = future.result()
            except Exception as exc:
                probes[index] = {"ok": False, "resolved_url": "", "item_count": 0,
                                 "sample_titles": [], "latest_published_at": "", "error": str(exc), "needs_token": ""}
    candidates = []
    for index, (feed, reason, subscribed) in enumerate(built):
        probe = probes[index]
        if probe.get("resolved_url"):
            feed = FeedConfig(feed.id, feed.name, feed.channel, probe["resolved_url"],
                              feed.enabled, feed.limit, feed.tags)
        candidates.append({"feed": feed.to_dict(), "reason": reason,
                           "already_subscribed": subscribed, "probe": probe})
    return {"ok": True, "protocol_version": DISCOVERY_PROTOCOL_VERSION, "query": query,
            "summary": summary + (f"（跳过 {invalid_count} 个无效候选）" if invalid_count else ""),
            "candidates": candidates}


def _normalize_url(url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query, ""))
