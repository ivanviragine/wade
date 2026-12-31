"""Review the exact checked tree. Keep docs, full rounds and focused follow-ups distinct."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from wade.git import delivery_work
from wade.models.run import Assessment, Attempt, Reply, Run, Stage, Verdict
from wade.providers import delivery as github
from wade.services import requirements
from wade.services.delivery import gates, magoo, records, runtime, verification
from wade.services.delivery.records import DeliveryError
from wade.utils.templates import load_prompt_template


def documents(run: Run, paths: tuple[str, ...]) -> tuple[str, ...]:
    declared = (run.trusted or run.preview.target).config.project.docs
    return tuple(
        p
        for p in paths
        if (
            p.split("/")[0] == "docs"
            or ("/" not in p and p.partition(".")[0].lower() == "readme")
            or any(
                p == d
                or p.startswith(d.rstrip("/") + "/")
                or (PurePosixPath("/") / p).match("/" + d)
                for d in declared
            )
        )
    )


def doc_problem(result: Assessment, docs: tuple[str, ...]) -> str | None:
    if not result.docs_reason.strip():
        return "Explain the documentation impact."
    if result.docs == "not_needed" and not docs:
        return None
    if result.docs == "updated" and docs and set(result.docs_paths) == set(docs):
        return None
    if result.docs == "missing":
        return "Missing documentation. " + result.docs_reason
    return "The documentation verdict does not cover the changed paths. " + (
        ", ".join(docs) or "No documentation changed."
    )


def _prompt(
    run: Run,
    stage: Stage,
    paths: tuple[str, ...],
    docs: tuple[str, ...],
    prior: Assessment | None,
    patch: Path,
) -> str:
    target = run.trusted or run.preview.target
    plan = run.preview.plan
    task = run.preview.task
    guide = runtime.review_guide(run.preview.recipe.docs_check)
    material = load_prompt_template("delivery-material.md").format(
        stage=stage,
        method=run.methods.get(stage, stage),
        task=requirements.material(
            "\n".join((task.title, task.body, run.instructions or "")), run.preview.requirements
        ),
        plan=plan.content if plan else "None",
        base=target.revision,
        head=run.head,
        patch=patch,
        paths="\n".join(paths),
        docs=("Documentation paths changed\n" + ("\n".join(docs) or "None"))
        if run.preview.recipe.docs_check
        else "",
        checks="\n".join(verification.commands(run)) or "None configured",
        previous=prior.model_dump_json() if prior else "None. Run the full assessment.",
        response=(run.submission.review_evidence if run.submission else "") or "None",
    )
    if run.feedback and run.head:
        delta = patch.with_name("corrections.diff")
        baseline = delivery_work.correction_base(run, target.revision)
        delta.write_bytes(delivery_work.patch(run.checkout, baseline, run.head))
        changed = set(delivery_work.paths(run.checkout, baseline, run.head))
        cited = {p for item in run.feedback.items for p in item.paths}
        focused = (
            target.revision == run.publication.reviewed_base
            and changed <= cited
            and not any(a.action in ("scope", "include") for a in run.approvals)
        )
        material += "\n" + load_prompt_template("delivery-feedback-review.md").format(
            scope="Correction review" if focused else "Full review",
            patch=delta,
        )
    return guide + "\n" + material


def _affected(result: Assessment) -> set[str]:
    return {path for item in result.findings if item.blocking for path in item.paths}


def _focused(run: Run, last: Attempt, docs: tuple[str, ...]) -> bool:
    target = run.trusted or run.preview.target
    result = last.assessment
    if (
        last.focused
        or not result
        or last.base != target.revision
        or last.scope != requirements.agreement(run.preview)
        or last.outcome != "succeeded"
        or not last.head
        or not run.head
    ):
        return False
    touched = set(delivery_work.paths(run.checkout, last.head, run.head))
    relevant = _affected(result)
    if run.preview.recipe.docs_check and result.docs == "missing":
        relevant.update(docs)
    return bool(relevant or any(f.blocking for f in result.findings)) and touched <= relevant


def _current(run: Run, attempt: Attempt | None) -> Assessment | None:
    target = run.trusted or run.preview.target
    explanation = run.submission.review_evidence if run.submission else ""
    if (
        attempt
        and attempt.head == run.head
        and attempt.base == target.revision
        and attempt.scope == requirements.agreement(run.preview)
        and attempt.explanation == explanation
        and (attempt.outcome == "succeeded" or (attempt.incomplete and not attempt.retry_requested))
    ):
        if attempt.stage == "docs" and attempt.assessment:
            attempt.assessment = attempt.assessment.assessment(advisory=True)
        return attempt.assessment
    return None


def _crossby(
    run: Run,
    stage: Stage,
    paths: tuple[str, ...],
    docs: tuple[str, ...],
    number: int,
    prior: Assessment | None = None,
) -> Assessment:
    choice = run.preview.recipe.implementation_review
    author = (
        choice.reviewer
        if stage == "implementation_review" and choice
        else run.preview.recipe.writer
    )
    assert author and run.head
    target = run.trusted or run.preview.target
    # A read-only reviewer may have a file reader and no shell, even for git diff.
    with TemporaryDirectory(prefix="wade-review-") as directory:
        patch = Path(directory).resolve() / "candidate.diff"
        patch.write_bytes(delivery_work.patch(run.checkout, target.revision, run.head))
        return runtime.review(
            run,
            stage,
            author,
            _prompt(run, stage, paths, docs, prior, patch),
            number=number,
            focused=prior is not None,
            attachments=(patch, patch.with_name("corrections.diff")) if run.feedback else (patch,),
        )


def _public_stage(run: Run) -> Stage:
    return "docs" if run.preview.recipe.docs_check else "summary"


def _branch(
    run: Run,
    paths: tuple[str, ...],
    docs: tuple[str, ...],
    attempts: list[Attempt],
) -> Reply | Assessment:
    prior = magoo.previous(attempts)
    attempt = magoo.preview(run, sum(a.spends_round for a in attempts) + 1, prior)
    attempt.link_retry(attempts)
    receipt = attempt.magoo
    assert receipt
    plan = receipt.plan
    interrupted = attempts and attempts[-1].outcome == "running"
    if interrupted:
        evidence = gates.digest(attempt.round, plan.plan_id)
        question = (
            "Previous review interrupted. Run a full branch review "
            f"at {plan.target.checkout_revision[:10]}?"
        )
        if pending := gates.decide(
            run,
            "magoo",
            evidence,
            f"{question} {magoo.describe(plan)}",
        ):
            return pending
    # Magoo reviews code. A separate read-only call supplies WADE's docs
    # and task-coverage fields, including the verified PR summary.
    prior_docs = next((a for a in reversed(run.attempts) if a.stage == _public_stage(run)), None)
    summary = _current(run, prior_docs) or _crossby(
        run, _public_stage(run), paths, docs, attempt.round
    )
    verification.ensure_current(run)
    run.attempts.append(attempt)
    records.save(run)
    try:
        findings = magoo.execute(attempt, prior)
        if attempt.incomplete:
            for old in reversed(attempts):
                if old.outcome == "succeeded":
                    break
                if (
                    old.incomplete
                    and old.assessment
                    and old.magoo
                    and old.magoo.plan.target == receipt.plan.target
                    and old.scope == attempt.scope
                ):
                    previous = tuple(
                        f for f in old.assessment.findings if f not in summary.findings
                    )
                    findings = magoo.carry_forward(previous, findings)
                    break
        attempt.assessment = summary.model_copy(
            update={
                "findings": (*summary.findings, *findings),
                "covers_task": summary.covers_task and not attempt.incomplete,
                "summary": attempt.incomplete or summary.summary,
                "risks": (*summary.risks, *(d.describe() for d in receipt.disagreements)),
            }
        )
        magoo.capture_usage(receipt)
        return attempt.assessment
    finally:
        runtime.finish(run, attempt)


def assess(run: Run, paths: tuple[str, ...]) -> Reply | Verdict:
    target = run.trusted or run.preview.target
    docs = documents(run, paths) if run.preview.recipe.docs_check else ()
    choice = run.preview.recipe.implementation_review
    stage: Stage = "implementation_review" if choice else _public_stage(run)
    attempts = [
        item for item in run.attempts if item.stage == stage and item.outcome != "cancelled"
    ]
    last = attempts[-1] if attempts else None
    explanation = run.submission.review_evidence if run.submission else ""
    result = _current(run, last)
    if result is None:
        valid = next((a for a in reversed(attempts) if a.outcome == "succeeded"), None)
        focused = bool(choice and choice.runner == "wade" and valid and _focused(run, valid, docs))
        spent = sum(item.spends_round for item in attempts)
        if (
            choice
            and not focused
            and (extra := gates.extension(run, stage, choice.max_rounds, spent))
        ):
            return extra
        verification.ensure_current(run)
        if not run.head:
            raise DeliveryError("Cannot review an unverified commit.")
        if choice and choice.runner == "magoo":
            checked = _branch(run, paths, docs, attempts)
            if isinstance(checked, Reply):
                return checked
            result = checked
        else:
            prior = valid.assessment if focused and valid else None
            result = _crossby(run, stage, paths, docs, spent if focused else spent + 1, prior)
        verification.ensure_current(run)
    last = next(
        (a for a in reversed(run.attempts) if a.stage == stage and a.outcome != "cancelled"), None
    )
    if last and last.incomplete:
        details = "\n".join(f.description for f in result.findings)
        if decision := gates.decide(
            run,
            "incomplete",
            gates.digest(last.id, last.head, last.base, last.scope),
            f"{last.incomplete} {details}\nContinue and leave the task open? "
            "Decline to retry the review.",
        ):
            return decision
        last.continued = True
    # Gate on the full assessment, but publish only the separate docs and
    # coverage review. Magoo findings and panel disagreements stay local.
    public = result
    if choice and choice.runner == "magoo":
        docs_attempt = next(
            (a for a in reversed(run.attempts) if a.stage == _public_stage(run)), None
        )
        summary = _current(run, docs_attempt)
        if not summary:
            raise DeliveryError("No matching public summary. Review the change again.")
        public = (
            summary.model_copy(update={"covers_task": False})
            if last and last.incomplete
            else summary
        )
    problems = [f.description for f in result.findings if f.blocking]
    if run.preview.recipe.docs_check:
        missing = doc_problem(result, docs)
        for item in run.attempts:
            if item.assessment is result or item.assessment is public:
                item.docs_valid = missing is None
                if missing:
                    item.warning = "Documentation advice: " + missing
    if problems:
        recent = [
            item
            for item in run.attempts
            if item.stage == stage
            and item.outcome == "succeeded"
            and item.base == target.revision
            and item.scope == requirements.agreement(run.preview)
        ]
        previous = recent[-2].assessment if len(recent) > 1 else None
        if (
            run.submission
            and run.submission.explanation
            and previous
            and any(f.blocking for f in previous.findings)
            and _affected(result) <= _affected(previous)
        ):
            if run.pr and not github.read(run.pr).draft:
                return Reply(
                    kind="parked",
                    message="Disputed findings on a ready PR. Discuss them before continuing.",
                )
            if decision := gates.decide(
                run,
                "draft",
                gates.digest(run.head, result.model_dump_json(), explanation),
                f"The reviewer reports {' / '.join(problems)}. "
                f"The writer responds {run.submission.explanation}. "
                "Share only a draft for human review and keep the task open?",
            ):
                return decision
            return Verdict(
                review=public,
                draft=True,
                partial=True,
                incomplete_review=bool(last and last.incomplete),
            )
        return gates.repair(run, problems)
    if (
        not result.covers_task
        and not (last and last.continued)
        and (
            decision := gates.decide(
                run,
                "partial",
                gates.digest(run.head, requirements.agreement(run.preview)),
                f"Partial coverage. {result.summary} Deliver this part and leave the task open?",
            )
        )
    ):
        return decision
    return Verdict(
        review=public,
        partial=not result.covers_task,
        incomplete_review=bool(last and last.incomplete),
    )
