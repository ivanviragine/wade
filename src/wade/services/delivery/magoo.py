"""Preview and verify Magoo's non-posting branch and published PR reviews."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from wade.models import magoo as native
from wade.models.daily import PullFact
from wade.models.magoo_usage import ReviewDetails
from wade.models.published import PullHealth
from wade.models.review_panel import Refusal, Sessions, panel_usage
from wade.models.run import Attempt, Finding, Pull, Run
from wade.services import jobs, requirements
from wade.services.delivery import magoo_usage, records
from wade.services.delivery.records import DeliveryError
from wade.ui.console import literal
from wade.utils import process
from wade.utils.templates import load_prompt_template


def executable() -> str:
    binary = shutil.which("magoo")
    if not binary:
        raise DeliveryError("Install Magoo or select a recipe without Magoo review.")
    return str(Path(binary).absolute())


def _invoke(root: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    try:
        return process.run_project_command(
            [executable(), *args, "--json"], cwd=root, timeout=timeout
        )
    except process.CommandError as exc:
        raise DeliveryError("Cannot start Magoo. Check the installation.") from exc


def _error(raw: str) -> str:
    try:
        result = Refusal.model_validate_json(raw, strict=True)
        hint = result.error or " ".join(result.refusals)
    except ValueError:
        hint = ""
    return literal(hint)[:360] or "Check the profile, permissions and target in Magoo."


def _args(
    kind: str, ref: str, base: str, profile: str, prior: int | None, explanation: str
) -> list[str]:
    args = [kind, ref, "--recipe", profile, "--post", "never"]
    if kind == "branch":
        # A local branch named like the shared base may be stale or missing.
        args.extend(["--base", base])
    if prior:
        args.extend(["--prior", str(prior)])
    if explanation:
        args.extend(
            [
                "--instruction",
                load_prompt_template("magoo-response.md").format(response=explanation),
            ]
        )
    return args


def _check(
    root: Path,
    profile: str,
    ref: str,
    head: str,
    base: str,
    *,
    expected: Pull | PullFact | None = None,
    prior: int | None = None,
    explanation: str = "",
) -> native.Preview:
    kind = "pr" if expected else "branch"
    args = _args(kind, ref, base, profile, prior, explanation)
    try:
        response = _invoke(root, "check", *args)
    except subprocess.TimeoutExpired:
        raise DeliveryError("Magoo preview timed out.") from None
    if response.returncode:
        raise DeliveryError("Magoo refused the preview. " + _error(response.stdout))
    try:
        plan = native.Preview.model_validate_json(response.stdout, strict=True)
    except ValueError:
        raise DeliveryError("Cannot verify Magoo's non-posting preview.") from None
    target = plan.target
    pr = target.pull_request
    if (
        plan.root != str(root.resolve())
        or plan.recipe != profile
        or plan.prior != prior
        or plan.refusals
        or target.kind != kind
        or target.checkout_revision != head
        or target.base_revision != base
        or target.omissions
    ):
        raise DeliveryError("Cannot verify the read-only Magoo method, target or profile.")
    if expected:
        key = expected.key
        if (
            not pr
            or pr.number != key.number
            or f"{pr.hostname}/{pr.base_nwo}".casefold() != key.repository.casefold()
            or target.base != expected.base
            or pr.reviewed_head_sha != head
            or pr.reviewed_base_sha != base
            or pr.comparison_base_sha not in (None, base)
        ):
            raise DeliveryError("Magoo selected a different PR or comparison base.")
    elif pr or target.label != ref or target.base != base:
        raise DeliveryError("Magoo selected a different branch or base.")
    return plan


def preview_request(root: Path, pr: PullFact) -> str:
    """A standalone preview has no delivery, round or permission to publish."""
    if not pr.base_head:
        raise DeliveryError("Refresh the PR before previewing a review.")
    plan = _check(root, "standard", str(pr.key.number), pr.head, pr.base_head, expected=pr)
    access = []
    if any(s.search_commands for s in plan.seats):
        access.append("search commands")
    if any(s.skills for s in plan.seats):
        access.append("skills")
    if any(s.mcp for s in plan.seats):
        access.append("MCP servers")
    if plan.related_repositories:
        access.append("related repositories")
    recipients = dict.fromkeys(
        " / ".join(filter(None, (s.tool, s.model, s.effort))) for s in plan.seats
    )
    return literal(
        f"Magoo {plan.recipe} · {len(plan.seats)} seats, up to {plan.max_sessions} sessions · "
        f"{', '.join(recipients)} · no posting"
        + (" · access to " + ", ".join(access) if access else "")
    )


def describe(method: native.Method) -> str:
    seats = dict.fromkeys(
        " / ".join(filter(None, (s.tool, s.model, s.effort, s.route_notice))) for s in method.seats
    )
    resources = sorted({name for s in method.seats for name in (*s.skills, *s.mcp)})
    resources.extend(r.get("path", str(r)) for r in method.related_repositories)
    if any(s.search_commands for s in method.seats):
        resources.append("search commands")
    extra = " · access " + ", ".join(resources) if resources else ""
    return literal(
        f"Magoo {method.recipe} · {len(method.seats)} seats, up to {method.max_sessions} "
        f"sessions per full round · {', '.join(seats)}{extra} · no posting"
    )


def preflight(run: Run) -> str:
    """Resolve recipients on the trusted base. No writer or review target is needed yet."""
    recipe = run.preview.recipe
    base = run.preview.target.revision
    details = []
    for label, choice in (
        ("Before push", recipe.implementation_review),
        ("Ready PR", recipe.pr_review),
    ):
        if not choice or choice.runner != "magoo" or (choice.optional and not run.request_review):
            continue
        assert choice.profile
        if choice is recipe.pr_review and run.pr:
            if run.feedback and run.feedback.draft:
                details.append("PR review deferred until ready.")
                continue
            remaining = records.saved_budget(run)
            if remaining and remaining.limit and len(remaining.heads) >= remaining.limit:
                details.append("PR review allowance used. Extra rounds require your approval.")
                continue
        if choice.profile not in run.magoo:
            try:
                plan = _check(run.root, choice.profile, base, base, base)
            except DeliveryError as exc:
                if choice.required:
                    raise
                details.append(f"PR review unavailable. {exc} Delivery can continue.")
                continue
            run.magoo[choice.profile] = plan.method()
        details.append(f"{label} · {describe(run.magoo[choice.profile])}.")
    return " ".join(details)


def previous(attempts: list[Attempt] | tuple[Attempt, ...]) -> native.MagooReview | None:
    return next((a.magoo for a in reversed(attempts) if a.magoo and a.outcome == "succeeded"), None)


def _history(
    root: Path, receipt: native.MagooReview, *, read_only: bool = False, timeout: float = 120
) -> native.History | None:
    # Magoo run numbers are scoped to a local repository. A number from a
    # different clone must never select an unrelated panel with the same ID.
    if not receipt.run_id or receipt.plan.root != str(root.resolve()):
        return None
    try:
        result = _invoke(root, "report", str(receipt.run_id), "--usage-summary", timeout=timeout)
        # The legacy command can write report files. Never run it from stats.
        legacy = result.returncode == 2 and not read_only
        if legacy:
            result = _invoke(root, "report", str(receipt.run_id))
        row = native.History.model_validate_json(result.stdout, strict=True)
    except (ValueError, DeliveryError, subprocess.TimeoutExpired):
        return None
    if (
        result.returncode
        or row.run != receipt.run_id
        or row.prior != receipt.plan.prior
        or row.target != receipt.plan.target
        or row.recipe != receipt.plan.recipe
    ):
        return None
    # A modern report also carries the old, discussion-inclusive total.
    if not legacy:
        row.usage = None
    return row


def _capture(receipt: native.MagooReview, row: native.History) -> None:
    if "usage_summary_v1" in row.model_fields_set:
        receipt.sessions = panel_usage(row.usage_summary_v1, "magoo", row.run)
        if receipt.sessions:
            receipt.details = magoo_usage.details(row, receipt.sessions)
    elif row.usage is not None:
        try:
            legacy = Sessions.model_validate(row.usage)
        except ValueError:
            return
        if not legacy.summary:
            receipt.sessions = legacy


def refresh(
    root: Path, receipt: native.MagooReview, *, timeout: float = 20
) -> ReviewDetails | None:
    """Match a new discussion snapshot to the exact saved review without changing it."""
    sessions = receipt.sessions
    if not sessions or not sessions.summary:
        return None
    row = _history(root, receipt, read_only=True, timeout=timeout)
    if not row or panel_usage(row.usage_summary_v1, "magoo", row.run) != sessions:
        return None
    latest = magoo_usage.details(row, sessions)
    if not latest.follow_up:
        return None
    saved = receipt.details
    if saved:
        if saved.follow_up and latest.follow_up.revision <= saved.follow_up.revision:
            return saved if latest.follow_up == saved.follow_up else None
        return saved.model_copy(update={"follow_up": latest.follow_up})
    return latest


def preview(
    run: Run, number: int, earlier: native.MagooReview | None, *, health: PullHealth | None = None
) -> Attempt:
    recipe = run.preview.recipe
    choice = recipe.pr_review if health else recipe.implementation_review
    assert choice and choice.profile and run.head
    if earlier and not _history(run.root, earlier):
        raise DeliveryError("Cannot verify the prior Magoo run. Use its original review checkout.")
    ref = str(health.pr.key.number) if health else run.branch
    base = health.base_head if health else (run.trusted or run.preview.target).revision
    explanation = run.submission.review_evidence if run.submission and not health else ""
    plan = _check(
        run.root,
        choice.profile,
        ref,
        run.head,
        base,
        explanation=explanation,
        expected=health.pr if health else None,
        prior=earlier.run_id if earlier else None,
    )
    if not plan.target.files_changed:
        raise DeliveryError("Magoo found an empty target. Check the head and base.")
    return Attempt(
        stage="pr_review" if health else "implementation_review",
        magoo=native.MagooReview(plan=plan, owner=os.getpid()),
        head=run.head,
        base=base,
        material=plan.target.material_digest,
        round=number,
        scope=requirements.agreement(run.preview),
        explanation=explanation,
    )


def _blocker(item: native.Finding) -> bool:
    return item.priority in ("P0", "P1") or item.severity == "Blocker"


def _finding(item: native.Finding) -> Finding:
    path = re.sub(r":\d+(?:-\d+)?$", "", item.location)
    return Finding(
        description=(
            f"{item.id} · {item.priority} · {item.location} · {item.title}\n"
            f"{item.evidence}\n{item.impact}\n{item.action}"
        ).strip(),
        paths=(path,),
        blocking=_blocker(item),
    )


def carry_forward(
    previous: tuple[Finding, ...], current: tuple[Finding, ...]
) -> tuple[Finding, ...]:
    """Keep findings through incomplete retries of the same revision."""
    # Native Magoo IDs prefix the display description, including unclassified items.
    index = {item.description.partition(" · ")[0]: item for item in current}
    for item in previous:
        key = item.description.partition(" · ")[0]
        if key not in index or (item.blocking and not index[key].blocking):
            index[key] = item
    return tuple(index.values())


def _verdict(items: list[native.Finding]) -> tuple[str, int]:
    priorities = {f.priority for f in items if f.status == "open"}
    code = 2 if "P0" in priorities else 1 if "P1" in priorities else 0
    return ("findings" if priorities else "clean", code)


def _verified(result: native.Result, code: int, items: list[native.Finding]) -> str | None:
    evidence = result.receipts
    if not evidence.reconciler.baseline_seal_intact:
        return "The baseline answer seal was broken."
    reasons = (*result.gate_reasons, *result.classification_errors, *evidence.reasons)
    if reasons or not (result.trustworthy and result.gate_passed and evidence.overall_passed):
        return literal(" ".join(reasons)) or "Magoo did not confirm complete coverage."
    # Older Magoo reports only the displayed findings in its status and process code.
    if (
        result.exit_code != code
        or result.classification_status != result.status
        or (result.status, code) not in (_verdict(list(result.findings)), _verdict(items))
    ):
        return f"Magoo's verdict conflicts with the findings or process exit {code}."
    return None


def _refresh_plan(receipt: native.MagooReview, plan: native.Preview) -> None:
    original = receipt.plan
    target = plan.target
    pr, old = target.pull_request, original.target.pull_request
    if (
        plan.root != original.root
        or plan.recipe != original.recipe
        or plan.prior != original.prior
        or plan.refusals
        or target.kind != original.target.kind
        or target.label != original.target.label
        or target.base != original.target.base
        or bool(pr) != bool(old)
        or (
            pr
            and old
            and (
                pr.number != old.number
                or pr.hostname != old.hostname
                or pr.base_nwo != old.base_nwo
                or pr.reviewed_head_sha != target.checkout_revision
                or pr.reviewed_base_sha != target.base_revision
                or pr.comparison_base_sha not in (None, target.base_revision)
            )
        )
    ):
        raise DeliveryError("Magoo refreshed a different target or profile.")
    receipt.previous_plan_id = receipt.previous_plan_id or original.plan_id
    receipt.plan = plan


def _record(
    attempt: Attempt,
    result: native.Result | native.Incomplete,
    earlier: native.MagooReview | None,
    code: int,
) -> tuple[Finding, ...]:
    receipt = attempt.magoo
    assert receipt
    plan = receipt.plan
    receipt.run_id = result.run
    receipt.exit_code = code
    if result.effective_preview or result.previous_plan_id:
        if not result.effective_preview or result.previous_plan_id != plan.plan_id:
            raise DeliveryError("Magoo did not link its refreshed preview to the requested plan.")
        _refresh_plan(receipt, result.effective_preview)
        plan = receipt.plan
    if any(
        getattr(result, key) != getattr(plan, key)
        for key in ("plan_id", "target", "recipe", "prior", "seats")
        if key in result.model_fields_set
    ) or (isinstance(result, native.Result) and result.receipts.recipe != plan.recipe):
        raise DeliveryError("Magoo returned a result for another plan or target.")
    receipt.disagreements = result.disagreements
    known: dict[str, native.Finding] = {}
    conflict = False
    for item in (*result.findings, *(h.finding for h in result.held_back)):
        old = known.get(item.id)
        if old and old != item:
            conflict = True
            if old.status == "open" and (
                item.status != "open"
                or (_blocker(old) and (not _blocker(item) or old.priority <= item.priority))
            ):
                continue
        known[item.id] = item
    held = {h.finding.id for h in result.held_back} - {f.id for f in result.findings}
    receipt.held_blockers = sum(
        known[key].status == "open" and _blocker(known[key]) for key in held
    )
    reason: str | None
    if isinstance(result, native.Incomplete):
        receipt.unclassified = result.unclassified
        reason = literal(" ".join(result.gate_reasons)) or "Inspect magoo runs."
    else:
        receipt.method_version = result.receipts.method_version
        reason = _verified(
            result, code, [f for f in known.values() if _blocker(f) or f.id not in held]
        )
        if not reason and earlier and not known.keys() >= set(earlier.blockers):
            reason = "Magoo's findings do not account for prior blockers."
    if row := _history(Path(plan.root), receipt):
        _capture(receipt, row)
    target = plan.target
    if (
        target.checkout_revision != attempt.head
        or target.base_revision != attempt.base
        or target.material_digest != attempt.material
        or target.omissions
    ):
        reason = (
            f"Magoo reviewed different material at {target.checkout_revision[:10]} "
            f"on {target.base_revision[:10]}. {reason or ''}"
        ).strip()
    if conflict:
        reason = f"Magoo reported conflicting findings with the same ID. {reason or ''}".strip()
    if reason:
        attempt.incomplete = f"Magoo run {result.run} incomplete. {reason}"
        if earlier:
            for prior in earlier.open_blockers:
                known.setdefault(prior.id, prior)
    else:
        attempt.outcome = "succeeded"
    receipt.open_blockers = tuple(f for f in known.values() if f.status == "open" and _blocker(f))
    receipt.blockers = tuple(f.id for f in receipt.open_blockers)
    items = [
        _finding(f)
        for f in known.values()
        if f.status == "open" and (reason or f.id not in held or _blocker(f))
    ]
    items.extend(
        Finding(
            description=f"{f.id} · Unclassified · {f.location} · {f.title}\n{f.evidence}",
            paths=(),
            blocking=False,
        )
        for f in receipt.unclassified
        if f.id not in known
    )
    if earlier and reason:
        items.extend(
            Finding(description=f"{key} · Earlier open blocker", paths=(), blocking=True)
            for key in earlier.blockers
            if key not in known
        )
    return tuple(items)


def _launch(plan: native.Preview, args: list[str]) -> subprocess.CompletedProcess[str]:
    return _invoke(
        Path(plan.root),
        *args,
        "--plan",
        plan.plan_id,
        timeout=int(plan.turn_timeout * plan.max_sessions) + 120,
    )


def _stale(response: subprocess.CompletedProcess[str]) -> bool:
    if response.returncode != 2:
        return False
    try:
        refusal = native.Refused.model_validate_json(response.stdout, strict=True)
    except ValueError:
        return False
    return refusal.error.startswith("Plan changed since")


def execute(attempt: Attempt, earlier: native.MagooReview | None) -> tuple[Finding, ...]:
    """The caller reserves the attempt before starting the exact checked plan."""
    receipt = attempt.magoo
    assert receipt
    plan = receipt.plan
    target = plan.target
    ref = str(target.pull_request.number) if target.pull_request else target.label
    attempt.outcome = "failed"
    args = _args(
        target.kind, ref, target.base_revision, plan.recipe, plan.prior, attempt.explanation
    )
    try:
        response = _launch(plan, args)
        # Legacy Magoo explicitly refused before starting a run. Never retry
        # a numbered outcome, including a P0, or an ambiguous interruption.
        if _stale(response):
            refreshed = _invoke(Path(plan.root), "check", *args)
            if refreshed.returncode:
                raise DeliveryError("Magoo refused the refresh. " + _error(refreshed.stdout))
            try:
                checked = native.Preview.model_validate_json(refreshed.stdout, strict=True)
            except ValueError:
                raise DeliveryError("Cannot verify the refreshed Magoo preview.") from None
            if (
                checked.target.checkout_revision != attempt.head
                or checked.target.base_revision != attempt.base
                or checked.target.material_digest != attempt.material
                or checked.target.omissions
            ):
                attempt.incomplete = (
                    f"Magoo preview changed to {checked.target.checkout_revision[:10]} "
                    f"on {checked.target.base_revision[:10]}. No review started."
                )
                return tuple(_finding(f) for f in earlier.open_blockers) if earlier else ()
            _refresh_plan(receipt, checked)
            response = _launch(checked, args)
    except jobs.Stopped:
        attempt.outcome = "cancelled"  # An explicit stop spends no round.
        raise
    except subprocess.TimeoutExpired:
        attempt.outcome = "timed_out"
        raise DeliveryError("Magoo timed out. Inspect the interrupted review.") from None
    if response.returncode == 4:
        try:
            failed = native.Incomplete.model_validate_json(response.stdout, strict=True)
        except ValueError:
            raise DeliveryError("Magoo did not complete its review. Inspect magoo runs.") from None
        return _record(attempt, failed, earlier, response.returncode)
    try:
        result = native.Result.model_validate_json(response.stdout, strict=True)
    except ValueError:
        attempt.outcome = "invalid_output"
        # A native plan refusal and a completed review with P0 findings both
        # exit with 2. Only a pre-launch refusal is a cancellation.
        if response.returncode == 2:
            try:
                native.Refused.model_validate_json(response.stdout, strict=True)
                attempt.outcome = "cancelled"
            except ValueError:
                pass
        raise DeliveryError("Magoo review incomplete. " + _error(response.stdout)) from None
    return _record(attempt, result, earlier, response.returncode)


def recipes(root: Path) -> tuple[native.RecipeInfo, ...]:
    """Optional settings hints only. Delivery still verifies the method on its pinned base."""
    try:
        result = _invoke(root, "recipe", "list", "--details", timeout=5)
        if not result.returncode:
            return native.RecipeCatalog.model_validate_json(result.stdout, strict=True).recipes
    except (DeliveryError, ValueError, OSError, subprocess.TimeoutExpired):
        pass
    # Retain the custom profile field on old or missing Magoo installations.
    return ()
