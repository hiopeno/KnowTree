from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from knowtree.models import CourseOrigin, UserProfile
from knowtree.storage import KnowTreeStore
from knowtree.templates import build_custom_course


def _store(path: Path) -> KnowTreeStore:
    store = KnowTreeStore(path)
    course = build_custom_course(
        course_id="course_a", discipline="工程", name="课程甲", initial_rating=0,
        modules=[("runtime", "运行时")], origin=CourseOrigin.COLD_START,
    )
    store.initialize_cold_start(
        user=UserProfile(education="研究生", major="计算机"), courses=[course],
        today="2026-12-13",
    )
    store.add_course(
        course_id="course_b", discipline="工程", name="课程乙", initial_rating=0,
        modules=[("mod", "其他模块")], today="2026-12-13",
    )
    return store


def test_protocol_handshake_tools_and_notifications(tmp_path: Path) -> None:
    from knowtree.mcp_server import dispatch

    store = _store(tmp_path / "data")
    initialized = dispatch(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-06-18"}})
    assert initialized["result"]["protocolVersion"] == "2025-06-18"
    assert initialized["result"]["serverInfo"]["version"]
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    assert dispatch(store, {"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
    tools = dispatch(store, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})["result"]["tools"]
    assert len(tools) == 7
    assert all(tool["annotations"]["openWorldHint"] is False for tool in tools)
    assert {tool["name"] for tool in tools} == {
        "knowtree_summary", "knowtree_get", "knowtree_search", "knowtree_update",
        "knowtree_set", "knowtree_review", "knowtree_history",
    }


def test_all_mcp_tools_and_structured_module_error(tmp_path: Path) -> None:
    from knowtree.mcp_server import _tool_result, call_tool

    store = _store(tmp_path / "data")
    assert call_tool(store, "knowtree_summary", {})["courses"]
    assert call_tool(store, "knowtree_get", {"path": "课程甲"})["node_kind"] == "course"
    store.add_course(
        course_id="course_c", discipline="工程", name="压缩课", initial_rating=0,
        modules=[{"id": "compaction", "name": "上下文压缩", "concepts": ["KV Cache compaction"]}],
        today="2026-12-13",
    )
    search = call_tool(store, "knowtree_search", {"keywords": ["上下文压缩", "compaction"]})
    assert search["count"] >= 1 and search["results"][0]["match_count"] == 2
    updates = call_tool(store, "knowtree_update", {"events": [
        {"path": "课程甲/运行时/REPL", "signal": "unfamiliar", "date": "2026-12-13"},
        {"path": "课程乙/其他模块/REPL", "signal": "unfamiliar", "date": "2026-12-13"},
    ]})
    assert updates["count"] == 2
    assert call_tool(store, "knowtree_set", {"path": "课程甲/运行时/REPL", "value": 30,
                                             "date": "2026-12-13"})["update"]["after"] == 30
    assert "items" in call_tool(store, "knowtree_review", {"date": "2026-12-13"})
    assert "summary" in call_tool(store, "knowtree_history", {"days": 7, "date": "2026-12-13"})
    error = _tool_result(store, {"name": "knowtree_update", "arguments": {"events": [
        {"path": "课程甲/拼错模块/节点", "signal": "applied", "date": "2026-12-13"}
    ]}})
    payload = error["structuredContent"]
    assert error["isError"] and payload["error"]["code"] == "ERR_MODULE_NOT_FOUND"
    assert payload["error"]["details"]["available_modules"] == ["运行时"]


def test_general_inbox_is_created_through_mcp_batch(tmp_path: Path) -> None:
    from knowtree.mcp_server import call_tool

    store = _store(tmp_path / "data")
    result = call_tool(store, "knowtree_update", {"events": [
        {"path": "通用工程基础/编程语言与运行时/REPL", "signal": "unfamiliar",
         "date": "2026-12-13"}
    ]})
    assert result["updates"][0]["resolved_path"].endswith("/REPL")
    assert store.load_course("general_foundations").modules[0].children[0].name == "REPL"


def test_mcp_null_arguments_empty_batch_and_set_nonleaf_reject(tmp_path: Path) -> None:
    from knowtree.mcp_server import _tool_result, call_tool

    store = _store(tmp_path / "data")
    null_args = _tool_result(store, {"name": "knowtree_summary", "arguments": None})
    assert not null_args["isError"]
    empty_batch = _tool_result(store, {"name": "knowtree_update", "arguments": {"events": []}})
    assert empty_batch["isError"]
    assert empty_batch["structuredContent"]["error"]["code"] == "ERR_INVALID_ARGUMENT"
    rejected = _tool_result(store, {"name": "knowtree_set", "arguments": {
        "path": "课程甲/运行时", "value": 20, "non_leaf_policy": "reject",
    }})
    assert rejected["isError"]
    assert rejected["structuredContent"]["error"]["code"] == "ERR_NON_LEAF_TARGET"


def test_stdio_subprocess_round_trip(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _store(data_dir)
    source_root = str(Path(__file__).resolve().parent.parent / "src")
    env = dict(os.environ)
    env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "knowtree.mcp_server", "--data-dir", str(data_dir)],
        input=(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
               + "\n" + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                     "params": {"name": "knowtree_summary", "arguments": {}}}) + "\n"),
        text=True, capture_output=True, env=env, check=True, timeout=5,
    )
    lines = [json.loads(line) for line in proc.stdout.splitlines()]
    assert lines[0]["result"]["serverInfo"]["name"] == "knowtree"
    assert lines[1]["result"]["structuredContent"]["courses"]
