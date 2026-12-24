"""One explicit handoff for interactive planning, local files and collected plans."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from wade.git.checkout import checkout_locations
from wade.git.delivery import remote_target
from wade.models.plan_bundle import BUNDLE_MARKER, PlanBundle, PlanMember
from wade.models.recipe import Requirements
from wade.models.run import PlanInput, PlanRun, ProposedTask
from wade.models.task import Complexity, PlanFile
from wade.services import jobs, requirements
from wade.services.delivery import records
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target
from wade.utils import safe_state
from wade.utils.filelock import file_lock
from wade.utils.gitref import is_valid_git_ref
from wade.utils.markdown import scan_markdown_structure

_INPUT = ("delivery", "plan-input")
_LIMIT = 2_000_000


def read_artifact(path: Path) -> str:
    """Read one explicitly named native artifact, bounded and without following a link."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Plan source must be a regular file")
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("Plan source exceeds the 2 MB import limit")
    return data.decode("utf-8")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field in plan bundle")
        result[key] = value
    return result


def parse_artifact(markdown: str) -> PlanBundle:
    """Accept one Markdown plan or one explicit envelope, never infer task boundaries."""
    if not markdown.strip() or len(markdown.encode("utf-8")) > _LIMIT:
        raise ValueError("native plan is blank or exceeds the 2 MB import limit")
    if not markdown.strip().startswith("<!-- wade:plan-bundle:"):
        return PlanBundle(plans=(PlanMember(filename="PLAN.md", markdown=markdown),))
    match = re.fullmatch(
        re.escape(BUNDLE_MARKER) + r"\s*```json\s*\n(.*)\n```\s*",
        markdown.strip(),
        re.DOTALL,
    )
    if match is None:
        raise ValueError("malformed or unsupported WADE plan bundle envelope")
    return PlanBundle.model_validate(json.loads(match[1], object_pairs_hook=_unique_keys))


def parse(member: PlanMember) -> PlanFile:
    """Read only actual top-level plan fields. Examples may contain other plans."""
    text = member.markdown
    headings = [h for h in scan_markdown_structure(text).headings if h.level <= 2]
    titles = [h for h in headings if h.level == 1]
    if len(titles) != 1 or titles[0] != headings[0] or not titles[0].title:
        raise DeliveryError(f"{member.filename} needs exactly one # Title before the sections.")
    title = titles[0]
    sections: dict[str, str] = {}
    for index, heading in enumerate(headings[1:], start=1):
        key = heading.title.lower()
        if key not in ("complexity", "base branch", "depends on"):
            continue
        if key in sections:
            raise DeliveryError(f"Repeated ## {heading.title} in {member.filename}.")
        end = headings[index + 1].start if index + 1 < len(headings) else len(text)
        sections[key] = text[heading.end : end].strip()
    estimate = re.match(
        r"^(easy|medium|complex|very_complex)\b", sections.get("complexity", ""), re.I
    )
    if not estimate:
        raise DeliveryError(f"Add a valid ## Complexity in {member.filename}.")
    base = sections.get("base branch", "").strip("`'\"")
    if "base branch" in sections and (not base or not is_valid_git_ref(base)):
        raise DeliveryError(f"Invalid ## Base Branch in {member.filename}.")
    return PlanFile(
        path=Path(member.filename),
        title=title.title,
        body=text[title.end :].strip(),
        complexity=Complexity(estimate[1].lower()),
        base_branch=base or None,
        sections=sections,
    )


def _members(bundle: PlanBundle) -> PlanBundle:
    members = []
    for member in bundle.plans:
        refs = parse(member).sections.get("depends on")
        if refs is not None:
            deps = tuple(
                re.sub(r"^[-*+]\s+", "", name.strip()).strip("`")
                for name in re.split("[,\n]", refs)
                if name.strip()
            )
            if member.depends_on and member.depends_on != deps:
                raise DeliveryError(f"Conflicting dependencies in {member.filename}.")
            member = member.model_copy(update={"depends_on": deps})
        members.append(member)
    return PlanBundle(plans=tuple(members), knowledge_proposals=bundle.knowledge_proposals)


def normalize(value: PlanInput) -> PlanInput:
    """Check every member's own fields before anyone relies on the bundle."""
    return value.model_copy(update={"bundle": _members(value.bundle)})


def read(files: list[Path], *, stdin: str | None = None, explanation: str = "") -> PlanInput:
    """Never scan a directory or native history to guess the planner's answer."""
    try:
        if stdin is not None:
            if files:
                raise DeliveryError("Choose files or stdin for one handoff.")
            source = parse_artifact(stdin)
        else:
            members = []
            size = 0
            for path in files:
                text = read_artifact(path)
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
    targets = {plan.target.base: plan.target}
    for member in bundle.plans:
        parsed = parse(member)
        assert parsed.complexity
        base = parsed.base_branch or plan.target.base
        if plan.task and len(bundle.plans) == 1 and base != plan.target.base:
            raise DeliveryError(
                "The plan changes the selected base. Review the target with --base."
            )
        # An existing task owns its brief. For a new task the proposal becomes that brief.
        creating = not plan.task or len(bundle.plans) > 1
        documents: Requirements = ()
        if creating and requirements.sources(parsed.body):
            if base not in targets:
                targets[base] = resolve_target(plan.root, explicit=base)
            documents = requirements.read(plan.root, targets[base], parsed.body)
        elif base not in verified:
            remote_target(plan.root, base)
        verified.add(base)
        result.append(
            ProposedTask(
                filename=member.filename,
                title=parsed.title,
                complexity=parsed.complexity,
                base=base,
                depends_on=member.depends_on,
                requirements=documents,
            )
        )
    proposed = tuple(result)
    requirements.texts(plan.requirements, proposed)
    return proposed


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


def submitted(common: Path, ticket: str) -> bool:
    """Whether an answer is waiting, without reading a plan of several megabytes."""
    return ticket + ".json" in (safe_state.list_state_files(common, _INPUT) or ())


def pending(plan: PlanRun) -> bytes | None:
    """A missing input directory is normal until the first terminal submission."""
    try:
        return safe_state.read_state_file_strict(
            plan.common, _INPUT, plan.ticket + ".json", max_bytes=4_000_000
        )
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise DeliveryError("Cannot read the pending plan. Inspect the saved files.") from exc


def take(plan: PlanRun, submission: PlanInput | None = None) -> PlanInput | None:
    """Accept one explicit revision or collect the pending handoff under the same lock."""
    name = plan.ticket + ".json"
    edited = submission is not None
    with file_lock(plan.common / ".wade" / plan.id, create_parent=False):
        if submission is None:
            raw = pending(plan)
            if raw is None:
                return None
            try:
                submission = PlanInput.model_validate_json(raw)
            except ValidationError:
                raise DeliveryError("Cannot decode the submitted plan. Submit it again.") from None
        assign(plan, submission)
        plan.ticket = uuid4().hex
        records.save(plan)
        if edited:
            jobs.applied()
        safe_state.delete_state_file(plan.common, _INPUT, name)
        return submission


def assign(plan: PlanRun, submission: PlanInput) -> None:
    if plan.publication:
        raise DeliveryError(
            "Already published or in progress. Resume publication or start a new plan."
        )
    bundle = _members(submission.bundle)
    proposed = tasks(plan, bundle)
    plan.bundle = bundle
    plan.tasks = proposed
    plan.explanation = submission.explanation
    plan.phase = "submitted"
    plan.accepted.clear()


def estimates(source: PlanInput, changes: Sequence[str]) -> PlanInput:
    """Edit the actual complexity field. Submit the result to the usual plan review."""
    members = {m.filename: m for m in source.bundle.plans}
    seen: set[str] = set()
    for change in changes:
        name, _, value = change.partition("=")
        if name not in members or name in seen or value not in set(Complexity):
            raise DeliveryError("Use one --estimate PLAN-name.md=easy per named plan member.")
        seen.add(name)
        member = members[name]
        parse(member)
        start = next(
            h.end
            for h in scan_markdown_structure(member.markdown).headings
            if h.level == 2 and h.title.lower() == "complexity"
        )
        tail = re.sub(r"^(\s*)\w+", r"\g<1>" + value, member.markdown[start:], count=1)
        members[name] = member.model_copy(update={"markdown": member.markdown[:start] + tail})
    bundle = source.bundle.model_copy(update={"plans": tuple(members.values())})
    return source.model_copy(update={"bundle": bundle})


def task_body(member: PlanMember, base: str, dependencies: tuple[str, ...]) -> str:
    """Replace filename-only fields with the resulting task's actual links."""
    fields = parse(member)
    body = fields.body
    headings = [h for h in scan_markdown_structure(body).headings if h.level <= 2]
    for i in reversed(range(len(headings))):
        h = headings[i]
        if h.title.lower() in ("depends on", "complexity", "base branch"):
            end = headings[i + 1].start if i + 1 < len(headings) else len(body)
            body = body[: h.start] + body[end:]
    parts = ["## Complexity\n\n" + fields.sections["complexity"], f"## Base Branch\n\n{base}"]
    if dependencies:
        parts.append("## Dependencies\n\n**Depends on:** " + ", ".join(dependencies))
    parts.append(body.strip())
    return "\n\n".join(parts).strip()
