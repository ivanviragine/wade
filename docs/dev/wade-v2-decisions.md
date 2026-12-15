# WADE v2 implementation decisions

Use the [specification](wade-v2-spec.md) for product behavior and the [delivery map](wade-v2-delivery.md) for dependencies. Record choices here when the implementation needs a trade-off the spec leaves open.

## Integration and release

Develop each change on a task branch off `wade-v2`. Run the same CI and title checks for PRs to either `main` or `wade-v2`. Check that the reviewed head includes the latest integration tip and all checks pass before merging. After a base change, sync the task branch and rerun checks. This avoids paying for a second CI run on every merge. The separate release workflow still watches only `main`.

Use a separate checkout with its own locked environment. This lets us test an unfinished CLI without changing the developer's installed command, hooks or project configuration.

Keep the delivery IDs in PR descriptions. Group related changes when one observable workflow exercises them together. Each PR should be independently testable against the integration branch.

Bring relevant `main` changes into `wade-v2` through reviewed sync PRs as needed and once more before P5. Preserve the release metadata from `main`. In the final PR, remove the temporary `project.base_branch`, branch filters and contributor instructions. Verify that a fresh task targets the repository default. Use a breaking `feat!:` squash commit for the combined change so [Release Please](releases.md) proposes the major version. Shipping requires separate approval of the release PR.

## Crossby capability check for F5, F6, R1–R3 and U3

Tested with Crossby 0.87.1. Use capability checks on the actual request. A host can support interactive writing and activity hooks without being able to produce a structured review.

| Adapter | Read-only schema preflight | Managed session with a scoped command list | Hook observation |
| --- | --- | --- | --- |
| Claude Code | Accepted | Accepted | A successful post-edit event provides the path. |
| Codex | Accepted with JSONL | Rejected | A multi-file patch has no single normalized path. |
| Cursor | Rejected | Rejected | The workspace root may be separate from the edit path. |

These are local preflights and replayed hook events. They establish which requests can start. F5 still has to validate the returned assessment. Where the host cannot preauthorize specific commands, keep its ordinary prompts. Never expand the allowlist for convenience. Agent detection worked for the installed host and marker fixtures. None of these checks establishes that a human approved a specific request. Use the [terminal handoff](wade-v2-spec.md#who-can-approve) in that case.

**Own the terminal from launch.** In a disposable experiment, a CLI process used Crossby's internal UI session manager to launch an echo program on a pseudo-terminal. Two independent clients waited for stream readiness, sent different inputs and received replies from the same process after disconnecting and reconnecting. The process exited when its owner shut down.

An ordinary inherited terminal has no such attachment handle. Crossby needs to expose a supported session handle for scoped attachment, input, resizing and disconnect before U3. Keep terminal transport in Crossby. WADE owns the mapping from the approved run to the live session and offers the checkpoint if that session ends.
