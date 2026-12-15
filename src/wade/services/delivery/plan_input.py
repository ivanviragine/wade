"""One explicit handoff for interactive planning, local files and collected plans."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from wade.git.checkout import checkout_locations
from wade.git.delivery import remote_target
from wade.models.plan_bundle import PlanBundle, PlanMember
from wade.models.run import PlanInput, PlanRun, ProposedTask
from wade.services import interactive_plan_service, native_plan_service
from wade.services.delivery import records
from wade.services.delivery.records import DeliveryError
from wade.utils import safe_state
from wade.utils.filelock import file_lock
from wade.utils.gitref import is_valid_git_ref
from wade.utils.plan_validation import parse_plan_file

_INPUT = ("delivery", "plan-input")
_LIMIT = 2_000_000


def _members(bundle: PlanBundle) -> PlanBundle:
    members = []
    for member in bundle.plans:
        parsed = parse_plan_file(Path(member.filename), member.markdown)
        if not parsed.body:
            raise DeliveryError(f"{member.filename} needs implementation details.")
        refs = parsed.sections.get("depends on")
        if refs is not None:
            deps = tuple(
                name.strip().removeprefix("- ").strip()
                for name in re.split("[,\n]", refs)
                if name.strip()
            )
            if member.depends_on and member.depends_on != deps:
                raise DeliveryError(f"Conflicting dependencies in {member.filename}.")
            member = member.model_copy(update={"depends_on": deps})
        members.append(member)
    return PlanBundle(plans=tuple(members), knowledge_proposals=bundle.knowledge_proposals)


def read(files: list[Path], *, stdin: str | None = None, explanation: str = "") -> PlanInput:
    """Never scan a directory or native history to guess the planner's answer."""
    try:
        if stdin is not None:
            if files:
                raise DeliveryError("Choose files or stdin for one handoff.")
            source = native_plan_service.parse_artifact(stdin)
        else:
            members = []
            size = 0
            for path in files:
                text = interactive_plan_service.read_artifact(path)
                size += len(text.encode())
                if size > _LIMIT:
                    raise DeliveryError("The complete plan exceeds 2 MB.")
                members.append(PlanMember(filename=path.name, markdown=text))
            source = PlanBundle(plans=tuple(members))
        return PlanInput(bundle=_members(source), explanation=explanation)
    except ValidationError as exc:
        raise DeliveryError(exc.errors(include_input=False)[0]["msg"]) from None


def tasks(plan: PlanRun, bundle: PlanBundle) -> tuple[ProposedTask, ...]:
    if plan.inline and len(bundle.plans) != 1:
        raise DeliveryError(
            "Implementation needs one plan for this task. Split work with wade plan."
        )
    result = []
    verified = {plan.target.base}
    for member in bundle.plans:
        parsed = parse_plan_file(Path(member.filename), member.markdown)
        sections = parsed.sections
        if not parsed.complexity or not re.match(
            r"^(easy|medium|complex|very_complex)\b", sections.get("complexity", ""), re.I
        ):
            raise DeliveryError(f"Add a valid ## Complexity in {member.filename}.")
        base = parsed.base_branch or plan.target.base
        if "base branch" in sections and (
            not parsed.base_branch
            or len(sections["base branch"].splitlines()) != 1
            or not is_valid_git_ref(base)
        ):
            raise DeliveryError(f"Invalid ## Base Branch in {member.filename}.")
        if plan.task and len(bundle.plans) == 1 and base != plan.target.base:
            raise DeliveryError(
                "The plan changes the selected base. Review the target with --base."
            )
        if base not in verified:
            remote_target(plan.root, base)
            verified.add(base)
        result.append(
            ProposedTask(
                filename=member.filename,
                title=parsed.title,
                complexity=parsed.complexity,
                base=base,
                depends_on=member.depends_on,
            )
        )
    return tuple(result)


def submit(path: Path, value: PlanInput) -> str:
    root, common = checkout_locations(path)
    owners = [
        item
        for item in records.plans(common)
        if item.checkout == root and item.phase in ("planning", "blocked")
    ]
    if len(owners) != 1:
        raise DeliveryError("Submit from the checkout of one open plan.")
    plan = owners[0]
    tasks(plan, value.bundle)
    with file_lock(common / ".wade" / plan.id, create_parent=False):
        current = records.plan(common, plan.id)
        if not current or current.ticket != plan.ticket or current.phase != plan.phase:
            raise DeliveryError("The active plan changed. Inspect it before submitting.")
        if not safe_state.atomic_write_state_file(
            common,
            _INPUT,
            plan.ticket + ".json",
            value.model_dump_json().encode(),
            max_bytes=4_000_000,
        ):
            raise DeliveryError("Cannot save this plan submission.")
    return f"Plan received for {plan.id}. Close the planner to continue review."


def take(plan: PlanRun) -> PlanInput | None:
    name = plan.ticket + ".json"
    with file_lock(plan.common / ".wade" / plan.id, create_parent=False):
        try:
            raw = safe_state.read_state_file_strict(plan.common, _INPUT, name, max_bytes=4_000_000)
        except safe_state.StateFileError as exc:
            if isinstance(exc.__cause__, FileNotFoundError):
                return None
            raise DeliveryError("Cannot read the pending plan. Inspect the saved files.") from exc
        submission = PlanInput.model_validate_json(raw)
        plan.ticket = uuid4().hex
        assign(plan, submission)
        records.save(plan)
        safe_state.delete_state_file(plan.common, _INPUT, name)
        return submission


def assign(plan: PlanRun, submission: PlanInput) -> None:
    bundle = _members(submission.bundle)
    proposed = tasks(plan, bundle)
    plan.bundle = bundle
    plan.tasks = proposed
    plan.explanation = submission.explanation
    plan.phase = "submitted"
    plan.accepted.clear()
