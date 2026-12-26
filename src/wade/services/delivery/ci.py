"""Turn a red PR into evidence that a person or a writer can use."""

from __future__ import annotations

import re

from wade.models.published import PullHealth
from wade.models.reading import FailedCheck, FailedChecks
from wade.models.run import Pull
from wade.providers import checks
from wade.services.delivery.records import DeliveryError
from wade.ui.console import literal
from wade.utils.templates import load_prompt_template

RED = ("FAILURE", "ERROR")
_KEPT = 120  # Lines of one log.
_LENGTH = 8_000
_DETAILED = 8  # Checks. Some systems pass the writer's whole text as one argument.
_STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
_STYLE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")
_RUN = "##[group]Run "
_EXIT = "##[error]Process completed with exit code"


def excerpt(log: str) -> str:
    """The command that failed and how it ended. Setup and cleanup steps say nothing."""
    lines = [_STYLE.sub("", _STAMP.sub("", line)).rstrip() for line in log.split("\n")]
    ends = [i for i, line in enumerate(lines) if line.startswith("##[error]")]
    if not ends:
        kept = lines[-_KEPT:]
    else:
        # Later steps can fail as well, because the results they upload are missing.
        end = next((i for i in ends if lines[i].startswith(_EXIT)), ends[-1]) + 1
        begin = next((i for i in range(end - 1, -1, -1) if lines[i].startswith(_RUN)), 0)
        command = lines[begin].removeprefix(_RUN) if lines[begin].startswith(_RUN) else ""
        # GitHub lists the shell and the environment of each step before its output.
        output = next((i for i in range(begin, end) if lines[i] == "##[endgroup]"), begin - 1) + 1
        first = max(output, end - _KEPT)
        gap = [f"… {first - output} earlier lines"] if first > output else []
        kept = [*([f"$ {command}"] if command else []), *gap, *lines[first:end]]
    text = "\n".join(line.replace("##[error]", "Error: ") for line in kept).strip()
    return text if len(text) <= _LENGTH else "…" + text[-_LENGTH:]


def read(pr: Pull, base: str | None) -> FailedChecks:
    found = checks.failures(pr.key.repository, pr.head, base)
    return FailedChecks(
        head=pr.head,
        checks=tuple(
            check.model_copy(
                update={
                    "log": excerpt(check.log),
                    "summary": check.summary[:2000],
                    "whole": _STYLE.sub("", f"{check.summary}\n{check.log}"),
                }
            )
            for check in found
        ),
    )


def to_fix(health: PullHealth) -> FailedChecks:
    found = read(health.pr, health.base_head) if health.checks in RED else None
    if not found or not found.checks:
        raise DeliveryError("CI reports no failure for this commit. Refresh to see the PR.")
    return found


def named(found: FailedChecks) -> str:
    """What the approval covers, one check a line."""
    return "\n".join(
        literal(f"{c.name} {c.result}" + (" · also fails on the base" if c.on_base else ""))
        for c in found.checks
    )


def _evidence(check: FailedCheck) -> str:
    parts = [f"### {check.name}", f"This check {check.result}."]
    if check.on_base:
        parts.append("It also fails on the base branch, without this change.")
    # A longer fence than any in the output, so the log cannot close it.
    for text in (check.summary, check.log):
        if text:
            fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", text)), default=0))
            parts.append(f"{fence}text\n{text}\n{fence}")
    return "\n\n".join(parts)


def instructions(found: FailedChecks, request: str | None = None) -> str:
    parts = [_evidence(check) for check in found.checks[:_DETAILED]]
    if rest := found.checks[_DETAILED:]:
        parts.append("These failed as well: " + ", ".join(check.name for check in rest))
    if request and request.strip():
        asked = "The developer read these failures and asks for this:"
        parts.insert(0, f"{asked}\n\n{request.strip()}")
    return load_prompt_template("delivery-ci.md").format(head=found.head, checks="\n\n".join(parts))
