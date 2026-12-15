"""Install WADE's personal commands without taking over existing skills."""

from __future__ import annotations

import contextlib
import hashlib
import shlex
import sys
import tempfile
from pathlib import Path

from wade.models.activity import Host, HostInstall, PersonalSkills
from wade.services.personal import PersonalError
from wade.utils.templates import get_templates_dir

_INTENTS = ("", "status", "today", "next", "standup")


def targets(hosts: tuple[HostInstall, ...]) -> tuple[PersonalSkills, ...]:
    # Codex's user skills live under HOME independently of CODEX_HOME.
    return tuple(
        PersonalSkills(
            host=h.host,
            directory=(Path.home() / ".agents" if h.host == "codex" else h.file.parent) / "skills",
        )
        for h in hosts
    )


def _name(host: Host, intent: str) -> str:
    if not intent:
        return "wade"
    return f"wade-{intent}" if host == "cursor" else f"wade:{intent}"


def shortcuts(skills: PersonalSkills) -> str:
    prefix = "$" if skills.host == "codex" else "/"
    return " ".join(
        prefix + _name(skills.host, intent) for intent in _INTENTS if intent in skills.digests
    )


def _render(host: Host, intent: str) -> bytes:
    folder = get_templates_dir() / "personal"
    file = folder / ("shortcut.md" if intent else "wade/SKILL.md")
    command = shlex.join([sys.executable, "-I", "-m", "wade"])
    text = file.read_text(encoding="utf-8")
    text = text.replace("{name}", _name(host, intent)).replace("{intent}", intent)
    return text.replace("{command}", command).encode()


def _update(file: Path, previous: str | None, content: bytes | None) -> str | None:
    """Only update files with the bytes WADE installed. Leave all other assets alone."""
    folder = file.parent
    if folder.is_symlink() or file.is_symlink():
        raise PersonalError("Linked skill preserved.")
    existed = file.exists()
    if existed:
        if (
            not previous
            or not file.is_file()
            or hashlib.sha256(file.read_bytes()).hexdigest() != previous
        ):
            raise PersonalError("Existing or edited skill preserved.")
    elif content is not None and folder.exists() and any(folder.iterdir()):
        raise PersonalError("Existing skill directory preserved.")
    if content is None:
        if existed:
            file.unlink()
            with contextlib.suppress(OSError):
                folder.rmdir()  # Only if still empty.
        return None

    digest = hashlib.sha256(content).hexdigest()
    if previous == digest and existed:
        return digest
    folder.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(content)
        if not existed:
            file.hardlink_to(pending)  # Exclusive create, even if another installer won.
        elif not file.is_symlink() and hashlib.sha256(file.read_bytes()).hexdigest() == previous:
            pending.replace(file)
        else:
            raise PersonalError("Skill changed during setup. Kept the edit.")
    finally:
        if pending:
            pending.unlink(missing_ok=True)
    return digest


def reconcile(
    current: tuple[PersonalSkills, ...],
    desired: tuple[PersonalSkills, ...],
    notices: list[str],
) -> tuple[PersonalSkills, ...]:
    """Refresh approved host folders. Remove unmodified copies on last unregister."""
    installed = {item.directory: item for item in current}
    for target in desired or current:
        root = target.directory
        if not root.is_absolute() or root.is_symlink() or root.parent.is_symlink():
            notices.append(f"{root} · Check the skills directory. Use the CLI.")
            continue
        old = installed.pop(root, target)
        digests = dict(old.digests)
        refresh = bool(desired)
        for intent in _INTENTS:
            if not refresh and intent not in digests:
                continue
            file = root / ("wade-" + intent if intent else "wade") / "SKILL.md"
            try:
                data = _render(target.host, intent) if refresh else None
                digest = _update(file, digests.get(intent), data)
                if digest:
                    digests[intent] = digest
                else:
                    del digests[intent]
            except (OSError, ValueError) as exc:
                notices.append(f"{file} · {exc} Use the CLI.")
                if isinstance(exc, PersonalError):
                    digests.pop(intent, None)
                if not intent:
                    if refresh and not isinstance(exc, PersonalError):
                        break  # A temporary I/O failure grants no reason to remove shortcuts.
                    # Retire our unchanged shortcuts if their target was replaced.
                    refresh = False
        if digests:
            installed[root] = target.model_copy(update={"digests": digests})
    return tuple(installed.values())
