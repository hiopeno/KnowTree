from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from knowtree.core.models import ContextEntry, CourseOrigin, SourceKind, SourceRef, UserProfile
from knowtree.core.scoring import collect_leaves
from knowtree.core.attachments import SourceArchive, normalize_source_inputs
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_custom_course


def _store(root: Path, source_dir: Path) -> KnowTreeStore:
    store = KnowTreeStore(root, source_dir=source_dir)
    course = build_custom_course(
        course_id="source_test", discipline="计算机", name="来源测试", initial_rating=0,
        modules=[{"id": "m", "name": "模块", "concepts": ["概念", "另一个概念"]}],
        origin=CourseOrigin.COLD_START,
    )
    store.initialize_cold_start(
        UserProfile(education="研究生", major="计算机"), [course],
        today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00",
    )
    return store


def test_file_archive_monthly_sha_dedup_and_same_name_collision(tmp_path: Path) -> None:
    archive = SourceArchive(tmp_path / "archive")
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    first = incoming / "notes.pdf"
    first.write_bytes(b"first content")
    refs, session = archive.stage([{"ref": str(first)}], timestamp="2026-12-16T19:50:43+08:00",
                                  resolved_path="Course/Module/Leaf")
    assert refs[0].ref == "2026-12/notes.pdf"
    assert not archive.source_dir.exists()  # staging is read-only
    archive.commit(session)
    assert (archive.source_dir / "2026-12/notes.pdf").read_bytes() == b"first content"
    first_index = json.loads(archive.index_path.read_text(encoding="utf-8"))
    assert archive.index_path.name == ".index.json"
    assert "urls" not in first_index
    first_file = next(iter(first_index["files"].values()))
    assert first_file["first_archived_at"] == "2026-12-16 19:50"

    same = incoming / "renamed.pdf"
    same.write_bytes(b"first content")
    refs2, session2 = archive.stage([{"ref": str(same)}], timestamp="2027-01-02 09:00",
                                    resolved_path="Course/Module/Other")
    assert refs2[0].ref == "2026-12/notes.pdf"
    archive.commit(session2)
    assert len(list(archive.source_dir.rglob("*.pdf"))) == 1

    collision = incoming / "notes.pdf"
    collision.write_bytes(b"different content")
    refs3, session3 = archive.stage([{"ref": str(collision)}], timestamp="2026-12-17 12:00",
                                    resolved_path="Course/Module/Third")
    assert refs3[0].ref == f"2026-12/notes__{hashlib.sha256(b'different content').hexdigest()[:8]}.pdf"
    archive.commit(session3)
    assert len(list(archive.source_dir.rglob("*.pdf"))) == 2


def test_archive_source_dir_reuse_urls_and_links_are_idempotent(tmp_path: Path) -> None:
    archive = SourceArchive(tmp_path / "archive")
    stored = archive.source_dir / "2026-12" / "图表.png"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"image")
    refs, session = archive.stage([
        {"ref": str(stored), "label": "   "},
        {"ref": "https://example.org/paper", "label": "   "},
    ], timestamp="2026-12-16T19:50:43+08:00", resolved_path="Course/Module/Leaf")
    assert refs[0].ref == "2026-12/图表.png"
    assert refs[0].label == "图表.png"
    assert refs[1].label == "example.org/paper"
    assert session.index_dirty is True
    archive.commit(session)

    _, repeated = archive.stage([{"ref": "https://example.org/paper", "label": "Paper"}],
                                timestamp="2026-12-16T20:00:42+08:00", resolved_path="Course/Module/Leaf")
    archive.commit(repeated)
    _, other_path = archive.stage([{"ref": "https://example.org/paper", "label": "Paper"}],
                                  timestamp="2026-12-17T10:00:37+08:00", resolved_path="Other/Module/Leaf")
    archive.commit(other_path)
    assert not (archive.source_dir / "links.md").exists()
    dec_links = archive.links_path("2026-12").read_text(encoding="utf-8")
    assert dec_links.startswith("# KnowTree 对话网址归档（2026-12）")
    assert dec_links.count("https://example.org/paper") == 1
    assert "[2026-12-17 10:00]" in dec_links
    assert dec_links.count("`Course/Module/Leaf`") == 1
    assert "`Other/Module/Leaf`" in dec_links

    _, jan_session = archive.stage([{"ref": "https://example.org/paper", "label": "Paper Jan"}],
                                   timestamp="2027-01-05 09:30", resolved_path="Jan/Module/Leaf")
    archive.commit(jan_session)
    jan_links = archive.links_path("2027-01").read_text(encoding="utf-8")
    assert jan_links.startswith("# KnowTree 对话网址归档（2027-01）")
    assert "`Jan/Module/Leaf`" in jan_links
    assert "`Jan/Module/Leaf`" not in archive.links_path("2026-12").read_text(encoding="utf-8")
    index = json.loads(archive.index_path.read_text(encoding="utf-8"))
    assert "urls" not in index

    url_only = SourceArchive(tmp_path / "url_only")
    _, url_session = url_only.stage([{"ref": "https://example.org/solo", "label": "Solo"}],
                                    timestamp="2026-12-16 21:00", resolved_path="Course/Mod/Leaf")
    url_only.commit(url_session)
    assert not url_only.index_path.exists()
    assert url_only.links_path("2026-12").is_file()


def test_source_validation_rejects_bad_files_protocols_and_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        SourceRef(SourceKind.FILE, "escape", "../escape.pdf")
    with pytest.raises(ValueError):
        SourceRef(SourceKind.FILE, "absolute", "/tmp/file.pdf")
    with pytest.raises(ValueError):
        SourceRef(SourceKind.FILE, "windows", "a\\b.pdf")
    for url in ("javascript:alert(1)", "data:text/plain,x", "file:///tmp/a", "ftp://example.org/a"):
        with pytest.raises(ValueError):
            normalize_source_inputs([{"ref": url}])

    archive = SourceArchive(tmp_path / "archive")
    folder = tmp_path / "folder"
    folder.mkdir()
    for raw in (str(folder), str(tmp_path / "missing.pdf")):
        with pytest.raises(ValueError):
            archive.stage([{"ref": raw}], timestamp="2026-12-16 19:50", resolved_path="x/y/z")


def test_update_batch_source_staging_has_no_partial_writes(tmp_path: Path) -> None:
    source_dir = tmp_path / "archive"
    store = _store(tmp_path / "tree", source_dir)
    incoming = tmp_path / "paper.pdf"
    incoming.write_bytes(b"paper")

    with pytest.raises(Exception):
        store.update_batch([
            {"path": "来源测试/模块/概念", "signal": "applied", "learned": "要点",
             "sources": [{"ref": str(incoming)}]},
            {"path": "来源测试/不存在/概念", "signal": "applied"},
        ], today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00")
    assert not source_dir.exists()

    with pytest.raises(Exception):
        store.update_batch([
            {"path": "来源测试/模块/概念", "signal": "applied",
             "sources": [{"ref": "https://example.org/rollback"}]},
            {"path": "来源测试/不存在/概念", "signal": "applied"},
        ], today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00")
    assert not store.source_archive.links_path("2026-12").exists()
    assert not store.load_course("source_test").modules[0].children[0].has_history
    assert len(store.read_changelog()) == 1

    with pytest.raises(ValueError):
        store.update_batch([
            {"path": "来源测试/模块/概念", "signal": "applied",
             "sources": [{"ref": str(incoming)}]},
            {"path": "来源测试/模块/另一个概念", "signal": "applied",
             "sources": [{"ref": "javascript:alert(1)"}]},
        ], today="2026-12-16")
    assert not source_dir.exists()

    with pytest.raises(Exception):
        store.update_batch([
            {"path": "来源测试/模块/概念", "signal": "applied",
             "sources": [{"ref": "https://example.org/rollback"}]},
            {"path": "来源测试/不存在/概念", "signal": "applied"},
        ], today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00")
    assert not store.source_archive.links_path("2026-12").exists()


def test_update_merges_same_learning_entry_sources_and_round_trips(tmp_path: Path) -> None:
    source_dir = tmp_path / "archive"
    store = _store(tmp_path / "tree", source_dir)
    one = tmp_path / "one.txt"
    two = tmp_path / "two.txt"
    one.write_text("one", encoding="utf-8")
    two.write_text("two", encoding="utf-8")
    store.update_node("来源测试/模块/概念", "applied", learned="同一要点", context="背景",
                      sources=[{"ref": str(one)}], today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00")
    store.update_node("来源测试/模块/概念", "applied", learned="同一要点", context="背景",
                      sources=[{"ref": str(two)}], today="2026-12-16", now_iso="2026-12-16T20:00:00+08:00")
    reloaded = store.load_course("source_test")
    leaf = collect_leaves(reloaded.modules[0].children)[0]
    assert len(leaf.contexts) == 1
    assert [source.label for source in leaf.contexts[0].sources] == ["one.txt", "two.txt"]
    assert [source.label for source in store.read_changelog()[-1].sources] == ["two.txt"]
    source_entry = ContextEntry.from_dict(leaf.contexts[0].to_dict())
    assert source_entry == leaf.contexts[0]
    assert len(leaf.learned_points) == 1
    assert "sources" in store.update_node("来源测试/模块/另一个概念", "applied",
                                           sources=[{"ref": "https://example.org/x"}],
                                           today="2026-12-16").to_dict()


def test_update_batch_indexes_file_already_inside_source_dir(tmp_path: Path) -> None:
    source_dir = tmp_path / "archive"
    existing = source_dir / "2026-12" / "already-there.pdf"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"existing attachment")
    store = _store(tmp_path / "tree", source_dir)
    outcome = store.update_batch([{
        "path": "来源测试/模块/概念", "signal": "applied",
        "sources": [{"ref": str(existing)}],
    }], today="2026-12-16", now_iso="2026-12-16T19:50:00+08:00")[0]
    index = json.loads(store.source_archive.index_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(b"existing attachment").hexdigest()
    assert index["files"][digest]["rel_path"] == "2026-12/already-there.pdf"
    assert existing.read_bytes() == b"existing attachment"
    assert not store.source_archive.links_path("2026-12").exists()
    assert outcome.to_dict()["sources"][0]["ref"] == "2026-12/already-there.pdf"
