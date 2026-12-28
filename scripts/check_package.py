#!/usr/bin/env python3
"""Build once, inspect wheel/sdist contents, and clean-install both distributions."""

from __future__ import annotations

import argparse
import email
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

from release import PROPAGATION_ATTEMPTS, PROPAGATION_DELAY, ROOT, distributions, project


def run(*args: str, cwd: Path = ROOT, env: dict[str, str] | None = None) -> str:
    return subprocess.check_output(args, cwd=cwd, env=env, text=True).strip()


def install_public(info: dict[str, str], environment: Path, scratch: Path) -> None:
    """Allow the simple index to catch up with the already verified PyPI upload."""
    requirement = info["name"] + "==" + info["version"]
    command = [
        "uv",
        "pip",
        "install",
        "--python",
        str(environment / "bin" / "python"),
        "--index-url",
        "https://pypi.org/simple",
        "--refresh-package",
        info["name"],
        requirement,
    ]
    for attempt in range(PROPAGATION_ATTEMPTS):
        result = subprocess.run(command, cwd=scratch, capture_output=True, text=True)
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        if result.returncode == 0:
            return
        # uv has no structured signal for a missing index version. Bound the
        # install retries without depending on its diagnostic wording. The
        # final installation failure and subsequent CLI checks still stop.
        if attempt == PROPAGATION_ATTEMPTS - 1:
            result.check_returncode()
        print("Public install failed; retrying after a short propagation delay...")
        time.sleep(PROPAGATION_DELAY)


def check_installed(
    info: dict[str, str], environment: Path, scratch: Path, env: dict[str, str]
) -> None:
    """Check the installed distribution and module without requiring a version flag."""
    code = (
        "import importlib, importlib.metadata, sys; "
        "actual = (importlib.metadata.version(sys.argv[1]), "
        "importlib.import_module(sys.argv[2]).__version__); "
        "expected = (sys.argv[3],) * 2; assert actual == expected, (actual, expected)"
    )
    run(
        str(environment / "bin" / "python"),
        "-c",
        code,
        info["name"],
        info["module"],
        info["version"],
        cwd=scratch,
        env=env,
    )
    entries = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    for command in entries:
        run(str(environment / "bin" / command), "--help", cwd=scratch, env=env)


def inspect(directory: Path, *, root: Path = ROOT) -> None:
    info = project(root)
    distributions(directory, info)
    module = info["module"]
    source = root / "src" / module
    required = {
        str(path.relative_to(root / "src")): path.read_bytes()
        for path in source.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix in {".py", ".json", ".yaml", ".yml", ".md", ".txt", ".toml"}
    }
    resources = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in (root / "templates").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }
    resources["assets/wade.png"] = (root / "assets/wade.png").read_bytes()
    wheel = next(directory.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        metadata = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata) != 1:
            raise ValueError("Wheel must contain one distribution metadata file")
        parsed = email.message_from_bytes(archive.read(metadata[0]))
        if parsed["Name"] != info["name"] or parsed["Version"] != info["version"]:
            raise ValueError("Wheel metadata differs from the source release")
        for name, payload in required.items():
            if archive.read(name) != payload:
                raise ValueError("Wheel is missing or changed source data: " + name)
        for name, payload in resources.items():
            if archive.read(module + "/" + name) != payload:
                raise ValueError("Wheel is missing or changed resource: " + name)
    with tarfile.open(next(directory.glob("*.tar.gz")), "r:gz") as archive:
        prefix = archive.getmembers()[0].name.split("/")[0]
        metadata_file = archive.extractfile(prefix + "/PKG-INFO")
        if metadata_file is None:
            raise ValueError("Source archive lacks distribution metadata")
        parsed = email.message_from_bytes(metadata_file.read())
        if parsed["Name"] != info["name"] or parsed["Version"] != info["version"]:
            raise ValueError("Source archive metadata differs from the release")
        pyproject = archive.extractfile(prefix + "/pyproject.toml")
        if pyproject is None or pyproject.read() != (root / "pyproject.toml").read_bytes():
            raise ValueError("Source archive changed the reviewed project metadata")
        for name, payload in required.items():
            member = archive.extractfile(prefix + "/src/" + name)
            if member is None or member.read() != payload:
                raise ValueError("Source archive is missing or changed source data: " + name)
        for name, payload in resources.items():
            member = archive.extractfile(prefix + "/" + name)
            if member is None or member.read() != payload:
                raise ValueError("Source archive is missing or changed resource: " + name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--published", action="store_true")
    args = parser.parse_args()
    info = project()
    with tempfile.TemporaryDirectory(prefix="release-package-") as temporary:
        scratch = Path(temporary)
        if args.published:
            environment = scratch / "public-venv"
            run(
                "uv",
                "venv",
                "--no-project",
                "--python",
                os.environ.get("PACKAGE_PYTHON", "3.13"),
                str(environment),
                cwd=scratch,
            )
            install_public(info, environment, scratch)
            env = dict(os.environ, PYTHONPATH="")
            check_installed(info, environment, scratch, env)
            print("Public PyPI clean install passed")
            return
        directory = args.out_dir.resolve() if args.out_dir else scratch / "dist"
        directory.mkdir(parents=True, exist_ok=True)
        if list(directory.iterdir()):
            raise ValueError("Build output directory must be empty")
        env = dict(os.environ)
        env["PYTHONPATH"] = ""
        env["SOURCE_DATE_EPOCH"] = run("git", "show", "-s", "--format=%ct", "HEAD")
        run("uv", "build", "--out-dir", str(directory), env=env)
        inspect(directory)
        requirements = scratch / "runtime.txt"
        run(
            "uv",
            "export",
            "--locked",
            "--no-hashes",
            "--no-dev",
            "--no-emit-project",
            "--no-editable",
            "--output-file",
            str(requirements),
        )
        artifact_paths = [directory / name for name in sorted(distributions(directory, info))]
        for index, artifact in enumerate(artifact_paths):
            environment = scratch / ("venv-" + str(index))
            run(
                "uv",
                "venv",
                "--no-project",
                "--python",
                os.environ.get("PACKAGE_PYTHON", "3.13"),
                str(environment),
                cwd=scratch,
            )
            executable = environment / "bin" / "python"
            run(
                "uv",
                "pip",
                "install",
                "--python",
                str(executable),
                "--strict",
                "--requirements",
                str(requirements),
                cwd=scratch,
            )
            run(
                "uv",
                "pip",
                "install",
                "--python",
                str(executable),
                "--no-deps",
                str(artifact),
                cwd=scratch,
            )
            check_installed(info, environment, scratch, env)
            print("Clean install passed: " + artifact.name)


if __name__ == "__main__":
    main()
