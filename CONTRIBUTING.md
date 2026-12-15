# Contributing to WADE

## Development Setup

**Prerequisites:** [gh CLI](https://cli.github.com/) must be installed and authenticated — WADE shells out to it for all GitHub operations.

```bash
gh auth login     # first-time setup
gh auth status    # verify it worked
```

Then clone and install:

```bash
git clone https://github.com/ivanviragine/wade.git
cd wade
uv pip install -e ".[dev]"
```

`uv.lock` is tracked for reproducible dependency validation. When adopting a
Crossby release, update the declaration, lockfile and contract tripwire together;
use `uv sync --all-extras` to verify the installed release without a local override.

## Running Checks

> Always use the scripts — never invoke `pytest`, `mypy`, or `ruff` directly.

| Command | What it does |
|---------|-------------|
| `./scripts/test.sh` | Run all tests (excludes live) |
| `./scripts/test.sh tests/unit/` | Unit tests only |
| `./scripts/check.sh` | Lint + type-check |
| `./scripts/check.sh --lint` | Lint only |
| `./scripts/check.sh --types` | mypy strict only |
| `./scripts/fmt.sh [paths...]` | Auto-format selected paths (default: `src/`) |
| `./scripts/check-all.sh` | Full suite (tests + lint + types) |

## Architecture

```
CLI Layer      →  services, models, config, logging, ui
Service Layer  →  providers, crossby (AI tool adapters), git, models, config, logging
Provider Layer →  models, config, logging  (no service imports)
Git Layer      →  models, config, logging  (no service imports)
Models Layer   →  nothing (leaf)
```

Never import a higher layer from a lower one, and keep business logic out of `cli/`. One sanctioned exception runs the other way: services may import the lower `skills/` utility layer for skill-file management (`install_skills`, the `*_SKILLS` registries, gitignore/cross-tool constants), never the reverse.

AI tool adapters live in the external [`crossby`](https://github.com/ivanviragine/crossby) package, not this repo — wade's services import `crossby.ai_tools` and `crossby.models.ai` directly. See `docs/dev/architecture.md`.

CLI modules are thin dispatch — parse flags with Typer, call service methods. Business logic lives in `services/`, not `cli/`.

See `docs/dev/architecture.md` for the full reference.

## Commits

Use [Conventional Commits](https://www.conventionalcommits.org/):

| Prefix | Semver bump |
|--------|------------|
| `feat:` | minor |
| `feat!:` | major (breaking) |
| `fix:` | patch |
| `docs:`, `refactor:`, `chore:`, `test:` | accumulate until a release-worthy change |

## Releasing

The [release guide](docs/dev/releases.md) describes the shared release-PR flow,
version policy, App setup, verification, recovery and cost controls. Normal PR
merges maintain one pending release PR. Merge that reviewed PR after required
CI and review are clear to approve shipping. The App tags the reviewed merge;
`publish.yml` tests and builds once, uploads through Trusted Publishing, verifies
public hashes and a clean install, then publishes the draft GitHub notes.

The legacy manual bump, local publisher and repository version-hook entry
points are retired. This does not affect WADE's worktree quality or tool guard
hooks. Keep the existing `pypi` environment and registered `publish.yml` filename.

## Detailed Reference

For the [WADE v2 work](docs/dev/wade-v2-delivery.md), branch from and open PRs against `wade-v2`. If using v1, run `wade implement <id> --base wade-v2` for each task. Include the delivery IDs in the PR and explain design choices in the [decision log](docs/dev/wade-v2-decisions.md).

| Topic | File |
|-------|------|
| Architecture, config, commands | `docs/dev/architecture.md` |
| Adding AI tools, providers, subcommands | `docs/dev/extending.md` |
| Writing and running tests | `docs/dev/testing.md` |
| Skills system and `wade init` | `docs/dev/skills-system.md` |
| Documentation policies | `docs/dev/documentation-policies.md` |
