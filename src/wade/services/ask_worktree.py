"""Bounded, read-only evidence for a single worktree attached to a browser turn."""

from __future__ import annotations

import threading
from fnmatch import fnmatchcase
from pathlib import Path

from wade.config.loader import ConfigError
from wade.git import inspection
from wade.git.checkout import snapshot
from wade.git.delivery import primary_tip
from wade.git.repo import GitError
from wade.git.scope import visible_patch
from wade.models.activity import Exclusions, Registration
from wade.models.ask_chat import FileQuery, Page
from wade.models.config import ProviderID
from wade.models.daily import LocalWork, Work
from wade.models.defaults import CREDENTIAL
from wade.services import cockpit_actions, personal
from wade.services.project_setup import SETUP_ERRORS, preferred_settings

_CHANGED = "This worktree changed or is unavailable. Refresh Today and reopen Ask WADE."
_CHUNK = 8192
_PRIVATE = {".wade.local.yml", ".wade.yml", ".npmrc", ".netrc", ".pypirc", "id_rsa", "id_ed25519"}


def _text(data: bytes) -> str:
    return CREDENTIAL.sub("[redacted]", data.decode(errors="replace"))


def _settings(project: Registration) -> tuple[set[str], str | None]:
    # Both Tasks and Today can have a Markdown tracker, with different exclusions.
    hidden = {"ISSUES.md"}
    config = preferred_settings(project.root, project.common_dir)
    for tracker in (personal.tracker(project), config.provider if config else None):
        if tracker and tracker.name == ProviderID.MARKDOWN:
            path = (
                project.root / Path(tracker.settings.get("path", "ISSUES.md")).expanduser()
            ).resolve()
            if path.is_relative_to(project.root):
                hidden.add(path.relative_to(project.root).as_posix())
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
        self.trackers, self.base = _settings(project)
        self.hidden = self.trackers.copy()
        self.verify()
        live = snapshot(self.root)
        if live.checkout != self.checkout:
            raise ConfigError(_CHANGED)
        # A rename may have only one visible end. Do not reveal its other name or contents.
        for change in live.changes:
            if change.original_path and not (
                self.include(change.path) and self.include(change.original_path)
            ):
                self.hidden.update((change.path, change.original_path))
        self.changes = [c for c in live.changes if self.include(c.path)]
        self.partial = len(self.changes) < len(live.changes) or bool(live.omitted_paths)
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

    def verify(self) -> None:
        try:
            cockpit_actions.verify_registration(self.project)
            if (
                personal.exclusions(self.project) == self.rules
                and personal.visible_worktree(self.project, self.row.location)
                and _settings(self.project) == (self.trackers, self.base)
                and primary_tip(self.root) == self.checkout.head
            ):
                return
        except SETUP_ERRORS:
            pass
        raise ConfigError(_CHANGED)

    def include(self, name: str) -> bool:
        leaf = name.rsplit("/", 1)[-1].lower()
        return (
            name not in self.hidden
            and leaf not in _PRIVATE
            and not leaf.startswith(".env")
            and not leaf.endswith((".pem", ".key", ".p12", ".pfx"))
            and personal.included(name, self.rules)
        )

    def patches(self, path: str = "", offset: int = 0) -> dict[str, object]:
        head = self.checkout.head
        layers = {"staged": ("--cached",), "unstaged": ()}
        if self.fork and head:
            layers["committed"] = (self.fork[1], head)
        result: dict[str, object] = {}
        for layer, options in layers.items():
            try:
                names, patch, partial = visible_patch(
                    self.root, options, lambda p: (not path or p == path) and self.include(p), set()
                )
            except GitError:
                result[layer] = {"unavailable": True}
                continue
            result[layer] = {
                "paths": names,
                "patch": _text(patch[offset : offset + _CHUNK]),
                "partial": partial or len(patch) > offset + _CHUNK,
            }
        return result

    def summary(self) -> dict[str, object]:
        new = [c.path for c in self.changes if c.status == "??"]
        excerpts = {}
        remaining = _CHUNK
        for name in new[:12]:
            data = inspection.read(self.root, name, min(remaining, 2048) + 1)
            if data is None:
                self.partial = True
                continue
            size = min(remaining, 2048)
            self.partial |= len(data) > size
            excerpts[name] = _text(data[:size])
            remaining -= len(data[:size])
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
        self, requests: tuple[FileQuery, ...], cancel: threading.Event
    ) -> list[dict[str, object]]:
        self.verify()
        try:
            names = [p for p in inspection.files(self.root) if self.include(p)]
        except GitError:
            raise ConfigError(_CHANGED) from None
        results = []
        for query in requests[:4]:
            if cancel.is_set():
                raise ConfigError("Stopped.")
            result = self._query(names, query, cancel)
            results.append({"request": query.model_dump(), "result": result})
        return results

    def _query(self, names: list[str], query: FileQuery, cancel: threading.Event) -> object:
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
            return self.patches(value, start)
        if query.kind == "read":
            data = (
                inspection.read(self.root, value, _CHUNK + 1, offset=start)
                if value in names
                else None
            )
            if data is None:
                return "Unavailable"
            return {"text": _text(data[:_CHUNK]), "partial": len(data) > _CHUNK}
        matches: list[dict[str, object]] = []
        partial = False
        budget = 32 * 1024 * 1024
        needle = value.encode()
        for index in range(start, len(names)):
            if cancel.is_set():
                raise ConfigError("Stopped.")
            if len(matches) >= 24 or budget <= 0 or index - start >= 5000:
                return {"matches": matches, "partial": True, "next": index + 1}
            name = names[index]
            data = inspection.read(self.root, name, 512 * 1024)
            if data is None:
                partial = True
                continue
            budget -= len(data)
            partial |= len(data) >= 512 * 1024
            if needle not in data:
                continue
            for number, line in enumerate(data.splitlines(), 1):
                if needle in line:
                    matches.append({"path": name, "line": number, "text": _text(line)[:240]})
                    if len(matches) >= 24:
                        partial = True
                        break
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
