# WADE cockpit tasks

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
