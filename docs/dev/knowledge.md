# Evidence-bound project knowledge

Knowledge prose and `KNOWLEDGE.ratings.jsonl` are tracked in the owning worktree.
The sidecar now also contains immutable, schema1 typed receipts. Legacy YAML and
JSONL votes remain historical usefulness only. Reads do not migrate them. First
owned append performs the existing deterministic YAML seed migration. Neither
negative usefulness nor legacy stale counts hide claims by default.

## Maintaining project notes

With `knowledge.enabled: true`, start with the read-only views in the project.

```bash
wade knowledge get --raw
wade knowledge tag list
wade knowledge tag list ENTRY
wade knowledge reconcile --check --json
```

Use the entry ID for `ENTRY`. For a historical note without an ID,
`wade knowledge identify 1` assigns one to the **first** entry in the raw
file. Confirm the position first. Identifying and tagging notes edit the
tracked file. Run these edits in a separate terminal in the owning parked
delivery checkout after the writer exits.

```bash
wade knowledge tag add ENTRY retries
wade knowledge tag remove ENTRY retries
```

To record exact-duplicate links, use the same developer terminal in the
owning parked checkout. Commit pending knowledge changes first, then review
`wade knowledge reconcile --check` at the current `HEAD` before running
`wade knowledge reconcile --apply`. The links preserve the original notes
and leave their correctness unverified.

## Authority and tree identity

Assessment (`unverified`, `checked-current`, `contradicted`, `needs-recheck`),
publication (`branch-local`, `integrated`, `unavailable`), usefulness and historical
relationships are independent. `knowledge check` derives claim-body SHA256,
HEAD, ordinary tracked file blobs and UTC timestamp. Dirty/staged/untracked,
missing, symlink and submodule evidence is refused before appending. Evidence
paths marked skip-worktree or assume-unchanged are rejected. Their hidden working
bytes cannot establish committed proof. The check reads the selected source files without editing generated files.
Local object reads disable Git replacement objects as well as lazy fetching.
Explicit JSON evidence additionally supports recorded tests, fetched URL snapshots and
PR/issue/ADR decisions. No command automatically runs tests or fetches URL bytes.

Use a regular file at the configured knowledge path. A symlink can redirect
its history lookup to a different file, even inside the same checkout.

Reconciliation resolves target, configured main and effective PR base once and
reads committed Git trees. It disables lazy object fetching and optional index
refresh. Code applicability compares target path/blob with stored blob, not
commit ancestry: source commit A followed by receipt commit B remains valid,
as do rebase/squash and unavailable historical commits. A changed, deleted or
renamed path needs recheck. Test-only proof on another commit needs recheck;
unchanged mixed code proof may remain applicable with explicitly historical
old tests. Captured URL snapshots never assert current remote bytes. Decisions
remain applicable until explicitly superseded/retired.

Publication compares same ID/content against locally available configured main,
separately for entry and each receipt. An intermediate dependency base determines
branch impact only; it never grants publication. Missing main produces unavailable,
without a fetch or guessed integration. Uncommitted knowledge is reported apart
from committed state. If displayed prose differs from the committed claim body,
`knowledge get` withholds its publication and reports prior assessments only as
historical evidence for different content. `knowledge reconcile --check` leaves
HEAD, the index and working files unchanged. `knowledge check` appends a
separate assessment receipt.

For version 3 projects, use the cached remote default branch for publication.
A clone checked out on an integration branch may have only `origin/main`.
Prefer that ref over a local branch, with the exact local branch as a fallback
when the default is known. A same-named tag supplies no evidence. In a delivery
or plan worktree compare changes against the approved base revision. A local
`knowledge reconcile --base` override changes only that comparison.

Typed event IDs deduplicate identical records and reject different payloads.
Folds are independent of line order; timestamps do not establish precedence.
Incompatible concurrent live assessments need an explicit replacement event.
Missing/wrong-entry replacement IDs and replacement cycles are structural errors.
Unverified claims, stale evidence and exact duplicates are valid report states;
malformed JSON, unknown schemas, duplicate prose IDs and conflicting events fail
completion. The full report includes branch-touched claims/events and claims
whose evidence references paths changed relative to the effective PR base.

## Exact duplicates

Body digest excludes date, tags and utility metadata. Duplicate digest v1 adds
semantic kind and optional claim key to the body, normalizing only line endings
and outer whitespace. Legacy session labels are not kinds; neutral `note` is the
default. No paraphrase/semantic merging occurs. Default display uses the smallest
entry ID, but member receipts remain independent and visible with `--all-history`
or reconciliation JSON. `--raw` returns all original Markdown. `--apply` appends
deterministic digest-bound aliases, retains prose/history and converges under
repetition/concurrent append. Changed text, kind, key or a new smaller member
causes fresh groups/links; an old alias never transfers correctness or suppresses
newly different prose. Plain entries remain readable/unverified; `identify`
explicitly assigns an ID in the owning implementation before assessment.

## Ownership, proposals and recovery

In a delivery worktree the approved snapshot identifies the knowledge path and
tracker. `knowledge feedback` records an observation for the specific run or
detached plan, task when known, commit and claim. Restoring the original branch
and origin restores access if the checkout changes. A worker may submit feedback
without permission to append to tracked knowledge.

### Accepting observations during delivery

Use `wade knowledge proposals list` to find a proposal ID. A reviewed plan can
carry observations in its typed bundle. WADE keeps them local, with the plan
ID and any named member. Only the accepted member for the task can supply
an owner. A new run for the same issue does not inherit another writer's
observations. Feedback from a primary checkout stays unassigned.

Park the task and let the writer exit. Open a terminal in the saved checkout.
Run `wade knowledge proposals accept ID` and confirm the displayed observation
and path. WADE verifies the original committed claim and its current content.
The original task, repository and selected plan must still match. A resumed
writer, changed claim or declined confirmation leaves the proposal pending.
To keep the observation pending with a reason, use
`wade knowledge proposals retain ID --note 'Recheck after the migration'`.
To dismiss it, run `wade knowledge proposals discard ID --note REASON` in
a developer terminal. Confirming removes it from the pending count and
prevents acceptance. The original observation stays in the local history.

The receipt is a local edit in the ratings file. No separate commit or push
occurs. To assess a claim, use `wade knowledge check ENTRY current --file PATH
--note REASON --proposal ID` with committed evidence. This requires the
matching receipt in this checkout and the shared acceptance record. On
resume, inspect the edits and include them in normal delivery. The regular
checks and recipe reviews still apply.

Make tracked edits with the knowledge commands in a separate terminal while
the checkout is parked. Resume waits while the command writes. Closing
preserves committed history, including from adopted work. WADE compares
new events in the proposed Git tree with the developer’s recorded edits.
Replanning after acceptance preserves the original decision. If you discard
an accepted observation before submitting it, remove its pending receipt.
If a writer edited the history file directly, restore those lines and use
`knowledge feedback` for the observation.

## Boundaries and verification

`services/knowledge_settings.py` resolves the approved worker settings
before consulting any file in a worker checkout. A personal checkout can
read its local settings, inspect claims and record observations. A plan
may carry observations, including per-member proposals for split plans.
Neither path gives the observer authority to edit receipts.

`services/knowledge_ownership.py` checks the actual worktree, origin,
current branch, run and terminal. Keep the edit lock shared with resume.
`services/knowledge_proposals.py` verifies an observation against the
original claim and the selected run or plan. An unrelated, stale or
ambiguous observation stays pending. Never infer its owner from a branch
name, a copied project file or the text of a claim.

`services/knowledge_store.py` appends typed events. The acceptance record
lives under the shared Git directory. Closing verifies the candidate's
tracked history before committing. Changes to ordinary source still go
through the configured review and verification steps.

Use the knowledge tests in [the testing guide](testing.md#coverage-by-workflow)
to check operation identity, drift, independent receipts and merges.
