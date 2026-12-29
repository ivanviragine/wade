# Skills and project setup

## Three places to look

| Change | Source | When it applies |
| --- | --- | --- |
| Personal commands | `templates/personal/` | Registering a checkout with `wade repo add` |
| Method for a recipe role | `templates/skills/<name>/SKILL.md` or a project file | Resolving the approved base |
| Task-specific instructions | `templates/prompts/` | Preparing the planner, writer, reviewers and specialists |

Use `utils/templates.py` to find assets in a source checkout or installed
distribution. Run `./scripts/check-package.sh` after changing packaged
assets. Never hand-edit installed copies to change what WADE ships.

## Personal commands

In the v2 build, `wade repo add` offers a user-level WADE skill and five
shortcuts from `templates/personal/`. They remain available in ordinary
sessions, linked worktrees and with hooks off. They never enter the
methodology catalog or a project's skill folders. Use an isolated home for
installation tests. The [decision log](wade-v2-decisions.md#d9--in-tool-commands)
describes discovery and ownership.

`services/personal_hooks.py` uses the detected host's configuration format.
`services/personal_skills.py` renders the skill and shortcuts with the
selected installation. Keep command names and shell quoting correct for a
Python path with spaces. Preserve user edits on updates and removal.
Codex uses each command's `statusMessage` as its title in `/hooks`.
Claude Code displays the same text while the hook runs. Cursor uses
flat command entries with a timeout.
Refreshing with `wade activity on` or registering again updates the
recorded interpreter and upgrades unnamed WADE entries. Keep unrelated
handlers in order, and leave hook trust to Codex and the developer.
The `repo add` confirmation covers the proposed personal files. `--no-hooks`
keeps the skill offer. A project needs its own settings for managed delivery.
The cockpit's **Activity & skill** panel uses the same registration and
installation services. Keep the CLI and skill on the same preview contract
as **Settings**. To remove a personal tracker override explicitly, use
`repo add . --use-project-tracker`. Refreshing the skill alone preserves it.

The general skill distinguishes starting work in place (`start`), recording
an association (`link`) and launching a recipe (`implement`). It translates
chat replies into explicit status actions and local reminder controls.
For “here”, inspect `resume --repo . --json` before relaying a terminal
command that could continue delivery. A repository alias includes sibling
worktrees. Preserve any PR selector on a status response.
During work, the skill can sync one visible automatic rule or apply a
directly requested open ClickUp or GitHub project status. Use `config board`
for native single-select choices. It must preserve an event's PR
and never turn a failed verification into a direct correction.
The Status, Today, Next and Standup shortcuts stay read-only. Test the
rendered commands with the interpreter recorded during registration,
including paths containing spaces.

| Host | Default personal folder | Example shortcut |
| --- | --- | --- |
| Claude Code | `~/.claude/skills` (or under `CLAUDE_CONFIG_DIR`) | `/wade:today` |
| Codex | `~/.agents/skills` | `$wade:today` |
| Cursor | `~/.cursor/skills` | `/wade-today` |

WADE installs the main skill in `wade/` and each shortcut in a sibling
folder such as `wade-today/`. The shortcut's relative link resolves after
installation. The name in the front matter controls the host-facing spelling.
Use `wade repo list` to inspect installed names. To refresh after changing
installations, repeat `wade repo add` and reload the tool.

The five shortcuts accept `--repo ALIAS` or `--project NAME`. Keep that
selection on follow-up views. An individual tracker lookup takes a single
repository alias from the group. Use `project list --json` to find members.

The `wade-ask` shortcut uses `templates/personal/ask.md` and invokes the
pinned `ask --json` command inside the current conversation. Refreshing
also removes unmodified retired shortcuts such as `wade-oracle`.
The standalone launch uses the same template, renders a generic skill under
`~/.wade/ask/.agents/skills/wade-ask/` and supplies the scoped instructions
directly through Crossby. This works even when a host uses another skill
directory. That skill file never includes the question or the requested project.
Opening an interactive terminal from the page also keeps the question in
its action's private record under `~/.wade/delivery/` for up to seven days
after it ends. Native chat keeps its transcript in the tab.

Both the main skill and `wade-ask` can prepare one task for a registered
repository with in-tool creation enabled. Preserve the choice when updating
hooks or refreshing the skill. Show the destination and all fields from `task create --preview
--json`. Ask for explicit approval of that exact proposal. Use the returned
project and ID with `task create --repo ALIAS --apply ID --json` once,
repeating the exact title, description and labels.
Every edit requires a new preview. A failed readback requires checking the
tracker before another creation. The skill must never infer consent from
a task description, hook or earlier permission to start a run.

## Project setup

Before registration, `personal_skills.browser_setup_skill` extracts the
browser section of the shipped WADE skill. Native setup chat uses a fresh
read-only Crossby turn and a bounded summary. Tracker lookups and preview
are explicit editor actions. A typed suggestion can select a tracker, open
a section or suggest a complexity mapping. The user clicks to change the
draft. Each file needs its own confirmation. Terminal setup still renders
the pinned command and the terminal section of the skill.

`wade init` writes a local `.wade.yml`. The exact file approved for the
target can start delivery until that target has its own settings. It does
not inject an AGENTS block, write host settings or install Git hooks.
`wade check-config` validates local edits without approving them.
See [configuration and selection](architecture.md#configuration-and-selection).

For conversational changes, the general skill calls `config show`,
`config clickup` and `config propose` through its registering interpreter.
Ask the developer to run `config apply ID` in that same installation.
The terminal shows the complete file before it can replace local settings.

## Recipe methods

Use `wade skills list` to see the configured references and
`wade skills check --base BRANCH` to verify their contents on a target.
`models/skill.py` defines the supported references. The built-ins are
`planning`, `plan-cleanup`, `plan-review`, `implementation`, `code-cleanup`
and `code-review`.

See the [configuration example](../../README.md#choose-project-methods).
The top-level `methods` entries bind `planner`, `plan_cleanup`, `plan_review`,
`writer`, `implementation_cleanup` and `implementation_review`. Cleanup runs
inside the corresponding author session, independently of its main method.
`list` reports the primary project's bindings.
`check` loads the selected base and verifies all six methods, including
ones unused by the current recipe.

`services/delivery/preparation.py` resolves each method as follows.

- `builtin:NAME` loads the packaged `templates/skills/NAME/SKILL.md`.
- `path:DIR` loads `DIR/SKILL.md` at the pinned base commit.
- `project:NAME` searches for `NAME/SKILL.md` under Crossby's project
  skill directories at that commit. These currently include `.agents/skills`,
  `.claude/skills`, `.cursor/skills`, `.github/skills` and `.grok/skills`.
  The lookup ignores zero-byte copies and accepts identical copies. There
  must be one distinct nonempty result. `check` also rejects whitespace-only
  instructions.

WADE freezes the text for the roles it runs. A delegated Comitia or Magoo
review uses that tool's own instructions. A writer's
local edits must not silently replace a verifier or a reviewer's instructions.
Keep reusable methods focused on how to do the work. Use the
[workflow services](workflows-and-skills.md) for ordering, retries,
permissions and checks.

## Documentation targets

The README and `project.docs` paths supply documentation scope.
A reviewer must give a reason for leaving documentation unchanged or
identify the actual changed paths. A writer cannot waive a configured
review by editing a method in its checkout.
