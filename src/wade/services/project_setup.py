"""Fresh project setup and authoritative configuration for delivery."""

from __future__ import annotations

import hashlib
import stat
import tempfile
from pathlib import Path

import yaml
from crossby.ai_tools import AbstractAITool
from crossby.config.defaults import get_defaults
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import CONFIG_FILENAME, ConfigError
from wade.config.recipes import DEFAULTS, parse_settings, validate_review_requirements
from wade.git.checkout import checkout_locations, primary_checkout
from wade.git.delivery import (
    local_default,
    origin_fingerprint,
    primary_tip,
    project_file,
    remote_target,
    tracked_tip,
)
from wade.git.repo import GitError
from wade.models.activity import Exclusions
from wade.models.config import ProviderID, Tracker
from wade.models.recipe import (
    Checks,
    DeliveryConfig,
    DeliveryTarget,
    ModelChoice,
    Project,
    Recipe,
    Recipes,
    Review,
    Setup,
    SetupApproval,
    Tools,
)
from wade.models.task import Complexity
from wade.services import jobs, user_defaults
from wade.services.approval import bound, confirm_action
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_APPROVAL = ("setup",)
_RECORD = "approved.json"
SETUP_ERRORS = (ConfigError, GitError, OSError, ValueError)


def local_content(root: Path) -> bytes | None:
    file = root / CONFIG_FILENAME
    if file.is_symlink() or (file.exists() and not file.is_file()):
        raise ConfigError(
            f"Expected a regular file at {file}. Leave it aside before running wade init."
        )
    return file.read_bytes() if file.exists() else None


def check_local(root: Path) -> DeliveryConfig:
    """Read local edits for inspection only. Delivery uses the approved target."""
    try:
        data = local_content(root)
    except OSError as exc:
        raise ConfigError(f"Cannot read {root / CONFIG_FILENAME}. Check file permissions.") from exc
    if data is None:
        raise ConfigError(f"Cannot read {root / CONFIG_FILENAME}.")
    config = parse_settings(data)
    validate_review_requirements(config)
    return config


def _documented_checks(root: Path) -> tuple[str, ...]:
    docs = "\n".join(
        file.read_text(encoding="utf-8", errors="replace")
        for file in (root / "AGENTS.md", root / "CONTRIBUTING.md", root / "README.md")
        if file.is_file() and not file.is_symlink()
    )
    matches = tuple(
        f"./scripts/{name}.sh"
        for name in ("check-all", "check", "test")
        if (root / "scripts" / f"{name}.sh").is_file() and f"scripts/{name}.sh" in docs
    )
    return matches[:1] if matches and "check-all" in matches[0] else matches


def recommended_tool(installed: list[AIToolID]) -> AIToolID | None:
    return next(
        (
            item
            for item in installed
            if AbstractAITool.get(item).capabilities().headless.supports_response_schema
        ),
        None,
    )


def model_defaults(tool: AIToolID) -> dict[Complexity, ModelChoice]:
    models = get_defaults(tool)
    return {
        tier: ModelChoice(model=getattr(models, tier), effort=getattr(models, f"{tier}_effort"))
        for tier in Complexity
        if getattr(models, tier)
    }


def propose(
    path: Path,
    *,
    ai: AIToolID | None = None,
    base: str | None = None,
    provider: ProviderID | None = None,
    checks: tuple[str, ...] = (),
    team_id: str | None = None,
    list_id: str | None = None,
) -> Setup:
    root, _ = checkout_locations(path)
    if root != primary_checkout(root):
        raise ConfigError(f"Run wade init from the primary checkout at {primary_checkout(root)}.")
    content = local_content(root)
    existing = content is not None
    hints: list[str] = []
    if content is not None:
        validate_review_requirements(parse_settings(content))
        if any((ai, base, provider, checks, team_id, list_id)):
            raise ConfigError(
                "Edit the existing .wade.yml directly, then run wade init to confirm it."
            )
        hints.append("Reviewing the existing local file. WADE will preserve it exactly.")
    else:
        installed = AbstractAITool.detect_installed() if ai is None else []
        defaults = user_defaults.read(root)
        inherit = not ai and defaults.effective is not None
        tool = ai or (
            defaults.effective.tool if defaults.effective else recommended_tool(installed)
        )
        if not tool:
            raise ConfigError("No supported tool detected. Choose one with wade init --ai TOOL.")
        if inherit:
            hints.append(
                f"Using {tool} from {defaults.source} defaults. The shared file inherits it."
            )
        else:
            hints.append(f"Tool from {'--ai' if ai else 'Crossby detection'} and Crossby models.")
        mapping = model_defaults(tool)
        tracker = provider or (
            ProviderID.MARKDOWN if (root / "ISSUES.md").is_file() else ProviderID.GITHUB
        )
        source = "ISSUES.md" if tracker == ProviderID.MARKDOWN else "the GitHub default"
        hints.append(f"Tracker from {'--provider' if provider else source}.")
        if tracker == ProviderID.CLICKUP:
            team_id = (team_id or "").strip()
            list_id = (list_id or "").strip()
            if not team_id or not list_id:
                raise ConfigError(
                    "ClickUp needs --team-id and --list-id. Keep the token in CLICKUP_API_TOKEN."
                )
            selected = Tracker(name=tracker, settings={"team_id": team_id, "list_id": list_id})
        else:
            if team_id or list_id:
                raise ConfigError("--team-id and --list-id apply only to --provider clickup.")
            selected = Tracker(name=tracker)
        commands = tuple(command.strip() for command in checks) or _documented_checks(root)
        if any(not command or len(command.splitlines()) != 1 for command in commands):
            raise ConfigError("Provide one non-empty command for each --check.")
        if commands:
            hints.append(f"Checks from {'--check' if checks else 'documented project scripts'}.")
        else:
            hints.append("No documented check scripts detected. Use --check COMMAND to supply one.")
        starters = defaults.everywhere
        recipes = Recipes(by_complexity={**DEFAULTS, **starters.recipes})
        if starters.reviewers:
            recipes = recipes.model_copy(
                update={
                    "defaults": Recipe(
                        pr_review=Review(runner="github", reviewers=starters.reviewers)
                    )
                }
            )
        if starters.reviewers or starters.recipes:
            hints.append("Starter recipes and reviewers from your global defaults will be shared.")
        config = DeliveryConfig(
            version=3,
            provider=selected,
            project=Project(base_branch=base) if base is not None else Project(),
            ai=Tools(default_tool=tool),
            models={tool: mapping},
            checks=Checks(code=commands),
            recipes=recipes,
        )
        content = yaml.safe_dump(
            config.model_dump(
                mode="json",
                exclude_unset=True,
                exclude_none=True,
                exclude={"ai", "models"} if inherit else set(),
            ),
            sort_keys=False,
        ).encode()
        parse_settings(content)
    return Setup(
        root=root,
        content=content,
        existing=existing,
        origin=origin_fingerprint(root),
        default_branch=local_default(root),
        hints=tuple(hints),
        defaults_revision=None if existing else defaults.revision,
    )


def _approval(content: bytes, origin: str) -> bytes:
    approval = SetupApproval(
        origin=origin,
        digest=hashlib.sha256(content).hexdigest(),
        base_branch=parse_settings(content).project.base_branch,
    )
    return approval.model_dump_json().encode()


def _save_approval(common: Path, content: bytes, *, previous: bytes | None = None) -> None:
    with file_lock(common / ".wade/setup", create_parent=False):
        # A preview may have waited on the remote while a newer init completed.
        if (
            previous is not None
            and safe_state.read_state_file(common, _APPROVAL, _RECORD) != previous
        ):
            return
        if previous is None:
            # Editing settings cannot undo the switch to a published base.
            new = SetupApproval.model_validate_json(content)
            original = _parse_approval(safe_state.read_state_file(common, _APPROVAL, _RECORD))
            if (
                original
                and original.base_configured
                and original.origin == new.origin
                and original.base_branch == new.base_branch
            ):
                content = (
                    new.model_copy(update={"base_configured": True}).model_dump_json().encode()
                )
        if not safe_state.atomic_write_state_file(common, _APPROVAL, _RECORD, content):
            raise ConfigError("Cannot save setup. Check the shared Git directory and retry.")


def _replace(root: Path, before: bytes, after: bytes) -> None:
    path = root / CONFIG_FILENAME
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(after)
        tmp.chmod(stat.S_IMODE(path.lstat().st_mode) & 0o777)
        if local_content(root) != before:
            raise ConfigError("The file changed. Preview the settings again.")
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def save_setup(
    setup: Setup,
    *,
    draft_only: bool,
    continuation: str = "wade init",
    replace: bytes | None = None,
) -> bool:
    """A flag may create a draft. Only an interactive confirmation conveys trust."""
    validate_review_requirements(parse_settings(setup.content))
    if replace is not None and (draft_only or not setup.existing):
        raise ConfigError("Existing settings require confirmation.")
    question = "Use these exact settings until the target branch has a .wade.yml?"
    if not setup.existing:
        question = (
            "Write .wade.yml here and approve it until the target branch has its own settings?"
        )
    if replace is not None:
        question = "Save .wade.yml for first use? Committed base settings take precedence."
    if not draft_only and not confirm_action(
        bound(question, setup.origin, setup.content, replace), continuation
    ):
        return False
    root, common = checkout_locations(setup.root)
    if root != primary_checkout(root) or origin_fingerprint(root) != setup.origin:
        raise ConfigError("Repository changed. Run wade init again.")
    with file_lock(common / ".wade/preferences", create_parent=False), jobs.uninterrupted():
        if setup.defaults_revision and user_defaults.read(root).revision != setup.defaults_revision:
            raise ConfigError("Personal defaults changed. Review the settings again.")
        _store(setup, common, draft_only=draft_only, replace=replace)
    return True


def _store(setup: Setup, common: Path, *, draft_only: bool, replace: bytes | None) -> None:
    root = setup.root
    if replace is not None:
        _replace(root, replace, setup.content)
    if not setup.existing:
        try:
            with (root / CONFIG_FILENAME).open("xb") as output:
                output.write(setup.content)
        except FileExistsError:
            raise ConfigError("A .wade.yml appeared. Review it with wade init.") from None
        for name, text in ((".gitignore", "*\n"), (".wade-managed", ".wade.yml\n")):
            if not safe_state.state_file_present(
                root, (), name
            ) and not safe_state.exclusive_write_state_file(root, (), name, text):
                raise ConfigError(
                    f"Could not initialize .wade/{name}. The configuration was preserved."
                )
    if local_content(root) != setup.content:
        raise ConfigError("The file changed. Review it again with wade init.")
    if not draft_only:
        try:
            _save_approval(common, _approval(setup.content, setup.origin))
        except (OSError, ConfigError) as exc:
            if replace is not None:
                _replace(root, setup.content, replace)
                raise ConfigError("Approval failed. The original settings were restored.") from exc
            raise ConfigError("The local file is saved. Approval failed. Retry wade init.") from exc


def committed_settings(root: Path) -> DeliveryConfig | None:
    """Read project preferences from the primary checkout's commit."""
    head = primary_tip(root)
    content = project_file(root, head) if head else None
    return parse_settings(content) if content is not None else None


def _parse_approval(data: bytes | None) -> SetupApproval | None:
    if not data:
        return None
    try:
        return SetupApproval.model_validate_json(data)
    except ValidationError:
        return None


def _receipt(root: Path, data: bytes | None) -> SetupApproval | None:
    receipt = _parse_approval(data)
    return receipt if receipt and receipt.origin == origin_fingerprint(root) else None


def _matching_file(root: Path, receipt: SetupApproval) -> bytes | None:
    local = local_content(root)
    return local if local and hashlib.sha256(local).hexdigest() == receipt.digest else None


def confirmed_settings(root: Path, common: Path) -> DeliveryConfig | None:
    """For personal actions only. Confirmation never replaces remote delivery rules."""
    receipt = _receipt(root, safe_state.read_state_file(common, _APPROVAL, _RECORD))
    content = _matching_file(root, receipt) if receipt else None
    return parse_settings(content) if content else None


def confirmed_tracker(root: Path, common: Path) -> Tracker | None:
    confirmed = confirmed_settings(root, common)
    return confirmed.provider if confirmed else None


def _approved_file(root: Path, receipt: SetupApproval) -> bytes | None:
    # Once the base supplies rules the draft can identify the branch only.
    return None if receipt.base_configured else _matching_file(root, receipt)


def preferred_settings(root: Path, common: Path) -> DeliveryConfig | None:
    """Use only committed or init-approved preferences to identify the tracker."""
    receipt = _receipt(root, safe_state.read_state_file(common, _APPROVAL, _RECORD))
    local = _approved_file(root, receipt) if receipt else None
    return parse_settings(local) if local else committed_settings(root)


def target_exclusions(root: Path, common: Path, base: str, *, offline: bool) -> Exclusions:
    """Read current reporting rules without consuming an initial setup approval."""
    if offline:
        revision = tracked_tip(root, base)
        default = local_default(root)
    else:
        default, _, revision = remote_target(root, base)
    content = project_file(root, revision)
    if content is None:
        receipt = _receipt(root, safe_state.read_state_file(common, _APPROVAL, _RECORD))
        if receipt and base == (receipt.base_branch or default):
            content = _approved_file(root, receipt)
    if content is None:
        raise ConfigError("Cannot verify base settings.")
    rules = parse_settings(content).exclude or Exclusions()
    # remote_target deliberately leaves tracking refs alone. An older fetch
    # must not undo exclusions seen on a live read. Keep only their digest.
    folder = ("delivery", "base-exclusions")
    name = hashlib.sha256(base.encode()).hexdigest()
    digest = hashlib.sha256(rules.model_dump_json().encode()).digest()
    try:
        observed = safe_state.read_state_file_strict(common, folder, name, max_bytes=32)
    except safe_state.StateFileError as exc:
        if not isinstance(exc.__cause__, FileNotFoundError):
            raise
        observed = None
    if observed == digest or (observed is None and (offline or rules == Exclusions())):
        return rules
    if offline:
        raise ConfigError("The local base has different exclusions. Refresh origin.")
    if not safe_state.atomic_write_state_file(common, folder, name, digest):
        raise ConfigError("Cannot remember the current base exclusions.")
    return rules


def resolve_target(
    path: Path,
    *,
    explicit: str | None = None,
    plan_base: str | None = None,
    retire: bool = True,
) -> DeliveryTarget:
    """Choose a branch once, then read its rules. Never follow a second base preference.

    Published rules retire the approval of the initial setup. A look at a draft leaves it alone.
    """
    _, common = checkout_locations(path)
    root = primary_checkout(path)
    data = safe_state.read_state_file(common, _APPROVAL, _RECORD)
    receipt = _receipt(root, data)
    requested, reason = explicit, "--base"
    if requested is None:
        requested, reason = plan_base, "accepted plan"
    if requested is None:
        if receipt and _matching_file(root, receipt):
            requested = receipt.base_branch
        elif settings := committed_settings(root):
            requested = settings.project.base_branch
        elif receipt:
            # A changed draft cannot redirect us. Check the approved base itself.
            requested = receipt.base_branch
        elif data is not None:
            raise ConfigError(
                "The saved initial setup is unreadable or belongs to another origin. "
                "Confirm it with wade init or select a configured branch with --base."
            )
        reason = "project.base_branch"
    default, base, revision = remote_target(root, requested)
    # An override can inspect a different branch's committed rules, but cannot
    # borrow or retire the temporary approval for the original destination.
    if receipt and base != (receipt.base_branch or default):
        receipt = None
    content = project_file(root, revision)
    from_base = content is not None
    if from_base:
        if retire and receipt and not receipt.base_configured:
            retired = receipt.model_copy(update={"base_configured": True})
            _save_approval(common, retired.model_dump_json().encode(), previous=data)
    elif receipt:
        content = _approved_file(root, receipt)
    if content is None:
        raise ConfigError(
            f"No .wade.yml on origin/{base} and no matching setup approval. "
            "Confirm the intended branch with wade init in the primary checkout "
            "or publish the project settings to that branch."
        )
    try:
        config = user_defaults.resolve(parse_settings(content), user_defaults.read(root))
    except ConfigError as exc:
        source = f"origin/{base}" if from_base else "initial setup"
        raise ConfigError(f"Invalid settings on {source}. {exc}") from None
    return DeliveryTarget(
        base=base,
        default_branch=default,
        revision=revision,
        config=config,
        reason=reason if requested is not None else "repository default",
        source="base" if from_base else "init",
        config_digest=hashlib.sha256(content).hexdigest(),
    )
