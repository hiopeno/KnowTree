#!/usr/bin/env python3
"""Start or reuse the local KnowTree dashboard service."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Sequence
from urllib.request import ProxyHandler, Request, build_opener

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = Path(__file__).resolve().parent
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
for path in (SRC_DIR, SCRIPTS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from knowtree.dashboard.server import DEFAULT_PORT  # noqa: E402
from knowtree.core.storage import KnowTreeStore, resolve_data_dir  # noqa: E402
from knowtree.dashboard.render import open_url_in_browser  # noqa: E402

DEFAULT_RSSHUB_DIR = REPO_ROOT / "RSSHub"


def _read_state(store: KnowTreeStore) -> dict[str, Any] | None:
    try:
        raw = json.loads((store.data_dir / ".dashboard_server.json").read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) and type(raw.get("pid")) is int and type(raw.get("port")) is int else None
    except (OSError, ValueError):
        return None


def _health(port: int, *, timeout: float = 0.5) -> dict[str, Any] | None:
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(Request(f"http://127.0.0.1:{port}/healthz", headers={"Host": f"127.0.0.1:{port}"}), timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data if data.get("ok") is True else None
    except (OSError, ValueError):
        return None


def _matches_state(state: dict[str, Any] | None, health: dict[str, Any] | None) -> bool:
    return bool(state and health and health.get("ok") is True
                and health.get("pid") == state.get("pid")
                and health.get("port") == state.get("port")
                and Path(str(health.get("data_dir", ""))).resolve() == Path(str(state.get("data_dir", ""))).resolve())


def _stop(store: KnowTreeStore, *, health_fn: Callable[[int], dict[str, Any] | None] = _health,
          kill_fn: Callable[[int, int], None] = os.kill,
          sleep_fn: Callable[[float], None] = time.sleep) -> bool:
    state = _read_state(store)
    if not _matches_state(state, health_fn(state["port"]) if state else None):
        (store.data_dir / ".dashboard_server.json").unlink(missing_ok=True)
        return False
    try:
        kill_fn(state["pid"], signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and health_fn(state["port"]):
        sleep_fn(0.05)
    (store.data_dir / ".dashboard_server.json").unlink(missing_ok=True)
    return True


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
         health_fn: Callable[[int], dict[str, Any] | None] = _health,
         sleep_fn: Callable[[float], None] = time.sleep) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = KnowTreeStore(resolve_data_dir(args.data_dir))
    state_path = store.data_dir / ".dashboard_server.json"
    if args.status:
        state = _read_state(store)
        health = health_fn(state["port"]) if state else None
        if _matches_state(state, health):
            output_fn(f"运行中：http://127.0.0.1:{state['port']}/")
            return 0
        output_fn("看板服务未运行。")
        return 1
    if args.stop:
        stopped = _stop(store, health_fn=health_fn, sleep_fn=sleep_fn)
        output_fn("已停止看板服务。" if stopped else "看板服务未运行。")
        return 0 if stopped else 1
    if not 1 <= args.port <= 65535:
        output_fn("端口必须为 1..65535。")
        return 1
    if not store.is_initialized():
        output_fn("KnowTree 尚未初始化，请先运行 `python3 scripts/init_skills.py`。")
        return 1
    state = _read_state(store)
    port = args.port
    if state:
        health = health_fn(state["port"])
        if _matches_state(state, health) and Path(health.get("data_dir", "")).resolve() == store.data_dir.resolve():
            port = state["port"]
        else:
            state_path.unlink(missing_ok=True)
            state = None
    if state is None:
        log_path = store.data_dir / ".dashboard_server.log"
        with log_path.open("ab") as log_file:
            popen_fn([sys.executable, "-m", "knowtree.dashboard.server", "--data-dir", str(store.data_dir),
                      "--port", str(args.port), "--rsshub-dir", str(Path(args.rsshub_dir).expanduser()),
                      *( ["--date", args.date] if args.date else [])],
                     cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                     start_new_session=True, close_fds=True)
        deadline = time.monotonic() + 10
        health = None
        while time.monotonic() < deadline:
            state = _read_state(store)
            if state:
                health = health_fn(state["port"])
                if health:
                    port = state["port"]
                    break
            sleep_fn(0.1)
        if not health:
            output_fn(f"无法启动看板服务，请检查 {log_path}")
            return 1
    url = f"http://127.0.0.1:{port}/"
    output_fn(f"KnowTree 看板：http://127.0.0.1:{port}/")
    if not args.no_open and not open_fn(url):
        output_fn("无法自动打开浏览器，请手动访问上方地址。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
