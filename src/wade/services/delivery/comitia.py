"""Run one native Comitia plan, then verify its public report by run number."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel, TypeAdapter

from wade.models import comitia as native
from wade.models.comitia import (
    ComitiaReview,
    History,
    Preview,
    Recipes,
    Report,
)
from wade.models.review_panel import Refusal, panel_signals, panel_usage
from wade.models.run import Assessment, Attempt, Finding, PlanRun
from wade.services import approval, jobs, requirements
from wade.services.delivery import records, runtime, terminal
from wade.services.delivery.records import DeliveryError
from wade.ui import prompts
from wade.utils.templates import load_prompt_template

_Result = TypeVar("_Result", bound=BaseModel)


def executable() -> str:
    binary = shutil.which("comitia")
    if not binary:
        raise DeliveryError("Install Comitia or choose a recipe using a WADE reviewer.")
    return str(Path(binary).absolute())


class _LegacyCatalogError(DeliveryError):
    """The installed Comitia does not recognize the optional catalog flag."""


def _read(root: Path, binary: str, schema: type[_Result], *args: str) -> _Result:
    try:
        result = subprocess.run(
            [binary, *args, "--json"],
            cwd=root,
            capture_output=True,
            timeout=5 if args[0] == "recipe" else 120,
        )
    except subprocess.TimeoutExpired:
        raise DeliveryError(f"Comitia {args[0]} timed out.") from None
    if result.returncode:
        if args == ("recipe", "list", "--details") and result.returncode == 2:
            raise _LegacyCatalogError("Use the older recipe list.")
        try:
            refusal = Refusal.model_validate_json(result.stdout)
            detail = refusal.error or " ".join(refusal.refusals)
        except ValueError:
            detail = ""
        hint = " ".join(detail.split())[:360] or f"Check the profile and access in {root}."
        raise DeliveryError(f"Comitia {args[0]} failed. {hint}")
    try:
        return schema.model_validate_json(result.stdout, strict=True)
    except ValueError:
        raise DeliveryError(f"Comitia returned an invalid {args[0]} result.") from None


def _details(root: Path, *, names: bool = False) -> Recipes | None:
    try:
        binary = executable()
        try:
            return _read(root, binary, Recipes, "recipe", "list", "--details")
        except _LegacyCatalogError:
            if names:
                return _read(root, binary, Recipes, "recipe", "list")
    except (DeliveryError, OSError):
        return None
    return None


def catalog(root: Path) -> tuple[tuple[str, ...], tuple[native.RecipeInfo, ...]]:
    """Keep older Comitia installations and custom profiles usable."""
    listed = _details(root, names=True)
    if listed is None:
        return (), ()
    if listed.details is not None:
        return tuple(r.name for r in listed.details if r.compatible), listed.details
    return tuple(dict.fromkeys([*listed.recipes, *listed.builtins])), ()


def profiles(root: Path) -> tuple[str, ...]:
    return catalog(root)[0]


def check_profile(root: Path, name: str) -> None:
    """Fail early on known mismatches. Only the native check can approve a run."""
    listed = _details(root)
    for item in (listed.details if listed else None) or ():
        if item.name != name:
            continue
        if not item.compatible:
            raise DeliveryError(f"Comitia {name} needs non-Delphi findings without human seats.")
        if item.missing:
            missing = ", ".join(item.missing)
            raise DeliveryError(
                f"Comitia {name} needs {missing}. Install it or choose another plan review profile."
            )


def _assessment(
    receipt: ComitiaReview,
    previous: ComitiaReview | None,
    *,
    partial: bool,
    failures: tuple[object, ...] = (),
) -> Assessment:
    ids = {f.id for f in receipt.findings}
    if len(ids) != len(receipt.findings):
        raise DeliveryError("Comitia returned duplicate findings.")
    missing = tuple(
        f for f in (previous.findings if previous else ()) if f.status == "open" and f.id not in ids
    )
    receipt.carried = False
    if missing:
        if not partial:
            receipt.status = "inconsistent"
            raise DeliveryError("Comitia did not account for each finding.")
        receipt.findings += missing
        receipt.carried = True
    label = f"Comitia {receipt.recipe} · run {receipt.run_id}"
    if partial:
        receipt.status = "partial"
        label += " · incomplete coverage"
        if failures:
            label += " · " + ", ".join(
                str((f.get("cause") if isinstance(f, dict) else f) or "unavailable")
                for f in failures
            )
    return Assessment(
        summary=label,
        findings=tuple(
            Finding(
                description=f"{f.id} · {f.title}\n{f.detail}".strip(),
                paths=(),
                blocking=f.severity == "blocker",
            )
            for f in receipt.findings
            if f.status == "open"
        ),
        risks=tuple(d.describe() for d in receipt.disagreements),
        covers_task=not partial and receipt.advice is None,
        docs="not_applicable",
        docs_reason="Plan only",
        docs_paths=(),
    )


def _record(attempt: Attempt, result: Assessment) -> None:
    if attempt.stage == "plan_review":
        attempt.assessment = result
    incomplete = bool(attempt.comitia and attempt.comitia.status == "partial")
    attempt.incomplete = result.summary if incomplete else None
    attempt.outcome = "failed" if incomplete else "succeeded"


def _report(
    root: Path,
    binary: str,
    receipt: ComitiaReview,
    previous: ComitiaReview | None,
) -> Assessment:
    # Native approval needs the real terminal. Identify the new run by the unique
    # material path, even if another Comitia user ran a different panel concurrently.
    if receipt.prior != (previous.run_id if previous else None):
        raise DeliveryError("Cannot verify the earlier Comitia review.")
    if receipt.version == 2:
        return _linked_report(root, binary, receipt, previous)
    paths = tuple(item.path for item in receipt.material)
    history = _read(root, binary, History, "runs")
    matches = [row for row in history.runs if row.material == paths]
    if len(matches) != 1 or (receipt.run_id and matches[0].run != receipt.run_id):
        receipt.status = "unavailable"
        raise DeliveryError(f"Cannot identify one matching Comitia run in {root}.")
    entry = matches[0]
    receipt.run_id = entry.run
    if entry.status not in ("done", "partial"):
        receipt.status = entry.status
        if entry.status in ("running", "starting"):
            raise DeliveryError(f"Comitia run {entry.run} is still active. Resume when it ends.")
        raise DeliveryError(f"Comitia run {entry.run} did not finish. Inspect it in {root}.")
    report = _read(root, binary, Report, "report", str(entry.run))
    receipt.status = report.status
    if (
        report.run != entry.run
        or report.material != paths
        or report.recipe != receipt.recipe
        or report.goal != receipt.goal
        or report.format != receipt.format
        or report.prior != receipt.prior
        or not report.approved_via.strip()
        or report.status not in ("done", "partial")
    ):
        raise DeliveryError(f"Comitia report {entry.run} does not match the approved plan.")
    receipt.approved_via = report.approved_via
    receipt.disagreements = report.disagreements
    receipt.findings = report.findings
    receipt.sessions = report.sessions
    return _assessment(
        receipt,
        previous,
        partial=report.status == "partial" or entry.status == "partial" or bool(report.failures),
        failures=report.failures,
    )


def _run(
    plan: PlanRun,
    profile: str,
    material: str,
    *,
    head: str | None = None,
    number: int = 0,
    previous: ComitiaReview | None = None,
) -> Assessment:
    if not approval.can_confirm():
        raise DeliveryError("Continue with Comitia in a separate terminal.")
    root = plan.checkout.resolve()
    binary = executable()
    goal = load_prompt_template("comitia-plan.md" if head else "comitia-discuss.md").strip()
    prior = previous.run_id if previous else None
    with TemporaryDirectory(prefix="wade-comitia-") as folder:
        file = Path(folder).resolve() / ("proposal.md" if head else "options.md")
        data = material.encode()
        digest = hashlib.sha256(data).hexdigest()
        file.write_bytes(data)
        args = [profile, "--material", str(file), "--goal", goal]
        if prior:
            args.extend(["--prior", str(prior)])
        # An earlier linked review must never downgrade to path matching.
        check = (
            None
            if previous and previous.version == 2
            else _read(root, binary, Preview, "check", *args)
        )
        if check is None or check.version == 2:
            origin = "wade-" + plan.id + ("-review" if head else "-discussion")
            key = uuid4().hex
            args.extend(["--origin", origin, "--launch-key", key])
            check = _read(root, binary, Preview, "check", *args)
            _verify_contract(check, origin, key, review=bool(head))
        elif check.version != 1 or check.integration_version is not None:
            raise DeliveryError("Unsupported Comitia preview. Check the installed integration.")

        if (
            check.refusals
            or check.root != str(root)
            or check.recipe != profile
            or check.goal != goal
            or check.prior != prior
            or len(check.material) != 1
            or check.material[0].path != str(file)
            or check.material[0].sha256 != digest
        ):
            raise DeliveryError(f"Cannot verify the Comitia plan for {profile}.")
        receipt = ComitiaReview(**check.model_dump())
        attempt = Attempt(
            stage="plan_review" if head else "discussion",
            comitia=receipt,
            material=digest,
            head=head,
            round=number,
            base=plan.target.revision,
            scope=requirements.plan_scope(plan),
            explanation=plan.explanation,
        )
        attempt.link_retry(plan.attempts)
        plan.attempts.append(attempt)
        records.save(plan)
        try:
            # Do not pipe, answer or replace Comitia's native approval. Its CLI
            # checks this exact plan ID again and renders the full review live.
            command = [binary, "run", *args, "--plan", check.plan_id]
            # A closing terminal must also end the reviewers Comitia launched.
            shield = [sys.executable, "-I", "-m", "wade.utils.hangup", *command]
            code = (
                terminal.converse(shield, root, can_finish=False)
                if jobs.current()
                else subprocess.run(command, cwd=root).returncode
            )
            if code in (2, 3):
                attempt.outcome = "cancelled"
                raise DeliveryError("Comitia declined or refused the plan. No round spent.")
            # A panel may exit nonzero after saving a usable partial report.
            receipt.status = "awaiting_report"
            records.save(plan)
            result = _report(root, binary, receipt, previous)
            _record(attempt, result)
            return result
        except jobs.Stopped:
            # The developer ended this one from the page. It spends no round.
            attempt.outcome = "cancelled"
            raise
        except (DeliveryError, OSError):
            if attempt.outcome == "running":
                attempt.outcome = "failed"
            raise
        finally:
            # Ctrl+C can interrupt our wait after the panel saved its report.
            # Leave the original attempt running for the same lookup as a crash.
            if attempt.outcome != "running":
                runtime.finish(plan, attempt)


def _last_review(attempts: list[Attempt]) -> ComitiaReview | None:
    """Pair the usable native --prior with the latest cumulative open findings."""
    carried: ComitiaReview | None = None
    for attempt in reversed(attempts):
        panel = attempt.comitia
        if (
            attempt.stage != "plan_review"
            or not panel
            or not panel.approved_via
            or panel.status not in ("done", "partial")
        ):
            continue
        if panel.carried:
            carried = carried or panel
            continue
        if carried:
            return panel.model_copy(update={"findings": carried.findings, "carried": True})
        return panel
    return None


def _pending(receipt: ComitiaReview) -> bool:
    # An absent or unrecognized state is never authority for a second launch.
    return receipt.version == 2 and receipt.status not in {
        "done",
        "partial",
        "failed",
        "stopped",
        "inconsistent",
    }


def recover(plan: PlanRun, command: str) -> None:
    """Consult the matching run after a controller restart or interrupted read."""
    if not plan.attempts:
        return
    attempt = plan.attempts[-1]
    receipt = attempt.comitia
    if not receipt or (
        attempt.outcome != "running"
        and receipt.status not in {"awaiting_report", "starting", "running"}
        and not (attempt.outcome == "failed" and _pending(receipt))
    ):
        return
    if receipt.version == 2:
        review = attempt.stage == "plan_review"
        origin = "wade-" + plan.id + ("-review" if review else "-discussion")
        _verify_contract(receipt, origin, receipt.launch_key or "", review=review)
        if len(receipt.material) != 1 or receipt.material[0].sha256 != attempt.material:
            raise DeliveryError("Comitia material does not match the saved attempt.")
    attempt.outcome = "running"
    if receipt.version != 2:
        receipt.status = "awaiting_report"
    previous = _last_review(plan.attempts[:-1]) if receipt.prior else None
    try:
        result = _report(plan.checkout, executable(), receipt, previous)
    except DeliveryError as exc:
        if receipt.status in ("running", "starting") or _pending(receipt):
            raise
        attempt.outcome = "failed"
        if (
            receipt.version == 2
            or receipt.status != "awaiting_report"
            or not approval.confirm_action(
                f"{exc} Leave the result unverified and allow a new paid attempt within the limit?",
                command,
            )
        ):
            raise
        receipt.status = "unavailable"
    else:
        _record(attempt, result)
    finally:
        if attempt.outcome != "running":
            runtime.finish(plan, attempt)


def review(plan: PlanRun, digest: str, number: int) -> Assessment:
    choice = plan.recipe.plan_review
    assert choice and choice.profile and plan.bundle
    content = [
        f"Base {plan.target.base} at {plan.target.revision}",
        requirements.plan_material(plan),
        plan.bundle.model_dump_json(indent=2),
    ]
    if plan.explanation:
        content.append("Planner response\n\n" + plan.explanation)
    previous = _last_review(plan.attempts)
    if previous and previous.carried:
        content.append(
            "Open findings from earlier reviews\n"
            + "\n".join(
                f"{f.id} · {f.title}\n{f.detail}" for f in previous.findings if f.status == "open"
            )
        )
    return _run(
        plan,
        choice.profile,
        "\n\n".join(content),
        head=digest,
        number=number,
        previous=previous,
    )


def describe(attempt: Attempt, checkout: Path, *, findings: bool = False) -> list[str]:
    """What a finished panel said, and where to read all of it."""
    panel = attempt.comitia
    if not panel or not panel.run_id:
        return []
    lines = [
        f"Comitia {panel.recipe} · {attempt.outcome} · comitia report {panel.run_id} in {checkout}"
    ]
    if not checkout.exists():
        lines = [
            f"Comitia {panel.recipe} · {attempt.outcome} · run {panel.run_id} from {checkout}",
            "Checkout removed. Find the original store with comitia runs --worktrees.",
        ]
    if attempt.incomplete:
        lines.append(attempt.incomplete)
    if panel.advice:
        lines.append("Advice · " + panel.advice)
    if findings:
        lines += [f"{f.id} · {f.title}\n{f.detail}".strip() for f in panel.findings]
    return lines + ["Disagreement · " + d.describe() for d in panel.disagreements]


def discuss(plan: PlanRun) -> None:
    """A discussion is advisory. Only the developer's choice becomes a planning input."""
    if not plan.options or plan.approach:
        return
    previous = next(
        (
            a
            for a in reversed(plan.attempts)
            if a.stage == "discussion" and a.outcome == "succeeded" and a.comitia
        ),
        None,
    )
    if not previous:
        options = "\n".join(f"- {option}" for option in plan.options)
        _run(plan, "decision-debate", requirements.plan_material(plan) + "\n\nOptions\n" + options)
        if plan.attempts[-1].incomplete:
            raise DeliveryError("Comitia discussion incomplete. Resume to try again.")
    if not approval.can_confirm():
        raise DeliveryError("Select the approach in a separate terminal.")
    discussed = next(
        a for a in reversed(plan.attempts) if a.stage == "discussion" and a.outcome == "succeeded"
    )
    for line in describe(discussed, plan.checkout, findings=True):
        prompts.note(line)
    index = prompts.select("Which approach should guide the plan?", ["Pause here", *plan.options])
    if not index:
        raise DeliveryError("No approach selected. The discussion is saved.")
    plan.approach = plan.options[index - 1]
    records.save(plan)


def _verify_contract(preview: Preview, origin: str, key: str, *, review: bool) -> None:
    kind = "findings" if review else "decision"
    if (
        preview.version != 2
        or preview.integration_version != 1
        or preview.origin != origin
        or preview.launch_key != key
        or not preview.recipe_sha
        or len(preview.recipe_sha) != 64
        or any(c not in "0123456789abcdef" for c in preview.recipe_sha)
        or not preview.primary
        or preview.declared.get(preview.primary) != kind
        or len(set(s.id for s in preview.seats)) != len(preview.seats)
    ):
        raise DeliveryError(f"Comitia must support integration v1 with a read-only {kind} output.")


def _linked_report(
    root: Path, binary: str, receipt: ComitiaReview, previous: ComitiaReview | None
) -> Assessment:
    if not receipt.launch_key or receipt.root != str(root.resolve()):
        raise DeliveryError("Cannot verify this Comitia launch.")
    report = _read(
        root, binary, native.LinkedReport, "integration", "--launch-key", receipt.launch_key
    )
    if (
        report.plan_id != receipt.plan_id
        or report.recipe_sha != receipt.recipe_sha
        or report.run != (receipt.run_id or report.run)
        or report.root != receipt.root
        or report.origin != receipt.origin
        or report.launch_key != receipt.launch_key
        or report.material != receipt.material
        or report.recipe != receipt.recipe
        or report.goal != receipt.goal
        or report.format != receipt.format
        or report.declared != receipt.declared
        or report.primary != receipt.primary
        or report.prior != receipt.prior
        or not report.approved_via.strip()
    ):
        raise DeliveryError("The Comitia run differs from the approved plan.")
    receipt.run_id = report.run
    receipt.status = report.status
    receipt.sessions = panel_usage(report.usage_summary_v1, "comitia", report.run)
    receipt.signals = panel_signals(report.insights_v1, receipt.sessions)
    receipt.disagreements = report.disagreements
    if report.status not in ("done", "partial"):
        raise DeliveryError(f"Comitia run {report.run} is {report.status}. No review credit.")
    partial = report.status == "partial" or bool(report.failures)
    primary = report.outputs.get(report.primary)
    if not primary or primary.value is None:
        if partial and report.declared.get(report.primary) == "findings":
            receipt.findings = ()
            receipt.approved_via = report.approved_via
            return _assessment(receipt, previous, partial=True, failures=report.failures)
        raise DeliveryError(f"Comitia run {report.run} lacks its primary output.")
    if primary.type != report.declared[report.primary] or (
        not partial and primary.status != "available"
    ):
        raise DeliveryError("Unexpected Comitia output.")
    if primary.type == "decision" and isinstance(primary.value, str) and primary.value.strip():
        receipt.advice = primary.value
    elif primary.type == "findings":
        try:
            receipt.findings = TypeAdapter(tuple[native.Finding, ...]).validate_json(
                json.dumps(primary.value), strict=True
            )
        except ValueError:
            raise DeliveryError("Invalid Comitia findings.") from None
    else:
        raise DeliveryError("Unexpected Comitia output.")
    receipt.approved_via = report.approved_via
    return _assessment(receipt, previous, partial=partial, failures=report.failures)
