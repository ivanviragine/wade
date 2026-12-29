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
    Answer,
    ComitiaReview,
    History,
    Person,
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
            raise DeliveryError(
                f"Comitia {name} needs non-Delphi findings without human or MCP seats."
            )
        if item.missing:
            missing = ", ".join(item.missing)
            raise DeliveryError(
                f"Comitia {name} needs {missing}. Install it or choose another plan review profile."
            )


def _matches(seat: Person, actual: Person) -> bool:
    # Comitia can report an observed model when the profile used a tool's default.
    return (
        seat.tool == actual.tool
        and seat.effort == actual.effort
        and (not seat.model or seat.model == actual.model)
    )


def _participants(preview: Preview, answers: tuple[Answer, ...]) -> bool:
    expected = [s for s in preview.seats if s.role == "participant"]
    return len(expected) == len(answers) and all(
        a.id == s.id and a.stated is not None and _matches(s, a)
        for s, a in zip(expected, answers, strict=True)
    )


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
    writer = next(s for s in receipt.seats if s.role == "report writer")
    if (
        report.run != entry.run
        or report.material != paths
        or report.recipe != receipt.recipe
        or report.goal != receipt.goal
        or report.format != receipt.format
        or report.prior != receipt.prior
        or report.approval != receipt.approval
        or not report.approved_via.strip()
        or not _matches(writer, report.written_by)
    ):
        raise DeliveryError(f"Comitia report {entry.run} does not match the approved plan.")
    receipt.approved_via = report.approved_via
    receipt.disagreements = report.disagreements
    receipt.findings = report.findings
    receipt.sessions = report.sessions
    ids = {f.id for f in report.findings}
    if len(ids) != len(report.findings) or (
        previous and any(f.id not in ids for f in previous.findings if f.status == "open")
    ):
        # Do not let a partial result replace an earlier list it failed to carry.
        receipt.status = "inconsistent"
        raise DeliveryError("Comitia did not account for each finding.")
    if (
        report.status != "done"
        or entry.status != "done"
        or report.failures
        or (not report.findings and any(a.stated for a in report.participants))
        or not _participants(receipt, report.participants)
    ):
        raise DeliveryError(f"Comitia report {entry.run} is incomplete. No review credit.")
    return Assessment(
        summary=f"Comitia {receipt.recipe} · run {entry.run}",
        findings=tuple(
            Finding(
                description=f"{f.id} · {f.title}\n{f.detail}".strip(),
                paths=(),
                blocking=f.severity == "blocker",
            )
            for f in report.findings
            if f.status == "open"
        ),
        risks=tuple(d.describe() for d in report.disagreements),
        covers_task=True,
        docs="not_applicable",
        docs_reason="Plan only",
        docs_paths=(),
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
        elif (
            check.version != 1
            or check.integration_version is not None
            or any(s.role == "synthesizer" for s in check.seats)
        ):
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
            or not any(s.role == "participant" for s in check.seats)
            or (check.version == 1 and sum(s.role == "report writer" for s in check.seats) != 1)
            or any(s.commands or s.mcp for s in check.seats)
        ):
            raise DeliveryError(f"Cannot verify a read-only Comitia plan for {profile}.")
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
            # A v2 launcher can exit after the owner persisted a complete report.
            # The same verified lookup decides the outcome after either exit.
            if code and receipt.version != 2:
                raise DeliveryError(f"Comitia failed. Inspect comitia runs in {root}.")
            receipt.status = "awaiting_report"
            records.save(plan)
            result = _report(root, binary, receipt, previous)
            if head:
                attempt.assessment = result
            attempt.outcome = "succeeded"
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


def _last_review(plan: PlanRun) -> ComitiaReview | None:
    return next(
        (
            a.comitia
            for a in reversed(plan.attempts)
            if a.stage == "plan_review"
            and a.comitia
            and a.comitia.approved_via
            and a.comitia.status in ("done", "partial")
        ),
        None,
    )


def _pending(receipt: ComitiaReview) -> bool:
    # An absent or unrecognized state is never authority for a second launch.
    return receipt.version == 2 and receipt.status not in {"done", "partial", "failed", "stopped"}


def recover(plan: PlanRun, command: str) -> None:
    """Consult the matching run after a controller restart or interrupted read."""
    if not plan.attempts:
        return
    attempt = plan.attempts[-1]
    receipt = attempt.comitia
    if not receipt or (
        attempt.outcome != "running"
        and receipt.status != "awaiting_report"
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
    previous = _last_review(plan) if receipt.prior else None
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
        if attempt.stage == "plan_review":
            attempt.assessment = result
        attempt.outcome = "succeeded"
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
    return _run(
        plan,
        choice.profile,
        "\n\n".join(content),
        head=digest,
        number=number,
        previous=_last_review(plan),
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
        or any(s.role == "report writer" or s.tool == "human" for s in preview.seats)
        or not {"file_edits", "shell_writes"} <= set(preview.require_blocked)
        or preview.format == "delphi"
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
        or report.approval != receipt.approval
        or not report.approved_via.strip()
    ):
        raise DeliveryError("The Comitia run differs from the approved plan.")
    receipt.run_id = report.run
    receipt.status = report.status
    receipt.sessions = panel_usage(report.usage_summary_v1, "comitia", report.run)
    receipt.signals = panel_signals(report.insights_v1, receipt.sessions)
    receipt.disagreements = report.disagreements
    if (
        report.status != "done"
        or report.failures
        or report.completed != tuple(s.id for s in receipt.seats)
        or set(report.outputs) != set(report.declared)
        or any(
            out.type != report.declared[key] or out.status != "available" or out.value is None
            for key, out in report.outputs.items()
        )
    ):
        raise DeliveryError(f"Comitia run {report.run} has incomplete evidence. No review credit.")
    primary = report.outputs[report.primary]
    if primary.type == "decision" and isinstance(primary.value, str) and primary.value.strip():
        receipt.advice = primary.value
    elif primary.type == "findings":
        try:
            receipt.findings = TypeAdapter(tuple[native.Finding, ...]).validate_json(
                json.dumps(primary.value), strict=True
            )
        except ValueError:
            raise DeliveryError("Invalid Comitia findings.") from None
        ids = {f.id for f in receipt.findings}
        if len(ids) != len(receipt.findings) or (
            previous and any(f.id not in ids for f in previous.findings if f.status == "open")
        ):
            raise DeliveryError("Comitia did not account for each prior finding.")
    else:
        raise DeliveryError("Unexpected Comitia output.")
    receipt.approved_via = report.approved_via
    return Assessment(
        summary=f"Comitia {receipt.recipe} · run {report.run}",
        findings=tuple(
            Finding(
                description=f"{f.id} · {f.title}\n{f.detail}".strip(),
                paths=(),
                blocking=f.severity == "blocker",
            )
            for f in receipt.findings
            if f.status == "open"
        ),
        risks=tuple(d.describe() for d in report.disagreements),
        covers_task=primary.type == "findings",
        docs="not_applicable",
        docs_reason="Plan only",
        docs_paths=(),
    )
