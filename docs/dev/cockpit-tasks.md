# WADE cockpit tasks

## 2.8.0 candidate follow-up, 31 December 2026

Reproduced on the wheel from `337ec17` with file-only Git remotes, simulated
review threads and stand-in tools. Covered by delivery and Chromium tests.

- [x] Block preview and launch when the target still has legacy settings,
  even after upgrading the primary checkout. Identify the branch to upgrade.
- [x] Follow navigation in an empty Ask composer. Keep a question with its
  original page until the developer switches.
- [x] Preview recovered task and plan drafts and confirm a switch to a
  repository with a draft. Keep both available.
- [x] Let developers inspect, copy or discard an excluded note without
  selecting a changed thread.
- [x] Offer bounded excerpts for long comments and identify omitted text.
- [x] Confirm before replacing a question or clearing it with New chat.
- [x] Restore the feedback filter for the same PR and run.
- [x] Explain empty filters and offer Show all before addressing findings.

## Developer workflow review, 31 December 2026

Inspected `9ce0f375` in Chromium with disposable repositories, simulated
trackers and stand-in tools. The desktop checks used 1280 × 768 and
1360 × 900. The narrow layout used 390 × 844. These are observations and
proposed acceptance checks. Keep the existing approval steps in every flow.

### First priority — protect work and report what happened

- [x] **Keep an unfinished answer when switching jobs.** Escape and
  **Hide panel** used to discard typed text. Reopen the same question in
  the same tab to recover it, even after visiting another terminal. A
  reload, a different question or an answer in another tab clears it.
  Reopening never submits the draft.
- [x] **Distinguish waiting, declined and started.** The task and running
  strip now say “Waiting for launch approval”. Choosing **No** reports
  “Launch declined” without a success checkmark. The controller supplies
  the outcome. A completed launch and a paused writer have separate tests.
- [x] **Make Standup safe to copy when CI fails.** Today showed “Checks
  failed on PR #107” beside a Standup entry ending in “now ready”. The
  shared report now says “ready for review” for an open non-draft PR and
  includes known CI failures and requested changes. Chromium checks both
  the card and full update against their clipboard text.
- [x] **Distinguish hiding a terminal from ending it.** **Hide panel**
  keeps the tool running. **Close session** explains what happens before
  submission. **Finish session** appears when the result is ready. **Stop**
  still asks for confirmation. The browser test checks that reopening
  reconnects to the same terminal.

### Find work and recover from interruptions

- [x] **Show results as repositories respond.** Tasks shows the loaded
  count while another tracker is slow. Each failed repository has its own
  retry. Keep the filters and focused row on a refresh and ignore late
  results after a view change.
- [x] **Explain why a task is hidden.** Show how many matching tasks the
  ownership preference hides. **Show all owners here** reveals them without
  writing a new preference. Distinguish a failed or incomplete read from
  an empty tracker.
- [x] **Recognize a pasted PR link in Find.** Match an observed PR by host,
  repository and number in the current view, including links to its files.
  Leave exact task IDs such as `part/007` intact.
- [x] **Tell the developer when Find is incomplete.** Keep the query and
  usable results while retrying failed plan or task sources. Show a
  separate message when the search succeeds without a match.
- [x] **Keep the task ID visible from list to launch.** Show the tracker
  label alongside the repository, link it when a URL exists and provide
  **Copy ID** even for local Markdown tasks with identical titles.
- [x] **Make unfinished task and plan drafts discoverable.** **Resume draft**
  and **Discard** appear in the appropriate list with the destination.
  Drafts stay in the tab and follow their registration. Switching between
  two repositories keeps the two sets of edits separate.
- [x] **Take settings errors to the field.** Path-based validation errors
  open the relevant section, including closed groups and recipe stages.
  Keep the rest of the draft when returning to the affected control.
- [x] **Update setup guidance as the draft changes.** Keep the initial check
  detection separate from the current draft. Update the check count
  immediately when typing or clearing commands. Link to the controls for
  checks, the tracker and a missing tool.

### Layout and keyboard access

- [x] **Make the approval controls easy to reach.** The destination and
  decision now precede the stage diagram. The outline and exact details
  remain available. Chromium checks the controls at 390 × 844, Escape
  back to **Answer**, and focus on **Start task** after declining.
- [x] **Take “See what failed” to the failed checks.** The Today action
  focuses the first failure once it loads for the selected PR. Moving
  elsewhere or scrolling cancels the jump.
- [x] **Condense empty Usage reports.** Repositories without recorded
  activity share a single panel below active reports. Unavailable data,
  missing costs and recorded zero spend keep their own explanations.

### PR feedback and review

- [x] **Recover feedback drafts on reload.** This tab keeps typed notes,
  replies, change requests and scroll position. Selections need the same
  registration, PR, run, head and thread revision. Suggestions, posting
  confirmations and permission to resolve stay out of browser storage.
- [x] **Keep feedback actions in reach.** The sticky bar counts selected
  and hidden rows. Filters include unclassified feedback. Bulk selection
  applies to visible rows within the run limit. J and K navigate outside
  the editor.
- [x] **Show code and review evidence.** The page shows bounded code and
  a line link when the reviewed commit and line are available. The task
  history presents saved findings separately. Magoo stores reports locally,
  so WADE offers the matching command when it has a verified run number.
- [x] **Keep Ask WADE beside the work on desktop.** Both the launcher
  and running terminal leave the page usable. An eligible comment can be
  quoted in an editable question. Duplicate folder chips are removed.
- [x] **Keep urgent work ahead of setup.** Today leads with work for
  registered repositories and remembers **Maybe later** for this checkout
  in the tab. **Local reviews** has the same inset as adjacent panels.
- [x] **Separate direct requests, team requests and follow-ups.** Today
  shows each PR once, using the direct request first. A failed membership
  read leaves direct requests visible. Only a verified direct request can
  offer a review preview.

## Ask WADE

- [x] Explain why GitHub can appear offline in chat. Distinguish a saved
  observation, a missing observation and a failed refresh. Preserve the
  observation time and any limitations on the results.
- [x] Widen the chat drawer and make it resizable with a pointer or keyboard.
  Keep the full width available on a phone.
- [x] Give GitHub and ClickUp separate, configurable refresh timeouts. Local
  inspection must not consume either allowance. Distinguish an expired
  deadline from missing credentials, permission errors and a failed connection.
  Cover the reported 7.6-second query that previously had only 6.1–6.9 seconds.

## Browser terminal

- [x] Make it clear when a running tool needs input. Verify keyboard input
  at a Codex-style update prompt during task startup and allow the developer
  to respond without leaving the browser. Verified with Codex 0.180.0
  using an isolated home and a simulated update notice.
- [x] Adopt [Crossby 0.93.1](https://github.com/ivanviragine/crossby/releases/tag/v0.93.1),
  which recognizes the Codex update menu before the first Plan composer.

## Tracker setup

- [x] Start ClickUp setup with the API token. Guide the developer through
  pasting a temporary token or using the configured environment variable,
  then choosing a workspace, space and list. Keep manual IDs available.
- [x] Let each WADE stage recognize multiple tracker statuses. Make the
  destination for a move explicit and let the developer add or remove aliases.

## Recipes

- [x] Restore the diagram when it would otherwise be blank. Preserve stage
  inspection and editing while the tracker setup is incomplete. Provide a
  retry when loading the diagram fails.
- [x] Open recipes in a read-only view. Let the developer switch recipes,
  inspect stages and try scenarios before explicitly choosing to edit.
- [x] With Implementation review and PR review required and no reviewer,
  keep the details and connections visible for quick-fix, feature and rigorous.
  An automatic bot alone does not select a reviewer. Catch this conflict
  before saving and in `wade check-config`. Point to the shared defaults,
  the individual PR review stage and the repository requirement.

## Tasks

- [x] Make the list easier to scan with aligned statuses, priorities,
  due dates and last changes, including on narrow screens.
- [x] Add filters for the list or repository, status, priority and due date.
  Keep search and open, closed and all task views. Make it easy to sort
  results, clear filters and see when a tracker returned only part of a list.
- [x] Snooze an open task until tomorrow or for a week. Show it under
  **Snoozed** with its return date, allow early restoration and expire the
  snooze on refresh. Keep this private to the developer and checkout.
- [x] Distinguish parents and subtasks in the list and detail view. Include
  ClickUp subtasks and let a nested task match both filters.
- [x] Show the same sample tasks before and after the list redesign.

## First launch and delivery

- [x] When `wade ui` starts without `.wade.yml`, offer the WADE setup skill.
  Ask for the tool and model, keep manual setup available and show the
  exact draft for approval before saving.
- [x] Release the Crossby terminal fix before adopting it in WADE 2.1.0.
  Deliver setup, snoozing and hierarchy afterwards. Verify published
  dependencies and use Codex review, checks and Release Please for delivery.
- [x] Start a conversational setup in native Ask WADE using the bundled
  skill, with only tool and model selection up front. Explain each feature
  briefly, check GitHub on request and keep ClickUp tokens outside chat.
- [x] Separate global preferences, shared project rules and private checkout
  overrides. Show the source, file and diff and confirm each save separately.
- [x] Discuss onboarding and approvals with Opus 5.6 at high effort. Check
  the new flow in Chromium, including the manual and terminal alternatives.
