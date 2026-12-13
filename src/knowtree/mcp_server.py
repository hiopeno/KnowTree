"""Minimal stdlib MCP server for KnowTree over newline-delimited stdio JSON-RPC."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import knowtree
from knowtree.models import Signal
from knowtree.queries import (
    build_batch_get_payload, build_get_payload, build_history_payload,
    build_search_payload, build_summary_payload,
)
from knowtree.review import build_store_review_report
from knowtree.storage import KnowTreeError, KnowTreeStore

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}


_STRING = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
TOOLS = [
    {"name": "knowtree_summary",
     "description": "Read the global L2 course overview and L3 module catalog once per session for semantic routing. Reuse existing domain-course modules first; the catalog also lists existing 其他知识 modules for fallback placement.",
     "inputSchema": _schema({"compact": _BOOL, "include_modules": _BOOL, "date": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_get",
     "description": "Read one or more course, module, or L4/L5 subtrees (use paths for cross-course batch loading).",
     "inputSchema": _schema({"path": _STRING, "paths": {"type": "array", "items": _STRING},
                             "compact": _BOOL, "depth": _INT, "full": _BOOL, "date": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_search", "description": "OR-search across course knowledge trees.",
     "inputSchema": _schema({"keywords": {"type": "array", "items": _STRING}, "limit": _INT}, ["keywords"]),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_update", "description": "Atomically record 1-3 learning signals based only on the user's own prompt. Route to existing domain courses first, sync only existing semantically equivalent nodes across courses, and use 其他知识/<module>/<concept> only when no domain course fits; reuse its listed modules or create a concise module there. Professional-course L3 modules remain locked.",
     "inputSchema": _schema({"events": {"type": "array", "items": {"type": "object",
        "properties": {"path": _STRING, "signal": {"type": "string", "enum": [s.value for s in Signal]},
                       "note": _STRING, "non_leaf_policy": {"type": "string", "enum": ["fallback", "reject"]},
                       "allow_new_module": _BOOL, "date": _STRING},
        "required": ["path", "signal"], "additionalProperties": False}}, "date": _STRING}, ["events"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "knowtree_set", "description": "Set a mastery value after an explicit learner correction.",
     "inputSchema": _schema({"path": _STRING, "value": _INT, "note": _STRING,
                              "allow_new_module": _BOOL, "non_leaf_policy": {"type": "string", "enum": ["fallback", "reject"]},
                              "date": _STRING}, ["path", "value"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "knowtree_review", "description": "List due mastery reinforcement items.",
     "inputSchema": _schema({"course": _STRING, "date": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "knowtree_history", "description": "Read recent change history.",
     "inputSchema": _schema({"days": _INT, "course": _STRING, "date": _STRING}),
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


def _error_payload(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, KnowTreeError):
        return {"ok": False, "error": {"code": exc.code, "message": str(exc),
                                         "details": exc.details}}
    code = ("ERR_INVALID_ARGUMENT" if isinstance(exc, (ValueError, TypeError, KeyError))
            else "ERR_INTERNAL")
    return {"ok": False, "error": {"code": code, "message": str(exc), "details": {}}}


def _opt_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    if key not in args or args[key] is None:
        return default
    val = args[key]
    if not isinstance(val, bool):
        raise TypeError(f"{key} must be a boolean")
    return val


def call_tool(store: KnowTreeStore, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise TypeError("tool arguments must be an object")
    if name == "knowtree_summary":
        return build_summary_payload(
            store,
            compact=_opt_bool(args, "compact", True),
            include_modules=_opt_bool(args, "include_modules", True),
            today=args.get("date"),
        )
    if name == "knowtree_get":
        has_path = "path" in args and args["path"] is not None
        has_paths = "paths" in args and args["paths"] is not None
        if has_path == has_paths:
            raise ValueError("provide exactly one of 'path' or 'paths'")
        full = _opt_bool(args, "full", False)
        if has_paths:
            compact = _opt_bool(args, "compact", not full)
            return build_batch_get_payload(
                store,
                args["paths"],
                depth=args.get("depth"),
                full=full,
                compact=compact,
                today=args.get("date"),
            )
        return build_get_payload(
            store,
            args["path"],
            depth=args.get("depth"),
            full=full,
            compact=_opt_bool(args, "compact", False),
            today=args.get("date"),
        )
    if name == "knowtree_search":
        keywords = args["keywords"]
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise TypeError("keywords must be an array of strings")
        return build_search_payload(store, keywords, limit=args.get("limit", 10))
    if name == "knowtree_update":
        events = args["events"]
        if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
            raise TypeError("events must be an array of objects")
        if not events:
            raise ValueError("events must contain at least one update")
        outcomes = store.update_batch(events, today=args.get("date"))
        return {"ok": True, "count": len(outcomes),
                "updates": [outcome.to_dict() for outcome in outcomes]}
    if name == "knowtree_set":
        outcome = store.set_node(args["path"], args["value"], note=args.get("note"),
                                 non_leaf_policy=args.get("non_leaf_policy", "fallback"),
                                 allow_new_module=args.get("allow_new_module", False),
                                 today=args.get("date"))
        return {"ok": True, "update": outcome.to_dict()}
    if name == "knowtree_review":
        report = build_store_review_report(store, today=args.get("date"),
                                           course_filter=args.get("course"))
        return report.to_dict()
    if name == "knowtree_history":
        return build_history_payload(store, days=args.get("days", 7),
                                     date=args.get("date"), course=args.get("course"))
    raise KeyError(f"Unknown KnowTree tool: {name}")


def _tool_result(store: KnowTreeStore, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    try:
        raw_args = params.get("arguments")
        result = call_tool(store, name, {} if raw_args is None else raw_args)
    except Exception as exc:  # Tool failures must not terminate the stdio server.
        result = _error_payload(exc)
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "structuredContent": result, "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "structuredContent": result, "isError": False}


def dispatch(store: KnowTreeStore, request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    request_id = request.get("id")
    if "id" not in request:
        return None
    if method == "initialize":
        params = request.get("params") or {}
        requested = params.get("protocolVersion", SUPPORTED_PROTOCOLS[0])
        version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "knowtree", "version": knowtree.__version__},
            "instructions": ("KnowTree tracks the user's personal knowledge graph in ~/.knowtree/. The user grants standing permission to read and update KnowTree on every technical, paper, or course Q&A turn (including independent Side Chats), except noise-firewall turns (pasted logs/stack traces, translation, pure formatting). Workflow: (1) call knowtree_summary(compact=true) once per session to load the global L2+L3 catalog; (2) route semantically to 1-4 relevant <course>/<module> paths and batch-load L4/L5 nodes via knowtree_get(paths=[...]); (3) commit 1-3 signals (misconception/unfamiliar/applied) based ONLY on the user's own prompt via knowtree_update and append a brief echo. Placement priority: always match existing domain courses first and never force unrelated co-occurring terms into L5 children; sync semantically equivalent existing nodes across courses in one batch; ONLY when no domain course fits, write to 其他知识/<模块名>/<知识点> (reuse existing L3 modules under 其他知识 from summary whenever possible, creating a concise new L3 only if none fits).")}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        result = _tool_result(store, request.get("params") or {})
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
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
                        help="KnowTree data directory (defaults to KNOWTREE_HOME or ~/.knowtree)")
    args = parser.parse_args(argv)
    return serve(data_dir=args.data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
