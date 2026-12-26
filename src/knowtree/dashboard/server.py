"""Loopback-only dashboard service and authenticated asynchronous briefing APIs."""
from __future__ import annotations

from collections import OrderedDict
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from knowtree import DEFAULT_RSSHUB_DIR
from knowtree.briefing.curator import run_briefing_pipeline
from knowtree.briefing.discovery import discover_briefing_feeds
from knowtree.briefing.rsshub import (
    ensure_rsshub_running, get_rsshub_status, stop_rsshub,
)
from knowtree.briefing.sources import (
    DEFAULT_RSSHUB_URL, SUPPORTED_CHANNELS, build_feed_from_spec, has_github_access_token,
    has_twitter_auth_token, probe_feed, validate_probe_url,
)
from knowtree.briefing.feeds import (
    compute_feed_health, init_feeds, load_feeds, load_recent_briefings, save_feeds_config,
)
from knowtree.core.storage import KnowTreeStore, atomic_write_json, resolve_data_dir
from knowtree.core.utils import make_unique_id
from knowtree.dashboard.render import (
    build_dashboard_data, open_url_in_browser, render_dashboard_html,
)

MAX_BODY_BYTES = 256 * 1024
DEFAULT_PORT = 8765


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def _make_log_fn(output_fn: Callable[[str], None] | None) -> Callable[[str], None]:
    if output_fn is None:
        return lambda _message: None
    lock = threading.Lock()

    def log(message: str) -> None:
        stamped = f"[{time.strftime('%H:%M:%S')}] {message}"
        with lock:
            if output_fn is print:
                print(stamped, flush=True)
            else:
                output_fn(stamped)

    return log


def _contains_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_contains_float(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_float(v) for v in value)
    return False


class JobManager:
    def __init__(self, *, max_jobs: int = 20,
                 thread_factory: Callable[..., threading.Thread] = threading.Thread,
                 log_fn: Callable[[str], None] | None = None) -> None:
        self.max_jobs = max_jobs
        self._thread_factory = thread_factory
        self._log_fn = log_fn or (lambda _message: None)
        self._lock = threading.RLock()
        self._jobs: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def create(self, kind: str, worker: Callable[[Callable[[str], None]], Any]) -> str:
        if kind not in {"discover", "refresh"}:
            raise ValueError("unsupported job kind")
        with self._lock:
            if kind == "refresh" and any(job["kind"] == kind and job["status"] == "running" for job in self._jobs.values()):
                raise RuntimeError("refresh already running")
            job_id = secrets.token_urlsafe(12)
            job = {"id": job_id, "kind": kind, "status": "running", "progress": "任务已排队",
                   "result": None, "error": "", "meta": None}
            self._jobs[job_id] = job
            while len(self._jobs) > self.max_jobs:
                self._jobs.popitem(last=False)
        self._log_fn(f"[{kind}] 任务已启动")

        def run() -> None:
            try:
                def progress(text: str, *, meta: dict[str, Any] | None = None,
                             silent: bool = False) -> None:
                    changes: dict[str, Any] = {"progress": text}
                    if meta is not None:
                        changes["meta"] = meta
                    self.update(job_id, silent=silent, **changes)
                progress.log = lambda message: self.log(job_id, message)  # type: ignore[attr-defined]
                result = worker(progress)
                self.update(job_id, status="succeeded", progress="已完成", result=result)
                self._log_fn(f"[{kind}] 任务完成")
            except Exception as exc:
                self.update(job_id, status="failed", progress="执行失败", error=str(exc))
                self.log(job_id, f"任务失败：{exc}")
        thread = self._thread_factory(target=run, daemon=True, name=f"knowtree-{kind}-{job_id}")
        thread.start()
        return job_id

    def log(self, job_id: str, message: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            kind = job["kind"] if job else "job"
        if job is not None:
            self._log_fn(f"[{kind}] {message}")

    def update(self, job_id: str, *, silent: bool = False, **changes: Any) -> None:
        progress_log: str | None = None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                prev_progress = job.get("progress")
                job.update(changes)
                new_progress = changes.get("progress")
                if (not silent and isinstance(new_progress, str)
                        and new_progress.strip()
                        and new_progress != prev_progress
                        and changes.get("status") not in {"succeeded", "failed"}):
                    progress_log = f"[{job['kind']}] {new_progress}"
        if progress_log is not None:
            self._log_fn(progress_log)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None


class DashboardService:
    def __init__(self, data_dir: Path | str, *, port: int = DEFAULT_PORT,
                 date_override: str | None = None, rsshub_dir: Path | None = None,
                 rsshub_base_url: str = DEFAULT_RSSHUB_URL,
                 session_token: str | None = None,
                 probe_fn: Callable[..., dict[str, Any]] = probe_feed,
                 discovery_fn: Callable[..., dict[str, Any]] = discover_briefing_feeds,
                 refresh_fn: Callable[..., Any] | None = None,
                 ensure_rsshub_fn: Callable[..., Any] | None = None,
                 job_manager: JobManager | None = None,
                 log_fn: Callable[[str], None] | None = None) -> None:
        self.store = KnowTreeStore(data_dir)
        self.data_dir = self.store.data_dir
        self.port = port
        self.date_override = date_override
        self.rsshub_dir = rsshub_dir or DEFAULT_RSSHUB_DIR
        self.rsshub_base_url = rsshub_base_url
        self.session_token = session_token or secrets.token_urlsafe(32)
        self.probe_fn = probe_fn
        self.discovery_fn = discovery_fn
        self.refresh_fn = refresh_fn
        self.ensure_rsshub_fn = ensure_rsshub_fn
        self.log_fn = log_fn or (lambda _message: None)
        self.jobs = job_manager or JobManager(log_fn=self.log_fn)
        self.feeds_lock = threading.RLock()

    @property
    def state_path(self) -> Path:
        return self.data_dir / ".dashboard_server.json"

    def write_state(self) -> None:
        atomic_write_json(self.state_path, {"pid": os.getpid(), "port": self.port,
                                            "data_dir": str(self.data_dir.resolve()),
                                            "rsshub_dir": str(self.rsshub_dir.resolve())})

    def feeds_payload(self) -> dict[str, Any]:
        with self.feeds_lock:
            feeds = init_feeds(self.store.briefings_dir)
            return {"ok": True, "feeds": [feed.to_dict() for feed in feeds],
                    "rsshub_base_url": self.rsshub_base_url,
                    "health": compute_feed_health(load_recent_briefings(self.store.briefings_dir, limit=14)),
                    "tokens": {"has_github_token": has_github_access_token(self.rsshub_dir),
                               "has_twitter_token": has_twitter_auth_token(self.rsshub_dir)}}

    def preview(self, body: dict[str, Any]) -> dict[str, Any]:
        existing = load_feeds(self.store.briefings_dir) if (self.store.briefings_dir / "feeds.json").exists() else []
        if isinstance(body.get("feed_id"), str):
            feed = next((item for item in existing if item.id == body["feed_id"]), None)
            if feed is None:
                raise KeyError("feed not found")
        else:
            channel = body.get("channel")
            spec = body.get("spec", {key: value for key, value in body.items() if key != "channel"})
            if channel not in SUPPORTED_CHANNELS:
                raise ValueError("unsupported channel")
            feed = build_feed_from_spec(channel, spec, rsshub_base_url=self.rsshub_base_url,
                                        existing_ids=[item.id for item in existing])
        validate_probe_url(feed.url, rsshub_base_url=self.rsshub_base_url)
        result = self.probe_fn(feed, rsshub_base_url=self.rsshub_base_url, rsshub_dir=self.rsshub_dir)
        if result.get("resolved_url"):
            from knowtree.briefing.feeds import FeedConfig
            feed = FeedConfig(feed.id, feed.name, feed.channel, result["resolved_url"], feed.enabled, feed.limit, feed.tags)
        with self.feeds_lock:
            existing = load_feeds(self.store.briefings_dir) if (self.store.briefings_dir / "feeds.json").exists() else []
        return {"ok": True, "feed": feed.to_dict(),
                "already_subscribed": any(f.url == feed.url for f in existing), "probe": result}

    def add_feeds(self, body: dict[str, Any]) -> dict[str, Any]:
        incoming = body.get("feeds")
        if not isinstance(incoming, list) or not incoming:
            raise ValueError("feeds must be a nonempty array")
        with self.feeds_lock:
            feeds = init_feeds(self.store.briefings_dir)
            known = {feed.url for feed in feeds}
            known_ids = {feed.id for feed in feeds}
            added, skipped = [], []
            for raw in incoming:
                from knowtree.briefing.feeds import FeedConfig
                feed = FeedConfig.from_dict(raw)
                validate_probe_url(feed.url, rsshub_base_url=self.rsshub_base_url)
                if feed.url in known:
                    skipped.append(feed.id)
                    continue
                if feed.id in known_ids:
                    feed = FeedConfig.from_dict({**feed.to_dict(),
                        "id": make_unique_id(feed.id, known_ids)})
                feeds.append(feed)
                known.add(feed.url)
                known_ids.add(feed.id)
                added.append(feed.id)
            if added:
                save_feeds_config(self.store.briefings_dir, feeds)
        return {"ok": True, "added": added, "skipped": skipped}

    def patch_feed(self, feed_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"enabled", "name", "limit", "tags"}
        if set(body) - allowed:
            raise ValueError("PATCH only accepts enabled/name/limit/tags")
        with self.feeds_lock:
            feeds = init_feeds(self.store.briefings_dir)
            for index, feed in enumerate(feeds):
                if feed.id == feed_id:
                    updated = feed.to_dict()
                    updated.update(body)
                    from knowtree.briefing.feeds import FeedConfig
                    feeds[index] = FeedConfig.from_dict(updated)
                    save_feeds_config(self.store.briefings_dir, feeds)
                    return {"ok": True, "feed": feeds[index].to_dict()}
        return None

    def delete_feed(self, feed_id: str) -> bool:
        with self.feeds_lock:
            feeds = init_feeds(self.store.briefings_dir)
            updated = [feed for feed in feeds if feed.id != feed_id]
            if len(updated) == len(feeds):
                return False
            save_feeds_config(self.store.briefings_dir, updated)
            return True

    def discover(self, body: dict[str, Any]) -> str:
        query, channels = body.get("query"), body.get("channels", list(SUPPORTED_CHANNELS))
        if not isinstance(query, str) or not query.strip() or not isinstance(channels, list):
            raise ValueError("query 与 channels 格式无效")
        return self.jobs.create("discover", lambda progress: self.discovery_fn(
            query, channels, self.store.briefings_dir, data_dir=self.data_dir,
            rsshub_dir=self.rsshub_dir, rsshub_base_url=self.rsshub_base_url, progress_fn=progress,
            ensure_rsshub_fn=self.ensure_rsshub_fn))

    def refresh(self, body: dict[str, Any]) -> str:
        feed_id = body.get("feed_id")
        if feed_id is not None and not isinstance(feed_id, str):
            raise ValueError("feed_id must be a string")
        since_hours = body.get("since_hours", 24)
        if type(since_hours) is not int or since_hours < 0 or since_hours > 8760:
            raise ValueError("since_hours must be an integer in 0..8760")
        raw = body.get("raw", False)
        include_seen = body.get("include_seen", False)
        if not isinstance(raw, bool) or not isinstance(include_seen, bool):
            raise ValueError("raw/include_seen must be booleans")
        def worker(progress):
            started_at = time.monotonic()
            state_lock = threading.Lock()
            in_flight: OrderedDict[str, str] = OrderedDict()
            state: dict[str, Any] = {
                "stage": "fetch", "completed": 0, "total": 0, "ok_count": 0,
                "fail_count": 0, "new_count": 0, "last_done": "", "elapsed_sec": 0,
            }
            if self.ensure_rsshub_fn is not None:
                feeds = init_feeds(self.store.briefings_dir)
                targets = [feed for feed in feeds if feed.enabled and (feed_id is None or feed.id == feed_id)]
                if any(feed.url.startswith(self.rsshub_base_url) for feed in targets):
                    progress("正在检查并唤醒本地 RSSHub…",
                             meta={"stage":"rsshub", "elapsed_sec":0}, silent=True)
                    self.ensure_rsshub_fn(self.rsshub_dir)
            heartbeat_stop = threading.Event()

            def heartbeat() -> None:
                while not heartbeat_stop.wait(5.0):
                    with state_lock:
                        if not in_flight:
                            continue
                        state["elapsed_sec"] = int(time.monotonic() - started_at)
                        names = list(in_flight.values())[:3]
                        completed, total = state["completed"], state["total"]
                        elapsed = state["elapsed_sec"]
                        meta = dict(state, in_flight=names)
                    progress(f"正在抓取订阅源 {completed}/{total}", meta=meta, silent=True)
                    progress.log(f"等待慢源（已完成 {completed}/{total}，当前：{'、'.join(names)}，已耗时 {elapsed}s）")

            heartbeat_thread = threading.Thread(target=heartbeat, daemon=True, name="knowtree-refresh-heartbeat")
            heartbeat_thread.start()

            def on_fetch_event(event: dict[str, Any]) -> None:
                kind = event["event"]
                if kind == "fetch_start":
                    with state_lock:
                        state.update(stage="fetch", total=event["total"], elapsed_sec=0)
                        meta = dict(state, in_flight=[])
                    window = "不限时间" if since_hours == 0 else f"过去 {since_hours}h"
                    if since_hours and since_hours < 96 and "arxiv" in event["channels"]:
                        window += "（arXiv 至少 96h）"
                    progress.log(f"开始抓取 {event['total']} 路订阅源（{len(event['channels'])} 类渠道并发，单渠道上限 2，窗口：{window}）")
                    progress(f"正在抓取订阅源 0/{event['total']}", meta=meta, silent=True)
                elif kind == "feed_start":
                    with state_lock:
                        in_flight[event["feed_id"]] = event["feed_name"]
                        state["elapsed_sec"] = int(time.monotonic() - started_at)
                        meta = dict(state, in_flight=list(in_flight.values())[:3])
                    progress(f"正在抓取订阅源 {meta['completed']}/{meta['total']}", meta=meta, silent=True)
                elif kind == "feed_done":
                    with state_lock:
                        in_flight.pop(event["feed_id"], None)
                        state["completed"] = event["completed"]
                        state["ok_count"] += int(event["ok"])
                        state["fail_count"] += int(not event["ok"])
                        state["new_count"] += event["new_count"]
                        state["last_done"] = event["feed_name"]
                        state["elapsed_sec"] = int(time.monotonic() - started_at)
                        meta = dict(state, in_flight=list(in_flight.values())[:3])
                    if event["ok"]:
                        progress.log(f"[{event['completed']}/{event['total']}] OK   {event['feed_name']}（新增 {event['new_count']} / 抓取 {event['fetched_count']}，{event['duration_ms'] / 1000:.1f}s）")
                    else:
                        progress.log(f"[{event['completed']}/{event['total']}] FAIL {event['feed_name']}（{event['duration_ms'] / 1000:.1f}s）：{event['error']}")
                    progress(f"正在抓取订阅源 {event['completed']}/{event['total']}", meta=meta, silent=True)
                elif kind == "fetch_done":
                    heartbeat_stop.set()
                    heartbeat_thread.join(timeout=1)
                    with state_lock:
                        state.update(ok_count=event["ok_count"], fail_count=event["fail_count"],
                                     new_count=event["new_total"], elapsed_sec=int(time.monotonic() - started_at))
                        meta = dict(state, in_flight=[])
                    suffix = " → 开始 Codex 精炼" if not raw and event["new_total"] else ""
                    progress.log(f"抓取完成：{event['ok_count']}/{event['total']} 成功，{event['fail_count']} 路异常，新增 {event['new_total']} 条{suffix}")
                    if not raw and event["new_total"]:
                        meta.update(stage="curate", detail="正在调用 Codex…")
                        progress(f"Codex 精炼中（{event['new_total']} 条未读候选）…", meta=meta, silent=True)
                    else:
                        progress(f"正在保存 {event['new_total']} 条简报…", meta=meta, silent=True)

            def curation_progress(text: str) -> None:
                with state_lock:
                    meta = {"stage":"curate", "total":state["total"],
                            "ok_count":state["ok_count"], "fail_count":state["fail_count"],
                            "new_count":state["new_count"], "elapsed_sec":int(time.monotonic() - started_at),
                            "detail":text}
                progress(text, meta=meta, silent=True)
                progress.log(text)

            try:
                result = run_briefing_pipeline(
                    self.store, feed_id=feed_id, include_seen=include_seen,
                    since_hours=since_hours, raw=raw, curate_fn=self.refresh_fn,
                    fetch_progress_fn=on_fetch_event, output_fn=curation_progress,
                )
            finally:
                heartbeat_stop.set()
                heartbeat_thread.join(timeout=1)
            total_elapsed = int(time.monotonic() - started_at)
            final_meta = {"stage":"done", "total":state["total"], "ok_count":state["ok_count"],
                          "fail_count":state["fail_count"], "new_count":state["new_count"],
                          "curated_count":len(result.report.items),
                          "retained_existing":bool(result.retained_existing), "mode":result.report.mode,
                          "elapsed_sec":total_elapsed}
            progress("前沿简报已完成", meta=final_meta, silent=True)
            if result.retained_existing:
                progress.log(f"本期无新增未读，已保留当日既有简报（共 {len(result.report.items)} 条，总耗时 {total_elapsed}s）")
            elif raw:
                progress.log(f"抓取完成：{len(result.report.items)} 条原始条目（总耗时 {total_elapsed}s）")
            else:
                progress.log(f"精炼完成：入选 {len(result.report.items)} 条（总耗时 {total_elapsed}s）")
            return result.report.to_dict()
        try:
            return self.jobs.create("refresh", worker)
        except RuntimeError as exc:
            raise ConflictError(str(exc)) from exc


class ConflictError(Exception):
    pass


def make_handler(service: DashboardService):
    class Handler(BaseHTTPRequestHandler):
        server_version = "KnowTreeDashboard/1"

        def _send(self, status: int, payload: Any, content_type: str = "application/json; charset=utf-8") -> None:
            raw = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            path = urlsplit(self.path).path
            if not (status == 200 and (path == "/healthz" or path.startswith("/api/jobs/"))):
                method = getattr(self, "command", "REQ")
                service.log_fn(f"HTTP {method} {path} -> {status}")

        def _host_ok(self) -> bool:
            host = self.headers.get("Host", "")
            if host not in {f"127.0.0.1:{service.port}", f"localhost:{service.port}"}:
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin in {f"http://127.0.0.1:{service.port}", f"http://localhost:{service.port}"}

        def _auth(self) -> bool:
            token = self.headers.get("X-KnowTree-Token", "")
            return self._host_ok() and hmac.compare_digest(token, service.session_token)

        def _body(self) -> dict[str, Any]:
            length = self.headers.get("Content-Length", "0")
            if not length.isdigit() or int(length) > MAX_BODY_BYTES:
                raise ValueError("请求体过大或长度无效")
            raw = self.rfile.read(int(length))
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or _contains_float(data):
                raise ValueError("请求体必须为无浮点数 JSON 对象")
            return data

        def _guard(self, public: bool = False) -> bool:
            if not self._host_ok() or (not public and not self._auth()):
                self._send(403, {"ok": False, "error": "forbidden"})
                return False
            return True

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/healthz":
                if not self._host_ok():
                    return self._send(403, {"ok": False})
                return self._send(200, {"ok": True, "pid": os.getpid(), "port": service.port,
                                        "data_dir": str(service.data_dir.resolve())})
            if path == "/":
                if not self._guard(public=True): return
                data = build_dashboard_data(service.store, today=service.date_override)
                html = render_dashboard_html(data, server_config={"token": service.session_token, "apiBase": ""})
                return self._send(200, html, "text/html; charset=utf-8")
            if not self._guard(): return
            if path == "/api/dashboard":
                return self._send(200, build_dashboard_data(service.store, today=service.date_override))
            if path == "/api/feeds":
                return self._send(200, service.feeds_payload())
            if path.startswith("/api/jobs/"):
                job = service.jobs.get(unquote(path.removeprefix("/api/jobs/")))
                return self._send(200 if job else 404, {"ok": True, "job": job} if job else {"ok": False, "error": "job not found"})
            self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._guard(): return
            path = urlsplit(self.path).path
            try:
                body = self._body()
                if path == "/api/feeds/preview":
                    return self._send(200, service.preview(body))
                if path == "/api/feeds":
                    return self._send(200, service.add_feeds(body))
                if path == "/api/feeds/discover":
                    job_id = service.discover(body)
                    return self._send(202, {"ok": True, "job_id": job_id})
                if path == "/api/briefings/refresh":
                    job_id = service.refresh(body)
                    return self._send(202, {"ok": True, "job_id": job_id})
                return self._send(404, {"ok": False, "error": "not found"})
            except ConflictError as exc:
                return self._send(409, {"ok": False, "error": str(exc)})
            except KeyError as exc:
                return self._send(404, {"ok": False, "error": str(exc).strip("'")})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return self._send(400, {"ok": False, "error": str(exc)})

        def do_PATCH(self) -> None:
            if not self._guard(): return
            path = urlsplit(self.path).path
            try:
                body = self._body()
                if not path.startswith("/api/feeds/"):
                    return self._send(404, {"ok": False, "error": "not found"})
                result = service.patch_feed(unquote(path.removeprefix("/api/feeds/")), body)
                return self._send(200 if result else 404, result or {"ok": False, "error": "feed not found"})
            except (ValueError, TypeError) as exc:
                return self._send(400, {"ok": False, "error": str(exc)})

        def do_DELETE(self) -> None:
            if not self._guard(): return
            path = urlsplit(self.path).path
            if not path.startswith("/api/feeds/"):
                return self._send(404, {"ok": False, "error": "not found"})
            feed_id = unquote(path.removeprefix("/api/feeds/"))
            removed = service.delete_feed(feed_id)
            return self._send(200 if removed else 404, {"ok": removed, "feed_id": feed_id})

        def log_message(self, fmt: str, *args: Any) -> None:
            return
    return Handler


def _ensure_rsshub(rsshub_dir: Path, *, log_fn: Callable[[str], None] | None = None) -> None:
    """Start RSSHub through its existing manager only when callers need local routes."""
    messages: list[str] = []

    def emit(line: str) -> None:
        text = line.strip()
        if not text:
            return
        messages.append(text)
        if log_fn is not None:
            log_fn(f"[RSSHub] {text}")

    result = ensure_rsshub_running(rsshub_dir, output_fn=emit)
    if result != 0:
        detail = messages[-1] if messages else ""
        if detail:
            raise RuntimeError(f"无法启动本地 RSSHub：{detail}")
        raise RuntimeError("无法启动本地 RSSHub，请检查 RSSHub 安装与运行状态")


def read_server_state(store: KnowTreeStore) -> dict[str, Any] | None:
    try:
        raw = json.loads((store.data_dir / ".dashboard_server.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict) and type(raw.get("pid")) is int and type(raw.get("port")) is int:
            return raw
    except (OSError, ValueError):
        pass
    return None


def check_server_health(port: int, *, timeout: float = 0.5) -> dict[str, Any] | None:
    opener = build_opener(ProxyHandler({}))
    request = Request(f"http://127.0.0.1:{port}/healthz", headers={"Host": f"127.0.0.1:{port}"})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data if isinstance(data, dict) and data.get("ok") is True else None
    except (OSError, ValueError):
        return None


def _server_state_matches(state: dict[str, Any] | None,
                          health: dict[str, Any] | None,
                          data_dir: Path | None = None) -> bool:
    return bool(
        state and health and health.get("ok") is True
        and health.get("pid") == state.get("pid")
        and health.get("port") == state.get("port")
        and Path(str(health.get("data_dir", ""))).resolve()
        == Path(str(state.get("data_dir", ""))).resolve()
        and (data_dir is None or Path(str(health.get("data_dir", ""))).resolve() == data_dir.resolve())
    )


def _stop_dashboard_and_rsshub(
    store: KnowTreeStore,
    *,
    rsshub_dir: Path | None = None,
    health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
    kill_fn: Callable[[int, int], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub,
) -> tuple[bool, bool]:
    state = read_server_state(store)
    target_rsshub = rsshub_dir or (
        Path(state["rsshub_dir"]) if state and isinstance(state.get("rsshub_dir"), str) else None
    )
    dashboard_stopped = False
    if _server_state_matches(state, health_fn(state["port"]) if state else None, store.data_dir):
        assert state is not None
        try:
            (kill_fn or os.kill)(state["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and health_fn(state["port"]):
            sleep_fn(0.05)
        (store.data_dir / ".dashboard_server.json").unlink(missing_ok=True)
        dashboard_stopped = True
    else:
        (store.data_dir / ".dashboard_server.json").unlink(missing_ok=True)
    rsshub_stopped = False
    if target_rsshub is not None:
        try:
            rsshub_stopped = bool(stop_rsshub_fn(target_rsshub))
        except (OSError, ValueError):
            rsshub_stopped = False
    return dashboard_stopped, rsshub_stopped


def stop_dashboard_server(
    store: KnowTreeStore,
    *,
    rsshub_dir: Path | None = None,
    health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
    kill_fn: Callable[[int, int], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub,
) -> bool:
    dashboard_stopped, rsshub_stopped = _stop_dashboard_and_rsshub(
        store, rsshub_dir=rsshub_dir, health_fn=health_fn, kill_fn=kill_fn,
        sleep_fn=sleep_fn, stop_rsshub_fn=stop_rsshub_fn,
    )
    return dashboard_stopped or rsshub_stopped


def build_open_dashboard_parser():
    import argparse
    parser = argparse.ArgumentParser(
        prog="open_dashboard.py",
        description="前台运行 KnowTree 本地交互看板（输出实时日志，按 Ctrl+C 停止看板与托管 RSSHub）",
    )
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--date")
    parser.add_argument("--rsshub-dir")
    parser.add_argument("--no-open", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    return parser


def serve(data_dir: Path | str, *, port: int = DEFAULT_PORT, date_override: str | None = None,
          rsshub_dir: Path | None = None, session_token: str | None = None,
          ready_fn: Callable[[int], None] | None = None,
          stop_rsshub_fn: Callable[[Path], bool] | None = None,
          output_fn: Callable[[str], None] | None = None) -> None:
    log = _make_log_fn(output_fn)
    service = DashboardService(
        data_dir, port=port, date_override=date_override,
        rsshub_dir=rsshub_dir, session_token=session_token,
        ensure_rsshub_fn=lambda path: _ensure_rsshub(path, log_fn=log),
        log_fn=log,
    )
    server = _ReusableThreadingHTTPServer(("127.0.0.1", port), make_handler(service))
    service.port = server.server_port
    service.write_state()
    log(f"KnowTree 看板已启动：http://127.0.0.1:{service.port}/")
    log(f"数据目录：{service.data_dir.resolve()}")
    log("RSSHub 按需自动启动，按 Ctrl+C 停止看板及托管 RSSHub...")
    if ready_fn:
        ready_fn(service.port)
    stopping = threading.Event()

    def request_shutdown(_signum, _frame):
        if not stopping.is_set():
            stopping.set()
            log("收到停止信号，正在关闭看板与托管 RSSHub...")
            threading.Thread(target=server.shutdown, daemon=True).start()

    previous = (
        {sig: signal.signal(sig, request_shutdown) for sig in (signal.SIGTERM, signal.SIGINT)}
        if threading.current_thread() is threading.main_thread()
        else {}
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        try:
            if stop_rsshub_fn is None:
                stop_rsshub(service.rsshub_dir, output_fn=lambda line: log(f"[RSSHub] {line}"))
            elif stop_rsshub_fn(service.rsshub_dir):
                log("[RSSHub] 已停止托管 RSSHub 进程。")
        except (OSError, ValueError):
            pass
        server.server_close()
        service.state_path.unlink(missing_ok=True)
        log("KnowTree 看板已停止。")


def run_open_dashboard_cli(
    argv: list[str] | None = None,
    *,
    output_fn: Callable[[str], None] = print,
    open_fn: Callable[[str], bool] = open_url_in_browser,
    serve_fn: Callable[..., None] = serve,
    health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
    kill_fn: Callable[[int, int], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    rsshub_status_fn: Callable[[Path], dict[str, Any]] = get_rsshub_status,
    stop_rsshub_fn: Callable[[Path], bool] | None = None,
) -> int:
    args = build_open_dashboard_parser().parse_args(argv)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    explicit_rsshub_dir = Path(args.rsshub_dir).expanduser() if args.rsshub_dir else None
    if args.status:
        state = read_server_state(store)
        health = health_fn(state["port"]) if state else None
        dashboard_running = _server_state_matches(state, health, store.data_dir)
        port = state["port"] if state else args.port
        output_fn(f"看板服务：运行中 http://127.0.0.1:{port}/" if dashboard_running
                  else "看板服务：未运行")
        status_dir = explicit_rsshub_dir or (
            Path(state["rsshub_dir"]) if state and isinstance(state.get("rsshub_dir"), str)
            else DEFAULT_RSSHUB_DIR
        )
        rss_status = rsshub_status_fn(status_dir)
        if rss_status["running"]:
            kind = f"托管 PID {rss_status['pid']}" if rss_status["managed"] else "外部实例"
            output_fn(f"RSSHub：运行中 http://localhost:{rss_status['port']}（{kind}）")
        else:
            output_fn("RSSHub：未运行（按需自动启动）")
        return 0 if dashboard_running else 1
    if args.stop:
        state = read_server_state(store)
        stop_rsshub_dir = explicit_rsshub_dir or (
            Path(state["rsshub_dir"]) if state and isinstance(state.get("rsshub_dir"), str)
            else DEFAULT_RSSHUB_DIR
        )
        stopped_dashboard, stopped_rsshub = _stop_dashboard_and_rsshub(
            store, rsshub_dir=stop_rsshub_dir, health_fn=health_fn,
            kill_fn=kill_fn, sleep_fn=sleep_fn,
            stop_rsshub_fn=stop_rsshub_fn or stop_rsshub,
        )
        if stopped_dashboard and stopped_rsshub:
            output_fn("已停止看板服务并清理托管 RSSHub。")
        elif stopped_dashboard:
            output_fn("已停止看板服务。")
        elif stopped_rsshub:
            output_fn("已清理残留托管 RSSHub。")
        else:
            output_fn("看板服务与托管 RSSHub 均未运行。")
        return 0 if stopped_dashboard or stopped_rsshub else 1
    if not 1 <= args.port <= 65535:
        output_fn("端口必须为 1..65535。")
        return 1
    if not store.is_initialized():
        output_fn("KnowTree 尚未初始化，请先运行项目初始化向导。")
        return 1
    state = read_server_state(store)
    if state and _server_state_matches(state, health_fn(state["port"]), store.data_dir):
        output_fn(f"检测到已有看板进程（PID {state['pid']}），正在切换为前台运行...")
        try:
            (kill_fn or os.kill)(state["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and health_fn(state["port"]):
            sleep_fn(0.05)
        (store.data_dir / ".dashboard_server.json").unlink(missing_ok=True)
    rsshub_dir = explicit_rsshub_dir or DEFAULT_RSSHUB_DIR

    def on_ready(bound_port: int) -> None:
        if not args.no_open and not open_fn(f"http://127.0.0.1:{bound_port}/"):
            output_fn("无法自动打开浏览器，请手动访问上方地址。")

    try:
        serve_fn(
            store.data_dir,
            port=args.port,
            date_override=args.date,
            rsshub_dir=rsshub_dir,
            ready_fn=on_ready,
            stop_rsshub_fn=stop_rsshub_fn,
            output_fn=output_fn,
        )
    except OSError as exc:
        output_fn(f"无法启动看板服务（端口 {args.port} 可能已被占用）：{exc}")
        return 1
    return 0
