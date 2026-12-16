"""Local knowledge reads and proposal identity across checkout types."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wade.config import loader
from wade.config.recipes import parse_settings
from wade.git import repo
from wade.git.checkout import checkout_locations
from wade.git.delivery import local_default, origin_fingerprint
from wade.git.knowledge import publication_ref
from wade.models.config import KnowledgeConfig, ProviderID
from wade.services.delivery import records


class KnowledgeSettings(BaseModel, frozen=True):
    project_root: Path
    knowledge: KnowledgeConfig
    provider: ProviderID
    main_ref: str | None
    effective_base: str | None = None
    delivery: bool = False
    operation_id: str | None = None
    task_id: str | None = None


def _worker(root: Path, common: Path) -> KnowledgeSettings | None:
    """Use the approved snapshot even if the checkout has no project file yet."""
    for run in records.history(common):
        if run.checkout != root or run.phase == "published":
            continue
        if (
            not repo.is_head_attached(root)
            or repo.get_current_branch_ref(root) != f"refs/heads/{run.branch}"
            or run.origin != origin_fingerprint(root)
        ):
            raise loader.ConfigError(
                f"Restore the original origin and branch {run.branch} for delivery {run.id}."
            )
        target = run.trusted or run.preview.target
        return KnowledgeSettings(
            project_root=root,
            knowledge=target.config.knowledge,
            provider=run.preview.key.provider,
            main_ref=publication_ref(root, target.default_branch),
            effective_base=target.revision,
            delivery=True,
            operation_id=run.id,
            task_id=run.preview.key.task_id,
        )
    for plan in records.plans(common):
        if plan.checkout != root or plan.inline or plan.phase == "ready":
            continue
        if repo.is_head_attached(root) or plan.origin != origin_fingerprint(root):
            raise loader.ConfigError(f"Restore the original detached checkout for plan {plan.id}.")
        return KnowledgeSettings(
            project_root=root,
            knowledge=plan.target.config.knowledge,
            provider=plan.target.config.provider.name,
            main_ref=publication_ref(root, plan.target.default_branch),
            effective_base=plan.target.revision,
            delivery=True,
            operation_id=plan.id,
            task_id=plan.task.task_id if plan.task else None,
        )
    return None


def knowledge_settings(start: Path | None = None) -> KnowledgeSettings:
    """Read local preferences only for observers outside a delivery worktree."""
    path = start or Path.cwd()
    try:
        checkout = checkout_locations(path)
    except repo.GitError:
        checkout = None
    if checkout and (checkout[0] / ".git").is_file():
        try:
            if worker := _worker(*checkout):
                return worker
        except (repo.GitError, records.DeliveryError) as exc:
            raise loader.ConfigError(f"Cannot verify the worktree for knowledge. {exc}") from exc
    file = loader.find_config_file(path)
    if file and loader.is_delivery_file(file):
        config = parse_settings(file.read_bytes())
        default = local_default(checkout[0]) if checkout else None
        return KnowledgeSettings(
            project_root=file.parent,
            knowledge=config.knowledge,
            provider=config.provider.name,
            main_ref=publication_ref(file.parent, default) if default else None,
            delivery=True,
        )
    legacy = loader.load_config(start)
    return KnowledgeSettings(
        project_root=Path(legacy.project_root) if legacy.project_root else path,
        knowledge=legacy.knowledge,
        provider=legacy.provider.name,
        main_ref=legacy.project.main_branch,
    )
