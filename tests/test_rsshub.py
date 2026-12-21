from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from knowtree.briefing import rsshub


def _make_rsshub(tmp_path: Path) -> Path:
    root = tmp_path / "isolated-rsshub"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "tsx").write_text("stub", encoding="utf-8")
    (root / "lib").mkdir()
    (root / "lib" / "index.ts").write_text("stub", encoding="utf-8")
    return root


def test_port_and_node_selection_are_validated_and_isolated(tmp_path: Path, monkeypatch) -> None:
    root = _make_rsshub(tmp_path)
    (root / ".env").write_text("# comment\nPORT=1300 # local\n", encoding="utf-8")
    assert rsshub.read_rsshub_port(root) == 1300
    assert rsshub.read_rsshub_port(root, 1450) == 1450
    with pytest.raises(ValueError):
        rsshub.read_rsshub_port(root, 70000)

    node = tmp_path / "node26"
    node.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(rsshub.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 0, stdout="v26.3.0", stderr=""))
    assert rsshub.find_node26_bin(str(node)) == node
    monkeypatch.setattr(rsshub.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 0, stdout="v24.9.0", stderr=""))
    with pytest.raises(RuntimeError):
        rsshub.find_node26_bin(str(node))


def test_ensure_rsshub_skips_healthy_service_and_rejects_missing_runtime(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "missing-rsshub"
    messages: list[str] = []
    monkeypatch.setattr(rsshub, "is_rsshub_healthy", lambda port: True)
    assert rsshub.ensure_rsshub_running(root, output_fn=messages.append) == 0
    assert "运行中" in messages[-1]
    monkeypatch.setattr(rsshub, "is_rsshub_healthy", lambda port: False)
    assert rsshub.ensure_rsshub_running(root, output_fn=messages.append) == 1
    assert "pnpm install" in messages[-1]


def test_ensure_rsshub_creates_managed_background_process(tmp_path: Path, monkeypatch) -> None:
    root = _make_rsshub(tmp_path)
    node = tmp_path / "node26"
    node.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(rsshub, "find_node26_bin", lambda *_: node)
    checks = iter([False, False, True])
    monkeypatch.setattr(rsshub, "is_rsshub_healthy", lambda port: next(checks, True))
    monkeypatch.setattr(rsshub.time, "sleep", lambda _: None)

    class Process:
        pid = 43210
        returncode = None
        def poll(self): return None

    captured: dict[str, object] = {}
    def popen(command, **kwargs):
        captured.update(kwargs)
        return Process()
    monkeypatch.setattr(rsshub.subprocess, "Popen", popen)
    assert rsshub.ensure_rsshub_running(root, wait_seconds=2, output_fn=lambda _: None) == 0
    assert str(node.parent) == captured["env"]["PATH"].split(":")[0]
    assert (root / rsshub.PID_FILENAME).read_text().strip() == "43210"
    assert captured["start_new_session"] is True


def test_stop_rsshub_only_stops_managed_pid_and_status_distinguishes_instances(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(rsshub.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    assert rsshub.stop_rsshub(root) is False
    assert not killed

    pidfile = root / rsshub.PID_FILENAME
    pidfile.write_text("4100", encoding="utf-8")
    monkeypatch.setattr(rsshub, "_is_pid_running", lambda pid: False)
    assert rsshub.stop_rsshub(root) is False
    assert not pidfile.exists() and not killed

    pidfile.write_text("4200", encoding="utf-8")
    alive = iter([True, False])
    monkeypatch.setattr(rsshub, "_is_pid_running", lambda pid: next(alive, False))
    monkeypatch.setattr(rsshub.time, "sleep", lambda _: None)
    assert rsshub.stop_rsshub(root) is True
    assert killed == [(4200, rsshub.signal.SIGTERM)] and not pidfile.exists()

    monkeypatch.setattr(rsshub, "is_rsshub_healthy", lambda port: True)
    pidfile.write_text("4300", encoding="utf-8")
    monkeypatch.setattr(rsshub, "_is_pid_running", lambda pid: True)
    assert rsshub.get_rsshub_status(root) == {
        "running": True, "port": rsshub.DEFAULT_PORT, "pid": 4300, "managed": True,
    }
    pidfile.unlink()
    assert rsshub.get_rsshub_status(root)["managed"] is False
    assert rsshub.get_rsshub_status(root)["running"] is True
    monkeypatch.setattr(rsshub, "is_rsshub_healthy", lambda port: False)
    status = rsshub.get_rsshub_status(root)
    assert status["running"] is False and status["pid"] is None and status["managed"] is False
