"""Tests for ui/prompts.py — select() back navigation and index mapping."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import questionary
import typer
from questionary.prompts.common import InquirerControl

from wade.models.job import Answer, Question
from wade.services import approval
from wade.ui import prompts
from wade.ui.prompts import _enable_choice_wrapping, confirm, select


def _mock_questionary_result(return_value: object) -> MagicMock:
    """Return a MagicMock that simulates questionary.select(...).ask() = return_value."""
    question = MagicMock()
    question.ask.return_value = return_value
    return question


def _choice_window_wraps(question: questionary.Question) -> bool:
    """True if the question's InquirerControl window has wrap_lines enabled."""
    windows = question.application.layout.find_all_windows()
    ic_windows = [w for w in windows if isinstance(w.content, InquirerControl)]
    assert ic_windows, "expected at least one InquirerControl window"
    return all(bool(w.wrap_lines()) for w in ic_windows)


class TestSelect:
    """select() returns straightforward index mapping."""

    def test_first_item_returns_zero(self) -> None:
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result("a")),
        ):
            result = select("Pick one", ["a", "b"])
        assert result == 0

    def test_second_item_returns_one(self) -> None:
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result("b")),
        ):
            result = select("Pick one", ["a", "b"])
        assert result == 1


class TestConfirm:
    """confirm() yes/no mapping and Ctrl+C (cancel) handling."""

    def test_yes_returns_true(self) -> None:
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result("Yes")),
        ):
            assert confirm("OK?") is True

    def test_no_returns_false(self) -> None:
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result("No")),
        ):
            assert confirm("OK?", default=True) is False

    def test_cancel_raises_typer_exit_by_default(self) -> None:
        """Ctrl+C (questionary returns None) aborts the program by default."""
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result(None)),
            pytest.raises(typer.Exit),
        ):
            confirm("OK?")

    def test_cancel_returns_cancel_default_when_given(self) -> None:
        """An optional prompt returns cancel_default instead of aborting on Ctrl+C."""
        with (
            patch("wade.ui.prompts.is_tty", return_value=True),
            patch("questionary.select", return_value=_mock_questionary_result(None)),
        ):
            assert confirm("OK?", default=True, cancel_default=False) is False


class TestSelectNonTty:
    """select() returns default immediately when not a TTY."""

    def test_returns_default_when_no_tty(self) -> None:
        with patch("wade.ui.prompts.is_tty", return_value=False):
            result = select("Pick one", ["a", "b", "c"], default=2)
        assert result == 2

    def test_default_zero_when_no_tty(self) -> None:
        with patch("wade.ui.prompts.is_tty", return_value=False):
            result = select("Pick one", ["a", "b"])
        assert result == 0


class TestEnableChoiceWrapping:
    """_enable_choice_wrapping() flips wrap_lines on the picker choice window."""

    def test_select_wrapping_disabled_by_default(self) -> None:
        # Guards against a questionary default change that would make our
        # helper a no-op — the fix only matters because the default crops.
        question = questionary.select("Pick", choices=["short", "x" * 120])
        assert _choice_window_wraps(question) is False

    def test_select_window_wraps_after_helper(self) -> None:
        question = questionary.select("Pick", choices=["short", "x" * 120])
        _enable_choice_wrapping(question)
        assert _choice_window_wraps(question) is True

    def test_checkbox_window_wraps_after_helper(self) -> None:
        question = questionary.checkbox("Pick", choices=["short", "y" * 120])
        _enable_choice_wrapping(question)
        assert _choice_window_wraps(question) is True

    def test_helper_is_noop_when_find_all_windows_raises(self) -> None:
        # Fail-safe: a future questionary/prompt_toolkit change that breaks the
        # walk must degrade to today's crop behavior, not crash the picker.
        question = MagicMock()
        question.application.layout.find_all_windows.side_effect = RuntimeError("boom")
        _enable_choice_wrapping(question)  # must not raise

    def test_helper_is_noop_on_magicmock_question(self) -> None:
        # The existing select()/multi_select() tests patch questionary with a
        # bare MagicMock; the helper must tolerate it (iterating the mock's
        # find_all_windows() result raises TypeError, caught by the fail-safe).
        _enable_choice_wrapping(MagicMock())  # must not raise


class TestRemoteAnswers:
    """A browser job answers the same prompts without a terminal."""

    @pytest.fixture
    def asked(self) -> Iterator[list[Question]]:
        yield (questions := [])
        questions.clear()
        prompts.answer_with(None)

    def reply(self, asked: list[Question], **value: Any) -> None:
        def answer(question: Question) -> Answer:
            asked.append(question)
            return Answer(question=question.id, **{"approved": True, **value})

        prompts.answer_with(answer)

    def test_each_kind_keeps_its_meaning(self, asked: list[Question]) -> None:
        self.reply(asked)
        assert prompts.confirm("Start?") and asked[-1].kind == "confirm"
        self.reply(asked, text="An answer")
        assert prompts.input_prompt("Why?") == "An answer" and not asked[-1].optional
        self.reply(asked, picks=(1,))
        assert prompts.select("Which?", ["a", "b"]) == 1 and asked[-1].options == ("a", "b")
        self.reply(asked, picks=(1, 0))
        assert prompts.multi_select("Which?", ["a", "b"], (1,)) == [0, 1]
        assert asked[-1].selected == (1,)

    def test_declining_is_a_no_but_leaving_a_choice_cancels(self, asked: list[Question]) -> None:
        self.reply(asked, approved=False)
        assert prompts.confirm("Start?") is False
        for leave in (
            lambda: prompts.input_prompt("Why?", allow_empty=True),
            lambda: prompts.select("Which?", ["a"]),
            lambda: prompts.multi_select("Which?", ["a"]),
        ):
            with pytest.raises(typer.Exit):
                leave()

    @pytest.mark.parametrize("picks", [(), (2,), (0, 1), (0, 0)])
    def test_impossible_choice_is_refused(
        self, asked: list[Question], picks: tuple[int, ...]
    ) -> None:
        self.reply(asked, picks=picks)
        with pytest.raises(ValueError, match="does not match"):
            prompts.select("Which?", ["a", "b"])

    def test_notes_explain_the_next_choice_and_never_an_approval(
        self, asked: list[Question], capsys: pytest.CaptureFixture[str]
    ) -> None:
        prompts.note("In a \x1b[2J terminal")
        assert "\x1b" not in capsys.readouterr().out
        self.reply(asked, picks=(0,))
        prompts.note("A is cheaper")
        prompts.select("Which?", ["a", "b"])
        assert asked[-1].notes == ("A is cheaper",)
        prompts.note("Unrelated")
        self.reply(asked)
        prompts.confirm("Merge?")
        assert not asked[-1].notes and not capsys.readouterr().out

    def test_the_page_leads_with_a_plain_question_and_keeps_the_exact_one(
        self, asked: list[Question], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval, "under_agent", lambda: False)
        self.reply(asked)
        exact = "Merge PR 107 at abc123 into main?"
        assert approval.confirm_action(exact, "wade merge", "Merge PR #107?")
        assert (asked[-1].text, asked[-1].details) == ("Merge PR #107?", exact)
        assert approval.confirm_action(exact, "wade merge")
        assert (asked[-1].text, asked[-1].details) == (exact, "")
