"""Packaging gates reject missing source/data and mismatched distribution metadata."""

from __future__ import annotations

import importlib.util
import io
import subprocess
import tarfile
import zipfile
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path, Path]:
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location("package_checks", scripts / "check_package.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / "source"
    package = source / "src" / "sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('__version__ = "1.2.3"\n')
    (package / "models.json").write_text('{"model":"sample"}\n')
    resources = {
        "templates/workflows/plan.md": b"# Packaged workflow\n",
        "assets/wade.png": b"\x89PNG",
    }
    for name, data in resources.items():
        (source / name).parent.mkdir(parents=True)
        (source / name).write_bytes(data)
    (source / "pyproject.toml").write_text(
        '[project]\nname="sample-cli"\nversion="1.2.3"\n'
        '[project.scripts]\nsample="sample.cli:main"\n'
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    metadata = b"Metadata-Version: 2.4\nName: sample-cli\nVersion: 1.2.3\n\n"
    with zipfile.ZipFile(dist / "sample_cli-1.2.3-py3-none-any.whl", "w") as archive:
        archive.writestr("sample_cli-1.2.3.dist-info/METADATA", metadata)
        for path in package.iterdir():
            archive.writestr("sample/" + path.name, path.read_bytes())
        for name, data in resources.items():
            archive.writestr("sample/" + name, data)
    with tarfile.open(dist / "sample_cli-1.2.3.tar.gz", "w:gz") as archive:
        files = {"PKG-INFO": metadata, "pyproject.toml": (source / "pyproject.toml").read_bytes()}
        files.update({"src/sample/" + path.name: path.read_bytes() for path in package.iterdir()})
        files.update(resources)
        for name, payload in files.items():
            entry = tarfile.TarInfo("sample_cli-1.2.3/" + name)
            entry.size = len(payload)
            archive.addfile(entry, io.BytesIO(payload))
    (dist / ".gitignore").write_text("*\n")
    return module, source, dist


def test_packaged_sources_and_data_agree(artifacts: tuple[ModuleType, Path, Path]) -> None:
    module, source, directory = artifacts
    module.inspect(directory, root=source)


@pytest.mark.parametrize("change", ["missing-data", "changed-source", "wrong-version"])
def test_wheel_integrity_failures_are_rejected(
    artifacts: tuple[ModuleType, Path, Path], change: str
) -> None:
    module, source, directory = artifacts
    path = directory / "sample_cli-1.2.3-py3-none-any.whl"
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    if change == "missing-data":
        del files["sample/models.json"]
    elif change == "changed-source":
        files["sample/__init__.py"] = b"unreviewed source"
    else:
        name = "sample_cli-1.2.3.dist-info/METADATA"
        files[name] = files[name].replace(b"1.2.3", b"9.9.9")
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    with pytest.raises((ValueError, KeyError)):
        module.inspect(directory, root=source)


def test_source_archive_must_preserve_reviewed_project_metadata(
    artifacts: tuple[ModuleType, Path, Path],
) -> None:
    module, source, directory = artifacts
    (source / "pyproject.toml").write_text(
        (source / "pyproject.toml").read_text() + "\n# changed after build\n"
    )
    with pytest.raises(ValueError, match="project metadata"):
        module.inspect(directory, root=source)


@pytest.mark.parametrize("resource", ["templates/workflows/plan.md", "assets/wade.png"])
def test_wheel_must_include_reviewed_resources(
    artifacts: tuple[ModuleType, Path, Path], resource: str
) -> None:
    module, source, directory = artifacts
    path = directory / "sample_cli-1.2.3-py3-none-any.whl"
    with zipfile.ZipFile(path) as archive:
        files = {
            name: archive.read(name) for name in archive.namelist() if name != "sample/" + resource
        }
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    with pytest.raises(KeyError):
        module.inspect(directory, root=source)


@pytest.mark.parametrize("resource", ["templates/workflows/plan.md", "assets/wade.png"])
def test_source_archive_must_preserve_resource_bytes(
    artifacts: tuple[ModuleType, Path, Path], resource: str
) -> None:
    module, source, directory = artifacts
    (source / resource).write_bytes(b"changed")
    # Keep the wheel aligned so this exercises the source-archive check.
    wheel = directory / "sample_cli-1.2.3-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files["sample/" + resource] = b"changed"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    with pytest.raises(ValueError, match="changed resource"):
        module.inspect(directory, root=source)


def test_public_install_recovers_without_parsing_resolver_messages(
    artifacts: tuple[ModuleType, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    module, source, _ = artifacts
    commands: list[list[str]] = []
    sleeps: list[int] = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if len(commands) == 1:
            return subprocess.CompletedProcess(
                command, 1, "", "The package index is still updating"
            )
        return subprocess.CompletedProcess(command, 0, "installed\n", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    module.install_public({"name": "sample-cli", "version": "1.2.3"}, source, source)
    assert len(commands) == 2
    assert commands[0] == commands[1]
    assert "--refresh-package" in commands[0]
    assert sleeps == [10]


@pytest.mark.parametrize("message", ["", "An incompatible dependency was found"])
def test_public_install_never_hides_a_permanent_failure(
    artifacts: tuple[ModuleType, Path, Path], monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    module, source, _ = artifacts
    commands: list[list[str]] = []
    sleeps: list[int] = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 1, "", message)

    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    with pytest.raises(subprocess.CalledProcessError) as failure:
        module.install_public({"name": "sample-cli", "version": "1.2.3"}, source, source)
    assert failure.value.stderr == message
    assert len(commands) == 31
    assert sum(sleeps) == 300
