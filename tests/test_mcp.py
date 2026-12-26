from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from knowtree.core.models import CourseOrigin, UserProfile
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_custom_course


def _store(path: Path) -> KnowTreeStore:
    store = KnowTreeStore(path)
    course = build_custom_course(
        course_id="course_a", discipline="工程", name="课程甲", initial_rating=0,
        modules=[{"id": "runtime", "name": "运行时", "concepts": ["REPL"]}],
        origin=CourseOrigin.COLD_START,
    )
    store.initialize_cold_start(user=UserProfile(education="研究生", major="计算机"),
                                courses=[course], today="2026-12-13")
    store.add_course(course_id="course_b", discipline="工程", name="课程乙", initial_rating=0,
                     modules=[{"id": "mod", "name": "其他模块", "concepts": ["概念"]}],
                     today="2026-12-13")
    return store


def _content_payload(result: dict) -> dict:
    return json.loads(result["content"][0]["text"])


def test_protocol_handshake_tools_and_notifications(tmp_path: Path) -> None:
    from knowtree.mcp_server import dispatch
    store = _store(tmp_path / "data")
    initialized = dispatch(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-06-18"}})
    assert initialized["result"]["protocolVersion"] == "2025-06-18"
    assert initialized["result"]["serverInfo"]["version"]
    assert "independent Side Chats" in initialized["result"]["instructions"]
    assert "knowtree_get(paths=[...])" in initialized["result"]["instructions"]
    assert "standalone concept itself" in initialized["result"]["instructions"]
    for cat in ("数学", "英语", "语文", "化学", "物理", "地理", "生物", "历史", "政治", "计算机", "电子", "经济", "哲学"):
        assert cat in initialized["result"]["instructions"]
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    assert dispatch(store, {"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
    tools = dispatch(store, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})["result"]["tools"]
    assert len(tools) == 7
    assert all(tool["annotations"]["openWorldHint"] is False for tool in tools)
    update_tool = next(tool for tool in tools if tool["name"] == "knowtree_update")
    for category in ("数学", "英语", "语文", "化学", "物理", "地理", "生物", "历史", "政治", "计算机", "电子", "经济", "哲学"):
        assert category in update_tool["description"]
    from knowtree.core.models import SourceKind
    source_schema = update_tool["inputSchema"]["properties"]["events"]["items"]["properties"]["sources"]
    assert source_schema["items"]["properties"]["kind"]["enum"] == [kind.value for kind in SourceKind]


def test_mcp_single_schema_batch_get_and_validation(tmp_path: Path) -> None:
    from knowtree.mcp_server import _tool_result, call_tool
    store = _store(tmp_path / "data")
    summary = call_tool(store, "knowtree_summary", {})
    assert summary["courses"] and all("modules" in course for course in summary["courses"])
    get = call_tool(store, "knowtree_get", {"paths": ["课程甲", "课程甲/运行时/REPL"]})
    assert get["count"] == 2 and get["items"][0]["node_kind"] == "course"
    assert get["items"][1]["node_kind"] == "leaf"
    partial = call_tool(store, "knowtree_get", {"paths": ["课程甲/运行时", "课程甲/坏模块"]})
    assert partial["count"] == 1 and partial["errors"][0]["code"] == "ERR_PATH_NOT_FOUND"
    error = _tool_result(store, {"name": "knowtree_update", "arguments": {"events": []}})
    assert error["isError"] and "structuredContent" not in error
    assert _content_payload(error)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_null_arguments_notifications_and_set_reject(tmp_path: Path) -> None:
    from knowtree.mcp_server import _tool_result, dispatch
    store = _store(tmp_path / "data")
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    assert not _tool_result(store, {"name": "knowtree_summary", "arguments": None})["isError"]
    rejected = _tool_result(store, {"name": "knowtree_set", "arguments": {
        "path": "课程甲/运行时", "value": 20, "non_leaf_policy": "reject"}})
    assert rejected["isError"] and _content_payload(rejected)["error"]["code"] == "ERR_NON_LEAF_TARGET"
    for bad in ([], "bad", 123):
        result = dispatch(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": bad})
        assert result["error"]["code"] == -32602
    for invalid_arguments in ([], "", 0):
        result = _tool_result(store, {"name": "knowtree_summary", "arguments": invalid_arguments})
        assert result["isError"]
        assert _content_payload(result)["error"]["code"] == "ERR_INVALID_ARGUMENT"
    bad_bool = _tool_result(store, {"name": "knowtree_set", "arguments": {
        "path": "课程甲/运行时/REPL", "value": 10, "allow_new_module": "false"}})
    assert bad_bool["isError"]
    bad_event = _tool_result(store, {"name": "knowtree_update", "arguments": {
        "events": [{"path": "课程甲/运行时/REPL", "signal": "nonsense"}]}})
    assert bad_event["isError"]


def test_mcp_history_limit_and_search_review_tools(tmp_path: Path) -> None:
    from knowtree.mcp_server import _tool_result, call_tool
    store = _store(tmp_path / "data")
    store.update_node("课程甲/运行时/REPL", "applied", today="2026-12-12")
    store.update_node("课程甲/运行时/REPL", "unfamiliar", today="2026-12-13")
    history = call_tool(store, "knowtree_history", {"days": 10, "limit": 1, "date": "2026-12-13"})
    assert history["summary"]["event_count"] == 1
    assert history["timeline"]
    assert call_tool(store, "knowtree_search", {"keywords": ["REPL"]})["count"] >= 1
    assert "items" in call_tool(store, "knowtree_review", {"date": "2026-12-14"})
    invalid_limit = _tool_result(store, {"name": "knowtree_history", "arguments": {"limit": 0}})
    assert invalid_limit["isError"]


def test_mcp_update_persists_learning_fields_and_rejects_bad_text(tmp_path: Path) -> None:
    from knowtree.mcp_server import TOOLS, _tool_result, call_tool

    store = _store(tmp_path / "data")
    props = next(tool for tool in TOOLS if tool["name"] == "knowtree_update")[
        "inputSchema"]["properties"]["events"]["items"]["properties"]
    assert "insight" in props and "learned" in props and "context" in props
    assert "exposed" in props["signal"]["enum"]
    assert "exposed" in props["signal"]["enum"]

    exposed = call_tool(store, "knowtree_update", {"events": [{
        "path": "课程甲/运行时/新导读概念",
        "signal": "exposed",
        "learned": "论文通过外部句柄管理长上下文",
        "context": "CLM 论文：第 1 节动机与上下文文件模型导读",
    }], "date": "2026-12-14"})
    assert exposed["updates"][0]["signal"] == "exposed"
    assert exposed["updates"][0]["before"] == 0 and exposed["updates"][0]["after"] == 10
    exposed_again = call_tool(store, "knowtree_update", {"events": [{
        "path": "课程甲/运行时/新导读概念",
        "signal": "exposed",
        "learned": "上下文文件支持原地改写与裁剪",
        "context": "CLM 论文：第 2 节机制细节导读",
    }], "date": "2026-12-14"})
    assert exposed_again["updates"][0]["before"] == 10 and exposed_again["updates"][0]["after"] == 10

    result = call_tool(store, "knowtree_update", {"events": [{
        "path": "课程甲/运行时/REPL",
        "signal": "applied",
        "insight": "把状态隔离在子进程相当于给推理配了可回滚草稿纸",
        "learned": "REPL 会在单独进程中执行语句",
        "context": "Python 工具链",
    }], "date": "2026-12-14"})
    assert result["updates"][0]["insight"] == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert result["updates"][0]["learned"] == "REPL 会在单独进程中执行语句"
    assert result["updates"][0]["context"] == "Python 工具链"
    leaf = call_tool(store, "knowtree_get", {"paths": ["课程甲/运行时/REPL"]})["items"][0]
    assert leaf["insights"][0]["content"] == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert leaf["insights"][0]["at"].startswith("2026-12-14 ")
    assert leaf["learned_points"][0]["content"] == "REPL 会在单独进程中执行语句"
    assert leaf["contexts"][0]["context"] == "Python 工具链"
    assert store.read_changelog(course_id="course_a")[-1].context == "Python 工具链"
    assert store.read_changelog(course_id="course_a")[-1].insight == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert call_tool(store, "knowtree_search", {"keywords": ["可回滚草稿纸"]})["results"][0]["matched_in"] == "insight"

    for field in ("note", "insight", "learned", "context"):
        invalid = _tool_result(store, {"name": "knowtree_update", "arguments": {
            "events": [{"path": "课程甲/运行时/REPL", "signal": "applied", field: 7}],
        }})
        assert invalid["isError"]
        assert _content_payload(invalid)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_sources_schema_archiving_search_and_invalid_input(tmp_path: Path) -> None:
    from knowtree.mcp_server import TOOLS, _tool_result, call_tool

    store = _store(tmp_path / "data")
    source = tmp_path / "附件.pdf"
    source.write_bytes(b"attachment")
    update_tool = next(tool for tool in TOOLS if tool["name"] == "knowtree_update")
    source_schema = update_tool["inputSchema"]["properties"]["events"]["items"]["properties"]["sources"]
    assert source_schema["type"] == "array"
    assert source_schema["items"]["additionalProperties"] is False

    result = call_tool(store, "knowtree_update", {"events": [{
        "path": "课程甲/运行时/REPL", "signal": "applied",
        "sources": [{"ref": str(source)}, {"ref": "https://example.org/repl"}],
    }], "date": "2026-12-16"})
    assert [item["kind"] for item in result["updates"][0]["sources"]] == ["file", "url"]
    assert store.source_dir.joinpath(result["updates"][0]["sources"][0]["ref"]).is_file()
    assert store.source_dir.joinpath("2026-12", "links.md").is_file()
    for bad_source in ("javascript:alert(1)", str(tmp_path / "missing.pdf")):
        invalid = _tool_result(store, {"name": "knowtree_update", "arguments": {"events": [{
            "path": "课程甲/运行时/REPL", "signal": "applied", "sources": [{"ref": bad_source}],
        }]}})
        assert invalid["isError"]
        assert _content_payload(invalid)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_stdio_subprocess_round_trip(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _store(data_dir)
    project_root = Path(__file__).resolve().parent.parent
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "knowtree_summary", "arguments": None}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    ]
    proc = subprocess.run([sys.executable, "-m", "knowtree.mcp_server", "--data-dir", str(data_dir)],
                          input="\n".join(json.dumps(x) for x in requests) + "\n",
                          capture_output=True, text=True, cwd=project_root, check=False)
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(lines) == 3
    assert "structuredContent" not in lines[1]["result"]
    assert json.loads(lines[1]["result"]["content"][0]["text"])["courses"]
