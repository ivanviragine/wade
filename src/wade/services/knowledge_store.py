"""Locked, durable append-only event persistence shared by knowledge services."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from wade.git import knowledge as git_knowledge
from wade.models.run import Run
from wade.services.delivery import records
from wade.utils.filelock import file_lock
from wade.utils.knowledge_events import (
    canonical_json,
    decode_history,
    digest_text,
    legacy_yaml_history,
)


def history_text(root: Path, commit: str, path: str) -> str:
    text = git_knowledge.read_tree_text(root, commit, path)
    if text is not None:
        return text
    legacy = git_knowledge.read_tree_text(root, commit, str(Path(path).with_suffix(".yml")))
    if legacy is None:
        return ""
    return legacy_yaml_history(legacy)


def _check_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Knowledge history cannot follow symlinks")


def checked_history(path: Path) -> str:
    """Reject an unreadable relationship log before appending a replacement note."""
    _check_path(path)
    if not path.exists():
        legacy = path.with_suffix(".yml")
        _check_path(legacy)
        if legacy.is_file():
            legacy_yaml_history(legacy.read_text(encoding="utf-8"))
        return ""
    if not path.is_file():
        raise ValueError("Expected a regular knowledge history file")
    # Verify write access without changing the file before a linked note is added.
    with path.open("r+", encoding="utf-8") as stream:
        text = stream.read()
    decoded = decode_history(text)
    if decoded.problems:
        raise ValueError("; ".join(decoded.problems))
    return text


def append_event(
    path: Path, record: dict[str, Any], *, tracked: bool = True, run: Run | None = None
) -> bool:
    if tracked:
        from wade.services.knowledge_ownership import assert_author_path

        assert_author_path(path)
    _check_path(path)
    with file_lock(path):
        if tracked:
            from wade.services.knowledge_service import _materialize_migration_locked

            _materialize_migration_locked(path)
            text = checked_history(path)
        else:
            text = path.read_text() if path.exists() else ""
        event_id = record.get("event_id", record.get("disposition_id"))
        for line in text.splitlines():
            if not line.strip():
                continue
            prior = json.loads(line)
            if not isinstance(prior, dict):
                raise ValueError("Knowledge history records must be objects")
            if prior.get("event_id", prior.get("disposition_id")) == event_id:
                if canonical_json(prior) != canonical_json(record):
                    raise ValueError(f"Conflicting payload for durable event {event_id}")
                return False
        if run is not None:
            # The caller holds the resume lock. Retain only the exact operator edit,
            # never the worker's other changes in the same file.
            run.knowledge_receipts.add(digest_text(canonical_json(record)))
            records.save(run)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fd:
            if text and not text.endswith("\n"):
                fd.write("\n")
            fd.write(canonical_json(record) + "\n")
            fd.flush()
            os.fsync(fd.fileno())
        return True
