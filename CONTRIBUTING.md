# Contributing to WADE

## Development Setup

Use a dedicated clone of `main`, Git, Python 3.11 or newer and
[uv](https://docs.astral.sh/uv/). The default tests use disposable provider
fixtures. Sign in with [GitHub CLI](https://cli.github.com/) for operations
against a real GitHub repository.

```bash
git clone https://github.com/ivanviragine/wade.git
cd wade
uv sync --locked --all-extras
.venv/bin/wade check-config
```

Use `.venv/bin/wade` to test this checkout. To run WADE from source alongside
an installed release and try it in another project, activate the environment first.

```bash
source .venv/bin/activate
wade --version
wade start --help
```

Keep the environment active when switching to a test repository. Hooks
and skills record the installation that registered the checkout. Check
the paths in the `wade repo add` preview before confirming.

`uv.lock` is tracked for reproducible dependency validation. When adopting a
Crossby release, update the declaration, lockfile and contract tripwire together;
use `uv sync --all-extras` to verify the installed release without a local override.

## Running Checks

> Always use the scripts — never invoke `pytest`, `mypy`, or `ruff` directly.

| Command | What it does |
|---------|-------------|
| `./scripts/test.sh` | Up to eight workers, excluding live and browser tests |
| `./scripts/test.sh tests/unit/` | Unit tests only |
| `./scripts/test-browser.sh` | Drive the cockpit in Chromium with disposable repositories |
| `./scripts/check.sh` | Lint + type-check |
| `./scripts/check.sh --lint` | Lint and format checks |
| `./scripts/check.sh --types` | mypy strict only |
| `./scripts/fmt.sh [paths...]` | Auto-format selected paths (default: `src/`) |
| `./scripts/check-all.sh` | Release metadata, the default suite, lint, format and types |
| `./scripts/check-package.sh` | Check the packaged assets and install both distributions |

For cockpit changes run the [browser suite](docs/dev/testing.md#drive-the-page-in-a-browser)
separately. The first run installs Chromium through Playwright.

## Architecture

```
CLI Layer      →  services, models, config, logging, ui
Service Layer  →  providers, crossby (AI tool adapters), git, models, config, logging
Provider Layer →  models, config, logging  (no service imports)
Git Layer      →  models, config, logging  (no service imports)
Models Layer   →  nothing (leaf)
```

Keep the CLI thin and put workflow logic in services. AI tool adapters live
in [Crossby](https://github.com/ivanviragine/crossby). See the
[architecture guide](docs/dev/architecture.md) for boundaries.
The [v2 specification](docs/dev/wade-v2-spec.md), [delivery map](docs/dev/wade-v2-delivery.md)
and [decision log](docs/dev/wade-v2-decisions.md) explain how v2 was designed and built.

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
version policy, App setup, verification, recovery and cost controls.
Only merges to `main` maintain the pending release PR. Merge that reviewed PR after required
CI and review are clear to approve shipping. The App tags the reviewed merge;
`publish.yml` tests and builds once, uploads through Trusted Publishing, verifies
public hashes and a clean install, then publishes the draft GitHub notes.

The legacy manual bump, local publisher and repository version-hook entry
points are retired. Personal activity hooks are configured separately with
`wade repo add`. Keep the existing `pypi` environment and registered `publish.yml` filename.

## Detailed Reference

Branch from and open PRs against `main` unless the work targets a shared
integration branch. CI and title checks run on PRs to either destination.
The [v2 delivery map](docs/dev/wade-v2-delivery.md) records the original
milestones and acceptance scenarios. Document new design trade-offs in
the [decision log](docs/dev/wade-v2-decisions.md).

| Topic | File |
|-------|------|
| Architecture, config, commands | `docs/dev/architecture.md` |
| Adding AI tools, providers, subcommands | `docs/dev/extending.md` |
| Writing and running tests | `docs/dev/testing.md` |
| Skills system and `wade init` | `docs/dev/skills-system.md` |
