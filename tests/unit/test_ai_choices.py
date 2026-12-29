"""What the page offers when a developer picks a tool, a model, an effort or a branch."""

from __future__ import annotations

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from wade.git.branch import branch_names
from wade.services import ai_choices, project_setup
from wade.services.delivery import comitia


def test_lists_every_known_model_of_a_tool() -> None:
    offered = ai_choices.catalog()
    for tool in AIToolID:
        adapter = AbstractAITool.get(tool)
        known = adapter.get_models() if adapter.capabilities().supports_model_flag else []
        assert list(offered[tool].models) == [model.id for model in known]


def test_a_live_list_is_read_once_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool that hangs must not slow down every request. A later sign-in still shows up."""
    adapter = type(AbstractAITool.get(AIToolID.CODEX))
    full = AbstractAITool.get(AIToolID.CODEX).get_models()
    clock = Mock(monotonic=Mock(return_value=-120.0))  # No other test reads in this minute.
    monkeypatch.setattr(ai_choices, "time", clock)
    signed_out = Mock(return_value=[])
    monkeypatch.setattr(adapter, "get_models", signed_out)
    for _ in range(3):
        assert not ai_choices.catalog()[AIToolID.CODEX].models
    assert signed_out.call_count == 1
    monkeypatch.setattr(adapter, "get_models", lambda _: full)
    clock.monotonic.return_value += 60
    assert list(ai_choices.catalog()[AIToolID.CODEX].models) == [model.id for model in full]


def test_effort_follows_the_model() -> None:
    offered = ai_choices.catalog()
    agy = offered[AIToolID.ANTIGRAVITY_CLI]
    assert agy.models["gemini-3.1-pro"] == ("low", "high")
    assert "xhigh" in agy.models["gemini-4-neon"]
    assert not agy.default_efforts  # It writes the effort into the model ID.
    assert offered[AIToolID.CODEX].default_efforts == offered[AIToolID.CODEX].efforts
    assert not offered[AIToolID.ANTIGRAVITY].supports_model
    assert not offered[AIToolID.COPILOT].efforts


def test_every_suggested_default_is_offered() -> None:
    for tool, can in ai_choices.catalog().items():
        for choice in project_setup.model_defaults(tool).values():
            if choice.effort:
                taken = can.models.get(choice.model or "", can.default_efforts)
                assert choice.effort in taken, (tool, choice.model)


def test_names_local_and_origin_branches_once(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty", "-m", "x")
    git("branch", "release/next")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("update-ref", "refs/remotes/origin/shared", "HEAD")
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    assert branch_names(tmp_path) == ("main", "release/next", "shared")


@pytest.mark.parametrize(
    ("output", "code", "names"),
    [
        (b'{"recipes": ["ours"], "builtins": ["prd-review"]}', 0, ("ours", "prd-review")),
        (b"not json", 0, ()),
        (b"", 1, ()),
    ],
)
def test_lists_comitia_profiles_or_leaves_the_field_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    output: bytes,
    code: int,
    names: tuple[str, ...],
) -> None:
    monkeypatch.setattr(comitia, "executable", lambda: "comitia")
    monkeypatch.setattr(
        subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, code, output)
    )
    assert comitia.profiles(tmp_path) == names


def test_comitia_profiles_check_the_chosen_panel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    info = comitia.native.RecipeInfo(
        name="ours",
        primary_type="findings",
        tools=("codex",),
        missing=("codex",),
        source="project",
        mcp=False,
        human=False,
        flexible=False,
    )
    decision = info.model_copy(update={"name": "discussion", "primary_type": "decision"})
    listed = comitia.native.Recipes(
        recipes=["ours", "discussion"], builtins=[], details=(info, decision)
    )
    monkeypatch.setattr(comitia, "_details", lambda root, **kwargs: listed)
    assert comitia.profiles(tmp_path) == ("ours",)
    with pytest.raises(comitia.DeliveryError, match="needs codex"):
        comitia.check_profile(tmp_path, "ours")
    with pytest.raises(comitia.DeliveryError, match="non-Delphi findings"):
        comitia.check_profile(tmp_path, "discussion")
    info.flexible = True
    info.missing = ()
    comitia.check_profile(tmp_path, "ours")


def test_legacy_recipe_discovery_only_retries_an_unsupported_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 2, b""),
            subprocess.CompletedProcess([], 0, b'{"recipes":["custom"],"builtins":[]}'),
            subprocess.TimeoutExpired("comitia", 5),
        ]
    )
    monkeypatch.setattr(comitia, "executable", lambda: "comitia")
    monkeypatch.setattr(subprocess, "run", run)
    assert comitia.profiles(tmp_path) == ("custom",)
    assert comitia.profiles(tmp_path) == ()
    assert run.call_count == 3


def test_two_pages_share_one_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second reading at the same time could fail and leave its empty list for the minute."""
    adapter = type(AbstractAITool.get(AIToolID.CODEX))
    full = AbstractAITool.get(AIToolID.CODEX).get_models()
    monkeypatch.setattr(ai_choices, "time", Mock(monotonic=Mock(return_value=-360.0)))
    calls: list[int] = []

    def slow(_: object) -> object:
        calls.append(1)
        time.sleep(0.2)
        return full if len(calls) == 1 else []

    monkeypatch.setattr(adapter, "get_models", slow)
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(lambda _: ai_choices.catalog()[AIToolID.CODEX].models, range(4)))
    assert len(calls) == 1 and all(len(models) == len(full) for models in found)
