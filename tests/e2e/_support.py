"""Shared helpers for deterministic E2E CLI contract tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, TypedDict

import pytest

WADE = "wade"
MAIN_BRANCH = "main"
_RUN_ENV_ALLOWLIST = (
    "HOME",
    "GH_CONFIG_DIR",
    "GH_PROMPT_DISABLED",
    "GIT_ALLOW_PROTOCOL",
    "LANG",
    "LC_ALL",
    "LOGNAME",
    "PATH",
    "PATHEXT",
    "SHELL",
    "SYSTEMROOT",
    "TEMP",
    "TERM",
    "TMP",
    "TMPDIR",
    "USER",
)


class MockGhCli(TypedDict):
    """Runtime artifacts for the stateful mock gh fixture."""

    log_file: Path
    state_file: Path
    mock_bin: Path


def _run(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 30,
    *,
    confirmed: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a wade CLI command as a subprocess."""
    run_env = {key: os.environ[key] for key in _RUN_ENV_ALLOWLIST if key in os.environ}
    run_env.update(
        {key: value for key, value in os.environ.items() if key.startswith("WADE_MOCK_")}
    )
    run_env.setdefault("LANG", "C.UTF-8")
    run_env.setdefault("LC_ALL", run_env["LANG"])
    run_env.setdefault("NO_COLOR", "1")
    run_env.setdefault("PYTHONIOENCODING", "utf-8")
    run_env.setdefault("PYTHONUTF8", "1")
    run_env.setdefault("TERM", "dumb")
    if env:
        run_env.update(env)
    command = [WADE]
    if confirmed:
        # The test-only operator imports the package from this interpreter.
        # Refuse to mix its writes with reads from a different installation.
        cli = shutil.which(WADE, path=run_env["PATH"])
        assert cli and Path(cli).resolve().parent == Path(sys.executable).parent.resolve(), (
            "Run CLI contracts from the same environment as the installed wade command."
        )
        # Emulate one terminal decision only for a disposable mock tracker.
        state_dir = Path(run_env["WADE_MOCK_GH_STATE"]).parent
        assert shutil.which("gh", path=run_env["PATH"]) == str(state_dir / "mock_bin/gh")
        command = [sys.executable, "-I", str(Path(__file__).with_name("_operator.py"))]
    return subprocess.run(
        [*command, *args],
        cwd=cwd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=run_env,
    )


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a git command."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _parse_json_output(stdout: str) -> Any:
    """Parse JSON from CLI stdout and fail if non-JSON text leaked."""
    stdout = stdout.strip()
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        pytest.fail(
            "--json output is not valid JSON (structlog may have leaked to stdout).\n"
            f"Raw stdout:\n{stdout!r}\n"
            f"JSONDecodeError: {exc}"
        )


def _read_gh_log(log_file: Path) -> list[list[str]]:
    """Parse the mock gh CLI JSONL log into a list of arg lists."""
    if not log_file.exists():
        return []
    return [json.loads(line) for line in log_file.read_text().splitlines() if line.strip()]


def _seed_mock_issue(
    state_file: Path,
    issue_number: int,
    title: str,
    body: str = "",
    issue_state: str = "OPEN",
    labels: list[str] | None = None,
) -> None:
    """Seed the mock gh state with a deterministic issue entry."""
    state_data = json.loads(state_file.read_text())
    state_data.setdefault("issues", {})
    state_data["issues"][str(issue_number)] = {
        "title": title,
        "body": body,
        "state": issue_state,
        "labels": labels or [],
    }
    state_data["next_issue"] = max(int(state_data.get("next_issue", 1)), issue_number + 1)
    state_file.write_text(json.dumps(state_data))


def _init_origin_remote(repo: Path) -> Path:
    """Create a local bare origin and push main so push-based workflows are testable."""
    remote_repo = repo.parent / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", str(remote_repo)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    _git(["remote", "add", "origin", str(remote_repo)], cwd=repo)
    _git(["push", "-u", "origin", MAIN_BRANCH], cwd=repo)
    return remote_repo
