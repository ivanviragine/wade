"""GitHub repository identity for checkout detection and delivery verification."""

from __future__ import annotations

import pytest

from wade.git.checkout import is_github_repository, parse_origin_repository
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
    repository = parse_origin_repository(url)
    assert repository == "github.com/owner/repo"
    assert is_github_repository(repository)


@pytest.mark.parametrize(
    "repository",
    [
        None,
        "git.example/owner/repo",
        "github.com.example/owner/repo",
        "git.example/github.com/repo",
        "github.com/owner",
        "github.com//repo",
        "github.com/owner/repo/extra",
    ],
)
def test_only_github_repository_identities_enable_github(repository: str | None) -> None:
    assert not is_github_repository(repository)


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
