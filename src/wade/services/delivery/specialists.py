"""Bounded writing jobs. Only the controller changes files in the approved checkout."""

from __future__ import annotations

import subprocess
from pathlib import PurePosixPath

from wade.git import candidate, delivery_work, specialist_edits
from wade.git.repo import GitError
from wade.models.run import Changes, Regression, Reply, Run, TestFirst, Verdict
from wade.services import approval, personal, requirements
from wade.services.delivery import assessment, handoff, preparation, records, runtime, verification
from wade.services.delivery.records import DeliveryError
from wade.utils import process
from wade.utils.templates import load_prompt_template


def task_material(run: Run) -> str:
    task, plan = run.preview.task, run.preview.plan
    brief = requirements.material(
        f"{task.id} · {task.title}\n\n{task.body}", run.preview.requirements
    )
    return "\n\n".join(p for p in (brief, plan.content if plan else None, run.instructions) if p)


def _test_file(name: str, declared: tuple[str, ...]) -> bool:
    path = PurePosixPath(name)
    return bool(
        {"tests", "test", "spec", "__tests__"}.intersection(path.parts[:-1])
        or any(path.match(pattern) for pattern in ("test_*.*", "*_test.*", "*.test.*", "*.spec.*"))
        or any(
            name.startswith(folder.rstrip("/") + "/") or path.match(folder) for folder in declared
        )
    )


def proposed_paths(run: Run, changes: Changes) -> tuple[str, ...]:
    target = run.trusted or run.preview.target
    rules = personal.delivery_rules(run.common, target.config.exclude)
    paths = tuple(dict.fromkeys(e.path for e in changes.edits))
    if any(not personal.included(name, rules) for name in paths):
        raise DeliveryError("The specialist proposed an excluded file.")
    return paths


def _apply(run: Run, changes: Changes, *, tests: bool) -> tuple[tuple[str, ...], str]:
    target = run.trusted or run.preview.target
    paths = proposed_paths(run, changes)
    primary = tuple(e.path for e in changes.edits if not e.supporting)
    if tests:
        if not primary or not all(
            _test_file(name, target.config.project.tests) for name in primary
        ):
            raise DeliveryError("The test writer proposed a non-test path. Check project.tests.")
    elif not primary or assessment.documents(run, primary) != primary:
        raise DeliveryError("The docs writer proposed a non-documentation path.")
    assert run.head
    head = run.head
    tree = specialist_edits.apply(
        run,
        changes.edits,
        lambda tree: verification.protect_checks(run, head, tree, paths),
        refresh=True,
    )
    run.fingerprint = candidate.fingerprint(run)
    return paths, tree


def _start_test(run: Run) -> TestFirst:
    person = run.preview.recipe.test_writer
    assert person
    target = run.trusted or run.preview.target
    if delivery_work.clean(run) != run.start:
        raise DeliveryError("Test first requires the unchanged starting code.")
    if target.revision != run.start and not run.pr:
        # Before a test proposal the clean task branch can pick up a repaired base.
        delivery_work.advance_start(run.checkout, run.start, target.revision)
        run.start = target.revision
        run.fingerprint = candidate.fingerprint(run)
    run.head = run.start
    if run.fingerprint is None:
        run.fingerprint = candidate.fingerprint(run)
    if target.revision != run.start:
        # Continuing a PR can require a verifier decision before the first check.
        paths = delivery_work.paths(run.checkout, target.revision, run.start)
        if pending := verification.rules_changed(run, paths):
            if not pending.question or not approval.confirm_action(
                pending.question.description, preparation.resume_command(run)
            ):
                raise DeliveryError("Starting checks left unapproved.")
            run.approvals.append(pending.question)
            records.save(run)
    commands = target.config.checks.code
    if not commands:
        raise DeliveryError("Test first needs a trusted test command in checks.code.")
    for command in commands:
        baseline = verification.execute(run, command, baseline=True)
        if not baseline.passed:
            raise DeliveryError(f"Check the test setup on the starting code. {baseline.detail}")
    prompt = load_prompt_template("test-writer.md").format(
        task=task_material(run),
        method=run.methods["writer"],
        locations=", ".join(
            ("test directories and test-named files", *target.config.project.tests)
        ),
        checks="\n".join(f"{i}. {command}" for i, command in enumerate(commands, 1)),
    )
    draft = runtime.ask(run, "test_writer", person, prompt, Regression)
    if (
        draft.check > len(commands)
        or len(draft.expected_failure.strip()) < 6
        or len(draft.expected_failure.strip().splitlines()) != 1
    ):
        raise DeliveryError(
            "The test writer must identify an approved check and a specific failure."
        )
    paths, tree = _apply(run, draft, tests=True)
    return TestFirst(
        command=commands[draft.check - 1],
        paths=paths,
        expected_failure=draft.expected_failure.strip(),
        tree=tree,
    )


def _prove(run: Run, test: TestFirst) -> None:
    target = run.trusted or run.preview.target
    if test.command not in target.config.checks.code:
        raise DeliveryError("The approved test command changed. Check the project setup.")
    tree = specialist_edits.test_tree(run, test.paths)
    if tree != test.tree:
        # The controller asks about edits before resuming. Recheck their scope here.
        if not any(a.action == "include" and a.evidence == run.fingerprint for a in run.approvals):
            raise DeliveryError("Inspect the changed test before resuming.")
        verification.protect_checks(run, run.start, tree, test.paths)
        test = test.model_copy(update={"tree": tree})
    if candidate.fingerprint(run) != run.fingerprint:
        raise DeliveryError("The proposed tests changed. Inspect them before resuming.")
    try:
        result = process.run_project_command(
            test.command, cwd=run.checkout, timeout=target.config.checks.timeout_seconds
        )
    except (process.CommandError, subprocess.TimeoutExpired) as exc:
        raise DeliveryError("Test setup problem. The test could not start or timed out.") from exc
    if candidate.fingerprint(run) != run.fingerprint:
        raise DeliveryError("The test changed the checkout. Inspect it before continuing.")
    if result.returncode == 0:
        raise DeliveryError("The regression test already passes. It did not expose the issue.")
    # A traceback can quote the assertion's source when an error occurred before it ran.
    source = {
        line.strip()
        for path in test.paths
        for line in (run.checkout / path).read_text(encoding="utf-8").splitlines()
    }
    reported = any(
        test.expected_failure in line and line.lstrip("> |").strip() not in source
        for line in (result.stdout + "\n" + result.stderr).splitlines()
    )
    if result.returncode < 0 or not reported:
        detail = verification.diagnostics(result.stdout, result.stderr)
        raise DeliveryError(
            f"Check the test setup. Expected {test.expected_failure!r}. Got {detail}"
        )
    specialist_edits.preserve_test(run, tree)
    run.test_first = test.model_copy(update={"observed": True})
    records.save(run)


def before_writer(run: Run) -> Reply | None:
    """Keep a proven failure on resume. Never spend another call to re-run a check."""
    if not run.preview.recipe.test_writer or (run.test_first and run.test_first.observed):
        return None
    try:
        # A developer may reject an unproved draft by restoring the original checkout.
        state = candidate.inspect(run)
        if run.test_first and not state.changes and state.checkout.head == run.start:
            run.test_first = None
        if not run.test_first:
            if any(a.stage == "test_writer" for a in run.attempts) and not approval.confirm_action(
                "Ask for another test proposal on the starting code?",
                preparation.resume_command(run),
            ):
                raise DeliveryError("No additional test writer requested.")
            run.test_first = _start_test(run)
            records.save(run)
        _prove(run, run.test_first)
    except (DeliveryError, GitError, ValueError) as exc:
        run.phase = "parked"
        run.next_action = f"Test first · {exc}"
        if run.test_first:
            run.next_action += (
                " Fix setup and resume to retry the check, or restore the starting "
                "checkout to request a new test."
            )
        run.reply = None
        records.save(run)
        return handoff.progress(run)
    run.next_action = None
    return None


def documentation(run: Run, result: Verdict) -> bool:
    """An optional documentation writer can help once without spending a repair."""
    person = run.preview.recipe.docs_writer
    if not person or not run.preview.recipe.docs_check or result.review.docs != "missing":
        return False
    if any(item.stage == "docs_writer" for item in run.attempts):
        return False
    locations = (run.trusted or run.preview.target).config.project.docs
    prompt = load_prompt_template("docs-writer.md").format(
        task=task_material(run),
        findings=result.review.docs_reason,
        locations=", ".join(("README", "docs/", *locations)),
    )
    try:
        changes = runtime.ask(run, "docs_writer", person, prompt, Changes)
        paths, _ = _apply(run, changes, tests=False)
    except (DeliveryError, GitError, ValueError) as exc:
        run.attempts[-1].warning = f"Documentation advice: {result.review.docs_reason} {exc}"
        records.save(run)
        return False
    run.attempts[-1].warning = "Documentation edits: " + ", ".join(paths)
    records.save(run)
    return True
