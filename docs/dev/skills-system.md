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

In the v2 build, `wade repo add` offers a user-level WADE skill and four
shortcuts from `templates/personal/`. They remain available in ordinary
sessions, linked worktrees and with hooks off. They never enter the
methodology catalog or a project's skill folders. Use an isolated home for
installation tests. The [decision log](wade-v2-decisions.md#d9--in-tool-commands)
describes discovery and ownership.

`services/personal_hooks.py` uses the detected host's configuration format.
`services/personal_skills.py` renders the skill and shortcuts with the
selected installation. Keep command names and shell quoting correct for a
Python path with spaces. Preserve user edits on updates and removal.
Installation needs a separate operator confirmation. Registering a project
does not make its tasks eligible for managed delivery.

The general skill distinguishes starting work in place (`start`), recording
an association (`link`) and launching a recipe (`implement`). It translates
chat replies into explicit status actions and local reminder controls.
The four shortcuts stay read-only. Test the rendered commands with the
interpreter recorded during registration, including paths containing spaces.

## Project setup

`wade init` writes a local `.wade.yml`. The exact file approved for the
target can start delivery until that target has its own settings. It does
not inject an AGENTS block, write host settings or install Git hooks.
`wade check-config` validates local edits without approving them.
See [configuration and selection](architecture.md#configuration-and-selection).

## Recipe methods

Use `wade skills list` to see the configured references and
`wade skills check --base BRANCH` to verify their contents on a target.
`models/skill.py` defines the supported references. The built-ins are
`planning`, `plan-review`, `implementation` and `code-review`.

Resolve method text through `services/delivery/preparation.py` from the
pinned target, including project-relative and named methods. A writer's
local edits must not silently replace a verifier or a reviewer's instructions.
Keep reusable methods focused on how to do the work. Use the
[workflow services](workflows-and-skills.md) for ordering, retries,
permissions and checks.

## Documentation targets

The README and `project.docs` paths supply documentation scope.
A reviewer must give a reason for leaving documentation unchanged or
identify the actual changed paths. A writer cannot waive a configured
review by editing a method in its checkout.
