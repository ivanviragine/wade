"""Crossby owns Plan mode, startup protocol and the collected-session transport."""

from __future__ import annotations

import hashlib
import shlex
import sys
from contextlib import suppress
from pathlib import Path

from crossby import api
from crossby.ai_tools import (
    AbstractAITool,
    InteractiveLaunchEvent,
    InteractiveLaunchEventKind,
    InteractiveSession,
    PlanSessionError,
    preflight_plan_session,
    terminal_interaction_handler,
)
from crossby.ai_tools.plan_mode import PlanModeLaunchError
from crossby.models.ai import (
    PlanArtifactLocation,
    PlanInteraction,
    PlanInteractionOutcome,
    PlanInteractionResponse,
    PlanSessionRequest,
)

from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.recipe import Participant, ResolvedRecipe
from wade.models.run import Attempt, PlanInput, PlanRun
from wade.services import jobs, requirements
from wade.services.delivery import comitia, plan_input, records, runtime, terminal
from wade.services.delivery.records import DeliveryError
from wade.ui import prompts
from wade.utils import safe_state
from wade.utils.templates import load_prompt_template


def interact(interaction: PlanInteraction) -> PlanInteractionResponse:
    """Present native IDs/constraints; Crossby validates and transports every response."""
    if not prompts.is_tty():
        return PlanInteractionResponse(outcome=PlanInteractionOutcome.SKIPPED)
    try:
        return terminal_interaction_handler(interaction)
    except EOFError:
        return PlanInteractionResponse(outcome=PlanInteractionOutcome.SKIPPED)
    except KeyboardInterrupt:
        return PlanInteractionResponse(outcome=PlanInteractionOutcome.CANCELLED)


def _directory(tool: AbstractAITool, root: Path) -> Path | None:
    if tool.capabilities().plan_mode.artifact_location == PlanArtifactLocation.REQUESTED_PATH:
        return root / ".wade" / "plans" / "native"
    return None


def _request(person: Participant, path: Path, prompt: str) -> PlanSessionRequest:
    return PlanSessionRequest(
        working_dir=path,
        prompt=prompt,
        model=person.model,
        effort=runtime.effort(person),
        plan_output_dir=_directory(AbstractAITool.get(person.tool), path),
    )


def preflight(recipe: ResolvedRecipe, root: Path, *, generate: bool) -> None:
    choice = recipe.plan_review
    if choice and choice.runner == "comitia":
        comitia.executable()
    elif choice:
        if not choice.reviewer or choice.runner != "wade":
            raise DeliveryError("This installation needs a WADE plan reviewer.")
        runtime.check_review(
            runtime.request(
                choice.reviewer,
                root,
                load_prompt_template("delivery-plan-review.md"),
                timeout_seconds=recipe.helper_timeout_seconds,
            )
        )
    if not generate:
        return
    person = recipe.planner
    if not person or person.tool not in AbstractAITool.detect_installed():
        raise DeliveryError("Install the selected planner or supply an explicit plan file.")
    tool = AbstractAITool.get(person.tool)
    template = load_prompt_template("delivery-plan.md")
    try:
        if tool.capabilities().supports_plan_mode:
            runtime.check_choice(person, tool)
            tool.validate_plan_mode_request(
                plan_mode=True,
                initial_message=template,
                working_dir=root,
                plan_output_dir=_directory(tool, root),
            )
        elif jobs.current():
            raise DeliveryError(
                f"{person.tool} cannot plan in the browser. Choose another planner "
                "or continue in a terminal."
            )
        else:
            preflight_plan_session(person.tool, _request(person, root, template))
    except (PlanModeLaunchError, PlanSessionError) as exc:
        raise DeliveryError(f"Cannot start {person.tool} Plan mode. {exc}") from exc


def instructions(plan: PlanRun) -> str:
    scope = (
        "Propose one plan for this existing task. Keep the selected base."
        if plan.inline
        else "Split only independently useful work into separate plans."
    )
    previous = plan.bundle.model_dump_json() if plan.bundle else ""
    return load_prompt_template("delivery-plan.md").format(
        knowledge=runtime.knowledge_note(plan.target.config.knowledge.enabled),
        brief=requirements.material(requirements.planning_brief(plan), plan.requirements),
        method=plan.methods["planner"],
        cleanup=runtime.cleanup_note(plan.methods, "plan_cleanup"),
        base=plan.target.base,
        bundle_marker=BUNDLE_MARKER,
        scope=scope,
        prior=(previous + "\n" + plan.feedback).strip() or "None",
        submit=shlex.join([sys.executable, "-I", "-m", "wade", "submit"]),
    )


def converse(plan: PlanRun) -> None:
    """Hold one native Plan mode session in this process's terminal."""
    person = plan.recipe.planner
    assert person
    prompt = instructions(plan)
    adapter = AbstractAITool.get(person.tool)
    deferred = adapter.capabilities().plan_mode.supports_ready_event
    directory = _directory(adapter, plan.checkout)
    if directory:
        # A fresh checkout may have no project .gitignore. Keep host-generated
        # scratch plans outside the candidate even in that first run.
        parts = ("plans", "native")
        if (
            not safe_state.exclusive_write_state_file(plan.checkout, parts, ".gitignore", "*\n")
            and safe_state.read_state_file(plan.checkout, parts, ".gitignore") != b"*\n"
        ):
            raise DeliveryError("Cannot prepare the planner output directory.")
    ready = submitted = False

    def receive(event: InteractiveLaunchEvent, session: InteractiveSession) -> None:
        nonlocal ready, submitted
        if event.tool_id != person.tool:
            raise DeliveryError("Plan startup event belongs to a different tool.")
        if event.kind == InteractiveLaunchEventKind.PLAN_READY:
            if ready:
                raise DeliveryError("The planner signalled readiness twice.")
            ready = True
            session.send_message(prompt)
        elif event.kind == InteractiveLaunchEventKind.MESSAGE_SUBMITTED:
            if not ready or submitted:
                raise DeliveryError("Unexpected plan submission event.")
            submitted = True

    code = runtime.interactive(
        plan,
        adapter,
        working_dir=plan.checkout,
        prompt=None if deferred else prompt,
        model=person.model,
        effort=runtime.effort(person),
        plan_mode=True,
        plan_output_dir=directory,
        on_event=receive if deferred else None,
        owned_process=True,
    )
    if code or (deferred and not submitted):
        raise DeliveryError("The planner did not finish. The checkout is preserved.")


def generate(plan: PlanRun) -> PlanInput | None:
    person = plan.recipe.planner
    assert person
    adapter = AbstractAITool.get(person.tool)
    prompt = instructions(plan)
    attempt = Attempt(
        stage="planner",
        participant=person,
        base=plan.target.revision,
        material=hashlib.sha256(prompt.encode()).hexdigest(),
        scope=plan.scope_digest,
    )
    plan.attempts.append(attempt)
    plan.phase = "planning"
    records.save(plan)
    attempt.outcome = "failed"
    try:
        if adapter.capabilities().supports_plan_mode:
            if not jobs.current():
                converse(plan)
            elif terminal.converse(
                [sys.executable, "-I", "-m", "wade.services.delivery.planner", plan.id],
                plan.checkout,
            ):
                raise DeliveryError("The planner did not finish. The checkout is preserved.")
            value = plan_input.take(plan)
        else:
            result = adapter.run_plan_session(
                _request(person, plan.checkout, prompt),
                interaction_handler=interact,
            )
            if result.usage:
                with suppress(ValueError):
                    attempt.usage = api.RunUsage.model_validate(
                        {
                            **result.usage.model_dump(include=set(api.RunUsage.model_fields)),
                            "source": "plan_session",
                            "scope": "session",
                        }
                    )
            if result.tool != person.tool or result.exit_code:
                raise DeliveryError("The planner did not return a successful session.")
            value = plan_input.read([], stdin=result.plan)
            plan_input.assign(plan, value)
        attempt.outcome = "succeeded" if value else "cancelled"
        return value
    except jobs.Stopped:
        attempt.outcome = "cancelled"
        raise
    except (PlanModeLaunchError, PlanSessionError) as exc:
        raise DeliveryError(f"Plan session stopped. {exc}") from exc
    finally:
        runtime.read_interactive(plan, attempt)
        runtime.finish(plan, attempt)
