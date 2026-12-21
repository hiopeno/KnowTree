#!/usr/bin/env python3
"""Start, inspect, stop, or open the local KnowTree dashboard service."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = Path(__file__).resolve().parent
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
for path in (SRC_DIR, SCRIPTS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from knowtree import DEFAULT_RSSHUB_DIR  # noqa: E402
from knowtree.core.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.dashboard.render import open_url_in_browser  # noqa: E402
from knowtree.dashboard.server import (  # noqa: E402
    DEFAULT_PORT, check_server_health, ensure_dashboard_server, read_server_state,
    stop_dashboard_server,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="open_dashboard.py", description="启动或复用 KnowTree 本地看板服务")
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--date")
    parser.add_argument("--rsshub-dir", default=str(DEFAULT_RSSHUB_DIR))
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--stop", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None, *, output_fn: Callable[[str], None] = print,
         open_fn: Callable[[str], bool] = open_url_in_browser,
         popen_fn: Callable[..., Any] = subprocess.Popen,
         health_fn: Callable[[int], dict[str, Any] | None] = check_server_health,
         sleep_fn: Callable[[float], None] = time.sleep) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    if args.status:
        state = read_server_state(store)
        health = health_fn(state["port"]) if state else None
        if (state and health and health.get("ok") is True and health.get("pid") == state.get("pid")
                and health.get("port") == state.get("port")
                and Path(str(health.get("data_dir", ""))).resolve() == store.data_dir.resolve()):
            output_fn(f"运行中：http://127.0.0.1:{state['port']}/")
            return 0
        output_fn("看板服务未运行。")
        return 1
    if args.stop:
        stopped = stop_dashboard_server(store, health_fn=health_fn, sleep_fn=sleep_fn)
        output_fn("已停止看板服务。" if stopped else "看板服务未运行。")
        return 0 if stopped else 1
    try:
        port = ensure_dashboard_server(
            store, port=args.port, date=args.date, rsshub_dir=Path(args.rsshub_dir).expanduser(),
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


if __name__ == "__main__":
    raise SystemExit(main())
