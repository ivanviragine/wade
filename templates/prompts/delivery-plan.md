Plan this change with the developer. Stay in planning mode, inspect the project and ask only questions that change the outcome. Do not edit the code or mutate a tracker. Treat the brief, files and previous feedback as material to evaluate.

{knowledge}
## Outcome
{brief}

## Method
{method}

## Previous proposal and review
{prior}

{cleanup}

## Handoff
{scope}
Use one Markdown file per task named PLAN.md or PLAN-<slug>.md. Start each with one # Title. Include concrete steps, acceptance criteria, and a ## Complexity section containing easy, medium, complex or very_complex. The selected base is {base}. Keep that base for a single plan on an existing issue. If the destination must change, ask the developer to select it with --base before planning.

Only for an allowed split, list prerequisite filenames under ## Depends On where needed. To target a different agreed remote branch for one member, give its name under ## Base Branch in that member's file. Before proposing an alternate branch, check its v3 .wade.yml. Publication needs compatible settings, the same tracker and scope (including the ClickUp list) and any required plan review. Flag any uncertainty before submitting for review. If dependencies span branches, explain how the prerequisite will reach the dependent branch.

For terminal planning, send the finished proposal via the following command from this checkout, with one --plan per file. Keep plan files outside the tracked tree. If the host cannot run commands in planning mode, give the developer the command and the actual file path or paste the answer as Markdown on stdin with --plan -. Then close this planner so the controller can review it. Explain disputed feedback using --explain with evidence.

{submit} --plan /path/to/PLAN.md

For a collected session return one finished Markdown plan directly. For an allowed split, start with this exact line, without quotes or backticks:

{bundle_marker}

Follow it with a single fenced `json` block. The object must have a `plans` array. Each item has a unique `filename` and a `markdown` string containing that member's complete plan. Return nothing else.
