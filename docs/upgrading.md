# Upgrade from v1

1. Run `wade worktree list` with your [v1 installation](https://github.com/ivanviragine/wade/blob/v1.11.0/README.md)
   and finish active sessions there. WADE v2 cannot resume them. An
   in-place upgrade removes the `wade-hook` executable used by v1 worktrees.
   To keep using them, try v2 in a [separate clone and environment](../CONTRIBUTING.md#development-setup).
2. Run `uv tool upgrade wade-cli`. If you pinned an exact v1 version,
   replace the pin with `uv tool install 'wade-cli>=2,<3'`. For other
   installation methods, upgrade `wade-cli` with the original package
   manager. Verify that `wade --version` reports 2.x.
3. For managed delivery, move the old `.wade.yml` to a safe place outside
   the checkout. Run `wade init` in the primary checkout to create a fresh
   `version: 3` file. Review the tracker, models and checks, then run
   `wade check-config`. Changing the version number alone does not migrate
   the settings.
4. If the target branch already contains a v1 file, land the replacement
   there through your usual Git review process **before** starting a v2
   delivery. A valid local file cannot bypass a legacy file on the target.

To use the personal skill and activity hooks, [register each clone](guide.md#track-everyday-work-across-tools)
with the installation you plan to keep. [Importing DALE history](guide.md#bring-over-a-dale-history)
is optional.
