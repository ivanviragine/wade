"""Bounded, read-only evidence for a single worktree attached to a browser turn."""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from fnmatch import fnmatchcase
from pathlib import Path

from wade.config.loader import ConfigError
from wade.git import inspection
from wade.git.checkout import snapshot
from wade.git.repo import GitError
from wade.git.scope import visible_patch
from wade.models.activity import Exclusions, Registration
from wade.models.ask_chat import FileQuery, Page
from wade.models.config import ProviderID
from wade.models.continuity import Snapshot
from wade.models.daily import LocalWork, Work
from wade.models.defaults import CREDENTIAL
from wade.services import cockpit_actions, personal
from wade.services.project_setup import SETUP_ERRORS, preferred_settings

_CHANGED = "This worktree changed or is unavailable. Refresh Today and reopen Ask WADE."
_CHUNK = 8192
_TIMEOUT = "Worktree inspection timed out. Ask about a smaller change."
_SECRET = re.compile(CREDENTIAL.pattern.encode(), re.IGNORECASE)
_PRIVATE = {".wade.local.yml", ".wade.yml", ".npmrc", ".netrc", ".pypirc", "id_rsa", "id_ed25519"}


def _mask(data: bytes, *, continued: bool = False) -> bytes:
    """Mask before slicing, preserving byte offsets for subsequent requests."""
    if continued:
        # The window can start inside a long credential. Discard the leading fragment.
        data = re.sub(rb"^\S+", lambda m: b"*" * len(m[0]), data)
    return _SECRET.sub(lambda m: b"*" * len(m[0]), data)


def _excerpt(data: bytes, start: int, size: int, *, continued: bool = False) -> str:
    masked = _mask(data, continued=continued)
    # Each page owns the characters whose first byte falls inside it.
    end = start + size
    while start < len(masked) and 0x80 <= masked[start] < 0xC0:
        start += 1
    while end < len(masked) and 0x80 <= masked[end] < 0xC0:
        end += 1
    return masked[start:end].decode(errors="replace")


def _file(root: Path, name: str, start: int, size: int) -> tuple[str, bool] | None:
    # Include context on both sides so a token split across pages is still recognized.
    offset = max(0, start - _CHUNK)
    left = start - offset
    data = inspection.read(root, name, left + size + 64, offset=offset)
    if data is None:
        return None
    return _excerpt(data, left, size, continued=bool(offset)), len(data) > left + size


def _settings(project: Registration, root: Path) -> tuple[set[str], str | None]:
    # Both Tasks and Today can have a Markdown tracker, with different exclusions.
    hidden = {"ISSUES.md"}
    config = preferred_settings(project.root, project.common_dir)
    for tracker in (personal.tracker(project), config.provider if config else None):
        if tracker and tracker.name == ProviderID.MARKDOWN:
            configured = Path(tracker.settings.get("path", "ISSUES.md")).expanduser()
            for checkout in {project.root, root}:
                path = checkout / configured
                for candidate in (path, path.resolve()):
                    if candidate.is_relative_to(checkout):
                        hidden.add(candidate.relative_to(checkout).as_posix())
    return hidden, config.project.base_branch if config else None


class Worktree:
    def __init__(
        self, project: Registration, row: LocalWork, work: Work, rules: Exclusions
    ) -> None:
        assert row.snapshot
        self.project = project
        self.row = row
        self.rules = rules
        self.checkout = row.snapshot.checkout
        self.root = self.checkout.path
        self.live = live = self._current()
        self.trackers, self.base = _settings(project, self.root)
        self.hidden = self.trackers.copy()
        base = (
            row.delivery.base
            if row.delivery
            else next((pr.base for pr in work.pulls if pr.key == row.pr), None)
        )
        self.fork = inspection.fork(
            self.checkout,
            base or self.base,
            lambda name: not any(fnmatchcase(name, pattern) for pattern in rules.branches),
        )
        # A hidden path can be renamed in the branch and again in the index.
        # A pathspec must never expose the other end as an ordinary addition.
        moves = inspection.renames(self.root, "--cached")
        if self.fork and self.checkout.head:
            moves.extend(inspection.renames(self.root, self.fork[1], self.checkout.head))
            # A delete committed on the branch can reappear as an index addition.
            moves.extend(inspection.renames(self.root, "--cached", self.fork[1]))
            # Include unstaged edits to tracked files when comparing to the same base.
            moves.extend(inspection.renames(self.root, self.fork[1]))
        moves.extend((c.original_path, c.path) for c in live.changes if c.original_path)
        aliases: dict[str, set[str]] = defaultdict(set)
        for old, new in moves:
            aliases[old].add(new)
            aliases[new].add(old)
        pending = [name for name in aliases if not self.include(name)]
        while pending:
            name = pending.pop()
            self.hidden.add(name)
            pending.extend(aliases.pop(name, set()) - self.hidden)
        self.changes = [c for c in live.changes if self.include(c.path)]
        self.partial = len(self.changes) < len(live.changes) or bool(live.omitted_paths)

    def _current(self) -> Snapshot:
        try:
            cockpit_actions.verify_registration(self.project)
            if personal.exclusions(self.project) == self.rules and personal.visible_worktree(
                self.project, self.row.location
            ):
                live = snapshot(self.root)
                if live.checkout == self.checkout:
                    return live
        except SETUP_ERRORS:
            pass
        raise ConfigError(_CHANGED)

    def verify(self) -> None:
        # A staged move from a hidden path can leave HEAD and the branch unchanged.
        if self._current().changes != self.live.changes or _settings(self.project, self.root) != (
            self.trackers,
            self.base,
        ):
            raise ConfigError(_CHANGED)

    def include(self, name: str) -> bool:
        leaf = name.rsplit("/", 1)[-1].lower()
        return (
            name not in self.hidden
            and all(name.casefold() != path.casefold() for path in self.trackers)
            and leaf not in _PRIVATE
            and not leaf.startswith(".env")
            and not leaf.endswith((".pem", ".key", ".p12", ".pfx"))
            and personal.included(name, self.rules)
        )

    def patches(
        self, path: str = "", offset: int = 0, *, deadline: float | None = None
    ) -> dict[str, object]:
        head = self.checkout.head
        layers = {"staged": ("--cached",), "unstaged": ()}
        if self.fork and head:
            layers["committed"] = (self.fork[1], head)
        left = min(offset, _CHUNK)
        result: dict[str, object] = {}
        for layer, options in layers.items():
            if deadline is not None and time.monotonic() >= deadline:
                raise ConfigError(_TIMEOUT)
            try:
                names, patch, partial = visible_patch(
                    self.root,
                    options,
                    self.include,
                    set(),
                    path=path,
                    window=(offset - left, left + _CHUNK + 64),
                    deadline=deadline,
                )
            except GitError:
                result[layer] = {"unavailable": True}
                continue
            result[layer] = {
                "paths": names,
                "patch": _excerpt(patch, left, _CHUNK, continued=offset > left),
                "partial": partial or len(patch) > left + _CHUNK,
            }
        return result

    def summary(self) -> dict[str, object]:
        new = [c.path for c in self.changes if c.status == "??"]
        excerpts = {}
        remaining = _CHUNK
        for name in new[:12]:
            part = _file(self.root, name, 0, min(remaining, 2048))
            if part is None:
                self.partial = True
                continue
            excerpts[name], partial = part
            self.partial |= partial
            remaining -= min(remaining, len(excerpts[name].encode()))
            if not remaining:
                break
        return {
            "project": self.project.alias,
            "branch": self.checkout.branch,
            "head": self.checkout.head,
            "base_ref": self.fork[0] if self.fork else None,
            "merge_base": self.fork[1] if self.fork else None,
            "status": [c.model_dump(exclude_none=True) for c in self.changes[:128]],
            "untracked": excerpts,
            "partial": self.partial or len(self.changes) > 128 or len(excerpts) < len(new),
            **self.patches(),
        }

    def inspect(
        self, requests: tuple[FileQuery, ...], cancel: threading.Event, deadline: float
    ) -> list[dict[str, object]]:
        try:
            names = [
                p
                for p in inspection.files(self.root, end=min(deadline, time.monotonic() + 10))
                if self.include(p)
            ]
        except GitError:
            raise ConfigError(_CHANGED) from None
        results = []
        for query in requests[:4]:
            if cancel.is_set():
                raise ConfigError("Stopped.")
            if time.monotonic() >= deadline:
                raise ConfigError(_TIMEOUT)
            result = self._query(names, query, cancel, deadline)
            results.append({"request": query.model_dump(), "result": result})
        if len(requests) > 4:
            results.append({"omitted": len(requests) - 4, "reason": "Four requests per batch."})
        return results

    def _query(
        self, names: list[str], query: FileQuery, cancel: threading.Event, deadline: float
    ) -> object:
        value = query.value
        start = max(0, query.start - 1)
        if len(value) > 512 or start > 100_000_000:
            return "Unavailable"
        if query.kind == "list":
            found = [p for p in names if p.startswith(value)]
            return {"paths": found[start : start + 100], "partial": len(found) > start + 100}
        if not value:
            return "Unavailable"
        if query.kind == "diff":
            return (
                self.patches(value, start, deadline=deadline)
                if self.include(value)
                else "Unavailable"
            )
        if query.kind == "read":
            part = _file(self.root, value, start, _CHUNK) if value in names else None
            if part is None:
                return "Unavailable"
            return {"text": part[0], "partial": part[1]}
        if "\n" in value or "\r" in value:
            return "Use a single line of literal text."
        matches: list[dict[str, object]] = []
        partial = False
        budget = 32 * 1024 * 1024
        needle = value.encode()
        for index in range(start, len(names)):
            if cancel.is_set():
                raise ConfigError("Stopped.")
            if time.monotonic() >= deadline:
                raise ConfigError(_TIMEOUT)
            if budget <= 0 or index - start >= 5000:
                return {"matches": matches, "partial": True, "next": index + 1}
            name = names[index]
            data = inspection.read(self.root, name, 512 * 1024)
            if data is None:
                partial = True
                continue
            budget -= len(data)
            partial |= len(data) >= 512 * 1024
            data = _mask(data)
            if needle not in data:
                continue
            for number, line in enumerate(data.splitlines(), 1):
                if needle in line:
                    text = line.decode(errors="replace")
                    left = max(0, text.find(value) - 60)
                    excerpt = ("…" if left else "") + text[left : left + 240]
                    matches.append({"path": name, "line": number, "text": excerpt})
                    if len(matches) >= 24:
                        return {
                            "matches": matches,
                            "partial": True,
                            "next": index + 2,
                            "continue_reading": name,
                            "after_line": number,
                        }
        return {"matches": matches, "partial": partial}


def attach(
    page: Page, work: Work | None, projects: dict[str, Registration], rules: dict[str, Exclusions]
) -> Worktree:
    rows = (
        [
            row
            for row in work.local
            if row.project == page.project
            and cockpit_actions.checkout_address(row) == page.checkout
        ]
        if work
        else []
    )
    if not work or len(rows) != 1 or not page.checkout:
        raise ConfigError(_CHANGED)
    row = rows[0]
    try:
        return Worktree(projects[row.project], row, work, rules[row.project])
    except (*SETUP_ERRORS, KeyError):
        raise ConfigError(_CHANGED) from None
