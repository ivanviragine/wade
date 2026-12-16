"""Review the exact checked tree. Keep docs, full rounds and focused follow-ups distinct."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from wade.git import delivery_work
from wade.models.run import Assessment, Attempt, Reply, Run, Stage, Verdict
from wade.providers import delivery as github
from wade.services import requirements
from wade.services.delivery import gates, runtime, verification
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
    guide = load_prompt_template("delivery-review.md")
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
        docs="\n".join(docs) or "None",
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
    if result.docs == "missing":
        relevant.update(docs)
    return bool(relevant or any(f.blocking for f in result.findings)) and touched <= relevant


def assess(run: Run, paths: tuple[str, ...]) -> Reply | Verdict:
    target = run.trusted or run.preview.target
    docs = documents(run, paths)
    choice = run.preview.recipe.implementation_review
    stage: Stage = "implementation_review" if choice else "docs"
    author = choice.reviewer if choice else run.preview.recipe.writer
    if not author:
        raise DeliveryError("This review needs its configured runner. Select a supported reviewer.")
    # Explicit cancellation preserves the pending round, even during a focused
    # verification. Failed calls and timeouts still consume their allowance.
    attempts = [
        item for item in run.attempts if item.stage == stage and item.outcome != "cancelled"
    ]
    last = attempts[-1] if attempts else None
    explanation = run.submission.review_evidence if run.submission else ""
    result = None
    if (
        last
        and last.head == run.head
        and last.base == target.revision
        and last.scope == requirements.agreement(run.preview)
        and last.explanation == explanation
        and last.outcome == "succeeded"
    ):
        result = last.assessment
    if result is None:
        focused = bool(choice and last and _focused(run, last, docs))
        spent = sum(not item.focused for item in attempts)
        if (
            choice
            and not focused
            and (extra := gates.extension(run, stage, choice.max_rounds, spent))
        ):
            return extra
        prior = last.assessment if focused and last else None
        verification.ensure_current(run)
        if not run.head:
            raise DeliveryError("Cannot review an unverified commit.")
        # A read-only reviewer may have a file reader and no shell, even for git diff.
        with TemporaryDirectory(prefix="wade-review-") as directory:
            patch = Path(directory).resolve() / "candidate.diff"
            patch.write_bytes(delivery_work.patch(run.checkout, target.revision, run.head))
            result = runtime.review(
                run,
                stage,
                author,
                _prompt(run, stage, paths, docs, prior, patch),
                number=spent if focused else spent + 1,
                focused=focused,
                readable_dirs=(patch.parent,),
            )
        verification.ensure_current(run)
    problems = [f.description for f in result.findings if f.blocking]
    missing = doc_problem(result, docs)
    if missing:
        problems.append(missing)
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
            not missing
            and run.submission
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
            return Verdict(review=result, draft=True, partial=True)
        return gates.repair(run, problems)
    if not result.covers_task and (
        decision := gates.decide(
            run,
            "partial",
            gates.digest(run.head, requirements.agreement(run.preview)),
            f"Partial coverage. {result.summary} Deliver this part and leave the task open?",
        )
    ):
        return decision
    return Verdict(review=result, partial=not result.covers_task)
