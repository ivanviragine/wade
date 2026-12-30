# Recovering a changed operation

Re-read the original task, checkout and destination before acting. A timestamp
or a new commit with the same tree needs no answer. Show material edits with
`delivery.refresh` and ask in place. Keep the person's unaffected choices.
A second change while deciding leaves the work available for another attempt.

## Remaining stops

The inventory covers explicit raises matching
`changed|moved|refresh|stale|start again` under `src/wade`. The rows below
group related sites by caller. Provider operations use their readback path
after a write, even if the client reports an error.

- **Live conflict.** Another owner, a different task or destination, an
  outstanding merge or changed files require a new selection or comparison.
  Recover in the current view. Respect the live owner. Keep edits in place.
  The controller and jobs tests exercise interrupted setup and simultaneous
  answers.
- **Invalid state.** A missing or unreadable record, inconsistent identity,
  corrupt linked document or malformed managed section loses its evidence.
  Load the intact source again or recreate the damaged record. Never
  overwrite it with a stale copy. See the records and requirements tests.
- **Uncertain write.** Re-read the branch, PR, posted comment, task or
  tracker status. Keep its saved receipt. Reuse the remote result if
  present. If a write cannot be identified, show the destination for
  inspection before offering another attempt. See the dropped-reply
  and uncertain-creation cases in `test_plan_publication.py`.

| Module | Live conflict | Invalid state | Uncertain write |
| --- | --- | --- | --- |
| `cli/stats.py` | `stats_cmd` | — | — |
| `git/activity.py` | `worktree_paths` | — | — |
| `git/adoption.py` | `capture`, `verify`, `retain` | — | — |
| `git/candidate.py` | `verify_source`, `inspect`, `ensure_available` | — | — |
| `git/delivery.py` | `remote_target` | — | — |
| `git/delivery_work.py` | `protect`, `clean`, `commit`, `remove_alternative` | — | — |
| `git/specialist_edits.py` | `apply`, `_apply_tree`, `comparison_start`, `save_alternative`, `stage_alternative` | — | — |
| `models/recipe.py` | — | `_saved_text` | — |
| `providers/daily.py` | `remaining` | — | — |
| `providers/delivery.py` | `_request`, `_pull`, `_check_owner` | — | — |
| `providers/github_projects.py` | `_schema`, `_people_or_labels`, `_values`, `snapshot`, `_position`, `fetch` | — | — |
| `providers/issue_questions.py` | `reply` | — | — |
| `providers/markdown.py` | `update_task` | — | — |
| `providers/published.py` | `inspect` | — | — |
| `services/ask.py` | `verify_registry` | — | — |
| `services/ask_chat.py` | `_setup`, `verify` | — | — |
| `services/associations.py` | `replace`, `withheld` | — | — |
| `services/availability.py` | `connect` | — | — |
| `services/cockpit.py` | `standup`, `past_days`, `_project`, `_selected`, `open_pr`, `findings_on`, `patch`, `_folder`, `failed_checks`, `report` | — | — |
| `services/cockpit_actions.py` | `_correct`, `_published` | — | — |
| `services/cockpit_ask.py` | `respond` | — | — |
| `services/cockpit_launch.py` | `_existing` | — | — |
| `services/cockpit_plans.py` | `_task`, `_edited` | — | — |
| `services/cockpit_projects.py` | `respond` | — | — |
| `services/cockpit_reading.py` | `respond` | — | — |
| `services/cockpit_server.py` | — | `_read` | — |
| `services/cockpit_targets.py` | `place`, `check` | — | — |
| `services/cockpit_tasks.py` | `_exact`, `_snooze` | — | — |
| `services/comment_advice.py` | `respond` | — | — |
| `services/daily.py` | `_local`, `discover_pr`, `collect` | — | — |
| `services/daily_sources.py` | `link` | — | — |
| `services/dale_import.py` | `apply` | — | — |
| `services/delivery/adoption.py` | `refresh_source`, `validate`, `create`, `attach` | — | `create` |
| `services/delivery/alternatives.py` | `_generate`, `_choose` | `retained` | — |
| `services/delivery/ci.py` | `to_fix` | — | — |
| `services/delivery/controller.py` | `_advance`, `_include_edits` | — | — |
| `services/delivery/coordination.py` | `_magoo_request` | — | `_magoo_request` |
| `services/delivery/feedback.py` | `verify_selection` | — | — |
| `services/delivery/flow.py` | `_current_pr`, `continue_pr` | — | — |
| `services/delivery/handoff.py` | `answer`, `decide` | — | — |
| `services/delivery/magoo.py` | `preview_request`, `execute` | — | — |
| `services/delivery/merging.py` | `preview`, `_merged`, `_checkout_files`, `remove_checkout`, `merge` | — | `_merged`, `merge` |
| `services/delivery/plan_drafts.py` | `_validate`, `create` | — | `create` |
| `services/delivery/plan_input.py` | `submit` | — | — |
| `services/delivery/plan_publication.py` | `_original`, `offer`, `_current`, `_publish_member`, `publish` | — | `_publish_member`, `publish` |
| `services/delivery/planned_tasks.py` | `verify` | — | — |
| `services/delivery/planning.py` | `update_brief`, `_verify`, `_unchanged`, `_advance`, `run_local`, `for_delivery` | — | — |
| `services/delivery/preparation.py` | `current_task`, `check_scope`, `_after_launch`, `authorize`, `prepare` | — | — |
| `services/delivery/publication.py` | `summary`, `_match`, `_target`, `_push`, `publish` | — | `_push`, `publish` |
| `services/delivery/questions.py` | `_current`, `post` | — | `post` |
| `services/delivery/records.py` | `claim`, `pr_budget` | `load` | — |
| `services/delivery/scope.py` | `refresh`, `before_writer` | — | — |
| `services/delivery/specialists.py` | `_prove` | — | — |
| `services/delivery/verification.py` | `ensure_current` | — | — |
| `services/delivery_preview.py` | `read_task` | — | — |
| `services/editors.py` | `open_folder` | — | — |
| `services/heads_up.py` | `_choose`, `_scope_mark`, `run`, `_look`, `respond`, `verify` | — | — |
| `services/jobs.py` | `uninterrupted` | `load` | — |
| `services/knowledge_assessment.py` | `check_entry` | — | — |
| `services/knowledge_proposals.py` | `verify_acceptance`, `accept_proposal`, `_record_acceptance` | — | — |
| `services/knowledge_reconcile.py` | `reconcile_knowledge` | — | — |
| `services/launch_options.py` | `accept` | — | — |
| `services/new_repositories.py` | `_preview`, `perform`, `verify` | — | — |
| `services/personal.py` | `settings_stamp` | `registry` | — |
| `services/personal_hooks.py` | `_save` | — | — |
| `services/personal_skills.py` | `_update` | — | — |
| `services/preferences.py` | `propose` | — | — |
| `services/project_service.py` | `execute` | `_value` | `execute` |
| `services/project_setup.py` | `_replace`, `save_setup`, `_store` | `target_exclusions` | — |
| `services/project_tasks.py` | `project`, `_recheck`, `_proposal`, `apply_task`, `update` | — | `apply_task`, `update` |
| `services/recipe_builder.py` | `_check_current` | — | — |
| `services/registration.py` | `_with`, `apply` | — | — |
| `services/repo_groups.py` | `joining`, `select` | — | — |
| `services/scope_check.py` | `_current`, `_publish` | — | `_publish` |
| `services/scope_inputs.py` | `inspect` | `readback` | — |
| `services/status_hints.py` | `_remember` | — | — |
| `services/task_status.py` | `_read`, `_delivered`, `_personal_merge`, `_proposal`, `move`, `_apply`, `_commit`, `sync`, `start`, `update`, `preapproved` | — | `_apply` |
| `services/user_defaults.py` | `save` | — | — |
| `utils/git_close_commit.py` | `inspect_close_commit`, `_check_current`, `_validate_candidate` | — | — |
| `utils/markdown.py` | — | `replace_owned_section`, `replace_owned_sections` | — |
