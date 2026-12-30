"""Compare the material a person saw with the latest state of that work."""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from wade.git.delivery import changed_paths
from wade.models.recipe import DeliveryTarget, Preview
from wade.services import requirements


@dataclass(frozen=True)
class Update:
    changed: bool
    detail: str = ""

    @property
    def needs_answer(self) -> bool:
        return bool(self.detail)


def compare(before: str, after: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile="Before",
            tofile="Now",
            lineterm="",
            n=1,
        )
    )


def base_changes(root: Path, before: DeliveryTarget, after: DeliveryTarget) -> str:
    paths = changed_paths(root, before.revision, after.revision)
    changes = []
    if paths or before.base != after.base:
        changes.append(
            f"{before.base} {before.revision[:10]} → {after.base} {after.revision[:10]}\n{paths}"
        )
    if before.default_branch != after.default_branch:
        changes.append(f"Default branch {before.default_branch} → {after.default_branch}")
    if before.config != after.config:
        changes.append(
            compare(before.config.model_dump_json(indent=2), after.config.model_dump_json(indent=2))
        )
    return "\n".join(changes)


def scope_changes(before: Preview, after: Preview) -> str:
    if requirements.agreement(before) == requirements.agreement(after):
        return ""

    def brief(item: Preview) -> str:
        return "\n".join((item.task.title, item.task.body, item.plan.content if item.plan else ""))

    return "\n".join(
        filter(
            None,
            (
                compare(brief(before), brief(after)),
                requirements.changes(before.requirements, after.requirements),
            ),
        )
    )


def preview(root: Path, before: Preview, after: Preview) -> Update:
    if before == after:
        return Update(False)
    changes = (scope_changes(before, after), base_changes(root, before.target, after.target))
    return Update(True, "\n".join(filter(None, changes)))
