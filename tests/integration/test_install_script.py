"""Exercise the published-package installer without network or user tools."""

import shutil
import subprocess
from pathlib import Path

import pytest

INSTALLER = Path(__file__).resolve().parents[2] / "install.sh"


def _stub(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def _install(home: Path, *, piped: bool = True) -> subprocess.CompletedProcess[str]:
    shell = shutil.which("dash") or "/bin/sh"
    (home / "sh").symlink_to(shell)
    return subprocess.run(
        [shell] if piped else [str(INSTALLER)],
        input=INSTALLER.read_text() if piped else None,
        cwd=home,
        env={"HOME": str(home), "PATH": f"{home}:{home / 'tool bin'}"},
        text=True,
        capture_output=True,
        timeout=10,
    )


@pytest.fixture
def with_uv(tmp_path: Path) -> Path:
    (tmp_path / "tool bin").mkdir()
    _stub(
        tmp_path / "uv",
        """case "$*" in
    --version) echo "uv 1" ;;
    "tool install wade-cli") : >installed ;;
    "tool dir --bin") echo "$HOME/tool bin" ;;
    *) exit 2 ;;
esac""",
    )
    return tmp_path


@pytest.mark.parametrize("piped", [True, False])
def test_install_by_shell_or_directly(with_uv: Path, piped: bool) -> None:
    _stub(with_uv / "tool bin/wade", '[ -f installed ] && [ "$*" = "--version" ] && echo "WADE 1"')
    result = _install(with_uv, piped=piped)
    assert result.returncode == 0, result.stderr
    assert "WADE installed successfully" in result.stdout
    assert "WADE 1" in result.stdout
    assert "PATH" not in result.stdout


def test_install_verifies_uvs_executable_when_another_wade_is_first(with_uv: Path) -> None:
    _stub(with_uv / "wade", "echo stale")
    _stub(with_uv / "tool bin/wade", "echo current")
    result = _install(with_uv)
    assert result.returncode == 0, result.stderr
    assert "current" in result.stdout and "stale" not in result.stdout
    assert str(with_uv / "tool bin") in result.stdout and "PATH" in result.stdout


@pytest.mark.parametrize("command", [None, "echo partial; exit 41", "exit 0"])
def test_install_requires_working_wade(with_uv: Path, command: str | None) -> None:
    if command:
        _stub(with_uv / "tool bin/wade", command)
    result = _install(with_uv)
    assert (with_uv / "installed").exists()
    assert result.returncode != 0
    assert "installed successfully" not in result.stdout
    assert "wade --version" in result.stderr


def test_install_bootstraps_missing_uv(with_uv: Path) -> None:
    local_bin = with_uv / ".local/bin"
    local_bin.mkdir(parents=True)
    (with_uv / "uv").rename(local_bin / "uv")
    _stub(with_uv / "curl", 'echo ": >bootstrapped"')
    _stub(with_uv / "tool bin/wade", '[ -f bootstrapped ] && [ -f installed ] && echo "WADE 1"')
    result = _install(with_uv)
    assert result.returncode == 0, result.stderr
    assert "WADE 1" in result.stdout


def test_failed_uv_download_never_executes_partial_script(tmp_path: Path) -> None:
    _stub(tmp_path / "curl", 'echo ">partial"; exit 22')
    result = _install(tmp_path)
    assert result.returncode == 22
    assert not (tmp_path / "partial").exists()
