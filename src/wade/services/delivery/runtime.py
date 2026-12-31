"""Crossby owns invocation, transport and JSON decoding. WADE verifies the result."""

from __future__ import annotations

import hashlib
import json
import shlex
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from crossby import api
from crossby.ai_tools import AbstractAITool
from pydantic import BaseModel

from wade.models.recipe import Participant, Preview
from wade.models.run import Assessment, Attempt, Coverage, PlanRun, Proposal, Regression, Run, Stage
from wade.services import jobs, requirements
from wade.services.delivery import records
from wade.services.delivery.records import DeliveryError
from wade.ui.console import console, literal
from wade.utils import safe_state
from wade.utils.templates import load_prompt_template


def knowledge_note(enabled: bool) -> str:
    if not enabled:
        return ""
    command = shlex.join([sys.executable, "-I", "-m", "wade", "knowledge"])
    return load_prompt_template("knowledge-feedback.md").format(command=command)


def cleanup_note(
    methods: dict[str, str], role: Literal["plan_cleanup", "implementation_cleanup"]
) -> str:
    # Runs approved before cleanup was available keep their original instructions.
    if role not in methods:
        return ""
    return load_prompt_template("delivery-cleanup.md").format(method=methods[role].strip())


def effort(person: Participant) -> api.EffortLevel | None:
    try:
        return api.EffortLevel(person.effort) if person.effort else None
    except ValueError:
        raise DeliveryError(f"Unknown effort {person.effort!r} for {person.tool}.") from None


def request(
    person: Participant,
    root: Path,
    prompt: str,
    *,
    readable_dirs: tuple[Path, ...] = (),
    schema: type[BaseModel] = Assessment,
    inspection_range: str | None = None,
    inspect: bool = True,
    timeout_seconds: float = 900,
) -> api.AskRequest:
    req = api.AskRequest(
        backend=api.CliBackend(tool=person.tool, model=person.model, effort=effort(person)),
        workspace=api.ProjectWorkspace(path=root),
        prompt=prompt,
        readable_dirs=readable_dirs,
        timeout_seconds=timeout_seconds,
        inspection_root=root if inspect else None,
        inspection_range=inspection_range,
        require_blocked=frozenset(
            {api.RestrictionChannel.FILE_EDITS, api.RestrictionChannel.SHELL_WRITES}
        ),
        response_schema=schema.model_json_schema(),
    )
    if "usage_details" in api.AskRequest.model_fields:
        return req.model_copy(update={"usage_details": True})
    return req


def check_review(req: api.AskRequest) -> None:
    try:
        report = api.preflight(req)
    except api.AskError as exc:
        raise DeliveryError(
            f"{req.backend.tool} cannot run this structured review. Change reviewer. {exc}"
        ) from exc
    if report.unmet or report.provenance.tool != req.backend.tool:
        raise DeliveryError(f"Cannot verify read-only review with {req.backend.tool}.")


def check_choice(author: Participant, adapter: AbstractAITool) -> None:
    level = effort(author)
    caps = adapter.capabilities()
    if author.model and not caps.supports_model_flag:
        raise DeliveryError(f"{author.tool} cannot receive an explicit model.")
    if level and (not caps.supports_effort or level not in caps.supported_efforts):
        raise DeliveryError(f"{author.tool} cannot use {level} effort. Adjust the model settings.")


def preflight(preview: Preview, root: Path, *, compared: bool = False) -> None:
    recipe = preview.recipe
    if preview.plan:
        # Resuming an approved plan needs only the remaining participants.
        recipe = recipe.model_copy(update={"planner": None, "plan_review": None})
    available = AbstractAITool.detect_installed()
    for author in (recipe.planner, recipe.writer):
        if author:
            if author.tool not in available:
                raise DeliveryError(f"Install {author.tool} or select an available writer.")
            adapter = AbstractAITool.get(author.tool)
            caps = adapter.capabilities()
            if not caps.supports_initial_message or not caps.blocks_until_exit:
                raise DeliveryError(
                    f"{author.tool} cannot receive this task. Choose an interactive CLI."
                )
            check_choice(author, adapter)
    if recipe.alternatives and not compared:
        for person in recipe.alternatives:
            check_review(
                request(
                    person,
                    root,
                    load_prompt_template("alternative.md"),
                    schema=Proposal,
                    timeout_seconds=recipe.helper_timeout_seconds,
                )
            )
    if recipe.test_writer:
        check_review(
            request(
                recipe.test_writer,
                root,
                load_prompt_template("test-writer.md"),
                schema=Regression,
                timeout_seconds=recipe.helper_timeout_seconds,
            )
        )
    if recipe.plan_review and recipe.plan_review.reviewer:
        check_review(
            request(
                recipe.plan_review.reviewer,
                root,
                load_prompt_template("delivery-review.md"),
                timeout_seconds=recipe.helper_timeout_seconds,
            )
        )
    choice = recipe.implementation_review
    assessor = choice.reviewer if choice and choice.reviewer else recipe.writer
    check_review(
        request(
            assessor,
            root,
            review_guide(recipe.docs_check),
            schema=Assessment if recipe.docs_check else Coverage,
            timeout_seconds=recipe.helper_timeout_seconds,
        )
    )


def review_guide(docs: bool) -> str:
    return load_prompt_template("delivery-review.md" if docs else "delivery-coverage.md")


_Response = TypeVar("_Response", bound=BaseModel)


def structured(result: api.AskResult, person: Participant, schema: type[_Response]) -> _Response:
    if not result.succeeded or result.provenance.tool != person.tool:
        raise DeliveryError(f"{person.tool} could not complete the review ({result.status}).")
    if not isinstance(result.output, api.JsonOutput):
        raise DeliveryError("Reviewer returned no structured assessment.")
    try:
        return schema.model_validate_json(
            json.dumps(result.output.value, allow_nan=False), strict=True
        )
    except (TypeError, ValueError):
        raise DeliveryError("Review output did not satisfy the requested schema.") from None


def warn_denials(attempt: Attempt, result: api.AskResult) -> None:
    if result.denials:
        actions = ", ".join(dict.fromkeys(result.denials))
        attempt.warning = literal(f"{result.provenance.tool} returned an answer. Denied: {actions}")
        console.warn(console.escape_markup(attempt.warning))


def finish(run: Run | PlanRun, attempt: Attempt, *, checkout: Path | None = None) -> None:
    attempt.finished = datetime.now(UTC)
    records.save(run)
    record_usage(run.root, checkout or run.checkout, attempt)


def record_usage(root: Path, checkout: Path, attempt: Attempt) -> None:
    # External tools record their own participants and costs.
    if attempt.outcome == "running" or not attempt.participant:
        return
    with suppress(api.UsageHistoryError, OSError, ValueError):
        api.record_usage_attempt(
            api.UsageAttempt(
                attempt_id=attempt.id,
                app="wade",
                workflow="wade." + attempt.stage,
                project=root,
                working_dir=checkout,
                tool=attempt.participant.tool,
                model=attempt.participant.model,
                effort=effort(attempt.participant),
                started_at=attempt.started,
                finished_at=attempt.finished,
                outcome=attempt.outcome,
                usage=attempt.usage,
            )
        )


def review(
    run: Run | PlanRun,
    stage: Stage,
    person: Participant,
    prompt: str,
    *,
    number: int,
    focused: bool = False,
    attachments: tuple[Path, ...] = (),
) -> Assessment:
    schema = Coverage if isinstance(run, Run) and not run.preview.recipe.docs_check else Assessment
    ask(
        run,
        stage,
        person,
        prompt,
        schema,
        number=number,
        focused=focused,
        attachments=attachments,
    )
    result = run.attempts[-1].assessment
    assert result is not None
    return result


def _material(prompt: str, attachments: tuple[Path, ...]) -> str:
    # Temporary patch directories change between review rounds. Compare the
    # exact prompt and patch contents without making that location a new review.
    for path in attachments:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        prompt = prompt.replace(str(path), f"{path.name}@{digest}")
    return hashlib.sha256(prompt.encode()).hexdigest()


def ask(
    run: Run | PlanRun,
    stage: Stage,
    person: Participant,
    prompt: str,
    schema: type[_Response],
    *,
    number: int = 0,
    focused: bool = False,
    attachments: tuple[Path, ...] = (),
) -> _Response:
    """Record each read-only provider call with its own role and schema."""
    readable_dirs = tuple(dict.fromkeys(path.parent for path in attachments))
    head: str | None
    if isinstance(run, PlanRun):
        assert run.bundle
        head = hashlib.sha256(run.bundle.model_dump_json().encode()).hexdigest()
        base = run.target.revision
        scope, explanation = requirements.plan_scope(run), run.explanation
    else:
        head = run.head
        base = (run.trusted or run.preview.target).revision
        scope = requirements.agreement(run.preview)
        explanation = run.submission.review_evidence if run.submission else ""
    recipe = run.recipe if isinstance(run, PlanRun) else run.preview.recipe
    req = request(
        person,
        run.checkout,
        prompt,
        readable_dirs=readable_dirs,
        schema=schema,
        timeout_seconds=recipe.helper_timeout_seconds,
        inspection_range=f"{base}..{head}" if isinstance(run, Run) and head else None,
    )
    check_review(req)
    attempt = Attempt(
        stage=stage,
        head=head,
        base=base,
        scope=scope,
        explanation=explanation,
        participant=person,
        material=_material(prompt, attachments),
        round=number,
        focused=focused,
    )
    prior = next(
        (
            a
            for a in reversed(run.attempts)
            if a.stage == stage
            and a.material == attempt.material
            and a.participant == person
            and a.head == head
            and a.focused == focused
            and a.explanation == explanation
            and a.scope == scope
            and a.base == base
        ),
        None,
    )
    if prior and prior.outcome in {"failed", "timed_out", "invalid_output"}:
        attempt.retry_of = prior.id
    run.attempts.append(attempt)
    records.save(run)
    try:
        return collect(attempt, schema, lambda: api.ask(req))
    finally:
        finish(run, attempt)


def collect(
    attempt: Attempt, schema: type[_Response], receive: Callable[[], api.AskResult]
) -> _Response:
    """The owner records the result even when the provider ran in another process."""
    person = attempt.participant
    assert person
    attempt.outcome = "failed"
    try:
        result = receive()
        attempt.provider_outcome = result.status.value
        attempt.provider_seconds = result.duration_seconds
        if result.usage:
            attempt.usage = api.RunUsage.model_validate(
                result.usage.model_dump(exclude={"complete"})
            )
        if result.status == api.AskStatus.TIMED_OUT:
            attempt.outcome = "timed_out"
        elif result.status == api.AskStatus.CANCELLED:
            attempt.outcome = "cancelled"
        elif result.status == api.AskStatus.INVALID_OUTPUT or (
            result.succeeded and result.provenance.tool == person.tool
        ):
            attempt.outcome = "invalid_output"
        value = structured(result, person, schema)
        if isinstance(value, Coverage):
            if not value.summary.strip() or any(not f.description.strip() for f in value.findings):
                raise DeliveryError("Reviewer returned an empty assessment or finding.")
            attempt.assessment = value.assessment(advisory=attempt.stage == "docs")
        attempt.outcome = "succeeded"
        warn_denials(attempt, result)
        return value
    except jobs.Stopped:
        attempt.outcome = "cancelled"
        raise
    except api.AskError as exc:
        raise DeliveryError(
            f"{person.tool} could not start or complete {attempt.stage}. {exc}"
        ) from exc


_SNAPSHOTS = ("delivery", "usage")


def _ticket(attempt: Attempt) -> str:
    return hashlib.sha256(attempt.id.encode()).hexdigest() + ".json"


def interactive(run: Run | PlanRun, adapter: AbstractAITool, **kwargs: Any) -> int:
    """Pass only counters from the interactive child back to the controller."""
    factory = getattr(api, "InteractiveUsage", None)
    if not factory or not run.attempts or adapter.TOOL_ID not in {"claude", "codex"}:
        return adapter.launch(**kwargs)
    attempt = run.attempts[-1]
    capture = factory()
    try:
        kwargs["usage_capture"] = capture
        return adapter.launch(**kwargs)
    finally:
        if capture.usage is not None:
            with suppress(ValueError, OSError):
                usage = api.RunUsage.model_validate(
                    {
                        **capture.usage.model_dump(include=set(api.RunUsage.model_fields)),
                        "source": "native launch",
                        "scope": "session",
                    }
                )
                data = json.dumps(
                    [
                        run.id,
                        attempt.id,
                        str(adapter.TOOL_ID),
                        str(run.checkout),
                        usage.model_dump(mode="json"),
                    ]
                ).encode()
                safe_state.atomic_write_state_file(run.common, _SNAPSHOTS, _ticket(attempt), data)


def read_interactive(run: Run | PlanRun, attempt: Attempt) -> None:
    if not attempt.participant or attempt.usage:
        return
    with suppress(ValueError, OSError, TypeError):
        name = _ticket(attempt)
        raw = safe_state.read_state_file(run.common, _SNAPSHOTS, name, max_bytes=16384)
        if not raw:
            return
        value = json.loads(raw)
        if isinstance(value, list) and value[:-1] == [
            run.id,
            attempt.id,
            str(attempt.participant.tool),
            str(run.checkout),
        ]:
            usage = api.RunUsage.model_validate(value[-1])
            if usage.scope == "session" and usage.source == "native launch":
                attempt.usage = usage
                safe_state.delete_state_file(run.common, _SNAPSHOTS, name)
