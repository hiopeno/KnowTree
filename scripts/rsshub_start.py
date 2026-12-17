#!/usr/bin/env python3
"""启动与管理本地独立的 RSSHub 服务（自动隔离 Node 26 与绕过系统代理检查）。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Callable, Sequence
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
if sys.version_info < (3, 11) and VENV_PYTHON.exists():
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

DEFAULT_RSSHUB_DIR = REPO_ROOT / "RSSHub"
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


def stop_rsshub(rsshub_dir: Path, *, output_fn: Callable[[str], None] = print) -> int:
    """停止由本脚本 `--daemon` 启动的后台 RSSHub 进程。"""
    rsshub_path = Path(rsshub_dir).expanduser()
    pid_path = rsshub_path / PID_FILENAME
    pid = _read_pid(pid_path)
    if pid is None:
        output_fn("未找到后台 RSSHub PID 文件（可能未通过 `--daemon` 启动或已停止）。")
        return 0
    if not _is_pid_running(pid):
        pid_path.unlink(missing_ok=True)
        output_fn(f"后台 RSSHub 进程已退出，已清理过期 PID 文件 ({pid})。")
        return 0
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        output_fn(f"停止 RSSHub 进程失败 (PID {pid})：{exc}")
        return 1
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and _is_pid_running(pid):
        time.sleep(0.1)
    pid_path.unlink(missing_ok=True)
    output_fn(f"已停止后台 RSSHub 进程 (PID {pid})。")
    return 0


def ensure_rsshub_running(
    rsshub_dir: Path = DEFAULT_RSSHUB_DIR,
    *,
    port: int | None = None,
    node_bin: str | None = None,
    daemon: bool = False,
    wait_seconds: int = 15,
    output_fn: Callable[[str], None] = print,
) -> int:
    """确保本地 RSSHub 可用；若已在运行直接幂等返回，否则按前台或后台方式启动。"""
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
    if not daemon:
        output_fn(f"正在前台启动 RSSHub（http://localhost:{resolved_port}，Node: {node_path}），按 Ctrl+C 退出...")
        try:
            proc = subprocess.run(cmd, cwd=str(rsshub_path), env=env, check=False)
            return int(proc.returncode)
        except KeyboardInterrupt:
            output_fn("RSSHub 已停止。")
            return 0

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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rsshub_start.py", description="启动或检查本地 RSSHub 服务")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-d", "--daemon", action="store_true", help="后台常驻启动并等待 /healthz 就绪")
    mode.add_argument("--status", action="store_true", help="仅检查本地 RSSHub 运行状态")
    mode.add_argument("--stop", action="store_true", help="停止由 --daemon 启动的后台进程")
    parser.add_argument("--rsshub-dir", default=str(DEFAULT_RSSHUB_DIR), help="RSSHub 目录路径")
    parser.add_argument("--port", type=int, default=None, help="覆盖端口（默认读 RSSHub/.env 或 1200）")
    parser.add_argument("--node-bin", default=None, help="显式指定 Node >= 26 可执行文件路径")
    parser.add_argument("--wait", type=int, default=15, help="后台启动健康检查等待秒数（默认 15）")
    return parser


def main(argv: Sequence[str] | None = None, *, output_fn: Callable[[str], None] = print) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    rsshub_dir = Path(args.rsshub_dir).expanduser()
    try:
        resolved_port = read_rsshub_port(rsshub_dir, args.port)
    except ValueError as exc:
        output_fn(f"参数错误：{exc}")
        return 1

    if args.status:
        if is_rsshub_healthy(resolved_port):
            pid = _read_pid(rsshub_dir / PID_FILENAME)
            pid_hint = f" (PID {pid})" if pid and _is_pid_running(pid) else ""
            output_fn(f"RSSHub 运行中：http://localhost:{resolved_port}{pid_hint}")
            return 0
        output_fn(f"RSSHub 未运行：http://localhost:{resolved_port}")
        return 1

    if args.stop:
        return stop_rsshub(rsshub_dir, output_fn=output_fn)

    return ensure_rsshub_running(
        rsshub_dir,
        port=args.port,
        node_bin=args.node_bin,
        daemon=args.daemon,
        wait_seconds=args.wait,
        output_fn=output_fn,
    )


if __name__ == "__main__":
    raise SystemExit(main())
