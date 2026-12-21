"""Loopback-only dashboard service and authenticated asynchronous briefing APIs."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from knowtree import DEFAULT_RSSHUB_DIR, REPO_ROOT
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
    init_feeds, load_feeds, save_feeds_config,
)
from knowtree.core.storage import KnowTreeStore, atomic_write_json, resolve_data_dir
from knowtree.core.utils import make_unique_id
from knowtree.dashboard.render import (
    build_dashboard_data, open_url_in_browser, render_dashboard_html,
)

MAX_BODY_BYTES = 256 * 1024
DEFAULT_PORT = 8765
_FINGERPRINT_SUFFIXES = {".py", ".html", ".css", ".js"}


def compute_server_fingerprint(package_root: Path | None = None) -> str:
    """Compute a lightweight code fingerprint for auto-restarting stale servers."""
    root = package_root or Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    paths = sorted(
        (
            path for path in root.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and path.suffix in _FINGERPRINT_SUFFIXES
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    for path in paths:
        stat = path.stat()
        rel = path.relative_to(root).as_posix()
        digest.update(f"{rel}:{stat.st_mtime_ns}:{stat.st_size}\n".encode("utf-8"))
    return digest.hexdigest()[:16]


def _contains_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_contains_float(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_float(v) for v in value)
    return False


class JobManager:
    def __init__(self, *, max_jobs: int = 20, thread_factory: Callable[..., threading.Thread] = threading.Thread) -> None:
        self.max_jobs = max_jobs
        self._thread_factory = thread_factory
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
                   "result": None, "error": ""}
            self._jobs[job_id] = job
            while len(self._jobs) > self.max_jobs:
                self._jobs.popitem(last=False)

        def run() -> None:
            try:
                result = worker(lambda text: self.update(job_id, progress=text))
                self.update(job_id, status="succeeded", progress="已完成", result=result)
            except Exception as exc:
                self.update(job_id, status="failed", progress="执行失败", error=str(exc))
        thread = self._thread_factory(target=run, daemon=True, name=f"knowtree-{kind}-{job_id}")
        thread.start()
        return job_id

    def update(self, job_id: str, **changes: Any) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(changes)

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
                 fingerprint: str | None = None) -> None:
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
        self.jobs = job_manager or JobManager()
        self.fingerprint = fingerprint or compute_server_fingerprint()
        self.feeds_lock = threading.RLock()

    @property
    def state_path(self) -> Path:
        return self.data_dir / ".dashboard_server.json"

    def write_state(self) -> None:
        atomic_write_json(self.state_path, {"pid": os.getpid(), "port": self.port,
                                            "data_dir": str(self.data_dir.resolve()),
                                            "rsshub_dir": str(self.rsshub_dir.resolve()),
                                            "fingerprint": self.fingerprint})

    def feeds_payload(self) -> dict[str, Any]:
        with self.feeds_lock:
            feeds = init_feeds(self.store.briefings_dir)
            return {"ok": True, "feeds": [feed.to_dict() for feed in feeds],
                    "rsshub_base_url": self.rsshub_base_url,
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
            progress("正在抓取订阅源")
            if self.ensure_rsshub_fn is not None:
                feeds = init_feeds(self.store.briefings_dir)
                targets = [feed for feed in feeds if feed.enabled and (feed_id is None or feed.id == feed_id)]
                if any(feed.url.startswith(self.rsshub_base_url) for feed in targets):
                    self.ensure_rsshub_fn(self.rsshub_dir)
            result = run_briefing_pipeline(
                self.store, feed_id=feed_id, include_seen=include_seen,
                since_hours=since_hours, raw=raw, curate_fn=self.refresh_fn,
                output_fn=lambda text: progress(text),
            )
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
                                        "data_dir": str(service.data_dir.resolve()),
                                        "fingerprint": service.fingerprint})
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


def _ensure_rsshub(rsshub_dir: Path) -> None:
    """Start RSSHub through its existing manager only when callers need local routes."""
    messages: list[str] = []
    result = ensure_rsshub_running(rsshub_dir, output_fn=messages.append)
    if result != 0:
        detail = next((line.strip() for line in reversed(messages) if line.strip()), "")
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


def ensure_dashboard_server(
    store: KnowTreeStore,
    *,
    port: int = DEFAULT_PORT,
    date: str | None = None,
    rsshub_dir: Path = DEFAULT_RSSHUB_DIR,
    popen_fn: Callable[..., Any] = subprocess.Popen,
    health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
    kill_fn: Callable[[int, int], None] | None = None,
    fingerprint_fn: Callable[[], str] = compute_server_fingerprint,
    sleep_fn: Callable[[float], None] = time.sleep,
    timeout: float = 10.0,
) -> int:
    if not 1 <= port <= 65535:
        raise ValueError("端口必须为 1..65535。")
    if not store.is_initialized():
        raise ValueError("KnowTree 尚未初始化，请先运行项目初始化向导。")
    expected_fingerprint = fingerprint_fn()
    state_path = store.data_dir / ".dashboard_server.json"
    state = read_server_state(store)
    if state:
        health = health_fn(state["port"])
        if _server_state_matches(state, health, store.data_dir):
            if (state.get("fingerprint") == expected_fingerprint
                    and health.get("fingerprint") == expected_fingerprint):
                return int(state["port"])
            try:
                (kill_fn or os.kill)(state["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and health_fn(state["port"]):
                sleep_fn(0.05)
        state_path.unlink(missing_ok=True)

    log_path = store.data_dir / ".dashboard_server.log"
    with log_path.open("ab") as log_file:
        popen_fn(
            [sys.executable, "-m", "knowtree.dashboard.server", "--data-dir", str(store.data_dir),
             "--port", str(port), "--rsshub-dir", str(Path(rsshub_dir).expanduser()),
             *( ["--date", date] if date else [])],
            cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL, stdout=log_file,
            stderr=subprocess.STDOUT, start_new_session=True, close_fds=True,
        )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = read_server_state(store)
        if state:
            health = health_fn(state["port"])
            if (_server_state_matches(state, health, store.data_dir)
                    and state.get("fingerprint") == expected_fingerprint
                    and health.get("fingerprint") == expected_fingerprint):
                return int(state["port"])
        sleep_fn(0.1)
    raise RuntimeError(f"无法启动看板服务，请检查 {log_path}")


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
    parser = argparse.ArgumentParser(prog="open_dashboard.py", description="启动或复用 KnowTree 本地交互看板")
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--date")
    parser.add_argument("--rsshub-dir")
    parser.add_argument("--no-open", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    return parser


def run_open_dashboard_cli(
    argv: list[str] | None = None,
    *,
    output_fn: Callable[[str], None] = print,
    open_fn: Callable[[str], bool] = open_url_in_browser,
    popen_fn: Callable[..., Any] = subprocess.Popen,
    health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
    sleep_fn: Callable[[float], None] = time.sleep,
    rsshub_status_fn: Callable[[Path], dict[str, Any]] = get_rsshub_status,
    stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub,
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
            sleep_fn=sleep_fn, stop_rsshub_fn=stop_rsshub_fn,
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
    rsshub_dir = explicit_rsshub_dir or DEFAULT_RSSHUB_DIR
    try:
        port = ensure_dashboard_server(
            store, port=args.port, date=args.date, rsshub_dir=rsshub_dir,
            popen_fn=popen_fn, health_fn=health_fn, sleep_fn=sleep_fn,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        output_fn(str(exc))
        return 1
    url = f"http://127.0.0.1:{port}/"
    output_fn(f"KnowTree 看板：{url}")
    if not args.no_open and not open_fn(url):
        output_fn("无法自动打开浏览器，请手动访问上方地址。")
    return 0


def serve(data_dir: Path | str, *, port: int = DEFAULT_PORT, date_override: str | None = None,
          rsshub_dir: Path | None = None, session_token: str | None = None,
          ready_fn: Callable[[int], None] | None = None,
          stop_rsshub_fn: Callable[[Path], bool] = stop_rsshub) -> None:
    service = DashboardService(data_dir, port=port, date_override=date_override,
                               rsshub_dir=rsshub_dir, session_token=session_token,
                               ensure_rsshub_fn=_ensure_rsshub)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(service))
    service.port = server.server_port
    service.write_state()
    if ready_fn:
        ready_fn(service.port)
    stopping = threading.Event()
    def request_shutdown(_signum, _frame):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=server.shutdown, daemon=True).start()
    previous = (
        {sig: signal.signal(sig, request_shutdown) for sig in (signal.SIGTERM, signal.SIGINT)}
        if threading.current_thread() is threading.main_thread()
        else {}
    )
    try:
        server.serve_forever()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        try:
            stop_rsshub_fn(service.rsshub_dir)
        except (OSError, ValueError):
            pass
        server.server_close()
        service.state_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m knowtree.dashboard.server")
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--date")
    parser.add_argument("--rsshub-dir")
    args = parser.parse_args(argv)
    try:
        serve(args.data_dir, port=args.port, date_override=args.date,
              rsshub_dir=Path(args.rsshub_dir) if args.rsshub_dir else None)
    except OSError as exc:
        print(f"dashboard server failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
