"""Open a folder in an editor that is already installed on this computer."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from wade.models.page import PageChange
from wade.models.reading import Editor, Editors
from wade.services import page_settings
from wade.services.personal import PersonalError

# The command each one installs, its name, and its application on macOS.
_KNOWN = (
    ("code", "VS Code", "Visual Studio Code"),
    ("cursor", "Cursor", "Cursor"),
    ("windsurf", "Windsurf", "Windsurf"),
    ("zed", "Zed", "Zed"),
    ("subl", "Sublime Text", "Sublime Text"),
    ("idea", "IntelliJ IDEA", "IntelliJ IDEA"),
    ("pycharm", "PyCharm", "PyCharm"),
    ("webstorm", "WebStorm", "WebStorm"),
)


def _command(name: str, application: str) -> list[str] | None:
    if found := shutil.which(name):
        return [found]
    if sys.platform == "darwin":
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            if (folder / f"{application}.app").is_dir():
                return ["open", "-a", str(folder / f"{application}.app")]
    return None


def _installed() -> dict[str, tuple[str, list[str]]]:
    found = {name: (title, _command(name, app)) for name, title, app in _KNOWN}
    return {name: (title, command) for name, (title, command) in found.items() if command}


def installed() -> Editors:
    names = _installed()
    chosen = page_settings.load().editor
    return Editors(
        installed=tuple(Editor(id=name, name=title) for name, (title, _) in names.items()),
        chosen=chosen if chosen in names else next(iter(names), None),
    )


def open_folder(folder: Path, editor: str) -> str:
    """The next click uses the same editor."""
    title, command = _installed().get(editor, ("", []))
    if not command:
        raise PersonalError("This editor is no longer installed. Refresh to choose another.")
    if not folder.is_dir():
        raise PersonalError("This folder no longer exists.")
    if page_settings.load().editor != editor:
        page_settings.change(PageChange(editor=editor))
    try:
        subprocess.Popen(
            [*command, str(folder)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise PersonalError(f"Could not open {title}.") from exc
    return f"Opened in {title}."
