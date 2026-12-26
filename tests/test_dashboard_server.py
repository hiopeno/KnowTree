from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from knowtree.dashboard import server as ds
from knowtree.briefing import curator as c
from knowtree.briefing.feeds import BriefingReport
from knowtree.core.models import UserProfile
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_custom_course


def make_store(path: Path) -> KnowTreeStore:
    store = KnowTreeStore(path)
    course = build_custom_course(discipline="工程", name="Test", initial_rating=0,
                                 modules=[{"id":"m", "name":"Runtime", "concepts":["Loop"]}])
    store.initialize_cold_start(UserProfile("研究生", "计算机"), [course], today="2026-12-21")
    return store


@pytest.fixture
def http_service(tmp_path):
    store = make_store(tmp_path / "data")
    probed = []
    def probe(feed, **kwargs):
        probed.append(feed.id)
        return {"ok": True, "resolved_url": feed.url, "item_count": 2,
                "sample_titles": ["one", "two"], "latest_published_at": "2026-12-21 10:00",
                "error": "", "needs_token": ""}
    service = ds.DashboardService(store.data_dir, port=0, session_token="secret-session-token", probe_fn=probe)
    server = ThreadingHTTPServer(("127.0.0.1", 0), ds.make_handler(service))
    service.port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield service, server, probed
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)


def request(service, path, *, method="GET", payload=None, token="secret-session-token", host=None, origin=None):
    headers = {"Host": host or f"127.0.0.1:{service.port}"}
    if token is not None: headers["X-KnowTree-Token"] = token
    if origin is not None: headers["Origin"] = origin
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None: headers["Content-Type"] = "application/json"
    req = Request(f"http://127.0.0.1:{service.port}{path}", data=data, headers=headers, method=method)
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=3) as response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
            return response.status, json.loads(raw) if "json" in content_type else raw.decode("utf-8")
    except HTTPError as error:
        return error.code, json.loads(error.read())


def wait_job(service, job_id):
    for _ in range(100):
        job = service.jobs.get(job_id)
        if job and job["status"] != "running": return job
        time.sleep(.01)
    raise AssertionError("job did not finish")


def test_host_origin_token_security_body_limit_and_no_token_on_disk(http_service):
    service, server, _ = http_service
    assert request(service, "/healthz", token=None)[0] == 200
    assert request(service, "/", token=None)[0] == 200
    assert request(service, "/api/feeds", token=None)[0] == 403
    assert request(service, "/api/feeds", token="wrong")[0] == 403
    assert request(service, "/api/feeds", origin="http://evil.example")[0] == 403
    assert request(service, "/api/feeds", host="evil.example")[0] == 403
    service.write_state()
    state = service.state_path.read_text()
    assert "secret-session-token" not in state and "session_token" not in state
    assert set(json.loads(state)) == {"pid", "port", "data_dir", "rsshub_dir"}
    assert json.loads(state)["port"] == service.port
    url = f"http://127.0.0.1:{service.port}/api/feeds"
    req = Request(url, data=b"x" * (ds.MAX_BODY_BYTES + 1), headers={"Host": f"127.0.0.1:{service.port}",
                 "X-KnowTree-Token":"secret-session-token", "Content-Length":str(ds.MAX_BODY_BYTES+1)}, method="POST")
    with pytest.raises(HTTPError) as caught: build_opener(ProxyHandler({})).open(req, timeout=3)
    assert caught.value.code == 400


def test_feed_api_preview_add_patch_delete_and_json_invariants(http_service):
    service, _, probed = http_service
    status, feeds = request(service, "/api/feeds")
    assert status == 200 and len(feeds["feeds"]) == 10
    assert feeds["health"] == {}
    assert all(type(value) is not float for value in feeds.values())
    status, preview = request(service, "/api/feeds/preview", method="POST",
                              payload={"channel":"blog", "spec":{"url_or_route":"/cursor/blog", "name":"Cursor"}})
    assert status == 200 and preview["probe"]["ok"] and probed
    feed = preview["feed"]
    status, added = request(service, "/api/feeds", method="POST", payload={"feeds":[feed]})
    assert status == 200 and added["added"] == [feed["id"]]
    status, existing_preview = request(service, "/api/feeds/preview", method="POST", payload={"feed_id":feed["id"]})
    assert status == 200 and existing_preview["feed"]["id"] == feed["id"] and probed[-1] == feed["id"]
    status, duplicate = request(service, "/api/feeds", method="POST", payload={"feeds":[feed]})
    assert status == 200 and duplicate["skipped"] == [feed["id"]]
    status, patched = request(service, "/api/feeds/" + feed["id"], method="PATCH", payload={"enabled":False,"limit":5})
    assert status == 200 and patched["feed"]["enabled"] is False and patched["feed"]["limit"] == 5
    assert request(service, "/api/feeds/" + feed["id"], method="PATCH", payload={"url":"http://127.0.0.1/x"})[0] == 400
    assert request(service, "/api/feeds/" + feed["id"], method="DELETE")[0] == 200
    assert request(service, "/api/feeds/" + feed["id"], method="DELETE")[0] == 404
    assert {p.name for p in service.data_dir.iterdir()} >= {"briefings", "changelog.jsonl", "config.json", "trees"}


def test_add_feed_same_id_different_url_allocates_unique_id(http_service):
    service, _, _ = http_service
    from knowtree.briefing.feeds import FeedConfig
    colliding = FeedConfig("x-elonmusk", "Other X source", "x", "http://localhost:1200/twitter/user/another_user")
    result = service.add_feeds({"feeds":[colliding.to_dict()]})
    assert result["added"] == ["x-elonmusk_2"]
    feeds = service.feeds_payload()["feeds"]
    matching = [feed for feed in feeds if feed["id"].startswith("x-elonmusk")]
    assert len(matching) == 2 and len({feed["url"] for feed in matching}) == 2


def test_all_failed_refresh_job_fails_without_running_curator(http_service, monkeypatch):
    service, _, _ = http_service
    monkeypatch.setattr(c, "fetch_briefings", lambda *args, **kwargs: BriefingReport(
        "2026-12-21", "2026-12-21 10:00", sources_status=[
            {"feed_id":"a", "feed_name":"A", "channel":"github", "ok":False, "error":"down"},
        ]))
    service.refresh_fn = lambda *args, **kwargs: pytest.fail("curator must not run when every feed failed")
    job_id = service.refresh({"since_hours":24})
    job = wait_job(service, job_id)
    assert job["status"] == "failed"
    assert job["error"] == "全部目标信源抓取失败，未执行精炼"


def test_discovery_job_and_refresh_conflict_and_completion(http_service, monkeypatch):
    service, _, _ = http_service
    service.discovery_fn = lambda query, channels, directory, **kwargs: {"ok":True,"query":query,"candidates":[]}
    status, started = request(service, "/api/feeds/discover", method="POST", payload={"query":"MCP", "channels":["github"]})
    assert status == 202
    discovery = wait_job(service, started["job_id"])
    assert discovery["status"] == "succeeded" and discovery["result"]["query"] == "MCP"
    assert request(service, "/api/jobs/missing")[0] == 404
    from knowtree.briefing.feeds import save_curated_briefing
    save_curated_briefing(service.store.briefings_dir, {"date":"2026-12-21", "generated_at":"2026-12-21 09:00",
        "overview":"原有概览", "items":[{"id":"old", "feed_id":"old", "feed_name":"Old", "channel":"github", "title":"保留条目"}]})
    fetch_kwargs = []
    monkeypatch.setattr(c, "fetch_briefings", lambda *args, **kwargs: (fetch_kwargs.append(kwargs) or BriefingReport(
        "2026-12-21", "2026-12-21 10:00", items=[])))
    entered, release = threading.Event(), threading.Event()
    def curate(store, report, **kwargs):
        entered.set(); release.wait(2); return report
    service.refresh_fn = curate
    status, started = request(service, "/api/briefings/refresh", method="POST", payload={"since_hours":0})
    assert status == 202 and entered.wait(1)
    assert request(service, "/api/briefings/refresh", method="POST", payload={})[0] == 409
    release.set()
    job = wait_job(service, started["job_id"])
    assert job["status"] == "succeeded" and job["result"]["mode"] == "curated"
    assert fetch_kwargs[0]["since_hours"] is None
    assert job["result"]["overview"] == "原有概览"
    assert [item["id"] for item in job["result"]["items"]] == ["old"]
    status, dashboard = request(service, "/api/dashboard")
    assert status == 200 and len(dashboard["briefings"]) == 1
    monkeypatch.setattr(c, "fetch_briefings", lambda *args, **kwargs: BriefingReport(
        "2026-12-22", "2026-12-22 10:00", items=[]))
    status, raw_job = request(service, "/api/briefings/refresh", method="POST", payload={"raw":True})
    raw_result = wait_job(service, raw_job["job_id"])
    assert raw_result["status"] == "succeeded" and raw_result["result"]["mode"] == "raw"


def test_serve_stops_managed_rsshub_on_graceful_shutdown(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "rsshub"
    stopped: list[Path] = []
    logs: list[str] = []

    class Server:
        server_port = 8777
        def __init__(self, address, handler): pass
        def serve_forever(self, poll_interval=0.2): raise KeyboardInterrupt
        def server_close(self): pass

    monkeypatch.setattr(ds, "_ReusableThreadingHTTPServer", Server)
    ready = []
    ds.serve(tmp_path / "data", port=0, rsshub_dir=root,
             ready_fn=ready.append, stop_rsshub_fn=lambda path: stopped.append(path) or True,
             output_fn=logs.append)
    assert ready == [8777]
    assert stopped == [root]
    assert not (tmp_path / "data" / ".dashboard_server.json").exists()
    joined = "\n".join(logs)
    assert "http://127.0.0.1:8777/" in joined
    assert "Ctrl+C" in joined
    assert "已停止托管 RSSHub" in joined
    assert "KnowTree 看板已停止。" in joined


def test_stop_dashboard_server_cleans_recorded_or_explicit_managed_rsshub_only(tmp_path: Path) -> None:
    store = KnowTreeStore(tmp_path / "data")
    recorded_dir = tmp_path / "recorded-rsshub"
    store.data_dir.mkdir(parents=True, exist_ok=True)
    state_path = store.data_dir / ".dashboard_server.json"
    state_path.write_text(json.dumps({"pid":1234, "port":8765,
        "data_dir":str(store.data_dir.resolve()), "rsshub_dir":str(recorded_dir)}), encoding="utf-8")
    called = []
    stopped = ds.stop_dashboard_server(
        store, health_fn=lambda _port: None,
        stop_rsshub_fn=lambda path: called.append(path) or True,
    )
    assert stopped is True and called == [recorded_dir]

    state_path.unlink(missing_ok=True)
    called.clear()
    assert ds.stop_dashboard_server(
        store, health_fn=lambda _port: None,
        stop_rsshub_fn=lambda path: called.append(path) or True,
    ) is False
    assert called == []


def test_refresh_job_reports_structured_meta_and_terminal_logs(tmp_path: Path, monkeypatch) -> None:
    from knowtree.briefing import curator as c
    logs: list[str] = []
    service_store = make_store(tmp_path / "data")
    manager = ds.JobManager(log_fn=logs.append)
    service = ds.DashboardService(service_store.data_dir, job_manager=manager)
    report = BriefingReport("2026-12-21", "2026-12-21 10:00", mode="raw", items=[], sources_status=[
        {"feed_id":"one", "feed_name":"Source One", "channel":"github", "ok":True,
         "fetched_count":3, "new_count":2},
        {"feed_id":"two", "feed_name":"Slow <source>", "channel":"blog", "ok":False,
         "error":"offline"},
    ])

    def fake_fetch(directory, *, progress_fn, **kwargs):
        progress_fn({"event":"fetch_start", "total":2, "channels":["github", "blog"], "since_hours":24})
        progress_fn({"event":"feed_start", "feed_id":"one", "feed_name":"Source One",
                     "channel":"github", "index":1, "total":2})
        progress_fn({"event":"feed_done", "feed_id":"one", "feed_name":"Source One",
                     "channel":"github", "index":1, "completed":1, "total":2, "ok":True,
                     "fetched_count":3, "new_count":2, "error":"", "duration_ms":15})
        progress_fn({"event":"feed_start", "feed_id":"two", "feed_name":"Slow <source>",
                     "channel":"blog", "index":2, "total":2})
        progress_fn({"event":"feed_done", "feed_id":"two", "feed_name":"Slow <source>",
                     "channel":"blog", "index":2, "completed":2, "total":2, "ok":False,
                     "fetched_count":0, "new_count":0, "error":"offline", "duration_ms":25})
        progress_fn({"event":"fetch_done", "total":2, "ok_count":1, "fail_count":1,
                     "fetched_total":3, "new_total":2, "duration_ms":30})
        return report

    monkeypatch.setattr(c, "fetch_briefings", fake_fetch)
    job_id = service.refresh({"raw":True, "since_hours":24})
    job = wait_job(service, job_id)
    assert job["status"] == "succeeded" and job["meta"]["stage"] == "done"
    assert job["meta"]["total"] == 2 and job["meta"]["ok_count"] == 1
    assert job["meta"]["fail_count"] == 1 and job["meta"]["new_count"] == 2
    assert any("[1/2] OK" in line for line in logs)
    assert any("[2/2] FAIL" in line for line in logs)
    assert any("抓取完成：1/2 成功" in line for line in logs)
    def no_float(value):
        if isinstance(value, float): return False
        if isinstance(value, dict): return all(no_float(v) for v in value.values())
        if isinstance(value, list): return all(no_float(v) for v in value)
        return True
    assert no_float(job)


def test_ensure_rsshub_streams_logs_and_preserves_error_and_job_logs(
    tmp_path: Path, monkeypatch,
) -> None:
    rsshub_dir = tmp_path / "rsshub"
    streamed: list[str] = []

    def failing_rsshub(_dir, *, output_fn):
        output_fn("正在检查 Node 环境...")
        output_fn("RSSHub 启动超时（15s 内未响应 /healthz），请查看日志：/tmp/rsshub.log")
        return 1

    monkeypatch.setattr(ds, "ensure_rsshub_running", failing_rsshub)
    with pytest.raises(RuntimeError, match="RSSHub 启动超时"):
        ds._ensure_rsshub(rsshub_dir, log_fn=streamed.append)
    assert any("[RSSHub] 正在检查 Node 环境..." in line for line in streamed)
    assert any("RSSHub 启动超时" in line for line in streamed)

    job_logs: list[str] = []
    manager = ds.JobManager(log_fn=job_logs.append)
    def worker(progress):
        progress("抓取订阅源")
        progress("抓取订阅源")
        progress("精炼简报")
        return {"ok": True}
    job_id = manager.create("refresh", worker)
    for _ in range(100):
        job = manager.get(job_id)
        if job and job["status"] != "running":
            break
        time.sleep(0.01)
    assert job_logs == [
        "[refresh] 任务已启动",
        "[refresh] 抓取订阅源",
        "[refresh] 精炼简报",
        "[refresh] 任务完成",
    ]

    fail_logs: list[str] = []
    fail_manager = ds.JobManager(log_fn=fail_logs.append)
    fail_id = fail_manager.create("discover", lambda _p: (_ for _ in ()).throw(RuntimeError("boom")))
    for _ in range(100):
        job = fail_manager.get(fail_id)
        if job and job["status"] != "running":
            break
        time.sleep(0.01)
    assert fail_logs == ["[discover] 任务已启动", "[discover] 任务失败：boom"]
