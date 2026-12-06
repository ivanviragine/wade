#!/usr/bin/env python3
"""Validate release metadata and the exact distributions uploaded to PyPI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"\d+\.\d+\.\d+")
PROPAGATION_ATTEMPTS = 31
PROPAGATION_DELAY = 10


class RegistryPendingError(ValueError):
    """The registry has not exposed every uploaded distribution yet."""


def project(root: Path = ROOT) -> dict[str, str]:
    data = tomllib.loads((root / "pyproject.toml").read_text())
    package = data["project"]
    scripts = package.get("scripts", {})
    command = data.get("tool", {}).get("release-checks", {}).get("primary-command")
    if command is None:
        if len(scripts) != 1:
            raise ValueError("Declare the primary release CLI when multiple entry points exist")
        command = next(iter(scripts))
    if not isinstance(command, str) or command not in scripts:
        raise ValueError("Primary release CLI must name a declared entry point")
    entry = scripts[command]
    module = entry.split(":")[0].split(".")[0]
    version = package.get("version")
    if not isinstance(version, str) or VERSION.fullmatch(version) is None:
        raise ValueError("Package version must be exactly MAJOR.MINOR.PATCH")
    return {"name": package["name"], "module": module, "command": command, "version": version}


def tag_version(tag: str) -> str:
    if not tag.startswith("v") or VERSION.fullmatch(tag[1:]) is None:
        raise ValueError("Release tag must be exactly vMAJOR.MINOR.PATCH")
    return tag[1:]


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def check(root: Path = ROOT, tag: str | None = None) -> dict[str, str]:
    info = project(root)
    version = info["version"]
    init = root / "src" / info["module"] / "__init__.py"
    matches = re.findall(r'^__version__\s*=\s*"([^"]+)"', init.read_text(), re.MULTILINE)
    lock = tomllib.loads((root / "uv.lock").read_text())
    entries = [p for p in lock.get("package", []) if p.get("name") == info["name"]]
    manifest = json.loads((root / ".release-please-manifest.json").read_text())
    if matches != [version] or len(entries) != 1 or entries[0].get("version") != version:
        raise ValueError("pyproject.toml, package __version__ and uv.lock must agree")
    if manifest != {".": version}:
        raise ValueError("Release manifest must match the package version")
    config = json.loads((root / "release-please-config.json").read_text())
    if config["packages"]["."]["package-name"] != info["name"]:
        raise ValueError("Release Please package name must match the distribution")
    if tag is not None:
        if tag_version(tag) != version:
            raise ValueError("Release tag does not match the package version")
        notes = (root / "CHANGELOG.md").read_text()
        if re.search(r"^## \[v?" + re.escape(version) + r"\]", notes, re.MULTILINE) is None:
            raise ValueError("CHANGELOG.md lacks the release version section")
        head = git(root, "rev-parse", "HEAD")
        if git(root, "status", "--porcelain"):
            raise ValueError("Release source must match the checked-out Git commit")
        if git(root, "rev-parse", "refs/tags/" + tag + "^{commit}") != head:
            raise ValueError("Release tag must point to the checked-out commit")
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", head, "origin/main"],
            cwd=root,
            check=True,
        )
        repo = os.environ.get("GITHUB_REPOSITORY")
        if repo:
            result = subprocess.run(
                ["gh", "release", "view", tag, "--repo", repo, "--json", "isDraft,targetCommitish"],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                release = json.loads(result.stdout)
                if release["isDraft"] and release["targetCommitish"] != head:
                    raise ValueError("Draft release must target the exact reviewed tag commit")
            elif "release not found" not in result.stderr.lower():
                raise RuntimeError(result.stderr.strip() or "Could not inspect release identity")
    return info


def distributions(directory: Path, info: dict[str, str]) -> dict[str, str]:
    files = sorted(directory.glob("*.whl")) + sorted(directory.glob("*.tar.gz"))
    name = re.sub(r"[-_.]+", "_", info["name"])
    expected = {
        name + "-" + info["version"] + "-py3-none-any.whl",
        name + "-" + info["version"] + ".tar.gz",
    }
    if {path.name for path in files} != expected or len(files) != 2:
        raise ValueError("Expected exactly the release's pure-Python wheel and source archive")
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def registry(info: dict[str, str]) -> dict[str, Any] | None:
    url = "https://pypi.org/pypi/" + urllib.parse.quote(info["name"], safe="")
    url += "/" + info["version"] + "/json"
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not isinstance(result, dict) or result.get("info", {}).get("version") != info["version"]:
        raise ValueError("PyPI returned unexpected release metadata")
    return result


def verify_registry(
    expected: dict[str, str], result: dict[str, Any] | None, *, require_all: bool
) -> None:
    uploaded: dict[str, str] = {}
    if result is not None:
        urls = result.get("urls")
        if not isinstance(urls, list):
            raise ValueError("PyPI omitted the release distribution list")
        for item in urls:
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                raise ValueError("PyPI returned malformed distribution metadata")
            digests = item.get("digests")
            digest = digests.get("sha256") if isinstance(digests, dict) else None
            if not isinstance(digest, str) or not digest:
                raise ValueError("PyPI omitted a distribution SHA256 digest")
            name = item["filename"]
            if name in uploaded and uploaded[name] != digest:
                raise ValueError("PyPI returned conflicting distribution hashes")
            uploaded[name] = digest
    if not set(uploaded).issubset(expected):
        raise ValueError("PyPI contains unexpected files for this release")
    for name, digest in uploaded.items():
        if expected[name] != digest:
            raise ValueError("PyPI already contains different bytes for " + name)
    if require_all and uploaded != expected:
        raise RegistryPendingError("PyPI has not exposed both verified release distributions yet")


def check_registry(directory: Path, *, require_all: bool = False) -> None:
    info = project()
    expected = distributions(directory, info)
    for attempt in range(PROPAGATION_ATTEMPTS if require_all else 1):
        try:
            verify_registry(expected, registry(info), require_all=require_all)
            return
        except RegistryPendingError:
            if attempt == PROPAGATION_ATTEMPTS - 1:
                raise
            time.sleep(PROPAGATION_DELAY)


def finalize(tag: str) -> None:
    check(tag=tag)
    repo = os.environ["GITHUB_REPOSITORY"]
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo) is None:
        raise ValueError("Invalid GitHub repository")
    result = subprocess.run(
        ["gh", "release", "view", tag, "--repo", repo, "--json", "isDraft"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        if json.loads(result.stdout)["isDraft"]:
            subprocess.run(
                ["gh", "release", "edit", tag, "--repo", repo, "--draft=false"], check=True
            )
    elif "release not found" in result.stderr.lower():
        notes = (ROOT / "CHANGELOG.md").read_text()
        section = re.search(
            r"^## \[v?" + re.escape(tag_version(tag)) + r"\].*?(?=^## |\Z)",
            notes,
            re.MULTILINE | re.DOTALL,
        )
        assert section is not None  # check() required this version's changelog section.
        subprocess.run(
            [
                "gh",
                "release",
                "create",
                tag,
                "--repo",
                repo,
                "--verify-tag",
                "--notes",
                section.group().strip(),
            ],
            check=True,
        )
    else:
        raise RuntimeError(result.stderr.strip() or "Could not inspect GitHub release")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    source = commands.add_parser("check")
    source.add_argument("--tag")
    upload = commands.add_parser("registry")
    upload.add_argument("--dist-dir", type=Path, default=Path("dist"))
    upload.add_argument("--require-all", action="store_true")
    release = commands.add_parser("finalize")
    release.add_argument("--tag", required=True)
    args = parser.parse_args()
    try:
        if args.command == "check":
            info = check(tag=args.tag)
            print("Release metadata agrees: " + info["name"] + " " + info["version"])
        elif args.command == "registry":
            check_registry(args.dist_dir, require_all=args.require_all)
            print("Registry artifact checks passed")
        else:
            finalize(args.tag)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
