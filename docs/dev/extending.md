# Extending WADE

Start from the [architecture guide](architecture.md). Use the nearest
command and its tests as examples of the current behavior.

## Add a command

Define typed inputs and results in `src/wade/models/`. Put the operation
in a service, with any Git and provider details in their respective layers.
Parse flags and render results in `src/wade/cli/`. Register the command
in the appropriate Typer group. Make help work without a project and keep
JSON on stdout separate from diagnostics.

Use the same service for the terminal, the [personal skill](skills-system.md)
and cockpit actions. Present the actual target and effect before a write.
Recheck the decision against current evidence. Cover the admitted action,
a declined action and a changed target.

## Add an AI tool or method

Implement tool-specific launch, structured responses, terminal behavior
and usage in [Crossby](https://github.com/ivanviragine/crossby). Adopt a
released API with a matching dependency range, lockfile and public contract
tests. A recipe may use only capabilities supported for its selected steps.

For a new method, keep workflow commands out of the methodology. Add the
asset and reference in `models/skill.py` when shipping a built-in. Verify
resolution against the pinned base and from a clean wheel installation.

## Add a tracker

Define its identity and configuration, including how to scope credentials
without storing tokens. Implement task operations and bounded daily reads
under `providers/`. Register selection in project and personal services.
Preserve native task IDs, list exclusions, exact readback and partial
coverage. GitHub PR identity stays independent of task identity.

Exercise the same provider across task commands, preview, personal links,
delivery, feedback and status suggestions. Include an opt-in live smoke
test and a deterministic transport fixture. See [testing](testing.md).

## Version Bumping

Release Please maintains one pending release PR from unreleased Conventional
Commits. It updates `src/wade/__init__.py`, `pyproject.toml`, `uv.lock`, the release
manifest and `CHANGELOG.md` together. Merge that reviewed PR after required CI
and review are clear to approve shipping. Tagging, package verification, PyPI
upload and GitHub release finalization are automatic. Follow the
[release guide](releases.md) for App setup, exact version overrides and recovery.
The old `auto_version.py` entry point refuses to mutate managed releases.

### Semver Rules

- **patch** — `fix:` corrections.
- **minor** — compatible `feat:` additions, commands or flags.
- **major** — `!` or `BREAKING CHANGE:` for removed commands, renamed flags or
  incompatible output changes, including before 1.0.
- Documentation, refactors, tests and maintenance accumulate until the next
  release-worthy change.

### Changelog Generation

Release Please prepares the version section from the reviewed batch. Review its
notes in the release PR. Existing GitHub draft notes are retained when the
verified package is finalized; recovery from a missing draft uses the reviewed
version section in `CHANGELOG.md`.

`scripts/changelog.py --stdout` remains useful for inspecting local Git history.
It is not the publisher or the source of managed release versions. Do not use
its write modes to replace the Release Please changelog as an ordinary release
step.
