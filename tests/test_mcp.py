from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from onetree.core.models import CourseOrigin, UserProfile
from onetree.core.storage import OneTreeStore
from onetree.core.templates import build_custom_course


def _store(path: Path) -> OneTreeStore:
    store = OneTreeStore(path)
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
    from onetree.mcp_server import dispatch
    store = _store(tmp_path / "data")
    initialized = dispatch(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-06-18"}})
    assert initialized["result"]["protocolVersion"] == "2025-06-18"
    assert initialized["result"]["serverInfo"]["version"]
    assert "independent Side Chats" in initialized["result"]["instructions"]
    assert "onetree_get(paths=[...])" in initialized["result"]["instructions"]
    assert "standalone concept itself" in initialized["result"]["instructions"]
    for cat in ("数学", "英语", "语文", "化学", "物理", "地理", "生物", "历史", "政治", "计算机", "电子", "经济", "哲学"):
        assert cat in initialized["result"]["instructions"]
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    assert dispatch(store, {"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
    tools = dispatch(store, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})["result"]["tools"]
    assert len(tools) == 8
    assert all(tool["annotations"]["openWorldHint"] is False for tool in tools)
    briefing_tool = next(tool for tool in tools if tool["name"] == "onetree_briefing")
    assert briefing_tool["annotations"]["readOnlyHint"] is True
    assert "onetree_briefing" in initialized["result"]["instructions"]
    assert "latest_context" in initialized["result"]["instructions"]
    assert "**第 " in initialized["result"]["instructions"]
    assert "（回忆 " in initialized["result"]["instructions"]
    review_tool = next(tool for tool in tools if tool["name"] == "onetree_review")
    assert "latest_context" in review_tool["description"]
    assert "onetree_briefing(days=7" not in initialized["result"]["instructions"]
    assert "triggering scene" in initialized["result"]["instructions"]
    assert "omit sources without extra lookups" in initialized["result"]["instructions"]
    assert "onetree_briefing(days=7" not in briefing_tool["description"]
    update_tool = next(tool for tool in tools if tool["name"] == "onetree_update")
    assert "onetree_briefing(days=7" not in update_tool["description"]
    assert "concrete triggering background" in update_tool["description"]
    assert "omit sources without extra lookups" in update_tool["description"]
    for category in ("数学", "英语", "语文", "化学", "物理", "地理", "生物", "历史", "政治", "计算机", "电子", "经济", "哲学"):
        assert category in update_tool["description"]
    from onetree.core.models import SourceKind
    source_schema = update_tool["inputSchema"]["properties"]["events"]["items"]["properties"]["sources"]
    assert source_schema["items"]["properties"]["kind"]["enum"] == [kind.value for kind in SourceKind]


def test_mcp_single_schema_batch_get_and_validation(tmp_path: Path) -> None:
    from onetree.mcp_server import _tool_result, call_tool
    store = _store(tmp_path / "data")
    summary = call_tool(store, "onetree_summary", {})
    assert summary["courses"] and all("modules" in course for course in summary["courses"])
    get = call_tool(store, "onetree_get", {"paths": ["课程甲", "课程甲/运行时/REPL"]})
    assert get["count"] == 2 and get["items"][0]["node_kind"] == "course"
    assert get["items"][1]["node_kind"] == "leaf"
    partial = call_tool(store, "onetree_get", {"paths": ["课程甲/运行时", "课程甲/坏模块"]})
    assert partial["count"] == 1 and partial["errors"][0]["code"] == "ERR_PATH_NOT_FOUND"
    error = _tool_result(store, {"name": "onetree_update", "arguments": {"events": []}})
    assert error["isError"] and "structuredContent" not in error
    assert _content_payload(error)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_null_arguments_notifications_and_set_reject(tmp_path: Path) -> None:
    from onetree.mcp_server import _tool_result, dispatch
    store = _store(tmp_path / "data")
    assert dispatch(store, {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    assert not _tool_result(store, {"name": "onetree_summary", "arguments": None})["isError"]
    rejected = _tool_result(store, {"name": "onetree_set", "arguments": {
        "path": "课程甲/运行时", "value": 20, "non_leaf_policy": "reject"}})
    assert rejected["isError"] and _content_payload(rejected)["error"]["code"] == "ERR_NON_LEAF_TARGET"
    for bad in ([], "bad", 123):
        result = dispatch(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": bad})
        assert result["error"]["code"] == -32602
    for invalid_arguments in ([], "", 0):
        result = _tool_result(store, {"name": "onetree_summary", "arguments": invalid_arguments})
        assert result["isError"]
        assert _content_payload(result)["error"]["code"] == "ERR_INVALID_ARGUMENT"
    bad_bool = _tool_result(store, {"name": "onetree_set", "arguments": {
        "path": "课程甲/运行时/REPL", "value": 10, "allow_new_module": "false"}})
    assert bad_bool["isError"]
    bad_event = _tool_result(store, {"name": "onetree_update", "arguments": {
        "events": [{"path": "课程甲/运行时/REPL", "signal": "nonsense"}]}})
    assert bad_event["isError"]


def test_mcp_history_limit_and_search_review_tools(tmp_path: Path) -> None:
    from onetree.mcp_server import _tool_result, call_tool
    store = _store(tmp_path / "data")
    store.update_node("课程甲/运行时/REPL", "applied", today="2026-12-12")
    store.update_node("课程甲/运行时/REPL", "unfamiliar", today="2026-12-13")
    history = call_tool(store, "onetree_history", {"days": 10, "limit": 1, "date": "2026-12-13"})
    assert history["summary"]["event_count"] == 1
    assert history["timeline"]
    assert call_tool(store, "onetree_search", {"keywords": ["REPL"]})["count"] >= 1
    assert "items" in call_tool(store, "onetree_review", {"date": "2026-12-14"})
    invalid_limit = _tool_result(store, {"name": "onetree_history", "arguments": {"limit": 0}})
    assert invalid_limit["isError"]


def test_mcp_review_gainable_recency_limit_exclude_and_validation(tmp_path: Path) -> None:
    from onetree.core.models import CourseOrigin
    from onetree.core.templates import build_custom_course
    from onetree.mcp_server import _tool_result, call_tool

    store = OneTreeStore(tmp_path / "review_data")
    full_course = build_custom_course(
        course_id="full_math", discipline="数学", name="全量数学", initial_rating=60,
        modules=[{"id": "m", "name": "核心", "concepts": [f"概念{i}" for i in range(1, 13)]}],
        origin=CourseOrigin.COLD_START,
    )
    ebb_course = build_custom_course(
        course_id="ebb_ai", discipline="AI", name="前沿课", initial_rating=0,
        modules=[{"id": "m", "name": "推理", "concepts": ["到期节点", "恢复节点", "未测节点"]}],
        origin=CourseOrigin.ADDED,
    )
    store.initialize_cold_start(
        user=UserProfile(education="研一", major="CS"),
        courses=[full_course, ebb_course],
        today="2026-12-01",
    )

    # 10 full_mode nodes updated on 12-01..12-10 (leaves 概念11, 概念12 untouched)
    for i in range(1, 11):
        store.update_node(
            f"全量数学/核心/概念{i}", "exposed",
            learned=f"要点{i}", insight=f"感悟{i}",
            today=f"2026-12-{i:02d}", now_iso=f"2026-12-{i:02d}T10:00:00+08:00",
        )
    # 1 cooldown_ready node with two contexts (latest: 12-15 with URL source)
    store.update_node(
        "前沿课/推理/到期节点", "exposed",
        learned="到期要点", context="旧背景",
        today="2026-12-14", now_iso="2026-12-14T12:00:00+08:00",
    )
    store.update_node(
        "前沿课/推理/到期节点", "exposed",
        context="SWE-bench 简报条目",
        sources=[{"kind": "url", "label": "SWE-bench Issue", "ref": "https://github.com/SWE-bench/SWE-bench/issues/762"}],
        today="2026-12-15", now_iso="2026-12-15T12:00:00+08:00",
    )
    # 1 recovery node (0->10->20->30 on 12-01..12-03, misconception 30->10 on 12-14 -> recovery 10->20)
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        store.update_node("前沿课/推理/恢复节点", "applied", today=d, now_iso=f"{d}T09:00:00+08:00")
    store.update_node(
        "前沿课/推理/恢复节点", "misconception", note="误区说明",
        today="2026-12-14", now_iso="2026-12-14T15:30:00+08:00",
    )

    # Default limit=10 returns 10 most recently changed out of 12 total eligible
    default_res = call_tool(store, "onetree_review", {"date": "2026-12-26"})
    assert default_res["total_eligible"] == 12
    assert default_res["count"] == 10
    assert "unlock_target_mastery" not in default_res["items"][0]
    assert [it["name"] for it in default_res["items"][:3]] == ["到期节点", "恢复节点", "概念10"]
    assert default_res["items"][0]["gain_reason"] == "cooldown_ready"
    assert default_res["items"][0]["target_mastery"] == 20
    assert default_res["items"][0]["learned_points"][0]["content"] == "到期要点"
    assert default_res["items"][0]["latest_context"] == {
        "at": "2026-12-15 12:00",
        "context": "SWE-bench 简报条目",
        "sources": [{"kind": "url", "label": "SWE-bench Issue", "ref": "https://github.com/SWE-bench/SWE-bench/issues/762"}],
    }
    assert default_res["items"][1]["gain_reason"] == "recovery"
    assert default_res["items"][1]["target_mastery"] == 20
    assert default_res["items"][1]["misconceptions"][0]["content"] == "误区说明"
    assert default_res["items"][1]["latest_context"] is None
    assert default_res["items"][2]["gain_reason"] == "full_mode"
    assert default_res["items"][2]["target_mastery"] == 70
    assert default_res["items"][2]["insights"][0]["content"] == "感悟10"

    # Temporary limit=5 returns 5 while total_eligible stays 12; next default call reverts to 10
    five_res = call_tool(store, "onetree_review", {"date": "2026-12-26", "limit": 5})
    assert five_res["total_eligible"] == 12 and five_res["count"] == 5
    reverted = call_tool(store, "onetree_review", {"date": "2026-12-26"})
    assert reverted["count"] == 10

    # exclude_paths skips non-gained items without distorting total_eligible
    excluded = call_tool(store, "onetree_review", {
        "date": "2026-12-26", "limit": 2, "exclude_paths": ["前沿课/推理/到期节点"],
    })
    assert excluded["total_eligible"] == 12
    assert [it["name"] for it in excluded["items"]] == ["恢复节点", "概念10"]

    # Committing applied today automatically removes the gained node from eligible pool
    store.update_node(
        "前沿课/推理/到期节点", "applied",
        today="2026-12-26", now_iso="2026-12-26T10:00:00+08:00",
    )
    after_apply = call_tool(store, "onetree_review", {"date": "2026-12-26"})
    assert after_apply["total_eligible"] == 11
    assert all(it["name"] != "到期节点" for it in after_apply["items"])

    # Marking a recovery node (ceiling >= 20) unfamiliar today removes it from today's queue
    # (no same-day #1 repeat loop), and surfaces it at #1 the very next day.
    store.update_node(
        "前沿课/推理/恢复节点", "unfamiliar",
        today="2026-12-26", now_iso="2026-12-26T18:29:38+08:00",
    )
    same_day = call_tool(store, "onetree_review", {"date": "2026-12-26"})
    assert same_day["total_eligible"] == 10
    assert all(it["name"] != "恢复节点" for it in same_day["items"])
    next_day = call_tool(store, "onetree_review", {"date": "2026-12-27"})
    assert next_day["items"][0]["name"] == "恢复节点"
    assert next_day["items"][0]["gain_reason"] == "recovery"

    # Invalid arguments
    for bad_limit in (0, -1, 51, "5", True):
        err = _tool_result(store, {"name": "onetree_review", "arguments": {"limit": bad_limit}})
        assert err["isError"] and _content_payload(err)["error"]["code"] == "ERR_INVALID_ARGUMENT"
    for bad_excl in ("前沿课/推理/到期节点", [123]):
        err = _tool_result(store, {"name": "onetree_review", "arguments": {"exclude_paths": bad_excl}})
        assert err["isError"] and _content_payload(err)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_briefing_tool_reads_local_snapshots_and_validates_args(tmp_path: Path) -> None:
    from onetree.briefing.feeds import save_curated_briefing
    from onetree.mcp_server import _tool_result, call_tool

    store = _store(tmp_path / "data")
    empty = call_tool(store, "onetree_briefing", {})
    assert empty["found"] is False and empty["available_dates"] == []
    assert "本地暂无前沿简报快照" in empty["markdown"]
    assert not store.briefings_dir.exists()

    from onetree.mcp_server import TOOLS
    briefing_tool = next(tool for tool in TOOLS if tool["name"] == "onetree_briefing")
    assert "verbatim" in briefing_tool["description"]
    assert "without paraphrasing" in briefing_tool["description"]

    save_curated_briefing(store.briefings_dir, {
        "date": "2026-12-25", "overview": "昨日简报", "sources_status": [],
        "items": [{
            "id": "b1", "feed_id": "ax", "feed_name": "arXiv", "channel": "arxiv",
            "title": "递归自我改进边界", "summary": "交叉复核可降低选优偏差。",
            "takeaway": "【踩坑与边界】接受后仍可能残留过拟合偏差。", "tags": ["RSI"],
        }],
    })
    save_curated_briefing(store.briefings_dir, {
        "date": "2026-12-26", "overview": "今日简报", "sources_status": [],
        "items": [{
            "id": "b2", "feed_id": "gh", "feed_name": "GitHub", "channel": "github",
            "title": "Agent 沙箱预热池", "summary": "引入 WarmPool 降低冷启动。",
            "takeaway": "【设计取舍】用常驻内存换取更低启动延迟。", "tags": ["Sandbox"],
        }],
    })

    latest = call_tool(store, "onetree_briefing", {})
    assert latest["found"] is True and latest["count"] == 1
    assert latest["reports"][0]["date"] == "2026-12-26"
    assert "sources_status" not in latest["reports"][0]
    for snippet in (
        "## 前沿简报 · 2026-12-26（精选 · 1/1 条）",
        "今日简报",
        "Agent 沙箱预热池",
        "- **内容摘要**：引入 WarmPool 降低冷启动。",
        "- **设计取舍**：用常驻内存换取更低启动延迟。",
        "`Sandbox`",
    ):
        assert snippet in latest["markdown"]
    assert latest["markdown"].index("- **内容摘要**：") < latest["markdown"].index("- **设计取舍**：")
    yesterday = call_tool(store, "onetree_briefing", {"date": "2026-12-25", "channel": "arxiv", "perspective": "boundary"})
    assert yesterday["total_items"] == 1 and yesterday["reports"][0]["items"][0]["id"] == "b1"
    assert "递归自我改进边界" in yesterday["markdown"]
    missing = call_tool(store, "onetree_briefing", {"date": "2026-12-20"})
    assert missing["found"] is False and missing["available_dates"] == ["2026-12-26", "2026-12-25"]
    assert "未找到 2026-12-20" in missing["markdown"]

    bad = _tool_result(store, {"name": "onetree_briefing", "arguments": {"date": "2026-12-26", "days": 3}})
    assert bad["isError"] and _content_payload(bad)["error"]["code"] == "ERR_INVALID_ARGUMENT"
    bad_path = _tool_result(store, {"name": "onetree_briefing", "arguments": {"date": "../feeds"}})
    assert bad_path["isError"] and _content_payload(bad_path)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_update_persists_learning_fields_and_rejects_bad_text(tmp_path: Path) -> None:
    from onetree.mcp_server import TOOLS, _tool_result, call_tool

    store = _store(tmp_path / "data")
    props = next(tool for tool in TOOLS if tool["name"] == "onetree_update")[
        "inputSchema"]["properties"]["events"]["items"]["properties"]
    assert "insight" in props and "learned" in props and "context" in props
    assert "exposed" in props["signal"]["enum"]
    assert "exposed" in props["signal"]["enum"]

    exposed = call_tool(store, "onetree_update", {"events": [{
        "path": "课程甲/运行时/新导读概念",
        "signal": "exposed",
        "learned": "论文通过外部句柄管理长上下文",
        "context": "CLM 论文：第 1 节动机与上下文文件模型导读",
    }], "date": "2026-12-14"})
    assert exposed["updates"][0]["signal"] == "exposed"
    assert exposed["updates"][0]["before"] == 0 and exposed["updates"][0]["after"] == 10
    exposed_again = call_tool(store, "onetree_update", {"events": [{
        "path": "课程甲/运行时/新导读概念",
        "signal": "exposed",
        "learned": "上下文文件支持原地改写与裁剪",
        "context": "CLM 论文：第 2 节机制细节导读",
    }], "date": "2026-12-14"})
    assert exposed_again["updates"][0]["before"] == 10 and exposed_again["updates"][0]["after"] == 10

    result = call_tool(store, "onetree_update", {"events": [{
        "path": "课程甲/运行时/REPL",
        "signal": "applied",
        "insight": "把状态隔离在子进程相当于给推理配了可回滚草稿纸",
        "learned": "REPL 会在单独进程中执行语句",
        "context": "Python 工具链",
    }], "date": "2026-12-14"})
    assert result["updates"][0]["insight"] == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert result["updates"][0]["learned"] == "REPL 会在单独进程中执行语句"
    assert result["updates"][0]["context"] == "Python 工具链"
    leaf = call_tool(store, "onetree_get", {"paths": ["课程甲/运行时/REPL"]})["items"][0]
    assert leaf["insights"][0]["content"] == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert leaf["insights"][0]["at"].startswith("2026-12-14 ")
    assert leaf["learned_points"][0]["content"] == "REPL 会在单独进程中执行语句"
    assert leaf["contexts"][0]["context"] == "Python 工具链"
    assert store.read_changelog(course_id="course_a")[-1].context == "Python 工具链"
    assert store.read_changelog(course_id="course_a")[-1].insight == "把状态隔离在子进程相当于给推理配了可回滚草稿纸"
    assert call_tool(store, "onetree_search", {"keywords": ["可回滚草稿纸"]})["results"][0]["matched_in"] == "insight"

    for field in ("note", "insight", "learned", "context"):
        invalid = _tool_result(store, {"name": "onetree_update", "arguments": {
            "events": [{"path": "课程甲/运行时/REPL", "signal": "applied", field: 7}],
        }})
        assert invalid["isError"]
        assert _content_payload(invalid)["error"]["code"] == "ERR_INVALID_ARGUMENT"


def test_mcp_sources_schema_archiving_search_and_invalid_input(tmp_path: Path) -> None:
    from onetree.mcp_server import TOOLS, _tool_result, call_tool

    store = _store(tmp_path / "data")
    source = tmp_path / "附件.pdf"
    source.write_bytes(b"attachment")
    update_tool = next(tool for tool in TOOLS if tool["name"] == "onetree_update")
    source_schema = update_tool["inputSchema"]["properties"]["events"]["items"]["properties"]["sources"]
    assert source_schema["type"] == "array"
    assert source_schema["items"]["additionalProperties"] is False

    result = call_tool(store, "onetree_update", {"events": [{
        "path": "课程甲/运行时/REPL", "signal": "applied",
        "sources": [{"ref": str(source)}, {"ref": "https://example.org/repl"}],
    }], "date": "2026-12-16"})
    assert [item["kind"] for item in result["updates"][0]["sources"]] == ["file", "url"]
    assert store.source_dir.joinpath(result["updates"][0]["sources"][0]["ref"]).is_file()
    assert store.source_dir.joinpath("2026-12", "links.md").is_file()
    for bad_source in ("javascript:alert(1)", str(tmp_path / "missing.pdf")):
        invalid = _tool_result(store, {"name": "onetree_update", "arguments": {"events": [{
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
            "name": "onetree_summary", "arguments": None}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    ]
    proc = subprocess.run([sys.executable, "-m", "onetree.mcp_server", "--data-dir", str(data_dir)],
                          input="\n".join(json.dumps(x) for x in requests) + "\n",
                          capture_output=True, text=True, cwd=project_root, check=False)
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(lines) == 3
    assert "structuredContent" not in lines[1]["result"]
    assert json.loads(lines[1]["result"]["content"][0]["text"])["courses"]
