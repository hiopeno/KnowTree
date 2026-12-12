"""Unit tests for `scripts/clean_local_data.py`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "clean_local_data.py"


def _load_clean_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("clean_local_data", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _populate_knowtree_dir(base: Path) -> None:
    (base / "courses").mkdir(parents=True, exist_ok=True)
    (base / "specs").mkdir(parents=True, exist_ok=True)
    (base / "config.json").write_text('{"schema_version":"1.0"}\n', encoding="utf-8")
    (base / "changelog.jsonl").write_text("{}\n", encoding="utf-8")
    (base / "courses" / "cs336.json").write_text("{}\n", encoding="utf-8")
    (base / "specs" / "cs336_spec.json").write_text("{}\n", encoding="utf-8")
    (base / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    # Unrelated user file must NEVER be deleted
    (base / "unrelated_note.txt").write_text("keep me", encoding="utf-8")


def test_clean_local_data_dry_run_keep_config_and_full_clean(tmp_path: Path) -> None:
    mod = _load_clean_script()

    fake_home_data = tmp_path / "home_knowtree"
    fake_workspace = tmp_path / "workspace"
    _populate_knowtree_dir(fake_home_data)
    _populate_knowtree_dir(fake_workspace / "data")
    (fake_workspace / "dashboard.html").write_text("<html></html>", encoding="utf-8")

    # 1. --dry-run deletes nothing
    out: list[str] = []
    code = mod.main(
        ["--data-dir", str(fake_home_data), "--dry-run"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert "dry-run" in "\n".join(out)
    assert (fake_home_data / "courses" / "cs336.json").exists()
    assert (fake_workspace / "dashboard.html").exists()

    # 2. Interactive cancel ('n') deletes nothing
    out.clear()
    code = mod.main(
        ["--data-dir", str(fake_home_data)],
        workspace_root=fake_workspace,
        input_fn=lambda _: "n",
        output_fn=out.append,
    )
    assert code == 0
    assert "已取消" in "\n".join(out)
    assert (fake_home_data / "config.json").exists()

    # 3. --home-only --keep-config --yes keeps config.json, unrelated files, and workspace data
    out.clear()
    code = mod.main(
        ["--home-only", "--data-dir", str(fake_home_data), "--keep-config", "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()
    assert not (fake_home_data / "courses").exists()
    assert not (fake_home_data / "changelog.jsonl").exists()
    assert not (fake_home_data / "specs").exists()
    assert not (fake_home_data / "dashboard.html").exists()
    assert (fake_workspace / "data" / "courses" / "cs336.json").exists()

    # 4. --workspace-only --yes cleans workspace data/ and dashboard.html only
    out.clear()
    code = mod.main(
        ["--workspace-only", "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_workspace / "data" / "courses").exists()
    assert not (fake_workspace / "data" / "config.json").exists()
    assert not (fake_workspace / "dashboard.html").exists()
    assert (fake_workspace / "data" / "unrelated_note.txt").exists()
    assert (fake_home_data / "config.json").exists()

    # 5. Full --yes wipes remaining config.json in fake_home_data
    out.clear()
    code = mod.main(
        ["--data-dir", str(fake_home_data), "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()
