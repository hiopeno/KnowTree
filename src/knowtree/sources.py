"""Local, offline source archiving for conversation files and URLs."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from typing import Any, Sequence
from urllib.parse import quote, urlsplit

from knowtree.models import SourceKind, SourceRef
from knowtree.utils import format_timestamp_minute


def normalize_source_inputs(raw_sources: Any) -> list[dict[str, Any]]:
    if raw_sources is None:
        return []
    if not isinstance(raw_sources, list):
        raise TypeError("sources must be an array")
    normalized: list[dict[str, Any]] = []
    for item in raw_sources:
        if not isinstance(item, dict):
            raise TypeError("each source must be an object")
        unknown = set(item) - {"ref", "label", "kind"}
        if unknown:
            raise ValueError(f"unsupported source fields: {sorted(unknown)}")
        ref = item.get("ref")
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("source ref must be a non-empty string")
        ref = ref.strip()
        raw_kind = item.get("kind")
        if raw_kind is None:
            if re.match(r"^https?://", ref, re.IGNORECASE):
                kind = SourceKind.URL
            elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", ref):
                raise ValueError("only http(s) URLs and local file paths are accepted")
            else:
                kind = SourceKind.FILE
        else:
            kind = SourceKind(raw_kind)
        label = item.get("label")
        if label is not None and not isinstance(label, str):
            raise TypeError("source label must be a string or None")
        if label is not None:
            label = label.strip()
        if not label:
            if kind == SourceKind.FILE:
                label = Path(ref).name
            else:
                parsed = urlsplit(ref)
                label = parsed.netloc + (parsed.path or "/")
        normalized.append({"kind": kind.value, "ref": ref, "label": label})
    return normalized


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_filename(name: str) -> str:
    name = Path(name).name.strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name or name in {".", ".."}:
        raise ValueError("source filename is empty after sanitization")
    return name


@dataclass
class SourceStageSession:
    index: dict[str, Any]
    index_dirty: bool = False
    staged_files: dict[str, tuple[Path, str]] = field(default_factory=dict)
    urls: dict[str, dict[str, Any]] = field(default_factory=dict)
    refs_by_event: list[list[SourceRef]] = field(default_factory=list)
    url_keys_by_event: list[list[str]] = field(default_factory=list)


class SourceArchive:
    def __init__(self, source_dir: Path | str) -> None:
        self.source_dir = Path(source_dir).expanduser().resolve()

    @property
    def index_path(self) -> Path:
        return self.source_dir / "index.json"

    @property
    def links_path(self) -> Path:
        return self.source_dir / "links.md"

    def _load_index(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return {"schema_version": 1, "files": {}, "urls": {}}
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("invalid source archive index")
        if not isinstance(data.get("files"), dict) or not isinstance(data.get("urls"), dict):
            raise ValueError("invalid source archive index collections")
        return data

    def stage(self, raw_sources: Any, *, timestamp: str, resolved_path: str,
              session: SourceStageSession | None = None) -> tuple[list[SourceRef], SourceStageSession]:
        timestamp = format_timestamp_minute(timestamp, timestamp[:10])
        if session is None:
            session = SourceStageSession(self._load_index())
        refs: list[SourceRef] = []
        event_url_keys: list[str] = []
        for item in normalize_source_inputs(raw_sources):
            kind = SourceKind(item["kind"])
            label = item["label"]
            raw_ref = item["ref"]
            if kind == SourceKind.URL:
                ref = SourceRef(kind, label, raw_ref)
                session.index_dirty = True
                if raw_ref not in session.urls:
                    existing_url = session.index["urls"].get(raw_ref)
                    session.urls[raw_ref] = ({**existing_url, "paths": list(existing_url.get("paths", []))}
                                             if existing_url else {
                        "url": raw_ref, "label": label, "first_seen_at": timestamp,
                        "last_seen_at": timestamp, "paths": [],
                    })
                info = session.urls[raw_ref]
                info["last_seen_at"] = timestamp
                if resolved_path and resolved_path not in info["paths"]:
                    info["paths"].append(resolved_path)
                event_url_keys.append(raw_ref)
                refs.append(ref)
                continue

            source_path = Path(raw_ref).expanduser().resolve()
            if not source_path.is_file():
                raise ValueError(f"source file does not exist or is not a regular file: {raw_ref}")
            original_name = _safe_filename(source_path.name)
            digest = _hash_file(source_path)
            existing = session.index["files"].get(digest)
            if existing:
                rel_path = existing["rel_path"]
                target = (self.source_dir / PurePosixPath(rel_path)).resolve()
                if not target.is_relative_to(self.source_dir):
                    raise ValueError("indexed source path escapes source archive")
                if not target.is_file():
                    session.staged_files[digest] = (source_path, rel_path)
            elif source_path.is_relative_to(self.source_dir):
                rel_path = source_path.relative_to(self.source_dir).as_posix()
            else:
                month = timestamp[:7]
                if not re.fullmatch(r"\d{4}-\d{2}", month):
                    raise ValueError("timestamp must start with YYYY-MM")
                filename = original_name
                rel_path = f"{month}/{filename}"
                target = (self.source_dir / PurePosixPath(rel_path)).resolve()
                if not target.is_relative_to(self.source_dir):
                    raise ValueError("source destination escapes source archive")
                occupied = target.exists() or any(path == rel_path for _, path in session.staged_files.values())
                if occupied:
                    stem, suffix = target.stem, target.suffix
                    rel_path = f"{month}/{stem}__{digest[:8]}{suffix}"
                    target = (self.source_dir / PurePosixPath(rel_path)).resolve()
                    if not target.is_relative_to(self.source_dir):
                        raise ValueError("source destination escapes source archive")
                session.staged_files[digest] = (source_path, rel_path)

            if digest not in session.index["files"]:
                session.index["files"][digest] = {
                    "sha256": digest, "rel_path": rel_path, "original_name": original_name,
                    "size_bytes": source_path.stat().st_size, "first_archived_at": timestamp,
                }
                session.index_dirty = True
            refs.append(SourceRef(kind, label, rel_path, digest[:12]))

        session.refs_by_event.append(refs)
        session.url_keys_by_event.append(event_url_keys)
        return refs, session

    @staticmethod
    def bind_event_path(session: SourceStageSession, event_index: int, resolved_path: str) -> None:
        for url in session.url_keys_by_event[event_index]:
            paths = session.urls[url]["paths"]
            if resolved_path not in paths:
                paths.append(resolved_path)

    def commit(self, session: SourceStageSession) -> None:
        self.source_dir.mkdir(parents=True, exist_ok=True)
        previous_index = self.index_path.read_bytes() if self.index_path.exists() else None
        previous_links = self.links_path.read_bytes() if self.links_path.exists() else None
        created: list[Path] = []
        try:
            for source, rel_path in session.staged_files.values():
                target = (self.source_dir / PurePosixPath(rel_path)).resolve()
                if not target.is_relative_to(self.source_dir):
                    raise ValueError("source destination escapes source archive")
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
                os.close(fd)
                try:
                    shutil.copyfile(source, tmp_name)
                    os.replace(tmp_name, target)
                    created.append(target)
                finally:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
            session.index["urls"].update(session.urls)
            _atomic_json(self.index_path, session.index)
            lines = ["# KnowTree 对话网址归档", ""]
            urls = sorted(session.index["urls"].values(), key=lambda item: item["last_seen_at"], reverse=True)
            for item in urls:
                label = item["label"].replace("\r", " ").replace("\n", " ")
                label = re.sub(r"([\\\[\]])", r"\\\1", label)
                url = item["url"].replace("(", "%28").replace(")", "%29").replace(">", "%3E")
                paths = "、".join("`" + path.replace("`", "\\`") + "`" for path in item["paths"])
                lines.append(f"- [{item['last_seen_at']}] [{label}](<{url}>) — {paths}")
            _atomic_write(self.links_path, "\n".join(lines) + "\n")
        except Exception:
            for target in created:
                target.unlink(missing_ok=True)
            if previous_index is None:
                self.index_path.unlink(missing_ok=True)
            else:
                _atomic_write(self.index_path, previous_index.decode("utf-8"))
            if previous_links is None:
                self.links_path.unlink(missing_ok=True)
            else:
                _atomic_write(self.links_path, previous_links.decode("utf-8"))
            raise

    def resolve_for_dashboard(self, ref: SourceRef, *, output_dir: Path | None = None) -> dict[str, Any]:
        if ref.kind == SourceKind.URL:
            parsed = urlsplit(ref.ref)
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
                raise ValueError("unsafe URL source")
            return {"kind": "url", "label": ref.label, "ref": ref.ref, "href": ref.ref, "exists": True}
        abs_path = (self.source_dir / PurePosixPath(ref.ref)).resolve()
        if not abs_path.is_relative_to(self.source_dir):
            raise ValueError("file source ref escapes source archive")
        result = {"kind": "file", "label": ref.label, "ref": ref.ref, "href": "", "exists": abs_path.is_file()}
        if output_dir is not None and abs_path.is_relative_to(output_dir.resolve()):
            relative = os.path.relpath(abs_path, output_dir.resolve()).replace(os.sep, "/")
            result["href"] = "/".join(quote(part) for part in relative.split("/"))
        else:
            result["href"] = abs_path.as_uri()
        return result
