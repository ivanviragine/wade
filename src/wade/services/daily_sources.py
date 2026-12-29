"""Read tracker and PR facts under independent deadlines. Keep offline coverage explicit."""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import time
from collections.abc import Iterator
from contextlib import closing, suppress
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path

import httpx

from wade.config.loader import ConfigError
from wade.git.checkout import is_github_repository, snapshot
from wade.git.repo import GitError
from wade.models.activity import Exclusions, Registration
from wade.models.config import ProviderID, Tracker
from wade.models.continuity import Checkout, TaskKey
from wade.models.daily import (
    Association,
    CachedFeed,
    Coverage,
    Feed,
    ProjectFacts,
    PullFact,
    TaskFact,
)
from wade.models.preferences import DirectoryItem, DirectoryQuery
from wade.models.task import TaskState
from wade.providers import clickup_directory
from wade.providers import daily as sources
from wade.providers.clickup import ClickUpProvider, MissingClickUpTokenError
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider, MarkdownProviderError
from wade.services import associations, board_status, personal, status_hints, user_defaults
from wade.services.approval import confirm_action
from wade.services.continuity import task_key, task_scope
from wade.utils import safe_state
from wade.utils.http import APIError
from wade.utils.process import CommandError

PROVIDER_ERRORS = (
    GitError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    APIError,
    httpx.HTTPError,
    OSError,
    CommandError,
    MarkdownProviderError,
    subprocess.TimeoutExpired,
)
DEFAULT_SECONDS = 10
NEWS = timedelta(days=3)  # A task that could start last week is no news.
_TIMEOUTS = (TimeoutError, subprocess.TimeoutExpired, httpx.TimeoutException)
# A historical lookup can get here first. Share only a page or a safe failure reason.
GitHubPages = dict[str, Feed | str]


def refresh_seconds(source: ProviderID, root: Path | None = None) -> int:
    """Environment, then private checkout and personal limits. Never a shared policy."""
    name = f"WADE_{source.value.upper()}_TIMEOUT_SECONDS"
    if name not in os.environ and source in (ProviderID.GITHUB, ProviderID.CLICKUP):
        with suppress(ConfigError, ValueError, GitError, OSError):
            layers = user_defaults.read(root)
            return (
                getattr(layers.checkout.timeouts, source.value)
                or getattr(layers.everywhere.timeouts, source.value)
                or DEFAULT_SECONDS
            )
    try:
        seconds = int(os.environ.get(name, DEFAULT_SECONDS))
    except ValueError:
        return DEFAULT_SECONDS
    return seconds if 1 <= seconds <= 120 else DEFAULT_SECONDS


def deadline_for(source: ProviderID, root: Path | None = None) -> float:
    seconds = refresh_seconds(source, root)
    return time.monotonic() + seconds


def _failure(error: Exception) -> str:
    if isinstance(error, _TIMEOUTS):
        return "refresh timed out"
    if isinstance(error, (MissingClickUpTokenError, sources.GitHubAccessError)):
        return str(error)
    if isinstance(error, APIError):
        return {
            401: "authentication failed",
            403: "access denied",
            408: "refresh timed out",
            429: "rate limit reached",
            504: "refresh timed out",
        }.get(error.status_code, "refresh unavailable")
    if isinstance(error, (httpx.NetworkError, ConnectionError)):
        return "connection failed"
    if isinstance(error, (KeyError, TypeError, AttributeError)):
        return "unexpected provider response"
    return "refresh unavailable"


def list_statuses(tracker: Tracker, *, timeout: float = 10) -> tuple[DirectoryItem, ...]:
    return clickup_directory.discover(
        DirectoryQuery(list_id=tracker.settings["list_id"]),
        token_env=tracker.api_token_env or "CLICKUP_API_TOKEN",
        timeout=timeout,
    ).items


def read_one(
    project: Registration,
    tracker: Tracker,
    checkout: Checkout,
    task_id: str,
    rules: Exclusions,
    deadline: float,
    *,
    resolve_dependencies: bool = False,
) -> TaskFact:
    key = task_key(checkout, tracker, task_id)
    if task_id in rules.tasks or (
        tracker.name == ProviderID.CLICKUP and tracker.settings["list_id"] in rules.lists
    ):
        raise personal.PersonalError("This task or list is excluded.")
    try:
        if tracker.name == ProviderID.CLICKUP:
            with closing(ClickUpProvider(tracker)) as client:
                item = client.observe_task(task_id, deadline)
        elif tracker.name == ProviderID.GITHUB:
            task = GitHubProvider(tracker).read_issue(
                key.scope, task_id, timeout=sources.remaining(deadline)
            )
            item = sources.task_fact(task, key)
        else:
            task = MarkdownIssueProvider(tracker, project_root=project.root).read_task(task_id)
            item = sources.task_fact(task, key)
    except _TIMEOUTS:
        raise TimeoutError("Task lookup timed out. Check the connection and try again.") from None
    except MissingClickUpTokenError as exc:
        raise personal.PersonalError(str(exc)) from None
    except PROVIDER_ERRORS:
        raise personal.PersonalError(
            f"Cannot verify this {tracker.name} task. Check the ID, connection and access."
        ) from None
    if resolve_dependencies:
        return _with_prerequisites(item, project, tracker, checkout, rules, deadline)
    return item


def _with_prerequisites(
    item: TaskFact,
    project: Registration,
    tracker: Tracker,
    checkout: Checkout,
    rules: Exclusions,
    deadline: float,
) -> TaskFact:
    """Complete only unresolved direct references, within the original read budget."""
    if (
        item.blocked is not None
        or not item.prerequisites
        or not associations.permitted(item, rules)
    ):
        return item
    for dependency in item.prerequisites:
        try:
            sources.remaining(deadline)
            prerequisite = read_one(project, tracker, checkout, dependency, rules, deadline)
        except (personal.PersonalError, TimeoutError):
            # We verified the task itself. Its eligibility is still unknown.
            return item
        if not associations.permitted(prerequisite, rules):
            return item
        if not prerequisite.closed:
            return item.model_copy(update={"blocked": True})
    return item.model_copy(update={"blocked": False})


def _after_merges(feed: Feed, facts: ProjectFacts, repository: str, deadline: float) -> Feed:
    """Check written dependencies once something they name was merged, and only then.

    Most open tasks wait for work that is still open, so an ordinary reading asks for nothing.
    """
    since = datetime.now(UTC) - NEWS
    merged = {p.key: p for p in feed.pulls if p.merged_at and p.merged_at >= since}
    done = {key for pull in merged.values() for key in pull.tasks}
    # A PR for another branch than the default one closes nothing, but WADE knows its task.
    done |= {link.task.key for link in facts.links.values() if link.task and link.pr in merged}
    ready = {
        task.key: list(task.prerequisites)
        for task in feed.tasks
        if task.blocked is None
        and not task.closed
        and associations.permitted(task, facts.rules)
        and any(task.key.model_copy(update={"task_id": i}) in done for i in task.prerequisites)
    }
    # An excluded prerequisite stays unknown, and so does the task that waits for it.
    asked = [i for ids in ready.values() for i in ids if i not in facts.rules.tasks]
    if not asked:
        return feed
    try:
        closed = sources.closed_issues(repository, asked, deadline)
    except (*PROVIDER_ERRORS, *_TIMEOUTS):
        return feed  # The tasks themselves were read. Only this about them stays unknown.
    tasks = tuple(
        task.model_copy(update={"blocked": sources.blocked_by(ready[task.key], closed)})
        if task.key in ready
        else task
        for task in feed.tasks
    )
    return feed.model_copy(update={"tasks": tasks})


def link(
    path: Path,
    task_id: str | None,
    *,
    unlinked: Checkout | None = None,
    start: bool = False,
) -> Association:
    """Verify before binding. Unlink is entirely local, even during an outage."""
    place = snapshot(path).checkout
    if not place.branch:
        raise personal.PersonalError("Switch to a named branch before linking work.")
    project = personal.registration(place.common_dir)
    if not project:
        raise personal.PersonalError("Register this checkout with wade repo add first.")
    before = associations.read(place)
    if unlinked and (place != unlinked or (before and before.task)):
        raise personal.PersonalError("Checkout or link changed. Refresh before linking.")
    same = before and before.checkout.repository == place.repository
    tracker = None
    if task_id is None:
        if not before or not before.task:
            return Association(checkout=place)
        after = Association(checkout=place)
        if same:
            after = before.model_copy(
                update={
                    "checkout": place,
                    "task": None,
                    "linked_at": None,
                    "started_at": None,
                }
            )
    else:
        rules = personal.exclusions(project)
        if not personal.observes(place, rules):
            raise personal.PersonalError(
                "This work is excluded. Use wade unlink to remove its link."
            )
        tracker = personal.tracker(project)
        if tracker is None:
            raise personal.PersonalError(
                "Choose a tracker with wade repo add . --provider markdown or "
                "--provider clickup --team-id WORKSPACE --list-id LIST."
            )
        task = read_one(
            project, tracker, place, task_id, rules, deadline_for(tracker.name, project.root)
        )
        if not associations.permitted(task, rules):
            raise personal.PersonalError(
                "Cannot verify eligibility under task and list exclusions."
            )
        if start and task.closed:
            raise personal.PersonalError("This task is closed. Check the tracker before starting.")
        if (
            before
            and before.task
            and (not same or task.key != before.task.key)
            and not confirm_action(
                f"Replace {before.task.key.provider} {before.task.key.task_id!r} "
                f"({before.task.key.scope!r}) on {place.branch!r} "
                f"with {tracker.name} {task_id!r} ({task.key.scope!r})?",
                shlex.join(["wade", "start" if start else "link", "--", task_id]),
            )
        ):
            raise personal.PersonalError("Kept the existing link.")
        after = Association(checkout=place, task=task, linked_at=datetime.now(UTC))
        if same and before:
            if before.task and before.task.key == task.key:
                # Repeating a link must not reset the start of the task's work.
                after = before.model_copy(update={"task": task})
            else:
                # Preserve identity for resume, but verify the current head
                # and destination again for this new task association.
                after = after.model_copy(
                    update={
                        "pr": before.pr,
                        "pr_node_id": before.pr_node_id,
                        "earlier_handoff": before.earlier_handoff,
                    }
                )
        if start and not after.started_at:
            after = after.model_copy(update={"started_at": datetime.now(UTC)})
        if (
            personal.registration(place.common_dir) != project
            or personal.exclusions(project) != rules
            or personal.tracker(project) != tracker
        ):
            raise personal.PersonalError("Registration changed. Repeat the link command.")
    if snapshot(path).checkout != place:
        raise personal.PersonalError("Checkout changed. Repeat the command.")
    associations.replace(before, after)
    # start refreshes the full view. Repeating a link alone must not replace
    # a PR decision with an incomplete, task-only observation.
    if tracker and after.task and not start and not after.pr:
        with suppress(ValueError, OSError, GitError):
            linked = after.task
            if tracker.status_board:
                (linked,) = board_status.attach(
                    project.root,
                    tracker.status_board,
                    (linked,),
                    deadline_for(ProviderID.GITHUB, project.root),
                )
            status_hints.observe(project.common_dir, linked, tracker, None, allow_edits=True)
    return after


def _fetch(
    source: ProviderID,
    project: Registration,
    tracker: Tracker | None,
    checkout: Checkout,
    deadline: float,
    since: datetime | None,
) -> Feed:
    if source == ProviderID.GITHUB:
        if not checkout.repository:
            raise ValueError("No GitHub remote.")
        return sources.github(checkout.repository, deadline, since=since)
    if tracker is None:
        raise ValueError("No tracker.")
    if source == ProviderID.CLICKUP:
        with closing(ClickUpProvider(tracker)) as client:
            return client.daily(deadline)
    tasks = MarkdownIssueProvider(tracker, project_root=project.root).list_tasks(
        state=None, limit=501
    )
    completed = {t.id: t.state == TaskState.CLOSED for t in tasks}
    scope = task_key(checkout, tracker, tasks[0].id).scope if tasks else ""
    return Feed(
        observed_at=datetime.now(UTC),
        tasks=tuple(
            sources.task_fact(t, TaskKey(provider=source, scope=scope, task_id=t.id), completed)
            for t in tasks[:500]
        ),
        gaps=("partial Markdown list",) if len(tasks) > 500 else (),
    )


def _filter(
    feed: Feed,
    rules: Exclusions,
    tracker: Tracker | None,
    hidden: set[str],
) -> Feed:
    tasks = []
    for task in feed.tasks:
        if (
            not tracker
            or task.key.provider != tracker.name
            or not associations.permitted(task, rules)
        ):
            continue
        tasks.append(task)
    pulls = tuple(
        p
        for p in feed.pulls
        if p.branch not in hidden
        and not any(fnmatchcase(p.branch, g) for g in rules.branches)
        and not any(t.task_id in rules.tasks for t in p.tasks)
    )
    return feed.model_copy(update={"tasks": tuple(tasks), "pulls": pulls})


def requested_review(pull: PullFact, rules: Exclusions) -> PullFact | None:
    """Reconfirm the signed-in viewer's own request, including on a fork PR."""
    try:
        feed = sources.github(
            pull.key.repository, time.monotonic() + DEFAULT_SECONDS, requested=pull.key.number
        )
    except PROVIDER_ERRORS:
        return None
    if rules.tasks and any("issue links" in gap for gap in feed.gaps):
        return None
    for current in _filter(feed, rules, None, set()).pulls:
        if (
            current.key == pull.key
            and current.state == "ready"
            and current.requested
            and current.node_id == pull.node_id
            and current.head == pull.head
            and current.base == pull.base
            and not any(fnmatchcase(current.base, rule) for rule in rules.branches)
            and current.branch == pull.branch
            and current.head_repository == pull.head_repository
            and current.base_head
            and (not pull.base_head or current.base_head == pull.base_head)
            and current.tasks == pull.tasks
        ):
            return current
    return None


def _linked_batches(
    facts: ProjectFacts,
    source: ProviderID,
    github_pages: GitHubPages,
    offline: bool,
    deadline: float,
    limit: float | None,
) -> Iterator[tuple[set[TaskKey], float]]:
    """Finish active tracker reads before spending any budget on older PRs."""
    active = {
        link.task.key
        for name, link in facts.links.items()
        if link.task and name in facts.local and name not in facts.historical
    }
    if source == ProviderID.CLICKUP:
        active.update(facts.recheck)
    yield active, deadline

    repo = facts.primary.repository
    if not facts.historical or not repo or not is_github_repository(repo) or offline:
        return
    # Share the same page with the later GitHub refresh. Only follow links
    # still on that page, independent of the number of saved branches.
    if repo not in github_pages:
        try:
            # A ClickUp/Markdown tracker can have a historical link to a PR.
            # Only GitHub pays for that read. Its page is reused below.
            start = time.monotonic()
            end = deadline_for(ProviderID.GITHUB, facts.project.root) if limit is None else limit
            github_pages[repo] = sources.github(repo, end, since=facts.since)
            if limit is None:
                deadline += time.monotonic() - start
        except PROVIDER_ERRORS as exc:
            github_pages[repo] = _failure(exc)
    page = github_pages[repo]
    if isinstance(page, str):
        return
    recent = {p.key for p in page.pulls}
    older = {
        link.task.key
        for name, link in facts.links.items()
        if name in facts.historical and name in facts.local and link.task and link.pr in recent
    } - active
    yield older, deadline


def refresh(
    facts: ProjectFacts,
    source: ProviderID,
    github_pages: GitHubPages,
    *,
    offline: bool,
    limit: float | None,
) -> tuple[Feed | None, Coverage]:
    project, tracker, place = facts.project, facts.tracker, facts.primary
    rules, links, hidden = facts.rules, facts.links, facts.hidden
    identity = (
        place.repository,
        tracker.model_dump_json() if tracker else None,
        rules.model_dump_json(),
    )
    scope = hashlib.sha256(repr(identity).encode()).hexdigest()
    name = source.value + ".json"
    folder = ("personal", "observations", associations.project_id(project.common_dir))
    cached = None
    data = safe_state.read_state_file(Path.home(), folder, name)
    if data:
        try:
            record = CachedFeed.model_validate_json(data)
            if record.scope == scope:
                cached = _filter(record.feed, rules, tracker, hidden)
        except ValueError:
            facts.gaps.append("unreadable offline copy")
        # Keep only a replaceable observation per source. Never prune handoffs,
        # developer links or original local activity when filters change.
        if cached is None and not safe_state.delete_state_file(Path.home(), folder, name):
            facts.gaps.append("could not clear obsolete offline copy")
    local = source == ProviderID.MARKDOWN
    skip = offline and not local
    message = "offline" if skip else "refresh unavailable"
    if source == ProviderID.CLICKUP and tracker and tracker.settings["list_id"] in rules.lists:
        return None, Coverage(
            project=project.alias, source=source, state="unavailable", gaps=("list excluded",)
        )
    if (
        local
        and tracker
        and not personal.visible_file(project.root, Path(task_scope(place, tracker)), rules)
    ):
        return None, Coverage(
            project=project.alias, source=source, state="unavailable", gaps=("task file excluded",)
        )
    if not skip:
        # Local inspection and other tracker reads have finished before this clock starts.
        deadline = deadline_for(source, project.root) if limit is None else limit
        try:
            # Clones can reuse this invocation's public GitHub observation.
            # Additional linked tasks and exclusions remain per registration.
            repo = place.repository if source == ProviderID.GITHUB else None
            if repo and repo in github_pages:
                page = github_pages[repo]
                if isinstance(page, str):
                    raise sources.GitHubAccessError(page)
                feed = page
            else:
                if not local:
                    sources.remaining(deadline)
                feed = _fetch(source, project, tracker, place, deadline, facts.since)
                if repo:
                    github_pages[repo] = feed
            # A linked issue can be closed or outside the first provider page.
            known = {t.key for t in feed.tasks}
            gaps = list(feed.gaps)
            timed_out = False
            extra = []
            if tracker and tracker.name == source:
                for linked, batch_end in _linked_batches(
                    facts, source, github_pages, offline, deadline, limit
                ):
                    deadline = batch_end
                    if not linked:
                        continue
                    # A listed task can have dependencies outside the page. Resolve
                    # them for linked work only, leaving unverified items unknown.
                    feed = feed.model_copy(
                        update={
                            "tasks": tuple(
                                _with_prerequisites(task, project, tracker, place, rules, deadline)
                                if task.key in linked
                                else task
                                for task in feed.tasks
                            )
                        }
                    )
                    for key in sorted(linked - known, key=lambda k: k.task_id):
                        if key.provider != source:
                            continue
                        if key != task_key(place, tracker, key.task_id):
                            gaps.append("linked task outside current tracker")
                            continue
                        try:
                            extra.append(
                                read_one(
                                    project,
                                    tracker,
                                    place,
                                    key.task_id,
                                    rules,
                                    deadline,
                                    resolve_dependencies=True,
                                )
                            )
                        except TimeoutError:
                            gaps.append("linked task refresh timed out")
                            timed_out = True
                            break
                        except PROVIDER_ERRORS:
                            gaps.append("linked task unavailable")
                    if timed_out:
                        break
                if source == ProviderID.GITHUB and place.repository and not offline:
                    feed = _after_merges(feed, facts, place.repository, deadline)
            feed = feed.model_copy(
                update={"tasks": (*feed.tasks, *extra), "gaps": tuple(dict.fromkeys(gaps))}
            )
            if source == ProviderID.CLICKUP and (rules.lists or rules.tasks):
                # Remember just the exclusion on a previously allowed link. The next
                # hook or offline resume must not use its former eligibility.
                denied = {t.key: t for t in feed.tasks if not associations.permitted(t, rules)}
                for task_fact in feed.tasks:
                    if task_fact.key not in denied:
                        associations.withheld(project.common_dir, task_fact.key, update=False)
                for name_key, link in links.items():
                    row = facts.local.get(name_key)
                    if row and row.delivery:
                        if link.task and link.task.key in denied:
                            associations.withheld(project.common_dir, link.task.key, update=True)
                        continue  # A run projection is not a personal link.
                    if link.task and link.task.key in denied:
                        observed = denied[link.task.key]
                        task = link.task.model_copy(
                            update={
                                "list_id": observed.list_id
                                if observed.list_id in rules.lists
                                else None,
                                "custom_id": observed.custom_id
                                if observed.custom_id in rules.tasks
                                else None,
                            }
                        )
                        try:
                            associations.replace(link, link.model_copy(update={"task": task}))
                        except (OSError, ValueError):
                            gaps.append("could not save changed exclusions")
            feed = _filter(feed, rules, tracker, hidden)
            if source == ProviderID.GITHUB and tracker and tracker.status_board:
                try:
                    enriched = board_status.attach(
                        project.root, tracker.status_board, feed.tasks, deadline
                    )
                    feed = feed.model_copy(update={"tasks": enriched})
                except (GitError, ValueError, OSError):
                    gaps.append("check the board field and GitHub read:project access")
            if tracker and (tracker.name == ProviderID.CLICKUP or tracker.status_board):
                # Classify the observed stage for recommendations. A direct
                # correction still checks actual prerequisites independently.
                names = tracker.status_aliases.get("blocked", ("Blocked",))
                blocked = {name.casefold() for name in names}
                classified = []
                for item in feed.tasks:
                    selected = item.board_status if tracker.status_board else item.status
                    if selected and selected.casefold() in blocked:
                        item = item.model_copy(update={"blocked": True})
                    classified.append(item)
                feed = feed.model_copy(update={"tasks": tuple(classified)})
            if not timed_out and not safe_state.atomic_write_state_file(
                Path.home(),
                folder,
                name,
                CachedFeed(scope=scope, feed=feed).model_dump_json().encode(),
            ):
                gaps.append("could not save offline copy")
            return feed, Coverage(
                project=project.alias,
                source=source,
                at=feed.observed_at,
                state="current",
                gaps=tuple(dict.fromkeys(gaps)),
            )
        except PROVIDER_ERRORS as exc:
            message = _failure(exc)
    if cached:
        later = cached.since and facts.since and facts.since < cached.since
        return cached, Coverage(
            project=project.alias,
            source=source,
            at=cached.observed_at,
            state="cached",
            gaps=(message, *(["read for a later day"] if later else []), *cached.gaps),
        )
    return None, Coverage(
        project=project.alias, source=source, state="unavailable", gaps=(message,)
    )
