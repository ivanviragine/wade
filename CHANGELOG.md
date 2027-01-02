# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Conventional Commits](https://conventionalcommits.org/).

## [2.11.0](https://github.com/ivanviragine/wade/compare/v2.10.2...v2.11.0) (2027-01-02)


### Features

* **stats:** refresh estimates and explain direct cost coverage with Crossby 0.100.0 ([#739](https://github.com/ivanviragine/wade/issues/739)) ([2392830](https://github.com/ivanviragine/wade/commit/2392830f5827b4041acc123bd244bcb523f9a3c1))

## [2.10.2](https://github.com/ivanviragine/wade/compare/v2.10.1...v2.10.2) (2027-01-01)


### Bug Fixes

* **cockpit:** preserve permissions when continuing saved sessions ([#736](https://github.com/ivanviragine/wade/issues/736)) ([5b96d7f](https://github.com/ivanviragine/wade/commit/5b96d7f4d0c7ea4793805d102a2ed5a87a983695))
* **docs:** check WADE prerequisites before registration and explain hooks ([#738](https://github.com/ivanviragine/wade/issues/738)) ([3d4c669](https://github.com/ivanviragine/wade/commit/3d4c669bb4bfa9a3ef5c30810148792b06686777))

## [2.10.1](https://github.com/ivanviragine/wade/compare/v2.10.0...v2.10.1) (2027-01-01)


### Documentation

* lead the README with what WADE does for you ([#734](https://github.com/ivanviragine/wade/issues/734)) ([c05517d](https://github.com/ivanviragine/wade/commit/c05517dce3a6cad44dd4dde3c3f1b03f9dcddbf3))

## [2.10.0](https://github.com/ivanviragine/wade/compare/v2.9.0...v2.10.0) (2027-01-01)


### Features

* **cockpit:** list a task's AI sessions and continue them from the page ([#730](https://github.com/ivanviragine/wade/issues/730)) ([96f5b0e](https://github.com/ivanviragine/wade/commit/96f5b0e176d346846f5913fd73c42f412f7aed4a))

## [2.9.0](https://github.com/ivanviragine/wade/compare/v2.8.2...v2.9.0) (2027-01-01)


### Features

* show setup prerequisites in WADE and cockpit settings ([#731](https://github.com/ivanviragine/wade/issues/731)) ([f63cfc6](https://github.com/ivanviragine/wade/commit/f63cfc643327b9e185cb3db3bc0437e97d725de3))

## [2.8.2](https://github.com/ivanviragine/wade/compare/v2.8.1...v2.8.2) (2027-01-01)


### Bug Fixes

* **cockpit:** keep feedback headings visible during keyboard navigation ([#728](https://github.com/ivanviragine/wade/issues/728)) ([cf8c656](https://github.com/ivanviragine/wade/commit/cf8c656b614c7177b7369813bf2fbdf2a3884463))

## [2.8.1](https://github.com/ivanviragine/wade/compare/v2.8.0...v2.8.1) (2027-01-01)


### Bug Fixes

* **cockpit:** keep long comment excerpt boundaries visible in Ask ([#725](https://github.com/ivanviragine/wade/issues/725)) ([77a937f](https://github.com/ivanviragine/wade/commit/77a937f6de862bc87f1dcd07d04c4322aac16808))

## [2.8.0](https://github.com/ivanviragine/wade/compare/v2.7.0...v2.8.0) (2027-01-01)


### Features

* **cockpit:** recover feedback, show review evidence and keep Ask beside the work ([#722](https://github.com/ivanviragine/wade/issues/722)) ([8fd1503](https://github.com/ivanviragine/wade/commit/8fd15031255b3a59e342cef59ea96f86ba59b213))
* find work faster and recover unfinished tasks and plans ([#721](https://github.com/ivanviragine/wade/issues/721)) ([31c8d7c](https://github.com/ivanviragine/wade/commit/31c8d7c47c465be9980a8cf0ab5335d83e9494b4))


### Bug Fixes

* block legacy delivery targets and preserve cockpit drafts and feedback context ([#723](https://github.com/ivanviragine/wade/issues/723)) ([e6dd74d](https://github.com/ivanviragine/wade/commit/e6dd74d4edf488376f015441632b4acb25ae0847))
* preserve job answers and clarify launch, terminal and PR status ([#720](https://github.com/ivanviragine/wade/issues/720)) ([84b816f](https://github.com/ivanviragine/wade/commit/84b816f3fe72c1aa9cdd8d0e8604d7058be43c3d))


### Performance Improvements

* reduce repeated Git reads and parallelize WADE CI ([#718](https://github.com/ivanviragine/wade/issues/718)) ([9ce0f37](https://github.com/ivanviragine/wade/commit/9ce0f3755531f3fac98dd7df58beb494bedf46ad))

## [2.7.0](https://github.com/ivanviragine/wade/compare/v2.6.0...v2.7.0) (2026-12-31)


### Features

* resume approved work and keep review progress ([#716](https://github.com/ivanviragine/wade/issues/716)) ([88f9163](https://github.com/ivanviragine/wade/commit/88f9163df927373f5b71e26bd64b31aec3a970a0))

## [2.6.0](https://github.com/ivanviragine/wade/compare/v2.5.0...v2.6.0) (2026-12-30)


### Features

* set ClickUp assignees when creating and updating tasks ([#710](https://github.com/ivanviragine/wade/issues/710)) ([44de808](https://github.com/ivanviragine/wade/commit/44de808858b4c2d8546a0d3af18ecadadbb74582))
* show AI tool icons in Ask WADE ([#706](https://github.com/ivanviragine/wade/issues/706)) ([af26748](https://github.com/ivanviragine/wade/commit/af26748e06791236dab9aea0c722d9f282ff6f58))

## [2.5.0](https://github.com/ivanviragine/wade/compare/v2.4.0...v2.5.0) (2026-12-29)


### Features

* preview incoming reviews, surface local drafts and check planning profiles ([#702](https://github.com/ivanviragine/wade/issues/702)) ([dcb2f49](https://github.com/ivanviragine/wade/commit/dcb2f49ab2166a09af9b8fd8cf8b5339c45ad27a))
* start Codex plans, draft tasks from worktrees and show linked progress and ownership ([#704](https://github.com/ivanviragine/wade/issues/704)) ([3182194](https://github.com/ivanviragine/wade/commit/3182194985e6035cc7a32f991e28050bf87202c7))

## [2.4.0](https://github.com/ivanviragine/wade/compare/v2.3.0...v2.4.0) (2026-12-29)


### Features

* **stats:** show cost sources in Smart stats and Ask WADE with Crossby 0.95.0 ([#700](https://github.com/ivanviragine/wade/issues/700)) ([3fc1e57](https://github.com/ivanviragine/wade/commit/3fc1e57dd64525bfc7c959d19c4a12d7190bef20))

## [2.3.0](https://github.com/ivanviragine/wade/compare/v2.2.1...v2.3.0) (2026-12-29)


### Features

* guide first launch in Ask WADE and layer personal defaults ([#697](https://github.com/ivanviragine/wade/issues/697)) ([b6f1da2](https://github.com/ivanviragine/wade/commit/b6f1da20df9c0671fdcc14c68cae0c0a4eefbc46))

## [2.2.1](https://github.com/ivanviragine/wade/compare/v2.2.0...v2.2.1) (2026-12-29)


### Dependencies

* **deps:** bump Crossby to 0.94.0 ([#695](https://github.com/ivanviragine/wade/issues/695)) ([bc87d77](https://github.com/ivanviragine/wade/commit/bc87d77dabde49654055ad0328727125a9bf5573))

## [2.2.0](https://github.com/ivanviragine/wade/compare/v2.1.0...v2.2.0) (2026-12-29)


### Features

* **cockpit:** guide setup with WADE, snooze tasks and show task hierarchy ([#694](https://github.com/ivanviragine/wade/issues/694)) ([2f210fc](https://github.com/ivanviragine/wade/commit/2f210fc859abbf3bbd0156e65de30fedf54d81b1))
* **stats:** explain task spend and forecast similar work in Ask WADE and Usage ([#692](https://github.com/ivanviragine/wade/issues/692)) ([ec17024](https://github.com/ivanviragine/wade/commit/ec170249a6f7495511d8331cb223aef0ae87ef4f))

## [2.1.0](https://github.com/ivanviragine/wade/compare/v2.0.0...v2.1.0) (2026-12-28)


### Features

* **cockpit:** add task filters, guided tracker setup and recipe previews ([#690](https://github.com/ivanviragine/wade/issues/690)) ([14e7f17](https://github.com/ivanviragine/wade/commit/14e7f17b6b3ffcb55fa4f74443d80dfa1c30ce8c))

## [2.0.0](https://github.com/ivanviragine/wade/compare/v1.11.0...v2.0.0) (2026-12-28)

WADE 2.0 brings everyday work and reviewed delivery together. Start a fix in
your coding tool, pick it up in another and take it through review on the same PR.

### ⚠ BREAKING CHANGES

* Finish active v1 sessions with the original installation before upgrading. WADE v2 cannot resume v1 sessions.
* Managed delivery requires a fresh `version: 3` configuration. Save the old `.wade.yml` elsewhere, run `wade init` and verify it with `wade check-config`. If the target branch has a v1 file, land the new settings there first. See the [upgrade guide](https://github.com/ivanviragine/wade/blob/v2.0.0/README.md#upgrade-from-v1).
* Registering a checkout with `wade repo add .` enables activity hooks by default in detected Claude Code, Codex and Cursor installations. Use `--no-hooks` to install the skill without enabling hooks. After moving WADE, repeat `wade repo add .` to refresh the hooks and shortcuts. In Codex, review changed commands in Settings → Hooks or `/hooks`.

### Features

* **Pick up where you left off.** Link a branch to a task, park a next step and resume by task or PR number. `wade today` and `wade standup` include work outside managed runs. Importing DALE history with `wade import dale` is optional.
* **Work from your editor or browser.** Use the WADE skill in your coding tool or open `wade ui` to see priorities, reconnect to a running writer and ask questions. Ask WADE can draft a task from any page for you to review and confirm.
* **Choose the review depth.** Preview a task with `wade implement 42 --preview`. Edit recipes by complexity, skip planning for a clear brief and configure separate plan, implementation and PR reviews. Use Comitia for design discussions and Magoo for branch or PR reviews.
* **Deliver on a shared branch.** Set `project.base_branch` for a series of PRs. Adopt existing work, address feedback and check the merge destination before approval.
* **See the cost of a change.** Inspect reported usage and costs by task or PR in the cockpit or with `wade stats --by-task` and `wade stats --by-pr`. With Magoo 0.24.0 you can see costs by review phase and refresh later discussions separately with `--refresh-magoo`.

See [WADE v2](https://github.com/ivanviragine/wade/pull/681) ([4056a87](https://github.com/ivanviragine/wade/commit/4056a87cf555f778fa07f244adfd2b5108dccecd)), [Crossby 0.91 and Magoo usage](https://github.com/ivanviragine/wade/pull/688) ([7a172bc](https://github.com/ivanviragine/wade/commit/7a172bcded28983f9885e93b452ce7e51370fee7)) and [hook updates](https://github.com/ivanviragine/wade/pull/689) ([c3484b3](https://github.com/ivanviragine/wade/commit/c3484b3a78838bc888ef7101cbbd88731961e7c1)).

## [1.11.0](https://github.com/ivanviragine/wade/compare/v1.10.0...v1.11.0) (2026-12-22)


### Features

* **models:** adopt Crossby 0.90 for Claude 5.6 defaults and OpenCode completions ([#635](https://github.com/ivanviragine/wade/issues/635)) ([fe63935](https://github.com/ivanviragine/wade/commit/fe63935ebd9e21e915cd8b2c15830639abc76959))

## [1.10.0](https://github.com/ivanviragine/wade/compare/v1.9.1...v1.10.0) (2026-12-19)


### Features

* adopt Crossby 0.89.0 model catalogs ([#629](https://github.com/ivanviragine/wade/issues/629)) ([b9612da](https://github.com/ivanviragine/wade/commit/b9612dad032a580d2e59e853022551fdceba9980))

## [1.9.1](https://github.com/ivanviragine/wade/compare/v1.9.0...v1.9.1) (2026-12-12)


### Bug Fixes

* **models:** adopt Crossby 0.87.1 for Copilot GPT-6.3 Astra ([#585](https://github.com/ivanviragine/wade/issues/585)) ([ab61fdb](https://github.com/ivanviragine/wade/commit/ab61fdb8f2562ae1926d4955dd636ff05084c0e8))

## [1.9.0](https://github.com/ivanviragine/wade/compare/v1.8.1...v1.9.0) (2026-12-12)


### Features

* **models:** adopt Crossby 0.87 for GPT-6.3 Astra and Gemini 4 Carbon ([#583](https://github.com/ivanviragine/wade/issues/583)) ([1172f71](https://github.com/ivanviragine/wade/commit/1172f7186d05aa71b0e8a1bf343d294a53409b31))

## [1.8.1](https://github.com/ivanviragine/wade/compare/v1.8.0...v1.8.1) (2026-12-08)


### Bug Fixes

* **plan:** restore Codex startup with terminal mode replies ([#578](https://github.com/ivanviragine/wade/issues/578)) ([ed4514a](https://github.com/ivanviragine/wade/commit/ed4514a74c098b0ad62538d87295f5fc6c3ddb9b))

## [1.8.0](https://github.com/ivanviragine/wade/compare/v1.7.1...v1.8.0) (2026-12-07)


### Features

* **review:** share usage and preview standalone reviewer capacity ([#576](https://github.com/ivanviragine/wade/issues/576)) ([9a450fa](https://github.com/ivanviragine/wade/commit/9a450fa24247d2906b461572b6d5e5da0cc72403))

## [1.7.1](https://github.com/ivanviragine/wade/compare/v1.7.0...v1.7.1) (2026-12-06)


### Bug Fixes

* **release:** automate reviewed release batches and verified publication ([#572](https://github.com/ivanviragine/wade/issues/572)) ([0ded2ce](https://github.com/ivanviragine/wade/commit/0ded2ce41ed347a3ca3ab5e0d9f27342c842287c))

## [v1.7.0] — 2026-12-05

### Features

- report usage from headless delegations (#569) (2dabd9d)

## [v1.6.0] — 2026-12-04

### Features

- add Grok Build as a separate AI tool alongside Cursor (#566) (c0d8e14)

### Chores

- prepare v1.6.0 (#567) (c7c7e62)

## [v1.5.0] — 2026-12-03

### Features

- report managed planning usage (#563) (4d8ed76)

## [v1.4.16] — 2026-12-01

### Bug Fixes

- keep ClickUp tokens out of the setup wizard (#561) (d5b64da)

### Chores

- harden release workflows and clarify onboarding (#559) (27b2f51)

## [v1.4.15] — 2026-12-01

### Bug Fixes

- ship WADE’s MIT license and refresh security dependencies (#558) (1cad7d3)

## [v1.4.14] — 2026-11-21

### Chores

- adopt Crossby 0.63.0 for Gemini 4 Neon/Hydrogen and GPT-6.2 models (#557) (9f84e33)

## [v1.4.13] — 2026-11-14

### Chores

- adopt Crossby 0.59.1 (#556) (9bc39c2)

## [v1.4.12] — 2026-11-13

### Chores

- adopt Crossby 0.59.0 (#555) (a3290d8)
- bump Crossby to 0.56.0 (#554) (7eb9418)

## [v1.4.11] — 2026-11-12

### Bug Fixes

- support opaque ClickUp task IDs throughout the workflow (#538) (f553362)

### Chores

- adopt Crossby 0.55.0 for GPT-6.1 Terra models (#553) (ee58df2)

## [v1.4.10] — 2026-10-19

### Chores

- bump Crossby to 0.44.0 for Gemini 4 Argon and Muse Wonder models (#552) (749ea68)

## [v1.4.9] — 2026-10-18

### Bug Fixes

- clarify review gate refusal after session sync (#551) (e6aef30)

### CI/CD

- replace per-merge releases with deliberate versioning (#550) (e977c4a)

## [v1.4.8] — 2026-10-16

### Bug Fixes

- reject empty reviewer output and report session-aware review budgets (#548) (153ee3a)

## [v1.4.7] — 2026-10-15

### Refactoring

- type init-wizard setup carriers as Pydantic models instead of dicts (#498) (f3fc21d)

## [v1.4.6] — 2026-10-15

### Bug Fixes

- classify ClickUp task state using canonical status types (#530) (f91926d)

## [v1.4.5] — 2026-10-15

### Bug Fixes

- allow safe cleanup after multi-commit squash merges (#535) (d9e9665)

## [v1.4.4] — 2026-10-15

### Bug Fixes

- preserve planning ownership across active runtime schema upgrades (#546) (dc55a53)

## [v1.4.3] — 2026-10-15

### Bug Fixes

- _recover_worktree fetch fails on a diverged/force-pushed open-PR branch (#486) (49b3639)

## [v1.4.2] — 2026-10-15

### Bug Fixes

- distinguish a reviewer that never launched from one that crashed (#485) (576cc61)

## [v1.4.1] — 2026-10-15

### Bug Fixes

- enforce ready-for-review PR completion (#484) (626db05)

## [v1.4.0] — 2026-10-15

### Features

- add GitHub Projects (v2) support: field-aware prioritization, sorting, and sync (#543) (1122e74)

## [v1.3.1] — 2026-10-14

### Bug Fixes

- persist replacement plans when replanning an existing task (#536) (31c3e89)

## [v1.3.0] — 2026-10-14

### Features

- make project knowledge evidence-bound and reconcile it at PR integration (#537) (5e0888c)

## [v1.2.20] — 2026-10-14

### Bug Fixes

- preserve embedded plan sections during PR summary replacement (#533) (0756c6a)

## [v1.2.19] — 2026-10-14

### Bug Fixes

- ignore fenced code examples when parsing Markdown tasks (#531) (ff9afcd)

## [v1.2.18] — 2026-10-14

### Bug Fixes

- isolate Markdown task auto-commits from unrelated staged work (#529) (b9f6658)

## [v1.2.17] — 2026-10-14

### Bug Fixes

- preserve copyable stash recovery commands at narrow terminal widths (#541) (f39e0a1)

## [v1.2.16] — 2026-10-14

### Bug Fixes

- restore post-merge stashes by identity across worktrees (#528) (d141f0b)

## [v1.2.15] — 2026-10-14

### Bug Fixes

- preserve untracked files when retargeting scaffold branches (#526) (8c51aee)

## [v1.2.14] — 2026-10-14

### Bug Fixes

- commit synchronized uv.lock with automatic version bumps (#534) (3ff2e97)
- refuse PR body updates when the current body cannot be read (#525) (d3e3be5)

## [v1.2.13] — 2026-10-14

### Bug Fixes

- adopt Crossby native planning startup repair for Codex 0.162.1 (#527) (dd74170)

## [v1.2.12] — 2026-10-13

### Chores

- bump Crossby to 0.38.2 for unpinned Codex Plan startup (#523) (a9bc7b8)

## [v1.2.11] — 2026-10-12

### Chores

- bump Crossby to 0.38.1 for GPT-6.1 Sol and Claude 5.5 models (#522) (39f24a3)

## [v1.2.10] — 2026-09-25

### Chores

- lock Crossby 0.37.2 for Codex Plan handoff (#521) (6dd4aa6)
- prepare Crossby 0.37.2 Plan handoff bump (#519) (304f5df)

### Other Changes

- Bump Wade to 1.2.9 (#520) (324d626)

## [v1.2.8] — 2026-09-25

### Chores

- bump Crossby dependency to 0.37.1 (#518) (d1253ff)

## [v1.2.7] — 2026-09-25

### Bug Fixes

- preserve and recover completed handoffs after filesystem access denial (#516) (dc83f62)

## [v1.2.6] — 2026-09-23

### Chores

- adopt Crossby 0.36 model catalogs and defaults (#517) (cc9ae47)

## [v1.2.5] — 2026-09-16

### Bug Fixes

- launch Codex native UI with deferred prompt delivery (#514) (8424a77)

## [v1.2.4] — 2026-09-16

### Bug Fixes

- restore native interactive planning for CLI tools (#513) (51ec787)

## [v1.2.3] — 2026-09-15

### Bug Fixes

- integrate Crossby native planning sessions (#512) (c58ea77)

## [v1.2.2] — 2026-09-09

### Bug Fixes

- keep retained effort editable in PR-comment retry sessions (#507) (8daabc8)

## [v1.2.1] — 2026-09-08

### Chores

- use sol high for planning (beec132)

## [v1.2.0] — 2026-09-08

### Features

- specialize review methodologies by lifecycle stage (#505) (75caed3)

## [v1.1.3] — 2026-09-08

### Chores

- configure wade workflow defaults (8062a91)

## [v1.1.2] — 2026-09-08

### Bug Fixes

- make closing reviews converge on final incremental changes (#503) (5599fb1)

## [v1.1.1] — 2026-09-08

### Bug Fixes

- review limitation on reviews (#500) (3479794)

## [v1.1.0] — 2026-09-04

### Features

- diagnose sandboxed parent runtimes and keep review gates closed (#481) (4440220)

## [v1.0.0] — 2026-09-03

### Breaking Changes

- replace the Codex network pin with a cross-tool sandbox profile (#479) (7fa9561)
  `ai.network_access` is retired and the AI runtime now launches **unsandboxed by default**. Set `ai.sandbox: true` to restore the previous confinement.

### Features

- replace the Codex network pin with a cross-tool sandbox profile (#479) (7fa9561)

## [v0.54.2] — 2026-09-02

### Chores

- adopt Crossby 0.28 and Opus defaults (#483) (99e32c1)

## [v0.54.1] — 2026-09-02

### Chores

- adopt Crossby 0.27.0 model catalogs and defaults (#477) (3b3a223)

## [v0.54.0] — 2026-08-31

### Features

- enable Codex implementation network access by default (#475) (0679c81)

## [v0.53.1] — 2026-08-31

### Bug Fixes

- relaunch Codex with implementation network policy after plan handoff (#473) (202018b)

## [v0.53.0] — 2026-08-31

### Features

- decouple session workflows from dynamic skills (#470) (3f588a4)

## [v0.52.0] — 2026-08-23

### Features

- make sandboxed AI sessions ready and stage throwaway knowledge votes (#463) (e682f2c)

## [v0.51.0] — 2026-08-23

### Features

- Offer option to post comments to CodeRabbit and other after implementation and review sessions (#465) (caf9857)

## [v0.50.7] — 2026-08-22

### Bug Fixes

- surface stderr from failed headless delegations (#461) (8fb852b)

## [v0.50.6] — 2026-08-20

### Bug Fixes

- agy plan sessions fail: Antigravity CLI's plan mode sandboxes writes to its own brain dir, not the worktree (#459) (a483155)

## [v0.50.5] — 2026-08-19

### Bug Fixes

- scope the write guard to MultiEdit so batched edits can't bypass it (#457) (28cbf36)

## [v0.50.4] — 2026-08-19

### Chores

- bump crossby to adopt the Antigravity CLI hook-contract fix (#456) (5cb582c)

## [v0.50.3] — 2026-08-19

### Bug Fixes

- pass changelog notes to gh release create via file, not inline template (1776e0d)

## [v0.50.2] — 2026-08-19

### Bug Fixes

- list uncommitted files before the PR-merge "work will be lost" prompt (#454) (932c645)

## [v0.50.1] — 2026-08-18

### Chores

- bump crossby to v0.24.3 (#452) (403daa8)

## [v0.50.0] — 2026-08-18

### Features

- harden and align review-pass budget and skip guidance across workflows (#451) (cef9d99)

## [v0.49.1] — 2026-08-18

### Bug Fixes

- don't report review bots done until they've actually reviewed (#449) (01a3192)

## [v0.49.0] — 2026-08-18

### Features

- standardize WADE session summaries with emoji status and decisive dialog prompts (#444) (4c4d730)

## [v0.48.5] — 2026-08-18

### Documentation

- align installed agent guidance with the plan-driven lifecycle (#442) (d5dbcfc)

## [v0.48.4] — 2026-08-18

### Bug Fixes

- wrap long choices in interactive pickers instead of cropping (#446) (6b162b6)

## [v0.48.3] — 2026-08-18

### Documentation

- reconcile developer references with the current codebase (#440) (c20a564)

## [v0.48.2] — 2026-08-17

### Documentation

- refresh public onboarding and product positioning (#438) (3f822e2)

## [v0.48.1] — 2026-08-17

### Documentation

- tighten session-skill communication — terse reporting and unambiguous exit/complete signaling (#436) (0384f72)

## [v0.48.0] — 2026-08-17

### Features

- add config-driven bot-review trigger command with optional auto-trigger (#432) (fc2ff0d)

## [v0.47.0] — 2026-08-17

### Features

- adopt crossby 0.24.0 refreshed AI-tool model catalogs (#434) (3842332)

## [v0.46.1] — 2026-08-16

### Bug Fixes

- propagate Codex worktree launch context through sessions (#429) (032daa2)
- resolve branch by issue number so retitled issues resume their PR/plan (#428) (c840b5e)

## [v0.46.0] — 2026-08-16

### Bug Fixes

- propagate Codex worktree launch context through sessions (3967453)

## [v0.45.10] — 2026-08-16

### Bug Fixes

- resolve branch by issue number so retitled issues resume their PR/plan (#428) (c840b5e)

## [v0.45.9] — 2026-08-16

### Bug Fixes

- apply resolved autonomy mode to resumed implementation sessions (#427) (30cc8c9)

## [v0.45.8] — 2026-08-16

### Chores

- default implementation sessions to yolo, matching plan/review_batch (#424) (43054af)

## [v0.45.7] — 2026-08-16

### Bug Fixes

- preserve user-set ai.implement keys on re-init (#425) (71a25db)

## [v0.45.6] — 2026-08-16

### Bug Fixes

- forward resolved permission mode to child sessions when explicit (#426) (fbdd9c9)

## [v0.45.5] — 2026-08-16

### Bug Fixes

- drop done.require_review: false bypass hint from done review-refusal output (#422) (5424a00)

## [v0.45.4] — 2026-08-15

### Bug Fixes

- _pull_main_after_merge untracked-collision backup is never restored on retry failure (#420) (de59eb7)

## [v0.45.3] — 2026-08-14

### Bug Fixes

- resolve worktree/branch by issue number + project-scope UX (#417) (6158a41)

## [v0.45.2] — 2026-08-13

### Refactoring

- shared typed worktree model for list_worktrees() consumers (#416) (69931c7)

## [v0.45.1] — 2026-08-13

### Bug Fixes

- merge_pr hard-fails on recoverable "Head branch is out of date" (stale PR head sync) (#415) (d81a658)

## [v0.45.0] — 2026-08-13

### Features

- support a configurable base branch for plans and implementation (#377) (7bbde95)

## [v0.44.3] — 2026-08-12

### Refactoring

- move deterministic git-hook logic out of skills.installer (service-layer boundary) (#412) (d93468d)

## [v0.44.2] — 2026-08-12

### Bug Fixes

- allow writes to system temp dirs through worktree/plan write-guards (#410) (81fcf74)

## [v0.44.1] — 2026-08-12

### Bug Fixes

- wade implement startup catchup silently aborts on knowledge-store-migration untracked_conflict, leaving the session on a stale base (#408) (9968583)

## [v0.44.0] — 2026-08-12

### Features

- make WADE session output report-by-exception (terse on success) (#402) (9f96c94)

## [v0.43.1] — 2026-08-12

### Bug Fixes

- surface stale base loudly and reconcile migration collisions at catchup (68150ef)

## [v0.43.0] — 2026-08-11

### Features

- allow AI-tool memory writes through worktree/plan write-guards (#388) (338a31c)

## [v0.42.6] — 2026-08-11

### Bug Fixes

- always surface the resolved permission mode and honor it in review sessions (#380) (01beb8a)

## [v0.42.5] — 2026-08-11

### Bug Fixes

- a timed-out headless review loses everything and is likely to time out again (#406) (1050ff9)

## [v0.42.4] — 2026-08-10

### Bug Fixes

- restore nested-session guard for Antigravity CLI in wade implement (#405) (8d16c06)

## [v0.42.3] — 2026-08-10

### Bug Fixes

- don't declare review complete when bot hasn't reviewed the latest commit (#404) (f36ed80)

## [v0.42.2] — 2026-08-10

### Bug Fixes

- `done` cannot tell a clean review from one that never ran (#400) (8788d52)

## [v0.42.1] — 2026-08-10

### Chores

- remove dead pre-push install wrappers superseded by the batch git-hook API (#399) (e39517a)

## [v0.42.0] — 2026-08-09

### Features

- enforce conventional-commit PR & issue titles across creation and done (#393) (c3f13d5)

## [v0.41.1] — 2026-08-09

### Bug Fixes

- allow /dev/ device writes in plan-mode write guard (#398) (adc6c61)

### Other Changes

- Lock-retry for `git stash push` is git-version-dependent (follow-up to #357 C3) (#396) (27e0eb9)

## [v0.41.0] — 2026-08-08

### Features

- re-inject session context on start/resume/compaction (#351) (#391) (8a9c0ed)

### Other Changes

- wade review crashes with Rich MarkupError when reviewer feedback contains bracket markup (#395) (2a224a6)

## [v0.40.0] — 2026-08-08

### Features

- honor a dedicated ai.review_pr_comments config for the auto-launched review session (#390) (d6b920e)

### Other Changes

- H3: Knowledge lifecycle — worktree-local, reviewed and merged through the PR (#386) (26af39f)

## [v0.39.3] — 2026-08-07

### Bug Fixes

- bound implementation-session review loop with a code-enforced 2-pass cap (#385) (3ed4f04)

### Other Changes

- E4: Repo-quality gates — pre-commit + commit-msg git hooks, and PostToolUse feedback (#381) (123727a)
- E2: Plan-phase enforcement (auto-validate + plan Stop guard) (#378) (92e6b43)
- E1: Make `done` the authoritative completion gate (+ pre-push backstop, + realign Stop) (#375) (2445c55)

## [v0.39.2] — 2026-08-05

### Chores

- stop tracking KNOWLEDGE.md/KNOWLEDGE.ratings.yml in git (c6a78b1)

### Other Changes

- H4: Drift &amp; layering — AGENTS.md, architecture.md, crossby hook comments, raw subprocess in services (#365) (3ae0ff3)

## [v0.39.1] — 2026-08-05

### Bug Fixes

- allow shell reads outside the worktree, block only writes (#373) (d9dc842)

## [v0.39.0] — 2026-08-05

### Features

- offer only tool-valid reasoning-effort levels in wade init (#371) (cb6458a)

## [v0.38.1] — 2026-08-04

### Bug Fixes

- accept permission_mode key in config validation (#369) (cdeb48e)

### Other Changes

- H2: Git &amp; remote-state hygiene — never lose work, never act on a stale read (+ retire `merge_strategy: direct`) (#362) (6e55893)
- H1: Hook-layer correctness — capability matrix + fail-closed containment (crossby 0.13) (#363) (623805f)

## [v0.38.0] — 2026-08-03

### Features

- add a documentation update pass to the implementation and pr-comments sessions (#361) (96b6b6d)

### Other Changes

- E: Context budget — slim the skills, say each rule once, load reference just-in-time (#364) (670cc29)

## [v0.37.0] — 2026-08-01

### Features

- modernize AI-tool hook integration via crossby runtime contract (#320) (76e8ca2)

## [v0.36.0] — 2026-07-25

### Features

- announce headless review timeout so orchestrators don't kill it early (#347) (1af5754)

## [v0.35.3] — 2026-07-25

### Chores

- bump crossby to v0.11.0 and adopt newer models (Opus 5) (#345) (d9ac8a5)

## [v0.35.2] — 2026-07-24

### Bug Fixes

- exclude scaffold-branch commits from generated changelog (c40a9ca)

### Chores

- bump crossby to v0.11.0 and adopt newer models (Opus 5) (ff0ab48)

## [v0.35.1] — 2026-07-24

### Bug Fixes

- PR merge fails with 'could not determine current branch' when repo_root HEAD is detached (#334) (7c79e88)

## [v0.35.0] — 2026-07-24

### Features

- refresh Antigravity support (CLI + IDE) for crossby 0.10.2 (#343) (8ff0f9a)

## [v0.34.0] — 2026-07-24

### Features

- add "auto" and "accept-edits" permission modes (#338) (5b82060)

## [v0.33.0] — 2026-07-23

### Breaking Changes

- replace Gemini CLI support with Antigravity CLI (bump crossby to 0.10.x) (#336) (c54af6d)
  Gemini CLI is no longer a supported AI tool. Projects with ai.default_tool: gemini (or a per-command tool: gemini) must switch to antigravity-cli or another supported tool.

### Features

- replace Gemini CLI support with Antigravity CLI (bump crossby to 0.10.x) (#336) (c54af6d)

## [v0.32.0] — 2026-07-23

### Features

- supersede existing issue when planning splits it into multiple plan files (#331) (2f1fb93)

## [v0.31.3] — 2026-07-22

### Bug Fixes

- --mode headless still blocks on TTY AI-selection confirm prompt (#332) (3095ed7)

## [v0.31.2] — 2026-07-17

### Refactoring

- convert init_service.py into a package of focused modules (#325) (25d19ef)

## [v0.31.1] — 2026-07-17

### Bug Fixes

- remove(stale=True) misclassifies worktree as ACTIVE when provider read fails in CI (regression from #315) (#327) (83edda9)

## [v0.31.0] — 2026-07-17

### Features

- modularize implementation_service/core.py into focused submodules (#315) (97c5767)

## [v0.30.3] — 2026-07-17

### Bug Fixes

- skip self-upgrade for editable uv-tool installs (#323) (65666ec)

## [v0.30.2] — 2026-07-16

### Bug Fixes

- prevent infinite self-upgrade re-exec loop in `wade update` (#322) (1e7afc7)

## [v0.30.1] — 2026-07-16

### CI/CD

- use GitHub App token for auto-version push (#319) (7045ef8)

## [v0.30.0] — 2026-07-16

### Features

- add `stale` rating to knowledge entries (56f6f44)

## [v0.29.9] — 2026-07-16

### Bug Fixes

- prevent auto-version workflow race condition on concurrent PR merges (2657e8c)

## [v0.29.8] — 2026-07-16

### Bug Fixes

- accept 'in-progress' as a synonym for 'in_progress' in Markdown task state parsing (6d03639)

## [v0.29.7] — 2026-07-16

### Refactoring

- refine auto-stash sync — skip redundant fetch, extend --no-stash to review session, drop dead stash helpers (45b5f49)

## [v0.29.6] — 2026-07-16

### Build

- bump crossby to v0.3.1 (07be390)

## [v0.29.5] — 2026-07-15

### Bug Fixes

- pin typer below 0.26 to avoid CLI usage-string breakage (3b8f234)

## [v0.29.4] — 2026-07-15

### Documentation

- document release auto-bump hook and PyPI trusted publishing (d38a87e)

## [v0.29.3] — 2026-07-15

### Build

- source crossby from PyPI instead of git (15937e0)

## [v0.29.2] — 2026-07-15

### CI/CD

- restore release and publish workflows (8a5ddc3)

## [v0.29.1] — 2026-07-15

### Documentation

- reflect crossby AI tool layer migration, remove dead artifacts (6927543)

## [v0.29.0] — 2026-07-14

### Features

- replace internal AI tool layer with the crossby dependency (#215) (9e8e92c)

## [v0.28.0] — 2026-07-13

### Features

- add current Claude models to registry and fix model probe (#309) (76b87f7)

## [v0.27.0] — 2026-05-15

### Features

- add Markdown file-backed task provider (#304) (a234bda)

## [v0.26.0] — 2026-05-15

### Features

- auto-stash dirty worktree during sync/catchup with safe recovery (#306) (155ec18)

## [v0.25.0] — 2026-04-29

### Features

- skip review-poll settle wait when comments are already settled (#303) (107c3de)

## [v0.24.2] — 2026-04-28

### Refactoring

- stop applying yolo to headless AI delegation (#301) (86b3245)

## [v0.24.1] — 2026-04-27

### Bug Fixes

- ensure_label produces spurious subprocess.failed error when label exists (#299) (bb557e7)

## [v0.24.0] — 2026-04-27

### Features

- rework wade init wizard — order, skippability, effort/yolo defaults (#294) (0b098a0)

## [v0.23.0] — 2026-04-27

### Features

- require knowledge rating after retrieval and reinforce entry quality rules (#296) (01b70de)

## [v0.22.0] — 2026-04-27

### Features

- plan-session prompt should ask open-ended question, not suggest options (#292) (79cab7c)

## [v0.21.0] — 2026-04-26

### Features

- add entry-writing style guide to knowledge skill (#291) (9cced4d)

## [v0.20.6] — 2026-04-25

### Bug Fixes

- plan and implementation session prompts instruct agent to read full KNOWLEDGE.md before topic is known (#287) (11779cc)

## [v0.20.5] — 2026-04-24

### Bug Fixes

- guard hooks fail open due to Claude Code JSON schema validation rejecting extra fields (#285) (c10e5e2)

## [v0.20.4] — 2026-04-24

### Documentation

- limit review cycles to at most 2 runs in skill partials (#289) (a165a5a)

## [v0.20.3] — 2026-04-23

### Bug Fixes

- knowledge search fails for plain ## Title entries and dumps full file (#283) (240c09d)

## [v0.20.2] — 2026-04-19

### Bug Fixes

- integrate knowledge search step into plan-session workflow (#279) (ac05154)

## [v0.20.1] — 2026-04-18

### Bug Fixes

- search knowledge after learning feature topic in plan-session skill (#277) (dbfb0e1)

## [v0.20.0] — 2026-04-18

### Features

- add Claude Opus 4.7, xhigh effort level, and refresh model registry (#275) (a8916d3)

## [v0.19.8] — 2026-04-11

### Tests

- pin unit test console width to 80 to catch CI wrapping regressions (8e9b1de)

## [v0.19.7] — 2026-04-11

### Bug Fixes

- prevent success messages from wrapping in narrow CI terminals (9870e95)

## [v0.19.6] — 2026-04-11

### Bug Fixes

- knowledge commands write/read worktree-local KNOWLEDGE.md instead of main repo (#273) (c56a201)

## [v0.19.5] — 2026-04-11

### Bug Fixes

- knowledge get --search silently ignores filters when knowledge file has no entries (#271) (8993657)

## [v0.19.4] — 2026-04-10

### Refactoring

- split implementation_service.py into package + add git layer wrappers (43e43ce)

## [v0.19.3] — 2026-04-10

### Bug Fixes

- continue polling when pending reviewers exist after review bot completes (#269) (c95e990)

## [v0.19.2] — 2026-04-10

### Bug Fixes

- reorder implementation session prompt to match plan session structure (#267) (53b83f8)

## [v0.19.1] — 2026-04-09

### Refactoring

- deduplicate code, fix bugs, and improve abstractions across codebase (34e9cc1)

## [v0.19.0] — 2026-04-09

### Features

- overhaul knowledge system with tagging, search, and contextual retrieval (#261) (f9b2fec)

## [v0.18.0] — 2026-04-09

### Features

- make review steps conditional in skill files based on wade.yml config (#265) (7a4e1c3)

## [v0.17.0] — 2026-04-09

### Features

- add TODO-based workflow tracking to session skills (#263) (40f3384)

## [v0.16.0] — 2026-04-09

### Features

- add knowledge enable/disable CLI commands (#259) (c4601cb)

## [v0.15.15] — 2026-04-08

### Bug Fixes

- detect committed session-specific files on `done` and `sync` (#257) (0170ec8)

## [v0.15.14] — 2026-04-02

### Refactoring

- remove commit prompt from `wade init` (#255) (3c87092)

## [v0.15.13] — 2026-04-02

### Bug Fixes

- update test to check manifest at .wade/.wade-managed after #251 move (39712fd)

## [v0.15.12] — 2026-04-02

### Bug Fixes

- plan-session write guard fails open on hook execution errors (#253) (5f5ccb8)

## [v0.15.11] — 2026-04-02

### Refactoring

- eliminate committed .gitignore block — move all wade artifacts to worktree-only (#251) (d1e12e9)

## [v0.15.10] — 2026-04-01

### Bug Fixes

- Gemini CLI integration errors — hooks format, deprecated allowed-tools, and positional args (#249) (71fde4b)

## [v0.15.9] — 2026-03-31

### Bug Fixes

- relax knowledge entry ID regex to allow descriptive IDs (#247) (51d85ae)

## [v0.15.8] — 2026-03-31

### Bug Fixes

- PR comment polling misses outdated threads and PR-level reviews (#245) (82c03ec)

## [v0.15.7] — 2026-03-30

### Bug Fixes

- strengthen review enforcement in implementation-session done command (#239) (1f1043e)
- detect completed bot reviews in PR comment polling (#243) (c7589e0)

## [v0.15.6] — 2026-03-30

### Bug Fixes

- plan-session and worktree guard hooks not blocking writes in Claude Code (#241) (dadaf82)

## [v0.15.5] — 2026-03-28

### Chores

- audit and fix gitignore patterns for wade-managed artifacts (#237) (be2661d)

## [v0.15.4] — 2026-03-27

### Chores

- add worktree_guard.py to gitignore for all AI tool dirs (639a7d1)

## [v0.15.3] — 2026-03-28

### Bug Fixes

- batch mode bugs and orchestrator improvements (#228) (0314b75)

## [v0.15.2] — 2026-03-28

### Bug Fixes

- add inline dialog reminders at key decision points in session skills (#236) (34ca81b)

## [v0.15.1] — 2026-03-28

### Refactoring

- move AGENTS.md pointer and AI tool settings from main to worktree-only (#234) (27007f0)

## [v0.15.0] — 2026-03-27

### Features

- add catchup step to sync worktree with base branch at implementation startup (#232) (947b5ce)

## [v0.14.0] — 2026-03-27

### Features

- add worktree file-write guard hook for implementation sessions (#230) (39f2543)

## [v0.13.1] — 2026-03-27

### Bug Fixes

- add retry logic for transient gh CLI network failures (976a83f)

## [v0.13.0] — 2026-03-27

### Features

- add workflow recap and state summary to all session skills (#223) (5171e7b)

## [v0.12.0] — 2026-03-27

### Features

- instruct AI agents to use native confirmation and question components (#225) (2ce2785)

## [v0.11.3] — 2026-03-26

### Bug Fixes

- batch mode stacked branches and chain-aware review (#218) (6115d0c)
- propagate yolo_explicit flag through review session handoff (#220) (bf88950)

## [v0.11.2] — 2026-03-25

### Tests

- rehabilitate workflow test reliability (#146) (26771d3)

## [v0.11.1] — 2026-03-24

### Bug Fixes

- prevent wade-managed skills from being committed in inited projects (#214) (6f7e789)

### Other Changes

- Knowledge service thumbs-up/down (#212) (8063192)

## [v0.11.0] — 2026-03-24

### Features

- auto-copy internal wade files to worktrees regardless of user config (0b81145)
- add timeout field to AICommandConfig and wire through review delegation (073c57b)

## [v0.10.0] — 2026-03-24

### Features

- add `knowledge get` command to read project knowledge file (#211) (bc1c05d)

## [v0.9.1] — 2026-03-22

### Bug Fixes

- config validation rejects `knowledge` key in .wade.yml (#209) (2dc7d5d)

## [v0.9.0] — 2026-03-22

### Features

- add project knowledge file for cross-session AI learning (#207) (6130c49)

## [v0.8.3] — 2026-03-20

### Documentation

- add hooks_util.py to architecture package structure tree (c2c97be)

## [v0.8.2] — 2026-03-20

### Documentation

- fix documentation inconsistencies and outdated references across codebase (bde4258)

## [v0.8.1] — 2026-03-20

### Refactoring

- reduce duplication and clean up dead code across services, providers, and config (#204) (bb6ae70)

## [v0.8.0] — 2026-03-20

### Features

- poll for PR comments in smart_start review flow (#202) (4f1d49e)

## [v0.7.2] — 2026-03-19

### Bug Fixes

- gracefully handle deleted GitHub issues in worktree list (#200) (b49d81e)

## [v0.7.1] — 2026-03-19

### Bug Fixes

- configure_plan_hooks emits invalid string hooks instead of required objects (#198) (d78b2c0)

## [v0.7.0] — 2026-03-19

### Features

- make review pr-comments polling commit-aware (#196) (80d6684)

## [v0.6.2] — 2026-03-19

### Bug Fixes

- use colon format Shell(wade:*) for Cursor CLI permission pattern (a11f0b2)

## [v0.6.1] — 2026-03-19

### Bug Fixes

- validate conventional commit prefix in plan titles at plan-session done (0eceb43)

### Other Changes

- Add "Open PR in browser" option to wade smart-start menu (#194) (00ea1ba)
- Make "Wait for reviews" actively poll for review comments (#192) (437b8cf)

## [v0.6.0] — 2026-03-19

### Features

- require conventional commit prefix in plan issue titles (0f6e773)

## [v0.5.10] — 2026-03-19

### Bug Fixes

- use colon format Bash(wade:*) for Claude Code permission pattern (3b7bee8)

## [v0.5.9] — 2026-03-19

### CI/CD

- add PR title linter to enforce conventional commit format (4d75edb)

## [v0.5.8] — 2026-03-19

### Bug Fixes

- read PR title instead of push commit message for version bump detection (ada6a26)

### Other Changes

- Add file-write guard hooks to plan session worktrees (#177) (fd01fdc)
- Effort configuration overhaul: Claude --effort flag + WADE_EFFORT env var (#190) (350c1bd)
- Fix review_batch default delegation mode from prompt to interactive (#188) (609ab36)

## [v0.5.7] — 2026-03-18

### Bug Fixes

- use full checklist-fallback pattern in implementation_service.start() (810e56f)

## [v0.5.6] — 2026-03-18

### Bug Fixes

- skip re-merge of already-MERGED branches in batch review integration branch (30be5cb)

### Other Changes

- Implement chain auto-continuation with merge-gated dependencies (#181) (9e30d6d)

## [v0.5.5] — 2026-03-18

### Bug Fixes

- reuse existing PR on batch review re-run (54dbf6e)

## [v0.5.4] — 2026-03-18

### Bug Fixes

- force-push integration branch on batch review re-run (61e4559)

### Other Changes

- Detect tracking issues in wade implement and wade <N> (#183) (31903be)
- Fix Ghostty terminal launch and add batch terminal launcher (#179) (3214463)

## [v0.5.3] — 2026-03-18

### Bug Fixes

- always propagate wade allowlist to worktrees unconditionally (6c9ebab)

### Other Changes

- Update model registries and default tier mappings for new OpenAI/Google models (#168) (64664c9)

## [v0.5.2] — 2026-03-18

### Documentation

- replace `python` with `uv run python` in version bump commands (8a3b52a)

## [v0.5.1] — 2026-03-18

### Other Changes

- Add CLI argument probing to probe script and improve Codex model discovery (#172) (5f29c56)
- Fall back to branch diff when `wade review implementation` finds no working-tree changes (#175) (72d5d79)
- Update Codex and Gemini adapters for new CLI capabilities (#170) (7ea9173)
- Comprehensive PR review status reporting (#162) (58d94c9)
- Fix `[NO PLAN]` badge showing for planned issues (#166) (a37e9f2)
- Rename "Self-review" to "Review" in implementation-session skill template (#164) (d67e70f)
- Make self-review output actionable for AI agents (#160) (9a3a45a)
- Fix init review/deps prompt ordering and self-review UX (#156) (a80e855)
- Fix plan-phase AI config leaking into implementation handoff (#158) (415ca7a)
- Enable Codex headless (non-interactive) execution via `exec` subcommand (#154) (c772d48)
- Fix medium complexity tier defaulting to fast-tier model in init (#152) (46ad404)
- Remove project scripts auto-detection from allowed commands (#148) (1289296)
- Fix prompt mode to return raw prompt without user-facing header (#150) (cd1d858)

## [v0.5.0] — 2026-03-12

### Features

- show review reminder in done commands (#145) (5b0f0ca)

### Other Changes

- Add post-batch coherence review session (#144) (96a5abc)
- Audit and fix skills, prompts, and session commands (#143) (cd18999)
- Show plan status badge in issue listing (#142) (a074615)

## [v0.4.2] — 2026-03-11

### Bug Fixes

- fetch_reviews() uses fragile branch-name reconstruction — prefer current branch (#140) (29598e9)

### Other Changes

- Align internal naming with CLI commands (#138) (0d057c6)
- Investigate adding AI-facing directives to work session boundary commands (#136) (65ca021)

## [v0.4.1] — 2026-03-10

### Bug Fixes

- check only latest CodeRabbit comment for review bot status (fd5626e)

## [v0.4.0] — 2026-03-10

### Features

- detect CodeRabbit review bot status and clarify review prompt wording (0b34717)

### Other Changes

- Add YOLO mode: skip AI tool permission prompts during work sessions (#135) (c9728aa)

## [v0.3.3] — 2026-03-10

### Bug Fixes

- hide smart-start from help, show `wade <N>` shorthand instead (aaa44a3)

## [v0.3.2] — 2026-03-10

### Bug Fixes

- add fallback instruction for PLAN.md in implement prompt (c416780)

## [v0.3.1] — 2026-03-10

### Bug Fixes

- lazy-load ClickUp provider to avoid import failure when httpx is missing (3911dd2)

## [v0.3.0] — 2026-03-10

### Features

- add multi-provider support with ClickUp (#134) (6188856)

## [v0.2.2] — 2026-03-10

### Bug Fixes

- fix delegation config parsing, prompt-mode deps, and rename prompt templates (02e7deb)

## [v0.2.1] — 2026-03-09

### Bug Fixes

- correct Claude Code session path encoding and add preservation to PR merge (6b698bf)

## [v0.2.0] — 2026-03-09

### Features

- unify delegation infrastructure across deps and review commands (#123, #124, #125) (805cabe)

### Other Changes

- Add generic AI delegation infrastructure with plan review and code review as first consumers (#122) (8cdcf43)
- Pass AI params through _offer_to_implement after planning (#129) (e4291d0)
- Defer AI selection until after plan check in work_service.start() (#127) (63ea499)
- Allow changing AI tool and model in auto-deps confirmation prompt (#132) (98017e1)

## [v0.1.6] — 2026-03-08

### Bug Fixes

- scope plan file discovery to PLAN*.md in planning worktrees (e51516a)

## [v0.1.5] — 2026-03-08

### Bug Fixes

- check all issue states when detecting duplicate tracking issues (#119) (d4f6743)

## [v0.1.4] — 2026-03-08

### Bug Fixes

- prevent shell injection in auto-version workflow (#117) (513e69a)

### Other Changes

- Selective per-command skill installation (#114) (ad1b2ea)
- Add "Resume session" option to "Continue working" menu (#112) (a208013)
- Prompt for CLI completion install during init (#116) (8a4e117)
- Reorganize CLI commands around workflow phases and audience separation (#110) (5aa1d00)
- Offer to start working session after planning (#107) (4bd677d)

## [v0.1.3] — 2026-03-06

### Bug Fixes

- prevent duplicate tracking issues in dependency analysis (8b660ae)

### Other Changes

- Make smart-start menu context-aware based on PR draft state and worktree (#102) (b7020cf)
- Fix terminal tab title for address-reviews sessions (#99) (926dd70)

## [v0.1.2] — 2026-03-06

### CI/CD

- add auto version bump workflow on PR merge (3a57876)

### Other Changes

- Add model thinking/effort mode support (#81) (7c57dc3)

## [v0.1.1] — 2026-03-06

### Bug Fixes

- always append usage entry to PR/issue body after session capture (6fc15af)

### Other Changes

- Add `wade plan-done` command for deterministic plan validation (#73) (ab760b1)
- Preserve AI tool session data on worktree deletion (#75) (e3cc093)
- Unify and complete AI tool permission pre-authorization (#76) (802e97a)
- Add `wade address-reviews` command to address PR review comments (#79) (ad00ee2)
- Support Cursor CLI (#72) (b13d2b5)
- Set terminal tab title during plan sessions (#70) (3a44666)
- Make wade new-task work non-interactively (#71) (fed841b)

## [v0.1.0] — 2026-03-05

### Features

- prompt for setup-worktree script during `wade init` (3742141)

## [v0.0.6] — 2026-03-05

### Bug Fixes

- remove snapshot-based issue detection from plan-task (bdce128)

### Other Changes

- Fix: include issue description in work-session initial prompt (#67) (da94b0a)
- Fix `wade init` not updating config values on re-init (#65) (e01ed4e)
- Add option to open PR and/or issue (#63) (1dbbc1d)
- Add interactive AI tool/model confirmation before launching AI sessions (#61) (f3979e6)

## [v0.0.5] — 2026-03-05

### Chores

- update statusline template — suppress branch in worktrees, replace bar with percentage (576faf1)

### Other Changes

- Make bootstrap_worktree self-init aware for wade development (#57) (3bbea63)
- Fix worktree dirty state caused by untracked wade init files (#47) (06c267a)
- Build setup-worktree.sh script (#53) (bfb11a9)
- Document and wire `setup-worktree` hook (#52) (aac3057)
- Audit and update all documentation for current command names and workflow (#44) (2907d57)
- Improve multiline input UX: fix Ctrl+D hint and tip shown to user (#43) (8b9272a)

## [v0.0.4] — 2026-03-04

### Chores

- remove unused Docker and script files (b110bc0)

## [v0.0.3] — 2026-03-04

### Bug Fixes

- update install.sh to use wade-cli package name (bb65a72)

### Chores

- add manual release script (40c4270)
- remove release and publish workflows (cd9b42d)
