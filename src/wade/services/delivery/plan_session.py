"""The rules for starting, continuing and publishing a plan, for the CLI and the browser."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path

from wade.models.planning import PlanOrder, PlanSession
from wade.models.run import PlanInput, PlanOffer, PlanRun
from wade.services import delivery_preview
from wade.services.delivery import plan_input, plan_publication, planning


def check(order: PlanOrder) -> None:
    """Refuse a contradictory request before anyone waits for its plan."""
    if not order.resume:
        return
    if order.brief or order.issue or order.base or order.recipe or order.options:
        raise ValueError("Resume the saved target and recipe. Use --from to revise it.")
    if order.limit is not None:
        raise ValueError("Use --publish-up-to at the start of planning, or --publish on resume.")


def _resume(path: Path, order: PlanOrder) -> PlanSession:
    assert order.resume
    plan = planning.existing(path, order.resume)
    delivery_preview.check_visibility(plan)
    supplied, publish, drafts = order.supplied, order.publish, order.drafts
    if order.estimates and not supplied:
        if not plan.bundle:
            raise ValueError("Supply a plan before adjusting estimates.")
        supplied = plan_input.estimates(PlanInput(bundle=plan.bundle), order.estimates)
    if publish and plan.publication and supplied and supplied.bundle == plan.bundle:
        supplied = None  # Retrying the same publication, not editing a saved plan.
    if plan.permission and not (publish or supplied or order.inspect) and plan.phase != "ready":
        # Continue an unfinished preapproved planner. An explicit --publish
        # selects tasks only unless --drafts was also supplied.
        publish, drafts = True, plan.permission.drafts
    display = plan
    if supplied:
        display = plan.model_copy(deep=True)
        plan_input.assign(display, supplied)
    return PlanSession(
        plan=plan, display=display, supplied=supplied, resumed=True, publish=publish, drafts=drafts
    )


def prepare(path: Path, order: PlanOrder) -> PlanSession:
    """Resolve the request without starting a tool or writing anything."""
    check(order)
    if order.supplied and order.estimates:
        changed = plan_input.estimates(order.supplied, order.estimates)
        order = order.model_copy(update={"supplied": changed, "estimates": ()})
    if order.resume:
        return _resume(path, order)
    if order.estimates:
        raise ValueError("Use --estimate with --from or --resume.")
    plan = planning.prepare(
        path,
        issue=order.issue,
        brief=order.brief,
        base=order.base,
        recipe=order.recipe,
        supplied=order.supplied,
        options=order.options,
    )
    if order.limit is not None:
        plan.permission = plan_publication.permission(plan, order.limit, order.drafts)
    return PlanSession(
        plan=plan,
        display=plan,
        supplied=order.supplied,
        resumed=False,
        publish=order.publish,
        drafts=order.drafts,
    )


def command(order: PlanOrder, files: tuple[str, ...] = ()) -> str:
    """The same request again, for a terminal that can ask."""
    args = ["wade", "plan"]
    if order.limit is not None:
        args.extend(["--publish-up-to", str(order.limit)])
    elif order.publish:
        args.append("--publish")
    if order.drafts:
        args.append("--drafts")
    for option in order.options:
        args.extend(["--discuss", option])
    for change in order.estimates:
        args.extend(["--estimate", change])
    for flag, value in (
        ("--resume", order.resume),
        ("--issue", order.issue),
        ("--base", order.base),
        ("--recipe", order.recipe),
    ):
        if value is not None:
            args.extend([flag, value])
    for file in files:
        args.extend(["--from", file])
    if order.brief:
        args.extend(["--", order.brief])
    return shlex.join(args)


def execute(
    session: PlanSession,
    command: str,
    present: Callable[[PlanRun, PlanOffer], None],
    *,
    require_confirmation: bool = False,
) -> PlanRun:
    """Plan and review, then offer the tasks when asked. Every write still needs approval."""
    plan = planning.run_local(
        session.plan,
        command,
        resume=session.resumed,
        supplied=session.supplied if session.resumed else None,
    )
    if plan.phase == "ready" and session.publish:
        offer = plan_publication.offer(plan, session.drafts)
        present(plan, offer)
        session.declined = not plan_publication.publish(
            plan, offer, require_confirmation=require_confirmation
        )
    return plan
