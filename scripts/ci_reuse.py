"""Reuse successful PR checks only for the Git tree they actually tested."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from typing import Any


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], timeout=15)


def api(path: str) -> Any:
    repo = os.environ["GITHUB_REPOSITORY"]
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"], timeout=20))


def tested(commit: str) -> bool:
    """Match a squash merge to its PR and the synthetic merge tested by Actions."""
    repo = os.environ["GITHUB_REPOSITORY"]
    matches = [
        pr
        for pr in api(f"commits/{commit}/pulls")
        if pr["merged_at"]
        and pr["merge_commit_sha"] == commit
        and pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["full_name"] == repo
        and pr["head"]["repo"]["full_name"] == repo
    ]
    if len(matches) != 1:
        return False
    pr = matches[0]
    head = pr["head"]["sha"]
    base = pr["base"]["sha"]
    if git("show", "-s", "--format=%P", commit).decode().strip() != base:
        return False
    # The Actions head SHA identifies the contributor's branch. The actual
    # checkout is GitHub's merge with the then-current base, recorded by ci.yml.
    runs = api(f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}")["workflow_runs"]
    prefix = f"CI #{pr['number']} at "
    run = next((r for r in runs if r["display_title"].startswith(prefix)), None)
    if not run or (
        run["conclusion"] != "success"
        or run["event"] != "pull_request"
        or run["path"] != ".github/workflows/ci.yml"
        or run["head_sha"] != head
        or run["head_repository"]["full_name"] != repo
    ):
        return False
    sha = run["display_title"].removeprefix(prefix)
    if not re.fullmatch("[0-9a-f]{40}", sha):
        return False
    merge = api(f"git/commits/{sha}")
    tree = git("rev-parse", commit + "^{tree}").decode().strip()
    return (
        merge["sha"] == sha
        and [p["sha"] for p in merge["parents"]] == [base, head]
        and merge["tree"]["sha"] == tree
    )


def metadata_only(base: str) -> bool:
    """Accept the five Release Please edits, including only WADE's own lock version."""
    manifest = ".release-please-manifest.json"
    fields = {
        "pyproject.toml": b'[project]\nname = "wade-cli"\nversion = "',
        "src/wade/__init__.py": b'__version__ = "',
        "uv.lock": b'[[package]]\nname = "wade-cli"\nversion = "',
    }
    paths = git("diff", "--no-renames", "--name-only", "-z", base, "HEAD").decode()
    if set(paths.removesuffix("\0").split("\0")) != {manifest, "CHANGELOG.md", *fields}:
        return False
    if git("diff", "--no-renames", "--summary", base, "HEAD"):
        return False

    def version(ref: str) -> str:
        data = git("show", f"{ref}:pyproject.toml")
        return str(tomllib.loads(data.decode())["project"]["version"])

    old, new = version(base), version("HEAD")
    if old == new or not re.fullmatch(r"\d+\.\d+\.\d+", new):
        return False
    if json.loads(git("show", f"HEAD:{manifest}")) != {".": new}:
        return False
    for path, field in fields.items():
        before = git("show", f"{base}:{path}")
        needle = field + old.encode() + b'"'
        if before.count(needle) != 1:
            return False
        if before.replace(needle, field + new.encode() + b'"') != git("show", f"HEAD:{path}"):
            return False
    return True


def reuse(phase: str) -> bool:
    try:
        if phase == "release-pr":
            base = os.environ["BASE_SHA"]
            parents = git("show", "-s", "--format=%P", "HEAD").decode().split()
            return len(parents) == 2 and parents[0] == base and metadata_only(base) and tested(base)
        if phase == "tag":
            return tested(git("rev-parse", "HEAD").decode().strip())
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        print("Unable to verify prior CI. Running all checks.", file=sys.stderr)
    return False


if __name__ == "__main__":
    verified = reuse(sys.argv[1])
    print("Verified prior CI." if verified else "Full checks required.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"reuse={str(verified).lower()}", file=output)
