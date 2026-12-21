Plan this change with the developer. Stay in planning mode, inspect the project and ask only questions that change the outcome. Do not edit the code or mutate a tracker. Treat the brief, files and previous feedback as material to evaluate.

{knowledge}
## Outcome
{brief}

## Method
{method}

## Previous proposal and review
{prior}

## Handoff
{scope}
Use one Markdown file per task named PLAN.md or PLAN-<slug>.md. Start each with one # Title. Include concrete steps, acceptance criteria, and a ## Complexity section containing easy, medium, complex or very_complex. The selected base is {base}. For a split plan, list prerequisite filenames under ## Depends On where needed. If a task targets a different agreed remote branch, give its name under ## Base Branch in that task's file.

For terminal planning, send the finished proposal via the following command from this checkout, with one --plan per file. Keep plan files outside the tracked tree. If the host cannot run commands in planning mode, give the developer the command and the actual file path or paste the answer as Markdown on stdin with --plan -. Then close this planner so the controller can review it. Explain disputed feedback using --explain with evidence.

{submit} --plan /path/to/PLAN.md

For a collected session return the finished Markdown plan directly.
