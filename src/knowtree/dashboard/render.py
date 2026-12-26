"""Single-file offline dashboard rendering and browser launch helpers."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import sys
from typing import Any
import webbrowser

from knowtree.core.storage import KnowTreeStore, atomic_write_text
from knowtree.dashboard.data import build_dashboard_data

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DASHBOARD_JS_MODULES = (
    "00_core.js",
    "10_overview_tree.js",
    "20_leaf_drawer.js",
    "30_timeline_review.js",
    "40_briefing.js",
    "50_feed_manager.js",
    "90_bootstrap.js",
)


def load_dashboard_js_module(name: str) -> str:
    if name not in DASHBOARD_JS_MODULES:
        raise ValueError(f"unknown dashboard JavaScript module: {name}")
    return (ASSETS_DIR / "js" / name).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def assemble_dashboard_js() -> str:
    body = "\n".join(load_dashboard_js_module(name) for name in DASHBOARD_JS_MODULES)
    return '(function () {\n  "use strict";\n' + body + "\n})();"

@lru_cache(maxsize=1)
def load_dashboard_assets() -> tuple[str, str, str]:
    """Load packaged dashboard HTML shell, CSS, and JavaScript sources."""
    html, css = ((ASSETS_DIR / name).read_text(encoding="utf-8") for name in ("dashboard.html", "dashboard.css"))
    return html, css, assemble_dashboard_js()


def _safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for embedding inside `<script type="application/json">`."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )

def render_dashboard_html(data: dict[str, Any], *, server_config: dict[str, Any] | None = None) -> str:
    """Render the static dashboard; controls activate only with an in-memory server config."""
    html, css, js = load_dashboard_assets()
    safe_json = _safe_json_for_script(data)
    server_json = _safe_json_for_script(server_config) if server_config is not None else "null"
    return (html.replace("__KNOWTREE_STYLE_CSS__", css, 1)
            .replace("__KNOWTREE_DATA_JSON__", safe_json, 1)
            .replace("__KNOWTREE_SERVER_JSON__", server_json, 1)
            .replace("__KNOWTREE_APP_JS__", js, 1))

def export_dashboard(
    store: KnowTreeStore,
    output_path: Path | str = "dashboard.html",
    *,
    today: date | str | None = None,
    now_iso: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Build dashboard data from `store` and atomically write a standalone HTML file."""
    data = build_dashboard_data(
        store,
        today=today,
        now_iso=now_iso,
        output_dir=Path(output_path).expanduser().resolve().parent,
    )
    html = render_dashboard_html(data)
    target = Path(output_path).expanduser()
    atomic_write_text(target, html)
    return target, data

def _launch_browser(target: str) -> bool:
    if sys.platform == "darwin":
        if subprocess.run(["open", target], check=False).returncode == 0:
            return True
    elif sys.platform.startswith("linux"):
        if subprocess.run(["xdg-open", target], check=False).returncode == 0:
            return True
    return bool(webbrowser.open(target))

def open_in_browser(path: Path) -> bool:
    """Open a generated static dashboard."""
    return _launch_browser(path.resolve().as_uri())

def open_url_in_browser(url: str) -> bool:
    """Open a local dashboard HTTP URL."""
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError("dashboard browser URL must be a loopback HTTP URL")
    return _launch_browser(url)
