# Releases

Merging a PR runs CI but does not create a release version or draft. Choose
the next semantic version when a batch is ready to ship. Conventional Commit
titles remain useful for the changelog; they no longer trigger version bumps.

Use a **fresh full clone of origin for each release**, rather than a development
checkout. A clean working tree does not prove that its local version tags are
published: the changelog generator reads every local `vMAJOR.MINOR.PATCH` tag,
and an unpushed tag can change the selected previous release. Do not import or
create local version tags in the release clone before running the bump script.

```bash
git clone https://github.com/ivanviragine/wade.git wade-release
cd wade-release
git fetch origin --tags
```

Choose a new destination if `wade-release` already exists; do not reuse or
overwrite an old release checkout. The fresh clone gets its version tags from
origin. Leave unrelated development-checkout tags untouched.

From that fresh checkout of `main`, create a release branch, such as
`git switch -c release/v1.4.15`.

1. Run `./scripts/check-all.sh`.
2. Preview the selected bump with
   `uv run python scripts/auto_version.py patch --dry-run` (or `minor`/`major`).
3. Run `uv run python scripts/auto_version.py patch` with the chosen bump.
   This synchronizes source versions, `uv.lock`, the changelog, the release
   commit, and its annotated tag. Inspect the resulting commit and tag, and
   verify that `CHANGELOG.md` has a section for the chosen new version before
   pushing. Stop if the section is absent.
4. Push the branch without pushing the local tag
   (`git push --no-follow-tags -u origin HEAD`). Open a release PR into
   `main` and wait for its required checks. Merge the PR and record the
   merge commit SHA. A squash merge changes the commit SHA.
5. Fetch `main` and confirm that the recorded merge commit is on it and
   contains the intended version and changelog entry. Confirm that the
   version tag does not already exist on origin. Verify that GitHub Actions
   and `Create Draft Release` are enabled. If an owner has paused them, stop
   until the owner resumes them because tag-push events during a pause are
   not replayed. Recreate the unpublished local tag on the merge commit,
   then push only that tag:

   ```bash
   git tag -f -a v1.4.15 <merge-commit-sha> -m "WADE v1.4.15"
   git push origin refs/tags/v1.4.15
   ```

   Replace the version and SHA with those for the release. Never move a
   published tag.
6. The tag-triggered `Create Draft Release` workflow prepares notes for this
   deliberate release. Review the draft and publish it in GitHub Releases
   when ready. `Publish to PyPI` then builds and uploads that release.

Existing drafts are retained. Publish an older draft only if that version is
intentionally being shipped. The `pypi` environment and Trusted Publishing
configuration govern uploads. The environment accepts version tags, and the
repository protects existing version tags from deletion or changes.

For a workflow or registry outage, rerun the failed job for the same release.
If PyPI already has the version, verify its wheel and source archive before
retrying. Ship a new patch version for a materially wrong distribution.

CI keeps linting, strict types, all three Python versions, and Docker E2E
coverage. A newer PR commit cancels superseded CI on that PR; main-branch runs
are allowed to finish.
