"""Read why GitHub's checks failed for one exact commit. Nothing here changes GitHub."""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from itertools import zip_longest
from typing import Any

from wade.models.reading import FailedCheck
from wade.utils.process import CommandError, run

_FAILED = {
    "failure": "failed",
    "timed_out": "timed out",
    "startup_failure": "could not start",
    "action_required": "needs approval on GitHub",
    "cancelled": "was cancelled",
}
_PAGE, _PAGES = 100, 10  # GitHub gives a commit's checks 100 at a time.
_LOGS = 4  # Matrix jobs mostly repeat one failure.


_COLORS = "--allow-escape-sequences"


def _get(repository: str, path: str) -> str:
    host, owner, name = repository.split("/")
    command = ["gh", "api", "--hostname", host, f"repos/{owner}/{name}/{path}"]
    try:
        return run(command, timeout=45).stdout
    except CommandError as exc:
        # Newer versions refuse a log with colors, and older ones do not know this option.
        # The excerpt removes them before anyone sees it.
        if _COLORS not in exc.stderr:
            raise
        return run([*command, _COLORS], timeout=45).stdout


def _rows(repository: str, path: str, field: str) -> list[dict[str, Any]]:
    """Every page, because the only failure can be on the last one."""
    rows: list[dict[str, Any]] = []
    try:
        for page in range(1, _PAGES + 1):
            text = _get(repository, f"{path}per_page={_PAGE}&page={page}")
            found = [dict(row) for row in json.loads(text)[field]]
            rows += found
            if len(found) < _PAGE:
                break
        return rows
    except (
        *(CommandError, subprocess.TimeoutExpired, OSError),
        *(ValueError, KeyError, TypeError),
    ) as exc:
        raise ValueError("Cannot read the failed checks from GitHub. Try again.") from exc


def _names(repository: str, head: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    runs = _rows(repository, f"commits/{head}/check-runs?filter=latest&", "check_runs")
    statuses = _rows(repository, f"commits/{head}/status?", "statuses")
    red = [row for row in runs if row.get("conclusion") in _FAILED]
    # One failure or a newer push cancels the rest. Those say nothing about this change.
    real = [row for row in red if row["conclusion"] != "cancelled"]
    return real or red, [row for row in statuses if row.get("state") in ("failure", "error")]


def attempts(rows: list[dict[str, Any]]) -> tuple[str, ...]:
    """A name for each failure in a PR's GraphQL rollup, which lists the last attempt only."""
    red = [row for row in rows if str(row.get("conclusion")).lower() in _FAILED]
    real = [row for row in red if row["conclusion"] != "CANCELLED"]
    names = [f"run {row['databaseId']}" for row in real or red]
    for row in rows:
        if row.get("state") in ("FAILURE", "ERROR"):
            names.append(f"status {row['context']} {row['createdAt']}")
    return tuple(sorted(names))


def _known(repository: str, base: str) -> set[str]:
    """Names only. Without them, the failures of this change are still worth reading."""
    try:
        runs, statuses = _names(repository, base)
    except ValueError:
        return set()
    return {str(r.get("name")) for r in runs} | {str(s.get("context")) for s in statuses}


def _log(repository: str, row: dict[str, Any]) -> str:
    """Only GitHub Actions keeps a log here. Its check and its job have the same number."""
    if (row.get("app") or {}).get("slug") != "github-actions" or row["conclusion"] == "cancelled":
        return ""
    try:
        return _get(repository, f"actions/jobs/{int(row['id'])}/logs")
    except (CommandError, subprocess.TimeoutExpired, OSError, ValueError, KeyError):
        return ""  # Logs expire, and a job that never started has none.


def failures(repository: str, head: str, base: str | None) -> tuple[FailedCheck, ...]:
    """Each check with its complete log. `base` tells which ones fail without this change."""
    runs, statuses = _names(repository, head)
    if not runs and not statuses:
        return ()
    before = _known(repository, base) if base else set()
    found = []
    with ThreadPoolExecutor(_LOGS) as pool:
        logs = list(pool.map(partial(_log, repository), runs[:_LOGS]))
    for row, log in zip_longest(runs, logs, fillvalue=""):
        assert isinstance(row, dict) and isinstance(log, str)
        output = row.get("output") or {}
        found.append(
            FailedCheck(
                name=str(row.get("name") or "Check"),
                result=_FAILED[row["conclusion"]],
                summary="\n".join(str(output[k]) for k in ("title", "summary") if output.get(k)),
                log=log,
                url=row.get("html_url") or row.get("details_url"),
                on_base=row.get("name") in before,
            )
        )
    for row in statuses:
        found.append(
            FailedCheck(
                name=str(row.get("context") or "Check"),
                result="failed",
                summary=str(row.get("description") or ""),
                url=row.get("target_url"),
                on_base=row.get("context") in before,
            )
        )
    return tuple(found)
