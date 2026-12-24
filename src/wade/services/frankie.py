"""Read personal evidence or start an ordinary interactive Crossby conversation."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.models.daily import Action, Daily, Work
from wade.models.frankie import Briefing, Candidate, FrankieChoice, FrankieSettings
from wade.services import ai_choices, approval, daily, daily_views, personal, personal_skills
from wade.services.delivery import runtime
from wade.utils import safe_state
from wade.utils.templates import load_prompt_template

_PREFERENCE = "frankie.json"
_EARLIER = "oracle.json"  # Saved before the rename. The next save writes the new name.
_LIMIT = 12
OPENING = "What should I do next and why?"


def _reason(action: Action, work: Work | None) -> str:
    """Today adds a command to run and a checkpoint's own words. Frankie reads those on request."""
    reason = action.reason
    if not work:
        return reason
    for note in daily_views.local_feedback(work):
        reason = reason.replace(note, "Review local findings")
    for row in work.local:
        if row.checkpoint and row.checkpoint.next_action:
            reason = reason.replace(row.checkpoint.next_action, "parked checkout")
        if row.delivery and row.delivery.question_action:
            reason = reason.replace(row.delivery.question_action, "an open question")
    return reason


def briefing(repo: str | None, *, offline: bool) -> Briefing:
    """Keep raw bodies, local paths and launch commands out of the first response."""
    return summarize(daily.collect(repo, offline=offline))


def summarize(view: Daily) -> Briefing:
    candidates = []
    for action in view.attention[:_LIMIT]:
        work = view.work[action.work_index] if action.work_index is not None else None
        task = work.task if work else None
        candidates.append(
            Candidate(
                project=action.project,
                subject=action.subject,
                reason=_reason(action, work),
                actionable=action.actionable,
                unverified_prerequisites=action.unverified_prerequisites,
                provider=action.task.provider if action.task else None,
                task_id=action.task.task_id if action.task else None,
                pr=action.pr.number if action.pr else None,
                estimate_minutes=action.estimate_minutes,
                due=task.due if task else None,
                status=task.current_status if task else None,
            )
        )
    return Briefing(
        date=view.date,
        candidates=tuple(candidates),
        omitted=len(view.attention) - len(candidates),
        coverage=view.coverage,
    )


def settings() -> FrankieSettings:
    default = None
    for name in (_PREFERENCE, _EARLIER):
        try:
            data = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, name)
            default = FrankieChoice.model_validate_json(data)
            break
        except safe_state.StateFileError as exc:
            if not isinstance(exc.__cause__, FileNotFoundError):
                raise personal.PersonalError(f"Cannot read ~/.wade/personal/{name}.") from exc
        except ValidationError:
            raise personal.PersonalError(
                f"Invalid Frankie preferences. Check ~/.wade/personal/{name}."
            ) from None
    catalog = ai_choices.catalog()
    return FrankieSettings(
        default=default, tools={tool: catalog[tool] for tool in ai_choices.interactive()}
    )


def select(
    tool: AIToolID | None,
    model: str | None,
    effort: str | None,
    default: FrankieChoice | None = None,
) -> FrankieChoice:
    """An override of the tool must never inherit another adapter's model or effort."""
    if default and tool is None:
        tool = default.tool
        model = model if model is not None else default.model
        effort = effort if effort is not None else default.effort
    if tool is None:
        raise personal.PersonalError("Choose a tool with wade config frankie --tool TOOL.")
    try:
        return FrankieChoice(tool=tool, model=model, effort=effort)
    except ValidationError:
        raise personal.PersonalError("Use a valid model ID and effort level.") from None


def adapter_for(choice: FrankieChoice) -> AbstractAITool:
    if choice.tool not in ai_choices.interactive():
        raise personal.PersonalError(
            f"Install the interactive {choice.tool} CLI or choose another tool with --tool."
        )
    adapter = AbstractAITool.get(choice.tool)
    runtime.check_choice(choice, adapter)
    return adapter


def describe(choice: FrankieChoice) -> str:
    return " · ".join(item for item in (choice.tool, choice.model, choice.effort) if item)


def command(
    choice: FrankieChoice, *, save: bool, repo: str | None = None, question: str | None = None
) -> str:
    args = [sys.executable, "-I", "-m", "wade"]
    if save:
        args.append("config")
    args += ["frankie", "--tool", choice.tool]
    if choice.model:
        args += ["--model", choice.model]
    if choice.effort:
        args += ["--effort", choice.effort]
    if repo and not save:
        args += ["--repo", repo]
    if question and not save:
        args += ["--", question]
    return shlex.join(args)


def configure(choice: FrankieChoice) -> bool:
    adapter_for(choice)
    if not approval.confirm_action(
        f"Use {describe(choice)} as your personal Frankie default?", command(choice, save=True)
    ):
        return False
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _PREFERENCE, choice.model_dump_json().encode()
    ):
        raise personal.PersonalError("Cannot save ~/.wade/personal/frankie.json.")
    return True


def launch_scope(repo: str | None) -> str | None:
    if not approval.can_confirm():
        raise personal.PersonalError(
            "Use the Frankie skill in this assistant, or run wade frankie "
            "in an interactive terminal."
        )
    # Resolve '.' before changing directories. Keep the scope and question in this session only.
    return daily.selection(repo).alias if repo is not None else None


def launch(choice: FrankieChoice, repo: str | None, question: str | None = None) -> int:
    return converse(choice, launch_scope(repo), question)


def converse(choice: FrankieChoice, alias: str | None, question: str | None) -> int:
    """The caller has the developer's approval, at a terminal or in the page."""
    adapter = adapter_for(choice)
    skill = personal_skills.frankie_skill()
    home = Path.home()
    if not safe_state.atomic_write_state_file(
        home, ("frankie", ".agents", "skills", "wade-frankie"), "SKILL.md", skill.encode()
    ):
        raise personal.PersonalError("Cannot prepare the Frankie workspace at ~/.wade/frankie.")
    args = [sys.executable, "-I", "-m", "wade", "frankie", "--json"]
    if alias:
        args += ["--repo", alias]
    prompt = load_prompt_template("frankie.md").format(
        skill=skill,
        briefing=shlex.join(args),
        scope=f"Keep all reads and task creation scoped to --repo {alias}."
        if alias
        else "Use registered projects.",
        question=question or OPENING,
    )
    code = adapter.launch(
        working_dir=home / ".wade" / "frankie",
        prompt=prompt,
        model=choice.model,
        effort=runtime.effort(choice),
        owned_process=True,
    )
    # Crossby returns a negative signal number. Shells expect 128 + signal.
    return 128 - code if code < 0 else code
