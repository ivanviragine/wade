"""Check a declared plan base before asking Git to resolve it."""

from __future__ import annotations

import re

# Characters git forbids anywhere in a ref name, plus ASCII control chars and
# DEL. The ``\x00-\x20`` range already covers all control chars, tab, newline,
# and space (0x20); ``\x7f`` adds DEL; the rest are git's explicitly-disallowed
# ref characters.
_FORBIDDEN_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")


def is_valid_git_ref(ref: str) -> bool:
    """Return ``True`` if *ref* is a plausibly well-formed git branch ref name.

    Approximates ``git check-ref-format --branch`` without shelling out. A
    ``True`` result does **not** guarantee the ref *exists* — only that it is
    syntactically usable as a branch name (existence is checked separately when
    the draft PR is created).
    """
    if not ref:
        return False
    if ref == "HEAD":
        # Git reserves HEAD: ``git check-ref-format --branch HEAD`` exits 128 with
        # "'HEAD' is not a valid branch name". Only the whole ref is reserved
        # (case-sensitive) — ``feat/HEAD`` and ``head`` remain valid.
        return False
    if _FORBIDDEN_RE.search(ref):
        return False
    if ".." in ref or "//" in ref or "@{" in ref:
        return False
    if ref.startswith(("/", "-", ".")) or ref.endswith(("/", ".", ".lock")):
        return False
    # No path component may be empty, begin with ``.`` (git forbids a dot-prefixed
    # component anywhere, e.g. ``release/.candidate``), or end in ``.lock``.
    return all(
        part and not part.startswith(".") and not part.endswith(".lock") for part in ref.split("/")
    )
