# Workflow and methodology

Read the [product specification](wade-v2-spec.md) for recipe examples and
the [architecture](architecture.md) for shared state. Paths below are under
`src/wade/services/delivery/` unless qualified.

## Follow one change

1. `services/delivery_preview.py` resolves a provider-scoped task, target,
   requirements, recipe, selected participants and checks. `--preview`
   shows this proposal without opening a writer. The operator can edit
   the proposed run and approve its concrete actions.
2. If a plan is needed, `planning.py` and `plan_runtime.py` start the planner.
   `plan_input.py` reads only submitted artifacts. A discussion contributes
   the approach selected by the developer. The planner applies the frozen
   `plan_cleanup` method to the complete draft before handoff, including
   revisions. Explicit files and stdin retain their submitted contents.
   Review the actual proposal before accepting it. A single collected plan
   is Markdown. For a split,
   `plan_runtime.py` supplies the `BUNDLE_MARKER` from `models/plan_bundle.py`
   so the collected answer can name each file and preserve dependencies.
   `plan_publication.py` handles a separate request to
   publish tasks and optional drafts.
3. `preparation.py` materializes the approved checkout and methods. The
   controller claims the run before launch. `writer.py` supplies the
   current task, approved plan, requirements and repair context. Crossby
   launches the coding tool. The writer applies `implementation_cleanup`
   after implementation and repairs, before submitting the resulting change.
   An alternative author applies it to the proposal within read-only access.
4. `wade submit` asks the controller to evaluate the current change.
   The writer waits for a result or a repair request. Repeating the same
   submission after a timeout retrieves the result. Keep the run resumable
   if the operator closes the tool. Do not start another writer to answer
   a pending decision.
5. `flow.py` verifies the candidate and sends the local work for the
   configured reviews. New files, operator edits and base changes can
   require fresh checks. A parked repair retains its findings and the
   developer's note. Reconcile before including those edits.
6. `publication.py` publishes an authorized head and reconciles the actual PR.
   GitHub review requests or a Magoo PR review concern that published head.
   `feedback.py` works from selected threads. Recheck the head and thread
   before applying a response or resolving it.
7. `merging.py` rechecks the live PR, checks, destination and review policy.
   Merge, issue completion and local cleanup have different preconditions.
   Preserve the checkout if a later step cannot finish safely.

Cleanup is an instruction to the existing author. It supplies no review
evidence, grants no new permissions and creates no extra attempt. A pending
handoff or review resumes against its saved inputs without launching cleanup
again. The later removal of a merged checkout requires its own confirmation.

## Keep the three reviews separate

| Stage | Material | Evidence |
| --- | --- | --- |
| `plan_review` | Proposed plan and requirements | Verdict for the selected plan |
| `implementation_review` | Local change before push | Findings tied to the candidate |
| `pr_review` | Actual PR, head and base | Review spend and recipients tied to the repository and PR |

A full internal round permits at most one focused repair check. Magoo's
`--prior` starts a new full round. An unavailable reviewer, an empty result
or a launch error cannot confer approval. Keep the current work available
when asking for another round, an explicit decision or a disputed draft.

`runtime.py` submits typed requests through Crossby. `comitia.py` and
`magoo.py` consume native reports, verifying the workflow, material and
participant choices. Store attempt IDs for usage reporting. Keep that
accounting independent of review evidence.

## Optional execution paths

- `adoption.py` captures approved existing work without changing the source
  checkout. A personal link needs no delivery or write authority.
- `specialists.py` validates scoped edits from the docs and test writers.
  A required failing test must demonstrate the intended regression.
- `alternatives.py` compares independent attempts and applies only the
  selected option. Send the chosen candidate through ordinary checks.
- `questions.py` can share one approved question and read an authorized
  answer. Text from the issue cannot authorize another operation.

The [skills guide](skills-system.md) describes the supported methodology
references. Leave all control flow in the services.
