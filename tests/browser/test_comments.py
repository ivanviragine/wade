"""Sorting review comments on the PR's page, and answering one of them."""

from __future__ import annotations

import re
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
from tests.integration.test_feedback import Conversations, comment, point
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
            filters = web.get_by_label("Filter feedback")
            filters.select_option("push_back")
            expect(web.locator(".finding:visible")).to_have_count(1)
            expect(web.locator(".feedback-bar")).to_contain_text("1 selected outside filter")
            filters.select_option("all")
            expect(first.get_by_label("Check case 1")).to_be_checked()
            note = first.get_by_label("Note for the AI tool")
            expect(note).to_have_value("Reset the count.")
            storage = web.evaluate("JSON.stringify(sessionStorage)")
            assert "Reset the count." not in storage and "The caller already checks" not in storage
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


def test_feedback_reload_rechecks_each_thread(
    site: GitHub, talk: Conversations, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    talk.items.extend(point(n) for n in range(4, 10))

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            rows = web.locator(".finding")
            expect(rows).to_have_count(9)
            expect(rows.first.locator(".excerpt")).to_contain_text("fix")
            rows.first.get_by_text("Add a note").click()
            note = rows.first.get_by_label("Note for the AI tool")
            note.fill("keep this")
            note.press("j")
            expect(note).to_be_focused()
            rows.nth(1).get_by_label("Check case 2").uncheck()
            rows.nth(1).get_by_text("Reply", exact=True).click()
            reply = rows.nth(1).get_by_label("Your reply")
            reply.fill("please clarify")
            rows.nth(1).get_by_label("Resolve the thread as well").check()
            rows.nth(1).get_by_text("Post reply").click()
            web.get_by_text("Ask for more changes").click()
            more = web.get_by_label("What should change?")
            more.fill("also add a test")
            rows.nth(4).scroll_into_view_if_needed()
            expect(web.get_by_role("button", name="Address selected")).to_be_in_viewport()
            top = web.evaluate("scrollY")
            talk.items[2]["comments"]["nodes"].append(comment(10))
            talk.items.append(point(11))
            web.reload()
            expect(rows).to_have_count(10)
            web.wait_for_function("y => Math.abs(scrollY-y)<3", arg=top, timeout=5000)
            expect(note).to_have_value("keep thisj")
            expect(reply).to_have_value("please clarify")
            expect(more).to_have_value("also add a test")
            expect(rows.first.get_by_label("Resolve the thread")).not_to_be_checked()
            expect(rows.nth(1).get_by_label("Resolve the thread as well")).not_to_be_checked()
            expect(web.get_by_text("Post now")).to_have_count(0)
            expect(rows.nth(2).get_by_label("Check case 3")).not_to_be_checked()
            expect(rows.last.get_by_label("Check case 11")).not_to_be_checked()
            web.get_by_text("Clear visible").click()
            expect(web.locator(".feedback-bar")).to_contain_text("0 of 10 selected")
            web.get_by_text("Select visible").click()
            expect(rows.first.get_by_label("Resolve the thread")).not_to_be_checked()
            web.keyboard.press("j")
            expect(rows.first).to_be_focused()
            web.keyboard.press("j")
            expect(rows.nth(1)).to_be_focused()
            web.keyboard.press("k")
            expect(rows.first).to_be_focused()
            # Simulate a draft from an older commit on this same PR.
            web.evaluate("""() => {
              const key = Object.keys(sessionStorage).find(key => key.startsWith("wade-feedback-"));
              const saved = JSON.parse(sessionStorage.getItem(key));
              sessionStorage.setItem(key, JSON.stringify({...saved, head:"older"}));
            }""")
            web.reload()
            expect(web.locator(".feedback-bar")).to_contain_text("0 of 10 selected")
            rows.first.get_by_label("Check case 1").check()
            expect(note).to_have_value("keep thisj")
            rows.first.get_by_text("Ask about this comment").click()
            expect(web.locator("#chat-question")).to_have_value(re.compile("Check case 1"))
            assert not web.locator("#chat").evaluate("node => node.matches(':modal')")
            assert not talk.replies

    work_through(monkeypatch, visit)


def test_recover_filtered_feedback_without_reselecting_a_changed_thread(
    site: GitHub, talk: Conversations, asked: Mock, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    asked.return_value = said(opinion(1), opinion(2, "push_back"), opinion(3, "decide"))

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            rows = web.locator(".finding")
            expect(rows).to_have_count(3)
            filters = web.get_by_label("Filter feedback")
            filters.select_option("fix")
            expect(web.locator(".finding:visible")).to_have_count(0)
            expect(web.locator(".feedback-bar")).to_contain_text("No findings match")
            address = web.get_by_role("button", name="Address selected")
            expect(address).to_be_disabled()
            web.get_by_role("button", name="Show all", exact=True).click()
            expect(address).to_be_enabled()
            rows.first.get_by_text("Add a note").click()
            rows.first.get_by_label("Note for the AI tool").fill("Keep the first retry.")
            web.get_by_role("button", name="Suggest what to do").click()
            expect(rows.first.locator(".advice")).to_be_visible()
            filters.select_option("push_back")
            talk.items[0]["comments"]["nodes"].append(comment(10))
            web.reload()
            expect(filters).to_have_value("push_back")
            expect(web.locator(".finding:visible")).to_have_count(1)
            expect(rows.nth(1)).to_be_visible()
            filters.select_option("all")
            first = rows.first
            first.get_by_text("Unsent note", exact=False).click()
            expect(first).to_contain_text("Keep the first retry.")
            expect(first.get_by_text("Copy note")).to_be_visible()
            expect(first.get_by_label("Check case 1")).not_to_be_checked()
            web.once("dialog", lambda dialog: dialog.accept())
            first.get_by_text("Discard note").click()
            web.reload()
            expect(rows).to_have_count(3)
            expect(first).not_to_contain_text("Unsent note")
            expect(first.get_by_label("Check case 1")).not_to_be_checked()
            assert not talk.replies and not talk.writes

    work_through(monkeypatch, visit)


def test_ask_draft_and_page_follow_the_developers_choice(
    site: GitHub, talk: Conversations, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    talk.items[1]["comments"]["nodes"][0]["body"] = "First line\n" + "a" * 3000 + "Last line"

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            rows = web.locator(".finding")
            ask = "Ask about this comment"
            second = rows.nth(1)
            second.get_by_label("Comment excerpt for Ask").select_option("1")
            second.get_by_text(ask).click()
            question = web.locator("#chat-question")
            chips = web.locator("#chat-context")
            expect(chips).to_contain_text("PR · 107")
            expect(question).to_have_value(re.compile("Earlier text omitted"))
            expect(question).to_have_value(re.compile("Last line"))
            assert "First line" not in question.input_value()
            question.fill("Keep this question")
            responses = iter([False, False, True, True])
            web.on(
                "dialog", lambda dialog: dialog.accept() if next(responses) else dialog.dismiss()
            )
            rows.first.get_by_text(ask).click()
            expect(question).to_have_value("Keep this question")
            web.locator("#chat-new").click()
            expect(question).to_have_value("Keep this question")
            rows.first.get_by_text(ask).click()
            expect(question).to_have_value(re.compile("Check case 1"))
            web.get_by_role("link", name="Today", exact=True).click()
            expect(web.locator("#chat-welcome")).to_contain_text("Draft for Work")
            expect(chips).to_contain_text("PR · 107")
            web.get_by_text("Use current page").click()
            expect(question).to_have_value(re.compile("Check case 1"))
            expect(chips).to_contain_text("Page · Today")
            web.locator("#chat-new").click()
            expect(question).to_have_value("")
            web.get_by_role("button", name="Duplicate retries").first.click()
            expect(chips).to_contain_text("PR · 107")
            web.get_by_role("link", name="Today", exact=True).click()
            expect(chips).to_contain_text("Page · Today")
            expect(chips).not_to_contain_text("PR · 107")
            expect(chips).not_to_contain_text("repo-wade-42")

    work_through(monkeypatch, visit)


def test_ask_opens_long_excerpts_at_the_question_with_a_visible_notice(
    site: GitHub, talk: Conversations, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    talk.items[1]["comments"]["nodes"][0]["body"] = "First line\n" + "word " * 718 + "\nFinal line"

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.set_viewport_size({"width": 1280, "height": 800})
            web.get_by_role("button", name="Duplicate retries").first.click()
            row = web.locator(".finding").nth(1)
            ask = row.get_by_text("Ask about this comment")
            question = web.locator("#chat-question")
            notice = web.locator("#chat-excerpt")
            for part, omitted, line in [(2, "Earlier", "Final line"), (1, "Later", "First line")]:
                row.get_by_label("Comment excerpt for Ask").select_option(str(part - 1))
                if part == 1:
                    web.once("dialog", lambda dialog: dialog.accept())
                ask.click()
                expect(web.locator("#chat-send")).to_be_enabled()
                expect(question).to_be_focused()
                expect(question).to_have_value(re.compile(line))
                expect(question).to_have_value(re.compile(omitted + " text omitted"))
                assert question.evaluate("n => n.scrollHeight > n.clientHeight")
                assert question.evaluate("n => n.scrollTop") == 0
                expect(notice).to_have_text(f"Excerpt {part} of 2 · {omitted} text omitted")
                expect(notice).to_be_in_viewport()
                question.evaluate("n => n.scrollTop = n.scrollHeight")
                assert question.evaluate("n => n.scrollTop") > 0
                expect(notice).to_be_in_viewport()
            question.fill("My replacement question")
            expect(notice).to_be_hidden()
            assert not talk.replies and not talk.writes

    work_through(monkeypatch, visit)


def test_feedback_keys_keep_the_heading_above_the_sticky_bar(
    site: GitHub, talk: Conversations, asked: Mock, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    talk.items.extend(point(n) for n in range(4, 10))
    verdicts = ("fix", "push_back", "decide")
    asked.return_value = said(*(opinion(n, verdicts[(n - 1) % 3]) for n in range(1, 10)))

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            rows = web.locator(".finding")
            expect(rows).to_have_count(9)
            web.get_by_role("button", name="Suggest what to do").click()
            fifth = rows.nth(4)
            expect(fifth.get_by_label("Your reply")).to_have_value("Do it.")
            bar = web.locator(".feedback-bar")
            heading = fifth.locator(":scope > label").first
            checkbox = fifth.get_by_label("Check case 5")
            web.set_viewport_size({"width": 844, "height": 390})
            for start, key in [(3, "j"), (5, "k")]:
                rows.nth(start).focus()
                web.keyboard.press(key)
                expect(fifth).to_be_focused()
                expect(checkbox).not_to_be_checked()
                top = bar.evaluate("n => n.getBoundingClientRect().top")
                assert fifth.evaluate("n => n.offsetHeight") > top
                assert heading.evaluate("n => n.getBoundingClientRect().top") >= 0
                assert heading.evaluate("n => n.getBoundingClientRect().bottom") <= top
                expect(checkbox).to_be_in_viewport(ratio=1)

            # Recompute the available space after resizing and skip hidden findings.
            web.set_viewport_size({"width": 1280, "height": 900})
            web.get_by_label("Filter feedback").select_option("push_back")
            rows.nth(1).focus()
            web.keyboard.press("j")
            expect(fifth).to_be_focused()
            bounds = fifth.evaluate("n => n.getBoundingClientRect().toJSON()")
            top = bar.evaluate("n => n.getBoundingClientRect().top")
            assert bounds["top"] > 0
            assert bounds["bottom"] < top
            assert abs(bounds["top"] - (top - bounds["bottom"])) < 2

    work_through(monkeypatch, visit)
