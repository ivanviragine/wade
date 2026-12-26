# Documentation policies

## Documentation rules

Update the closest source of truth in the same change.

| Change | Update |
| --- | --- |
| Command, option, default, setup or normal recovery | `README.md` with a runnable example |
| Architecture, workflow or convention | `AGENTS.md` and the relevant `docs/dev/` guide |
| Generic planning, implementation or review method | `templates/skills/` |
| Host-facing commands or shortcuts | `templates/personal/` |
| Task instructions or structured handoff | `templates/prompts/` and the service consuming it |
| Decision needed to connect delivery components | `docs/dev/wade-v2-decisions.md` with the reason and trade-off |

For a target project, the selected reviewer assesses documentation against
the task, README and configured paths. Keep evidence tied to the current
change. See [documentation targets](skills-system.md#documentation-targets).

## Change checklist

- Run `./scripts/check-all.sh` and relevant integration, package or CLI lanes.
- Check help, examples, relative links, JSON output and failure messages.
- Verify that documentation distinguishes an unapproved draft, a preview,
  a confirmed action and an independently verified result.
- Keep lifecycle decisions in services and reusable methodology in templates.
- Record review findings and their disposition, then use a conventional commit.

## Documentation Feedback Loop

After completing any task, reflect on whether you encountered any friction during the session — ambiguity, missing context, misleading guidance, unexpected behavior, or anything that required more investigation than it should have. **Friction is a signal.** Act on it before closing the session.

**At the end of every session, ask yourself:**

1. **Did I hit a bug or unexpected behavior?**
   - Describe it to the user and **offer** to create a GitHub Issue (`wade task create`)
   - Do not silently work around it — surface it so it can be tracked and fixed

2. **Did I hit a doc gap or architecture misunderstanding?**
   - Was something in `AGENTS.md` or `docs/dev/` missing, wrong, or misleading?
   - Did I have to dig into source files to answer a question that should have been documented?
   - **Offer** to update the relevant doc to prevent future agents from hitting the same gap

3. **Did I have to investigate more than expected?**
   - Did I look at files, run commands, or make assumptions to fill in missing context?
   - If so, that context belongs in the docs — **offer** to add it

**The goal: every friction point should happen at most once.** If a future agent would hit the same issue, the documentation has failed.

Always **offer** — don't create issues or edit docs without the user's confirmation. But never skip the reflection.

## Correction-Driven Documentation

When the user corrects you — changes your approach, points out a wrong assumption, or redirects your reasoning — that correction reveals a gap in the documentation. **Do not just fix the immediate task.** Also, **in the same response where you acknowledge the correction**:

1. **Identify the root cause** — What documentation was missing, ambiguous, or misleading that led to the wrong approach? If a rule already existed but you rationalized around it, the rule's wording is the gap. Ask: was the existing wording precise enough to prevent the rationalization? If not, that is a documentation failure, not just an adherence failure.
2. **Propose a documentation update** — Suggest adding or tightening the rule in the appropriate file (`AGENTS.md`, a `docs/dev/` file, a reusable method in `templates/skills/`, in-tool guidance in `templates/personal/`, or a handoff in `templates/prompts/`). Do this in the same response as the acknowledgement — not as a follow-up, not after the user asks.
3. **Apply the update** — If the user agrees, add the rule immediately as part of the current task. Documentation updates from corrections are not follow-ups.

The goal: every correction should happen **at most once**. If a future agent would make the same mistake, the documentation has failed.
