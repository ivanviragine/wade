"""GitHub repository identity for checkout detection and delivery verification."""

from __future__ import annotations

import pytest

from wade.git.checkout import parse_origin_repository
from wade.git.repo import GitError


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:owner/repo.git",
        "https://github.com/owner/repo.git",
        "https://github.com/owner/repo",
        "ssh://git@github.com/owner/repo.git",
    ],
)
def test_supported_origin_spellings(url: str) -> None:
    assert parse_origin_repository(url) == "github.com/owner/repo"


@pytest.mark.parametrize(
    "url",
    [
        "/local/repo",
        "https://github.com/owner/repo/extra",
        "https://user@github.com/owner/repo",
        "ssh://git@github.com:222/owner/repo",
        "https://github.com/owner/repo?query",
        "https://github.com/owner/repo\nhttps://github.com/other/repo",
    ],
)
def test_unsupported_or_ambiguous_origin_is_unknown(url: str) -> None:
    with pytest.raises((GitError, ValueError)):
        parse_origin_repository(url)
