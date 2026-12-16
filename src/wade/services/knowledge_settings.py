"""Local knowledge reads and proposal identity across checkout types."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wade.config import loader
from wade.config.recipes import parse_settings
from wade.git import repo
from wade.git.checkout import checkout_locations
from wade.git.delivery import local_default, origin_fingerprint
from wade.models.config import KnowledgeConfig, ProviderID
from wade.services.delivery import records


class KnowledgeSettings(BaseModel, frozen=True):
    project_root: Path
    knowledge: KnowledgeConfig
    provider: ProviderID
    main_ref: str | None
    delivery: bool = False
    operation_id: str | None = None
    task_id: str | None = None


def _worker(root: Path, common: Path) -> KnowledgeSettings | None:
    """Use the approved snapshot even if the checkout has no project file yet."""
    if repo.is_head_attached(root):
        branch = repo.get_current_branch_ref(root)
        for run in records.history(common):
            if run.checkout != root or branch != f"refs/heads/{run.branch}":
                continue
            if run.origin != origin_fingerprint(root) or run.phase == "published":
                return None
            target = run.trusted or run.preview.target
            return KnowledgeSettings(
                project_root=root,
                knowledge=target.config.knowledge,
                provider=run.preview.key.provider,
                main_ref=target.default_branch,
                delivery=True,
                operation_id=run.id,
                task_id=run.preview.key.task_id,
            )
    else:
        for plan in records.plans(common):
            if plan.checkout != root or plan.inline or plan.phase == "ready":
                continue
            if plan.origin != origin_fingerprint(root):
                return None
            return KnowledgeSettings(
                project_root=root,
                knowledge=plan.target.config.knowledge,
                provider=plan.target.config.provider.name,
                main_ref=plan.target.default_branch,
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
    if checkout and (checkout[0] / ".git").is_file() and (worker := _worker(*checkout)):
        return worker
    file = loader.find_config_file(path)
    if file and loader.is_delivery_file(file):
        config = parse_settings(file.read_bytes())
        return KnowledgeSettings(
            project_root=file.parent,
            knowledge=config.knowledge,
            provider=config.provider.name,
            main_ref=local_default(checkout[0]) if checkout else None,
            delivery=True,
        )
    legacy = loader.load_config(start)
    return KnowledgeSettings(
        project_root=Path(legacy.project_root) if legacy.project_root else path,
        knowledge=legacy.knowledge,
        provider=legacy.provider.name,
        main_ref=legacy.project.main_branch,
    )
