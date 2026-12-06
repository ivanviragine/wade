"""Release safety boundaries: synchronized versions and immutable artifact bytes."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def release() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "release.py"
    spec = importlib.util.spec_from_file_location("release_checks", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    (tmp_path / "src" / "sample").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="sample-cli"\nversion="1.2.3"\n'
        '[project.scripts]\nsample="sample.cli:main"\n'
    )
    (tmp_path / "src/sample/__init__.py").write_text('__version__ = "1.2.3"\n')
    (tmp_path / "uv.lock").write_text(
        'version=1\n[[package]]\nname="sample-cli"\nversion="1.2.3"\n'
    )
    (tmp_path / ".release-please-manifest.json").write_text('{".":"1.2.3"}')
    (tmp_path / "release-please-config.json").write_text(
        json.dumps({"packages": {".": {"package-name": "sample-cli"}}})
    )
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## [1.2.3]\n\nFixed a bug.\n")
    return tmp_path


def test_coherent_source_metadata(release: ModuleType, source: Path) -> None:
    assert release.check(source) == {
        "name": "sample-cli",
        "module": "sample",
        "command": "sample",
        "version": "1.2.3",
    }


@pytest.mark.parametrize("primary", [None, "sample", "unknown"])
def test_multiple_clis_require_an_explicit_declared_primary(
    release: ModuleType, source: Path, primary: str | None
) -> None:
    with (source / "pyproject.toml").open("a") as stream:
        stream.write('sample-hook="sample.hook:main"\n')
        if primary is not None:
            stream.write('[tool.release-checks]\nprimary-command="' + primary + '"\n')
    if primary == "sample":
        assert release.project(source)["command"] == "sample"
    else:
        with pytest.raises(ValueError, match=r"[Pp]rimary"):
            release.project(source)


@pytest.mark.parametrize(
    "filename",
    ["pyproject.toml", "src/sample/__init__.py", "uv.lock", ".release-please-manifest.json"],
)
def test_source_version_drift_is_rejected(release: ModuleType, source: Path, filename: str) -> None:
    path = source / filename
    path.write_text(path.read_text().replace("1.2.3", "1.2.4"))
    with pytest.raises(ValueError, match=r"agree|match"):
        release.check(source)


def test_duplicate_lock_entry_is_rejected(release: ModuleType, source: Path) -> None:
    with (source / "uv.lock").open("a") as stream:
        stream.write('[[package]]\nname="sample-cli"\nversion="1.2.3"\n')
    with pytest.raises(ValueError, match="agree"):
        release.check(source)


@pytest.mark.parametrize("tag", ["latest", "--help", "v1.2", "v1.2.3/foreign", "v1.2.3junk"])
def test_only_exact_semantic_tags_are_accepted(release: ModuleType, tag: str) -> None:
    with pytest.raises(ValueError, match="vMAJOR"):
        release.tag_version(tag)


def test_tag_must_match_source_version(release: ModuleType, source: Path) -> None:
    with pytest.raises(ValueError, match="does not match"):
        release.check(source, "v1.2.4")


def test_changelog_section_is_required_before_tagged_publication(
    release: ModuleType, source: Path
) -> None:
    (source / "CHANGELOG.md").write_text("# Changelog\n")
    with pytest.raises(ValueError, match="section"):
        release.check(source, "v1.2.3")


@pytest.mark.parametrize(
    "filename", ["src/sample/injected.py", "README.md", "tests/injected.py", "docs/unreviewed.md"]
)
def test_tag_identity_and_source_changes_are_checked(
    release: ModuleType, source: Path, filename: str
) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=source,
            text=True,
        ).strip()

    git("init", "-q", "--initial-branch=main")
    git("add", ".")
    git("commit", "-qm", "Initial release")
    git("tag", "v1.2.3")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert release.check(source, "v1.2.3")["version"] == "1.2.3"
    injected = source / filename
    injected.parent.mkdir(parents=True, exist_ok=True)
    injected.write_text("unreviewed source\n")
    with pytest.raises(ValueError, match="Git commit"):
        release.check(source, "v1.2.3")
    git("add", ".")
    git("commit", "-qm", "A later commit")
    with pytest.raises(ValueError, match="tag must point"):
        release.check(source, "v1.2.3")


def test_registry_partial_upload_can_resume_but_cannot_complete(
    release: ModuleType,
) -> None:
    expected = {"sample.whl": "abc", "sample.tar.gz": "def"}
    partial = {"urls": [{"filename": "sample.whl", "digests": {"sha256": "abc"}}]}
    release.verify_registry(expected, partial, require_all=False)
    with pytest.raises(release.RegistryPendingError):
        release.verify_registry(expected, partial, require_all=True)
    with pytest.raises(release.RegistryPendingError):
        release.verify_registry(expected, None, require_all=True)


def test_registry_never_accepts_conflicting_bytes(release: ModuleType) -> None:
    uploaded = {"urls": [{"filename": "sample.whl", "digests": {"sha256": "wrong"}}]}
    with pytest.raises(ValueError, match="different bytes"):
        release.verify_registry({"sample.whl": "expected"}, uploaded, require_all=False)


def test_registry_rejects_unexpected_files(release: ModuleType) -> None:
    uploaded = {"urls": [{"filename": "foreign.whl", "digests": {"sha256": "abc"}}]}
    with pytest.raises(ValueError, match="unexpected files"):
        release.verify_registry({"sample.whl": "abc"}, uploaded, require_all=False)


@pytest.mark.parametrize("uploaded", [{}, {"urls": [{"filename": "sample.whl"}]}])
def test_registry_explains_missing_distribution_metadata(
    release: ModuleType, uploaded: dict[str, object]
) -> None:
    with pytest.raises(ValueError, match="PyPI"):
        release.verify_registry({"sample.whl": "abc"}, uploaded, require_all=False)


def test_complete_registry_verification_accepts_only_matching_hashes(release: ModuleType) -> None:
    expected = {"sample.whl": "abc", "sample.tar.gz": "def"}
    uploaded = {
        "urls": [
            {"filename": name, "digests": {"sha256": digest}} for name, digest in expected.items()
        ]
    }
    release.verify_registry(expected, uploaded, require_all=True)


def test_registry_recovers_after_more_than_a_minute_of_propagation(
    release: ModuleType, source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    sleeps: list[int] = []
    monkeypatch.setattr(release, "project", lambda: {"name": "sample-cli", "version": "1.2.3"})
    monkeypatch.setattr(release, "distributions", lambda directory, info: {"sample.whl": "abc"})

    def registry(info: object) -> dict[str, object] | None:
        calls.append(info)
        if len(calls) <= 20:
            return None
        return {"urls": [{"filename": "sample.whl", "digests": {"sha256": "abc"}}]}

    monkeypatch.setattr(release, "registry", registry)
    monkeypatch.setattr(release.time, "sleep", sleeps.append)
    release.check_registry(source, require_all=True)
    assert len(calls) == 21
    assert sum(sleeps) == 200


@pytest.mark.parametrize("require_all", [False, True])
def test_registry_waits_only_after_publication_and_stops_at_its_budget(
    release: ModuleType, source: Path, monkeypatch: pytest.MonkeyPatch, require_all: bool
) -> None:
    calls: list[object] = []
    sleeps: list[int] = []
    monkeypatch.setattr(release, "project", lambda: {"name": "sample-cli", "version": "1.2.3"})
    monkeypatch.setattr(release, "distributions", lambda directory, info: {"sample.whl": "abc"})

    def registry(info: object) -> None:
        calls.append(info)

    monkeypatch.setattr(release, "registry", registry)
    monkeypatch.setattr(release.time, "sleep", sleeps.append)
    if require_all:
        with pytest.raises(release.RegistryPendingError):
            release.check_registry(source, require_all=True)
    else:
        release.check_registry(source)
    assert len(calls) == (31 if require_all else 1)
    assert sum(sleeps) == (300 if require_all else 0)


def test_distribution_filenames_must_match_release(
    release: ModuleType, source: Path, tmp_path: Path
) -> None:
    directory = tmp_path / "dist"
    directory.mkdir()
    (directory / "foreign-9.9.9-py3-none-any.whl").write_bytes(b"foreign")
    (directory / "sample_cli-1.2.3.tar.gz").write_bytes(b"source")
    with pytest.raises(ValueError, match="exactly"):
        release.distributions(directory, release.project(source))


@pytest.mark.parametrize("target", ["main", "b" * 40, "a" * 40])
def test_draft_must_bind_to_the_reviewed_commit(
    release: ModuleType, source: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/test")
    monkeypatch.setattr(release, "git", lambda root, *args: "" if args[0] == "status" else "a" * 40)

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        output = json.dumps({"isDraft": True, "targetCommitish": target})
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(release.subprocess, "run", run)
    if target == "a" * 40:
        assert release.check(source, "v1.2.3")["version"] == "1.2.3"
    else:
        with pytest.raises(ValueError, match="exact reviewed"):
            release.check(source, "v1.2.3")


def test_recovery_release_uses_reviewed_changelog_notes(
    release: ModuleType, source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/test")
    monkeypatch.setattr(release, "ROOT", source)
    monkeypatch.setattr(release, "check", lambda **kwargs: release.project(source))
    commands: list[list[str]] = []

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        if args[2] == "view":
            return subprocess.CompletedProcess(args, 1, "", "release not found")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(release.subprocess, "run", run)
    release.finalize("v1.2.3")
    assert "--verify-tag" in commands[-1]
    assert commands[-1][-2:] == ["--notes", "## [1.2.3]\n\nFixed a bug."]
