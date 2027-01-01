# Everyday commands

[Commands you run](#commands-you-run) · [Base branch](#base-branch) · [Ask about a worktree](#ask-about-a-worktree) · [Reviews in Today](#reviews-in-today)

## Commands you run

| Goal | Start here |
| --- | --- |
| Configure a repository, tracker, models and reviews | `wade ui` → **Settings** |
| Track a repository you work on by hand | `wade repo add . --as payments` then `wade today` |
| Connect existing work to a task | `wade link PAY-142` |
| Start working in this conversation and checkout | `wade start PAY-142` |
| Inspect work on a specific day | `wade standup --date 2026-12-14` |
| Find where you left off on a PR | `wade resume --pr 107 --json` |
| Prepare a standup | `wade standup` |
| Compare priorities across repositories | `wade ask "Who can I unblock before lunch?"` |
| [See one group of repositories](guide.md#group-repositories-into-projects) | `wade today --project Payments` |
| Capture a task as you work | **Ask WADE** on any page or “file a bug for this” in your coding tool |
| [Assign a ClickUp task](guide.md#assign-clickup-tasks) | `wade task create --title "Fix retries" --assignee me` or `wade task update PAY-142 --assignee 123 --remove-assignee me` |
| Start with a small issue | `wade implement 42 --preview` then `wade 42` |
| Investigate first | `wade plan --issue 42` |
| Choose tools or adjust reviews | `wade implement 42 --edit` |
| Find work in a different checkout | `wade worktree list` then `wade cd 42` |
| Check progress without a network request | `wade today --offline` |
| [Inspect project methods](guide.md#choose-project-methods) | `wade skills list` then `wade skills check` |
| Check PR reviews | `wade review pr --pr 107` |

Use `--help` on a command for its options. A bare number starts a task
with `implement`. Pass opaque IDs explicitly, as in `wade implement PAY-142`.
A PR number always takes `--pr`. `wade p` and `wade i` abbreviate `plan`
and `implement`.

## Base branch

For a group of PRs that should land together, create a shared branch on
`origin` first. Set `project.base_branch` to its name in the project's
`.wade.yml`. The selection order for a new delivery is `--base`, the
accepted plan's target, the project setting and finally the repository
default branch. For example, a task PR merged into `feature/checkout`
can finish its own issue. The parent feature and the final PR to the
default branch stay separate.

## Ask about a worktree

Open the checkout in **Today** and choose **Ask WADE**. Review the folder
and page details before choosing **Start terminal**. The assistant runs
with its normal permissions, hooks and project instructions. To
[create a task](guide.md#create-a-task-from-chat),
ask for a draft and review its contents and destination before approving.

**Tasks** remembers your Ownership choice and shows linked work as **In progress**
or **Parked**. Choose **Open in Today** to continue on the same branch.
Use **Hide panel** to switch jobs without ending the tool. Reopen a job
from **Running** to return to its terminal or unfinished answer in this tab.
Reloading clears unsent answers.

## Reviews in Today

Run `wade ui` in your terminal and open **Today**. Choose **Preview in Magoo**
on a review request to verify the PR and see the panel before opening Magoo.
Expand **Local reviews** to check a repository for unposted drafts and
Comitia turns. Both actions are read-only.

In **Settings**, choose a Comitia findings profile for plan review. If you
have only one tool installed, recent Comitia releases offer `plan-claude`,
`plan-codex` and `plan-antigravity`. WADE keeps the panel you choose.
