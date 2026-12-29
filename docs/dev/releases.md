# Releases

Crossby, Comitia, WADE and Magoo use the same release-PR process. Each package
keeps its own version, compatibility requirements and package checks.

## Preparing a release candidate

Pull requests to integration branches run CI. Release preparation starts
when changes reach `main`. For a combined change, bring the branch up to
date with `main` first. Preserve the latest release metadata and use a
[breaking commit](#versions-and-compatibility) for incompatible changes.

Check the [installation instructions](../../README.md#installation) against
clean installs of the candidate wheel and source archive. The README also
serves as the PyPI description. Use links that work outside the checkout.
Exercise the [release scenarios](testing.md#validate-the-release-candidate)
and [terminal attachment](testing.md#test-browser-attachment) with the
published Crossby package. Keep its dependency floor, lock and contract
test in sync.

The release PR description supplies the draft notes. The matching
`CHANGELOG.md` section is the fallback if the draft is missing. Edit both
when clarifying features or upgrade steps. Keep the generated version
heading and PR delimiters intact. A refresh can replace manual edits.
Keep a copy and compare both versions after the last refresh, before merging.

## Approving a release

Normal PR merges update one pending release PR. They do not independently bump
the version on `main` or publish a package. Release Please collects unreleased
Conventional Commits and updates `pyproject.toml`, the package `__version__`,
`uv.lock`, its release manifest and `CHANGELOG.md` together.

Code PRs run the full CI matrix. To run it again on any branch, choose
**CI → Run workflow**. A merge to `main` starts release preparation without
repeating the PR matrix.

On a Release Please PR, `scripts/ci_reuse.py` checks that the only changes are
the changelog, manifest and exact version replacements for WADE in the other
three files. It verifies the base's merged PR and successful CI run. The run
name records the synthetic merge commit that Actions checked out. Both parents
must match the reviewed base and head, and its Git tree must match the squash
commit on `main`. A branch prefix alone never establishes this.

When those checks pass, the release PR still runs lint, types, all unit tests,
release integration tests, concurrency, CLI smoke, Docker E2E and release
metadata checks. It can omit the browser suite and unrelated integration
tests. Changes to dependencies, other source edits, a changed base or missing
evidence trigger the full matrix.

Review that PR and its changelog, wait for CI and review findings to be clear,
then merge it. This is the approval to ship. The remaining steps are automatic:

1. `Prepare Release` tags the reviewed merge commit and creates draft notes.
2. The tag starts `Publish to PyPI`, using the repository's registered publisher
   workflow (`publish.yml` for WADE).
3. The build job checks matching source versions, changelog, tag identity and
   ancestry on `main`. It verifies the same PR and tree evidence for the
   actual tag. A manual dispatch or missing proof runs `./scripts/check-all.sh`
   before packaging. Automatically prepared drafts
   target the full reviewed commit SHA; manually created drafts naming only a
   moving branch are rejected. The job builds a wheel and source
   archive once, checks their contents and clean-installs both.
4. A separate upload job publishes those exact files with PyPI Trusted
   Publishing. Only this job receives OIDC publishing permission.
5. A verification job checks the public artifact hashes and clean-installs the
   public package. Only after it passes are the draft GitHub notes published.

Existing draft notes are retained so a maintainer's edits survive finalization.
If the draft is missing, recovery uses the reviewed version's changelog section.

No terminal release command or second **Publish Release** click is needed for
the normal path. The release PR can be reviewed and merged by a maintainer or
an authorized agent. The automation never enables auto-merge itself.

WADE's release quality gate and clean installations use Python 3.13, which is
in the existing Python 3.11/3.12/3.13 CI matrix. Docker E2E remains required.
The package gate checks the declared CLI and all bundled skill, prompt and cockpit
assets as well as installed distribution and module versions.

## Versions and compatibility

- `fix:` produces a patch release; `feat:` produces a minor release.
- A `!` or `BREAKING CHANGE:` footer produces a major release, including for
  packages below 1.0. The same policy applies across the four repositories.
- Documentation, tests and maintenance changes can accumulate until the next
  release-worthy change. Use a `fix:` commit for a maintenance correction that
  needs a package release; an override alone does not make hidden changelog
  entries release-worthy.
- Crossby consumers keep independent version ranges. A new Crossby API can
  require a dependency-update PR in its consumers; it does not force identical
  package versions or simultaneous releases.

To refresh the pending release PR or deliberately choose a new stable version:

```bash
gh workflow run auto-version.yml --ref main
gh workflow run auto-version.yml --ref main -f release_as=X.Y.Z
```

Use a real `MAJOR.MINOR.PATCH` value above the published version. Review the
resulting release PR. The override chooses the version for that refresh; if
another merge refreshes the PR, request the override again before merging the
release. Do not edit the manifest as an ordinary version-bump
shortcut. Keep the explicit package and lockfile updaters in
`release-please-config.json`: `release-contract` exercises the actual engine
bundled in the pinned action and verifies that dependency resolutions survive
the update. The explicit override uses the matching CLI because the pinned
action does not forward that input in manifest mode. The contract also exercises
this CLI path. Update both engine pins alongside any release-action upgrade.

## One-time GitHub App configuration

Use a dedicated GitHub App installed only on the repositories it manages. It
needs repository **Contents**, **Issues** and **Pull requests** read/write, with
the default Metadata read access. It needs no webhook server, Actions write
permission or branch-protection bypass. Its token creates release PRs and tags;
ordinary required CI and review checks still apply to the merge.

Configure these Actions secrets separately in each repository:

- `RELEASE_APP_ID`: the numeric App ID.
- `RELEASE_APP_PRIVATE_KEY`: the downloaded private key, stored as an encrypted
  Actions secret. Do not commit it or paste it into issue/PR discussions.

For example, after selecting the intended repository and a local key file:

```bash
gh secret set RELEASE_APP_ID --repo OWNER/REPO --body "$release_app_id"
gh secret set RELEASE_APP_PRIVATE_KEY --repo OWNER/REPO < "$release_key_path"
```

The App token lets its PRs and tag pushes start workflows automatically.
`GITHUB_TOKEN` does not trigger ordinary downstream push workflows. Avoid
`pull_request_target`; GitHub's default policy blocks it in public repos.
See [workflow triggers](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)
and [the default event policy](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target).

Keep PyPI's Trusted Publisher bound to the existing repository, publisher
filename and `pypi` environment. Renaming a workflow without updating that
registration breaks OIDC. The environment permits version-tag refs. Published
version tags must remain protected from updates and deletion.

## Cost controls

The four public repositories use standard Ubuntu runners. No larger runner,
paid GitHub plan or hosted release service is required. Release preparation
keeps one pending refresh, superseded PR CI is canceled, distribution artifacts
are retained for one day, and publishing does not retain dependency caches.
Keep paid runner and Copilot AI-review usage separate from this automation.

## Recovery

For a workflow outage or upload failure, inspect the failed step and rerun the
failed jobs for the same tag. The GitHub release remains a draft until public
verification succeeds. After a successful PyPI upload, rerunning the final
notes job does not rebuild or upload the package.

Verification allows up to five minutes of backoff for each of PyPI's metadata
and package-index checks to catch up. The public install refreshes its index without
parsing resolver error messages. Persistent install failures, incorrect hashes
and failing CLI checks still stop the release.

To restart publishing explicitly, dispatch the workflow **at the tag**, rather
than at `main` with only a tag input:

```bash
gh workflow run publish.yml --ref vX.Y.Z -f tag=vX.Y.Z
```

This preserves the tag-only environment and OIDC identity. Source and tag
versions must agree, and the tag must identify a reviewed commit on `main`.
Existing PyPI files must have the expected hashes. A partial upload can resume;
different bytes for an existing filename stop the workflow. If one-day build
artifacts have expired, rerun the build and check the comparison before
continuing. Do not bypass a hash conflict or replace an uploaded distribution.

If App authentication fails, check its installation, approved permissions and
the two repository secrets, then refresh `Prepare Release`. If only GitHub
notes failed after a verified upload, rerun that job. Fix a materially wrong
published package with a new release version. Never force-push a published tag.

## Migrating older release commands

The legacy `scripts/auto_version.py`, `scripts/release.sh` and repository
version-bump pre-push hook no longer mutate or publish managed releases.
`scripts/install-hooks.sh` does not install that old version hook. Inspect an
existing copy before removing it; preserve unrelated hooks. An installed legacy
copy can still call the retired script and abort a direct push to `main`; remove
that old copy before pushing. The script deliberately fails rather than allowing
the old hook to continue to its tag-push step. Main changes use reviewed PRs.
This does not change
WADE's generated worktree quality hooks or tool guard hooks.

The existing changelog history and published tags remain intact. The release
manifest starts from the last published version.
