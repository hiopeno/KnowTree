"""Minimal stdlib MCP server for KnowTree over newline-delimited stdio JSON-RPC."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from knowtree import __version__
from knowtree.briefing.feeds import (
    BRIEFING_CHANNELS, BRIEFING_PERSPECTIVE_PREFIXES, build_briefing_payload,
)
from knowtree.setup.integrations import COMPANION_PROTOCOL_INSTRUCTIONS
from knowtree.core.models import ERR_INVALID_ARGUMENT, NonLeafPolicy, Signal, SourceKind
from knowtree.core.queries import build_get_payload, build_history_payload, build_search_payload, build_summary_payload
from knowtree.core.review import DEFAULT_REVIEW_LIMIT, build_store_review_report
from knowtree.core.storage import KnowTreeError, KnowTreeStore
from knowtree.core.attachments import normalize_source_inputs

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}

_STRING = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
TOOLS = [
    {"name": "knowtree_summary", "description": "Read the global course and module catalog once per session.",
     "inputSchema": _schema({"date": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_get", "description": "Batch-read one or more course, module, or concept paths.",
     "inputSchema": _schema({"paths": {"type": "array", "items": _STRING},
                              "depth": _INT, "full": _BOOL, "date": _STRING}, ["paths"]),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_search", "description": "OR-search node names, IDs, misconceptions, insights, learned content, and learning contexts.",
     "inputSchema": _schema({"keywords": {"type": "array", "items": _STRING}, "limit": _INT}, ["keywords"]),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_update", "description": "Atomically record 1-3 signals (misconception/unfamiliar/exposed/applied) from the user's own prompt. Use unfamiliar only when the user explicitly asks about a specific concept, and exposed when guiding through a paper section or chapter (0->10, >=10 preserved). Optional insight (≤1 sentence, high-bar) records ONLY the user's own genuine mental model, analogy, cross-concept link, or trade-off synthesis—allowed on any signal (primarily applied); leave empty for routine correct usage, and never write commentary like 'user mastered X' or restate textbook definitions. Optional learned (≤1 sentence) MUST be a context-free, standalone knowledge point (general definition, mechanism, invariant, or boundary that remains true without the current paper, section number, PPT slide, or local experiment)—never put reading progress or situational qualifiers like 'introduction states', 'local repro', or 'user asked' in learned. Strip surrounding topics ONLY for path routing and learned: put the concrete triggering background (specific paper, benchmark, or briefing item—never over-generalize it away) in optional context, and pass existing local files or triggering http(s) URLs already present in the conversation in sources (including a frontier briefing item's {ref: url, label: title} even when asking about a general term inside it; if no file or URL appears in the conversation, omit sources without extra lookups, never inventing paths or URLs). Prefer domain courses that teach the concept itself; otherwise use one of the 13 fixed L2 category courses under 其他知识 (数学/英语/语文/化学/物理/地理/生物/历史/政治/计算机/电子/经济/哲学) via <大类>/<module>/<concept>.",
     "inputSchema": _schema({"events": {"type": "array", "items": {"type": "object",
        "properties": {"path": _STRING, "signal": {"type": "string", "enum": [s.value for s in Signal]},
                       "note": _STRING, "insight": _STRING, "learned": _STRING, "context": _STRING,
                       "sources": {"type": "array", "items": {"type": "object",
                           "properties": {"ref": _STRING, "label": _STRING,
                                           "kind": {"type": "string", "enum": [kind.value for kind in SourceKind]}},
                           "required": ["ref"], "additionalProperties": False}},
                       "non_leaf_policy": {"type": "string", "enum": ["fallback", "reject"]},
                       "allow_new_module": _BOOL, "date": _STRING},
        "required": ["path", "signal"], "additionalProperties": False}}, "date": _STRING}, ["events"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "knowtree_set", "description": "Set mastery after an explicit learner correction.",
     "inputSchema": _schema({"path": _STRING, "value": _INT, "note": _STRING,
                              "allow_new_module": _BOOL, "non_leaf_policy": {"type": "string", "enum": ["fallback", "reject"]},
                              "date": _STRING}, ["path", "value"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "knowtree_review", "description": "List today's gainable knowledge nodes (measured + previously changed across cooldown_ready, recovery, and full_mode), sorted by last_seen_at descending. Returns total_eligible, count, and per-item learned_points/misconceptions/insights/latest_context (for spoiler-free recall cues) for one-by-one quizzing. Stateless default limit is 10 (1..50); pass exclude_paths to skip already-quizzed non-gained items in the same session.",
     "inputSchema": _schema({"course": _STRING, "date": _STRING, "limit": _INT,
                              "exclude_paths": {"type": "array", "items": _STRING}}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_history", "description": "Read recent change history.",
     "inputSchema": _schema({"days": _INT, "filter_date": _STRING, "date": _STRING,
                              "limit": _INT, "course": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_briefing", "description": "Read locally saved frontier briefing snapshots without fetching the network. Defaults to the latest 1 day; pass date (YYYY-MM-DD) for a specific day or days (1..14, mutually exclusive with date) for recent days, with optional channel/perspective/keyword filters and include_sources_status (default false for token efficiency). Returns structured reports plus a fixed, lossless pre-rendered markdown field—output markdown verbatim to the user without paraphrasing, summarizing, or omitting any original briefing content.",
     "inputSchema": _schema({
         "date": _STRING,
         "days": _INT,
         "channel": {"type": "string", "enum": list(BRIEFING_CHANNELS)},
         "perspective": {"type": "string", "enum": list(BRIEFING_PERSPECTIVE_PREFIXES)},
         "keyword": _STRING,
         "include_sources_status": _BOOL,
     }),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


def _error_payload(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, KnowTreeError):
        return {"ok": False, "error": {"code": exc.code, "message": str(exc), "details": exc.details}}
    code = ERR_INVALID_ARGUMENT if isinstance(exc, (ValueError, TypeError, KeyError)) else "ERR_INTERNAL"
    return {"ok": False, "error": {"code": code, "message": str(exc), "details": {}}}


def _opt_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    value = args.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise TypeError(f"{key} must be a boolean")
    return value


def call_tool(store: KnowTreeStore, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise TypeError("tool arguments must be an object")
    if name == "knowtree_summary":
        return build_summary_payload(store, today=args.get("date"))
    if name == "knowtree_get":
        return build_get_payload(store, args["paths"], depth=args.get("depth"),
                                 full=_opt_bool(args, "full", False), today=args.get("date"))
    if name == "knowtree_search":
        keywords = args["keywords"]
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise TypeError("keywords must be an array of strings")
        return build_search_payload(store, keywords, limit=args.get("limit", 10))
    if name == "knowtree_update":
        events = args["events"]
        if not isinstance(events, list) or not events:
            raise ValueError("events must be a non-empty array")
        if not all(isinstance(e, dict) and isinstance(e.get("path"), str)
                   and e.get("signal") in {signal.value for signal in Signal} for e in events):
            raise ValueError("each event requires a string path and valid signal")
        for event in events:
            _opt_bool(event, "allow_new_module", False)
            NonLeafPolicy(event.get("non_leaf_policy", "fallback"))
            for field in ("note", "insight", "learned", "context"):
                if event.get(field) is not None and not isinstance(event[field], str):
                    raise TypeError(f"{field} must be a string")
            if "sources" in event:
                event["sources"] = normalize_source_inputs(event["sources"])
        outcomes = store.update_batch(events, today=args.get("date"))
        return {"ok": True, "count": len(outcomes), "updates": [item.to_dict() for item in outcomes]}
    if name == "knowtree_set":
        outcome = store.set_node(args["path"], args["value"], note=args.get("note"),
                                 non_leaf_policy=args.get("non_leaf_policy", "fallback"),
                                 allow_new_module=_opt_bool(args, "allow_new_module", False),
                                 today=args.get("date"))
        return {"ok": True, "update": outcome.to_dict()}
    if name == "knowtree_review":
        limit = args.get("limit", DEFAULT_REVIEW_LIMIT)
        if limit is None:
            limit = DEFAULT_REVIEW_LIMIT
        exclude_paths = args.get("exclude_paths")
        if exclude_paths is not None and (
            not isinstance(exclude_paths, list)
            or not all(isinstance(p, str) for p in exclude_paths)
        ):
            raise TypeError("exclude_paths must be an array of strings")
        return build_store_review_report(
            store,
            today=args.get("date"),
            course_filter=args.get("course"),
            limit=limit,
            exclude_paths=exclude_paths,
        ).to_dict()
    if name == "knowtree_history":
        return build_history_payload(store, days=args.get("days", 7),
                                     date=args.get("date"), filter_date=args.get("filter_date"),
                                     course=args.get("course"), limit=args.get("limit"))
    if name == "knowtree_briefing":
        return build_briefing_payload(
            store.briefings_dir,
            date=args.get("date"),
            days=args.get("days"),
            channel=args.get("channel"),
            perspective=args.get("perspective"),
            keyword=args.get("keyword"),
            include_sources_status=_opt_bool(args, "include_sources_status", False),
        )
    raise KeyError(f"Unknown KnowTree tool: {name}")


def _tool_result(store: KnowTreeStore, params: dict[str, Any]) -> dict[str, Any]:
    try:
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise TypeError("tool arguments must be an object")
        result = call_tool(store, params.get("name"), arguments)
        error = False
    except Exception as exc:
        result = _error_payload(exc)
        error = True
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False,
                                                              separators=(",", ":"))}],
            "isError": error}


def dispatch(store: KnowTreeStore, request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    if "id" not in request:
        return None
    request_id = request["id"]
    params = request.get("params")
    if params is not None and not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32602, "message": "Invalid params"}}
    params = params or {}
    if method == "initialize":
        requested = params.get("protocolVersion", SUPPORTED_PROTOCOLS[0])
        version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "knowtree", "version": __version__},
            "instructions": COMPANION_PROTOCOL_INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        return {"jsonrpc": "2.0", "id": request_id, "result": _tool_result(store, params)}
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve(*, data_dir: str | None = None, stdin=None, stdout=None) -> int:
    source = stdin if stdin is not None else sys.stdin
    target = stdout if stdout is not None else sys.stdout
    store = KnowTreeStore(data_dir)
    for line in source:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                response = {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                            "error": {"code": -32600, "message": "Invalid Request"}}
            else:
                response = dispatch(store, request)
        except json.JSONDecodeError as exc:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error", "data": str(exc)}}
        if response is not None:
            target.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            target.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="knowtree-mcp")
    parser.add_argument("--data-dir", default=None,
                        help="KnowTree data directory (defaults to KNOWTREE_HOME or repo data/)")
    args = parser.parse_args(argv)
    return serve(data_dir=args.data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
