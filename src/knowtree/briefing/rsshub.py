"""Manage a local RSSHub service without importing scripts."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from knowtree import DEFAULT_RSSHUB_DIR

DEFAULT_PORT = 1200
MIN_NODE_MAJOR = 26
PID_FILENAME = ".rsshub.pid"
LOG_REL_PATH = Path("logs") / "rsshub.log"


def _parse_strict_port(raw: int | str) -> int:
    if isinstance(raw, bool):
        raise ValueError("port must be an integer between 1 and 65535")
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid port: {raw!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"port must be between 1 and 65535, got {port}")
    return port


def read_rsshub_port(rsshub_dir: Path, override_port: int | None = None) -> int:
    """从参数或 `RSSHub/.env` 读取服务端口，默认 1200。"""
    if override_port is not None:
        return _parse_strict_port(override_port)
    env_path = Path(rsshub_dir) / ".env"
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key.strip() == "PORT":
                cleaned = val.split("#", 1)[0].strip().strip("'\"")
                if cleaned:
                    return _parse_strict_port(cleaned)
    return DEFAULT_PORT


def _parse_node_major(version_output: str) -> int | None:
    text = version_output.strip().lstrip("vV")
    head = text.split(".", 1)[0]
    try:
        return int(head)
    except ValueError:
        return None


def find_node26_bin(explicit_node_bin: str | None = None) -> Path:
    """定位主版本 >= 26 的 Node 可执行文件，避免误用系统旧版 Node 24。"""
    candidates: list[Path] = []
    if explicit_node_bin:
        candidates.append(Path(explicit_node_bin).expanduser())
    else:
        for default_path in (Path("/opt/homebrew/bin/node"), Path("/usr/local/bin/node")):
            candidates.append(default_path)
        which_node = shutil.which("node")
        if which_node:
            which_path = Path(which_node)
            if which_path not in candidates:
                candidates.append(which_path)

    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen or not candidate.is_file():
            continue
        seen.add(candidate)
        proc = subprocess.run([str(candidate), "-v"], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            continue
        major = _parse_node_major(proc.stdout)
        if major is not None and major >= MIN_NODE_MAJOR:
            return candidate

    raise RuntimeError(
        f"未找到 Node >= {MIN_NODE_MAJOR}，请先运行 `brew install node pnpm`（不可使用 Node 24 默认环境）。"
    )


def is_rsshub_healthy(port: int, *, host: str = "localhost", timeout: int = 2) -> bool:
    """直连检查本地 `/healthz`（显式绕过系统代理）。"""
    url = f"http://{host}:{port}/healthz"
    request = Request(url, headers={"User-Agent": "KnowTree-RSSHub/1.0"})
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="ignore").lower()
            return getattr(resp, "status", 200) == 200 and "ok" in body
    except (URLError, TimeoutError, OSError, ValueError):
        return False


def _read_pid(pid_path: Path) -> int | None:
    if not pid_path.is_file():
        return None
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def _is_pid_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def stop_rsshub(rsshub_dir: Path, *, output_fn: Callable[[str], None] | None = None) -> bool:
    """Stop only an RSSHub process recorded in this directory's managed PID file."""
    rsshub_path = Path(rsshub_dir).expanduser()
    pid_path = rsshub_path / PID_FILENAME
    pid = _read_pid(pid_path)
    if pid is None:
        if pid_path.exists():
            pid_path.unlink(missing_ok=True)
        return False
    if not _is_pid_running(pid):
        pid_path.unlink(missing_ok=True)
        if output_fn:
            output_fn(f"后台 RSSHub 进程已退出，已清理过期 PID 文件 ({pid})。")
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        if output_fn:
            output_fn(f"停止 RSSHub 进程失败 (PID {pid})：{exc}")
        return False
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and _is_pid_running(pid):
        time.sleep(0.1)
    pid_path.unlink(missing_ok=True)
    if output_fn:
        output_fn(f"已停止后台 RSSHub 进程 (PID {pid})。")
    return True


def get_rsshub_status(rsshub_dir: Path, override_port: int | None = None) -> dict[str, Any]:
    port = read_rsshub_port(rsshub_dir, override_port)
    pid = _read_pid(Path(rsshub_dir).expanduser() / PID_FILENAME)
    managed = pid is not None and _is_pid_running(pid)
    return {"running": is_rsshub_healthy(port), "port": port,
            "pid": pid, "managed": managed}


def ensure_rsshub_running(
    rsshub_dir: Path = DEFAULT_RSSHUB_DIR,
    *,
    port: int | None = None,
    node_bin: str | None = None,
    wait_seconds: int = 15,
    output_fn: Callable[[str], None] = print,
) -> int:
    """Ensure RSSHub is available, starting a managed background process if needed."""
    rsshub_path = Path(rsshub_dir).expanduser()
    resolved_port = read_rsshub_port(rsshub_path, port)
    if is_rsshub_healthy(resolved_port):
        output_fn(f"RSSHub 已在 http://localhost:{resolved_port} 运行中。")
        return 0

    tsx_path = rsshub_path / "node_modules" / ".bin" / "tsx"
    entry_path = rsshub_path / "lib" / "index.ts"
    if not tsx_path.is_file() or not entry_path.is_file():
        output_fn(
            f"RSSHub 目录未就绪或缺少依赖（未找到 {tsx_path} 或 {entry_path}），"
            f"请先进入 {rsshub_path} 执行 `pnpm install --frozen-lockfile`。"
        )
        return 1

    try:
        node_path = find_node26_bin(node_bin)
    except RuntimeError as exc:
        output_fn(str(exc))
        return 1

    env = dict(os.environ)
    env["PATH"] = f"{node_path.parent}:{env.get('PATH', '')}" if env.get("PATH") else str(node_path.parent)
    env["NODE_ENV"] = "dev"
    env["NODE_OPTIONS"] = "--max-http-header-size=32768"
    if port is not None:
        env["PORT"] = str(resolved_port)

    cmd = [str(tsx_path), "lib/index.ts"]
    log_path = rsshub_path / LOG_REL_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path = rsshub_path / PID_FILENAME
    with log_path.open("ab") as log_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=str(rsshub_path),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_path.write_text(f"{proc.pid}\n", encoding="utf-8")

    deadline = time.monotonic() + max(1, wait_seconds)
    while time.monotonic() < deadline:
        if is_rsshub_healthy(resolved_port):
            output_fn(
                f"RSSHub 已在后台启动并就绪：http://localhost:{resolved_port} "
                f"(PID {proc.pid}，日志：{log_path})"
            )
            return 0
        if proc.poll() is not None:
            pid_path.unlink(missing_ok=True)
            output_fn(f"RSSHub 启动失败并退出（code={proc.returncode}），请查看日志：{log_path}")
            return 1
        time.sleep(0.25)

    output_fn(f"RSSHub 启动超时（{wait_seconds}s 内未响应 /healthz），请查看日志：{log_path}")
    return 1

