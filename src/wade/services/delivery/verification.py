"""Run the approved checks and inspect relevant changes to the checks themselves."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from wade.config.recipes import parse_settings
from wade.git import candidate, delivery_work, specialist_edits
from wade.git.delivery import committed_file
from wade.git.knowledge import publication_ref
from wade.models.run import CheckResult, Reply, Run
from wade.services import requirements
from wade.services.delivery import gates, records
from wade.services.delivery.records import DeliveryError
from wade.services.knowledge_reconcile import reconcile_knowledge
from wade.utils import process

_TOOL_FILES = {
    "pytest": ("pytest.ini", "conftest.py"),
    "ruff": (".ruff.toml", "ruff.toml"),
    "mypy": ("mypy.ini", ".mypy.ini"),
    "coverage": (".coveragerc",),
    "tox": ("tox.ini",),
    "pyright": ("pyrightconfig.json",),
}


def commands(run: Run) -> tuple[str, ...]:
    rules = (run.trusted or run.preview.target).config.checks
    return tuple(dict.fromkeys((*rules.code, *rules.docs)))


def _config(path: Path, rev: str) -> dict[str, Any]:
    source = committed_file(path, rev, "pyproject.toml") or b""
    return tomllib.loads(source.decode("utf-8"))


def _wrappers(script: str) -> set[str]:
    """Read simple executable and config positions, leaving check inputs editable."""
    configs = {"make": "Makefile", "just": "justfile", "pre-commit": ".pre-commit-config.yaml"}
    tokens = shlex.shlex(script.replace("\n", " ; "), posix=True, punctuation_chars=True)
    tokens.whitespace_split = True
    wrappers: set[str] = set()
    previous = ""
    for word in tokens:
        if word in configs:
            wrappers.add(configs[word])
        if word in {"&&", "||", "|", ";", "(", "&"}:
            previous = ""
            continue
        direct = not previous or previous in {"run", "exec", "bash", "sh", "source", "."}
        interpreter = re.fullmatch(r"python(?:\d+(?:\.\d+)?)?|node|tsx|bun", Path(previous).name)
        option, _, value = word.partition("=")
        if option in {"--config", "--config-file", "--rcfile", "-c"}:
            if not value:
                previous = "--config"
                continue
            path = value
        elif previous == "--config" or (
            (direct or interpreter)
            and ("/" in word or word.endswith((".py", ".sh", ".js", ".mjs", ".cjs", ".ts")))
        ):
            path = word
        else:
            if not word.startswith("-") and not (not previous and "=" in word):
                previous = word
            continue
        if not path.startswith(("/", "-")) and ".." not in path.split("/"):
            wrappers.add(path.removeprefix("./"))
        previous = word
    return wrappers


def _package(root: Path, revision: str, name: str) -> dict[str, Any]:
    source = committed_file(root, revision, name)
    value = json.loads(source) if source is not None else {}
    if not isinstance(value, dict):
        raise ValueError("Invalid package manifest")
    return value


def _node_checks(root: Path, base: str, head: str, names: tuple[str, ...]) -> set[str]:
    """A package script can delegate to other scripts, including pre/post hooks."""
    changed: set[str] = set()
    manifests = {"package.json", *(p for p in names if Path(p).name == "package.json")}
    ignored = {
        "name",
        "version",
        "description",
        "keywords",
        "author",
        "license",
        "repository",
        "homepage",
        "private",
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    }
    for file in manifests:
        try:
            old = _package(root, base, file)
            if file in names:
                new = _package(root, head, file)
                if any(old.get(k) != new.get(k) for k in (old.keys() | new.keys()) - ignored):
                    changed.add(file)
            scripts = old.get("scripts", {})
            if isinstance(scripts, dict):
                for command in scripts.values():
                    if isinstance(command, str):
                        for wrapper in _wrappers(command):
                            target = str(Path(file).parent / wrapper)
                            if target in names:
                                changed.add(target)
        except ValueError:
            changed.add(file)  # The effect of a malformed definition is unknown.
    for name in names:
        if re.fullmatch(
            r"\.(?:npmrc|yarnrc(?:\.yml)?|eslintrc(?:\..+)?)|tsconfig(?:\..+)?\.json"
            r"|(?:eslint|jest|vitest|playwright|vite)\.config\..+",
            Path(name).name,
        ):
            changed.add(name)
    return changed


def _tools(
    root: Path, base: str, head: str, names: tuple[str, ...], script: str
) -> tuple[str, ...]:
    wrappers = _wrappers(script)
    used = script
    for file in wrappers - {"pyproject.toml"}:
        source = committed_file(root, base, file)
        if source:
            used += "\n" + source.decode("utf-8", errors="replace")
    # A project often wraps its test, lint and type checks in a shared script.
    for nested in set(re.findall(r"\bscripts/[\w./-]+\.(?:sh|py)\b", used[len(script) :])):
        if nested not in wrappers and ".." not in nested.split("/"):
            wrappers.add(nested)
            source = committed_file(root, base, nested)
            if source:
                used += "\n" + source.decode("utf-8", errors="replace")
    tools = {tool for tool in (*_TOOL_FILES, "hatch") if re.search(rf"\b{tool}\b", used)}
    if "pytest" in tools and "--cov" in used:
        tools.add("coverage")
    if not tools or "tox" in tools:
        tools.update(_TOOL_FILES)
    changed = {
        name
        for name in names
        if name != "pyproject.toml"
        and (
            name in wrappers
            or name == "setup.cfg"
            or (name.startswith("scripts/") and Path(name).name in used[len(script) :])
            or any(Path(name).name in _TOOL_FILES.get(tool, ()) for tool in tools)
        )
    }
    if re.search(r"\b(?:npm|pnpm|yarn|bun|npx|node)\b", used):
        changed.update(_node_checks(root, base, head, names))
    if "pyproject.toml" in names:
        try:
            old, new = (_config(root, rev) for rev in (base, head))
            before, after = old.get("tool", {}), new.get("tool", {})
            for tool in sorted(tools):
                if before.get(tool) != after.get(tool):
                    keys = set()
                    a, b = before.get(tool, {}), after.get(tool, {})
                    if isinstance(a, dict) and isinstance(b, dict):
                        keys = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
                    for key in keys or {""}:
                        changed.add(f"pyproject.toml tool.{tool}.{key}".rstrip("."))
            if re.search(r"\b(build|hatch|install)\b", used):
                if old.get("build-system") != new.get("build-system"):
                    changed.add("pyproject.toml build-system")
                if before.get("hatch", {}).get("build") != after.get("hatch", {}).get("build"):
                    changed.add("pyproject.toml tool.hatch.build")
        except (ValueError, AttributeError):
            changed.add("pyproject.toml (unable to verify settings)")
    return tuple(sorted(changed))


def protect_checks(run: Run, base: str, tree: str, paths: tuple[str, ...]) -> None:
    """Specialists cannot edit the command they are supposed to make pass."""
    if _tools(run.checkout, base, tree, paths, "\n".join(commands(run))):
        raise DeliveryError("The specialist job would change the test setup. Check it separately.")


def rules_changed(run: Run, paths: tuple[str, ...]) -> Reply | None:
    target = run.trusted or run.preview.target
    if not run.head:
        raise DeliveryError("A commit is required for verification.")
    required = commands(run)
    changed = (
        _tools(run.checkout, target.revision, run.head, paths, "\n".join(required))
        if required
        else ()
    )
    difference = ""
    if required and ".wade.yml" in paths:
        before, after = (
            committed_file(run.checkout, rev, ".wade.yml") for rev in (target.revision, run.head)
        )
        old = parse_settings(before).checks if before else None
        new = parse_settings(after).checks if after else None
        if old != new:
            changed = (".wade.yml", *changed)
            difference = f" Proposed check commands: {old} → {new}."
    if not changed:
        return None
    inputs = tuple(
        sorted(
            {
                item.partition(" ")[0] if item.startswith("pyproject.toml ") else item
                for item in changed
            }
            | {
                "pyproject.toml",
                "uv.lock",
                "poetry.lock",
                "requirements.txt",
                "package.json",
                "package-lock.json",
                "pnpm-lock.yaml",
                "yarn.lock",
                "bun.lock",
            }
        )
    )
    evidence = gates.digest(
        target.config_digest,
        required,
        changed,
        delivery_work.blobs(run.checkout, target.revision, inputs),
        delivery_work.blobs(run.checkout, run.head, inputs),
    )
    return gates.decide(
        run,
        "verifier",
        evidence,
        f"The settings or scripts for {', '.join(required)} changed in {', '.join(changed)}. "
        f"Inspect {run.head[:10]} in {run.checkout}.{difference} "
        f"Run the selected checks ({', '.join(required) or 'none'}) on this change?",
    )


def clean_fingerprint(run: Run) -> str:
    """Bind the fingerprint to the same clean checkout and expected commit."""
    state = candidate.inspect(run)
    if delivery_work.clean_head(state) != run.head:
        raise DeliveryError(
            "The checkout changed during verification. Inspect the changes before resuming."
        )
    return candidate.snapshot_fingerprint(state)


def ensure_current(run: Run) -> None:
    if clean_fingerprint(run) != run.fingerprint:
        raise DeliveryError(
            "The checkout changed during verification. Inspect the changes before resuming."
        )


def diagnostics(stdout: str | bytes | None, stderr: str | bytes | None) -> str:
    # Python can return partial bytes on timeout even for text commands.
    def last(stream: str | bytes | None, size: int) -> str:
        if not stream:
            return ""
        text = stream.decode(errors="replace") if isinstance(stream, bytes) else stream
        return text.strip()[-size:]

    return (last(stdout, 1700) + "\n" + last(stderr, 700)).strip()


def execute(run: Run, command: str, *, baseline: bool = False) -> CheckResult:
    target = run.trusted or run.preview.target
    # Keep just the digest. Environment values can contain credentials.
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"_", "SHLVL", "PWD", "OLDPWD", "TERM_SESSION_ID", "SSH_TTY"}
    }
    key = gates.digest(
        target.revision,
        run.head,
        target.config_digest,
        command,
        requirements.agreement(run.preview),
        environment,
    )
    last = next((item for item in reversed(run.checks) if item.inputs == key), None)
    if not baseline and last and last.passed:
        return last
    ensure_current(run)
    timeout = target.config.checks.timeout_seconds
    try:
        result = process.run_project_command(command, cwd=run.checkout, timeout=timeout)
        passed = result.returncode == 0
        detail = (
            "passed"
            if passed
            else diagnostics(result.stdout, result.stderr) or f"exit {result.returncode}"
        )
    except subprocess.TimeoutExpired as exc:
        unit = "second" if timeout == 1 else "seconds"
        passed, detail = False, f"Check timed out after {timeout} {unit}."
        if output := diagnostics(exc.stdout, exc.stderr):
            detail += "\n" + output
    except process.CommandError:
        passed, detail = False, "Check could not start. Check its environment."
    ensure_current(run)
    receipt = CheckResult(
        command=command,
        inputs=key,
        passed=passed,
        detail=detail,
        head=run.head,
        base=target.revision,
    )
    if not baseline:
        run.checks.append(receipt)
        records.save(run)
    return receipt


def verify(run: Run, paths: tuple[str, ...]) -> Reply | None:
    target = run.trusted or run.preview.target
    test = run.test_first
    if run.preview.recipe.test_writer:
        if not test or not test.observed or not target.config.checks.code:
            raise DeliveryError(
                "Missing original failing test or approved command. Inspect the test setup."
            )
        if not specialist_edits.includes_test(run, test):
            return gates.repair(
                run, ["Restore the original regression test. " + ", ".join(test.paths)]
            )
    if pending := rules_changed(run, paths):
        return pending
    problems = []
    for command in commands(run):
        check = execute(run, command)
        if not check.passed:
            problems.append(f"{command} failed. {check.detail}")
    if target.config.knowledge.enabled:
        report = reconcile_knowledge(
            run.checkout,
            target.config.knowledge,
            main_ref=publication_ref(run.checkout, target.default_branch),
            effective_base=target.revision,
        )
        if not report.valid or report.local_dirty_paths or report.checked_commit != run.head:
            detail = " / ".join((*report.problems, *report.local_dirty_paths))[:1200]
            problems.append("Check knowledge history. " + (detail or "The commit changed."))
    if problems:
        return gates.repair(run, problems)
    ensure_current(run)
    return None
