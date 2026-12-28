"""Sorting review comments on the PR's page, and answering one of them."""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect

from tests.browser.test_workflow import work_through
from tests.integration import (
    test_comment_advice,
    test_delivery_status,
    test_pr_coordination,
    test_work_page,
)
from tests.integration.delivery_project import fake_writer
from tests.integration.test_comment_advice import opinion, said
from tests.integration.test_delivery import SUBMIT
from tests.integration.test_feedback import Conversations, comment
from tests.integration.test_pr_coordination import GitHub
from wade.models.activity import Exclusions
from wade.services import personal
from wade.services.cockpit_server import CockpitServer

site = test_pr_coordination.site
talk = test_work_page.talk
asked = test_comment_advice.asked


def test_sort_the_comments_then_fix_one_and_answer_another(
    site: GitHub, talk: Conversations, asked: Mock, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    asked.return_value = said(
        opinion(1, text="Reset the count."),
        opinion(2, "push_back", "The caller already checks this."),
        opinion(3, "decide"),
    )

    def visit(ui: CockpitServer) -> None:
        with tab(ui, refusals=1) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            findings = web.locator(".finding")
            expect(findings).to_have_count(3)
            expect(web.get_by_text("the code around them to Claude Code")).to_be_visible()
            asked.assert_not_called()
            # What the developer wrote before asking is theirs.
            findings.nth(2).get_by_role("button", name="Add a note").click()
            mine = findings.nth(2).get_by_label("Note for the AI tool")
            mine.fill("Only if it is cheap")
            web.get_by_role("button", name="Suggest what to do").click()
            expect(
                web.get_by_text("1 to fix · 1 to push back on · 1 for you to decide")
            ).to_be_visible()
            first, second, third = (findings.nth(n) for n in range(3))
            expect(first.locator(".advice")).to_contain_text("Reason 1.")
            expect(first.get_by_label("Check case 1")).to_be_checked()
            note = first.get_by_label("Note for the AI tool")
            expect(note).to_have_value("Reset the count.")
            note.fill("Reset the count, and keep the test.")
            expect(second.get_by_label("Check case 2")).not_to_be_checked()
            expect(third.get_by_label("Check case 3")).not_to_be_checked()
            third.get_by_label("Check case 3").check()
            expect(mine).to_have_value("Only if it is cheap")
            third.get_by_label("Check case 3").uncheck()

            # Only a comment that goes to the writer can be resolved by its fix.
            fixed = "Resolve the thread after a verified fix"
            expect(first.get_by_label(fixed)).to_be_checked()
            expect(second.get_by_label(fixed)).to_have_count(0)

            # The reply waits for a second click, and Cancel sends nothing.
            reply = second.get_by_label("Your reply")
            expect(reply).to_have_value("The caller already checks this.")
            reply.fill("The caller checks this in retry().")
            second.get_by_role("button", name="Post reply").click()
            expect(second.get_by_text("under your name")).to_be_visible()
            second.get_by_role("button", name="Cancel").click()
            assert not talk.replies
            # Someone answers first, so the reply is refused and the text stays.
            talk.items[1]["comments"]["nodes"].append(comment(9))
            second.get_by_role("button", name="Post reply").click()
            second.get_by_role("button", name="Post now").click()
            expect(second.get_by_text("Read the new reply first")).to_be_visible()
            assert not talk.replies
            web.get_by_role("button", name="Read again").click()
            expect(second.locator(".advice")).to_have_count(0)
            expect(reply).to_have_value("The caller checks this in retry().")
            second.get_by_role("button", name="Post reply").click()
            second.get_by_role("button", name="Post now").click()
            expect(web.get_by_text("Posted. The thread stays open.")).to_be_visible()
            expect(second.get_by_text("You replied")).to_be_visible()
            assert talk.replies == [("T2", "The caller checks this in retry().")]

            # A suggestion can end while its conversation stays the same.
            third.get_by_label("Check case 3").check()
            rules = Exclusions(paths=("elsewhere/**",))
            monkeypatch.setattr(personal, "exclusions", lambda _: rules)
            web.get_by_role("button", name="Read again").click()
            expect(first.locator(".advice")).to_have_count(0)
            expect(note).to_have_value("Reset the count, and keep the test.")  # Typed.
            asked.return_value = said(opinion(1, text="Other."), opinion(2, "push_back", "No."))
            web.get_by_role("button", name="Suggest what to do").click()
            expect(third.get_by_text("Push back")).to_be_visible()
            expect(third.get_by_label("Check case 3")).not_to_be_checked()
            expect(third.get_by_label("Your reply")).to_have_value("No.")
            monkeypatch.setattr(personal, "exclusions", lambda _: Exclusions())
            web.get_by_role("button", name="Read again").click()
            expect(third.locator(".advice")).to_have_count(0)
            expect(third.get_by_label("Your reply")).to_have_count(0)  # Nobody typed it.

            # The other choices are as they were, and the note goes with the fix.
            expect(note).to_have_value("Reset the count, and keep the test.")
            first.get_by_label("Resolve the thread").uncheck()
            web.get_by_role("button", name="Address selected").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("Your note: Reset the count, and keep the test.")
            expect(panel).not_to_contain_text("Check case 2")
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_be_hidden()

    fake_writer(site.host.root, monkeypatch, f"echo more >> fix.py\n{SUBMIT} > ../reply\n")
    work_through(monkeypatch, visit)
