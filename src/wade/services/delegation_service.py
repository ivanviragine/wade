"""Generic AI delegation service — delegate and wait.

Three modes share the same caller contract (call → block → get feedback):

- **prompt**      — returns the prompt text as feedback; caller self-reviews
- **headless**    — runs AI non-interactively; captures stdout
- **interactive** — launches AI in a new terminal; blocks until done; reads output file
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import structlog
from crossby import api
from crossby.ai_tools import AbstractAITool, HeadlessPreflightError, HeadlessTransportError
from crossby.models.ai import (
    AIToolID,
    EffortLevel,
    HeadlessEvent,
    HeadlessEventKind,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    PlanCommandPolicy,
    PlanRequestBehavior,
)

from wade.models.config import WADE_BASE_ALLOWLIST_PATTERN, AICommandConfig
from wade.models.delegation import (
    DelegationMode,
    DelegationRequest,
    DelegationResult,
    DelegationUsageAttempt,
)
from wade.models.permission import permission_mode_launch_kwargs
from wade.services.ai_resolution import LAUNCH_NETWORK_ACCESS, announce_inherited_sandbox
from wade.services.delegation_usage import combine_attempt_usage, save_usage_receipt, usage_summary
from wade.services.prompt_delivery import deliver_prompt_if_needed
from wade.services.review_capacity import eligible
from wade.services.shared_usage import record_provider_usage
from wade.ui import prompts
from wade.ui.console import console
from wade.utils.runtime_env import detect_parent_runtime, requires_unsandboxed_relaunch

logger = structlog.get_logger()

# ---------------------------------------------------------------------------
# Headless timeout scaling + budget-aware retry
# ---------------------------------------------------------------------------
#
# A headless review/deps subprocess embeds the whole payload (diff or issue
# context) in its prompt, so cost is ~proportional to prompt size *and* reasoning
# effort. A flat budget over-serves a tiny diff and starves a big one (the #363
# repro timed out twice at 300s / effort:high, then finished in one run at 900s).
# Scale the first-attempt budget from both signals, bounded floor..ceiling, and
# retry once at a longer budget on timeout — bounding the *sum* of both attempts
# so the worst case is predictable. These constants are tuned against the #363
# repro; treat them as a starting point to measure, not as sacred.
TIMEOUT_FLOOR = 600  # landed default (#385): CLI cold-start + a small high-effort run
TIMEOUT_CEILING = 1500  # single-attempt upper bound
# ~0.0075 s/byte: an ~800-line (~40 KB) prompt adds ~300s over the floor.
_TIMEOUT_SECONDS_PER_BYTE = 0.0075
_EFFORT_MULTIPLIER = {"high": 1.5, "xhigh": 1.75, "max": 1.75}  # else 1.0

TIMEOUT_RETRY_MULTIPLIER = 1.5
# Sized so a ceiling-length first attempt still gets the *full* multiplier on
# retry: TIMEOUT_CEILING + TIMEOUT_CEILING * TIMEOUT_RETRY_MULTIPLIER. A flat
# cap here (e.g. 2400) would clip the retry below the first attempt for large
# first-attempt budgets (#366 review) — exactly the big-prompt case a retry
# needs to help most. ~3750s (62.5 min) at current constants.
TOTAL_TIMEOUT_CAP = TIMEOUT_CEILING + round(TIMEOUT_CEILING * TIMEOUT_RETRY_MULTIPLIER)

MAX_HEADLESS_STDERR_LINES = 20
MAX_HEADLESS_STDERR_CHARS = 4_000
_NO_TIMEOUT_OUTPUT = "<no output before the budget elapsed>"


def scaled_timeout(payload_bytes: int, effort: str | None = None) -> int:
    """Scale a headless budget from payload size and effort, bounded floor..ceiling."""
    base = TIMEOUT_FLOOR + round(_TIMEOUT_SECONDS_PER_BYTE * payload_bytes)
    base = round(base * _EFFORT_MULTIPLIER.get(effort or "", 1.0))
    return max(TIMEOUT_FLOOR, min(TIMEOUT_CEILING, base))


def effective_timeout(prompt: str, configured: int | None, effort: str | None = None) -> int:
    """Resolve the first-attempt headless budget for ``prompt``.

    An explicit ``ai.<cmd>.timeout`` is a deliberate override: honor it verbatim
    and bypass scaling. This preserves the per-project ``.wade.yml`` workaround
    semantics and is the escape hatch for orchestrators with a hard tool-timeout
    (set it below the harness limit). Otherwise scale from payload bytes + effort.
    """
    if configured is not None:
        return configured
    return scaled_timeout(len(prompt.encode("utf-8")), effort)


def extended_timeout(t: int) -> int:
    """Retry budget for a timed-out first attempt of length ``t`` seconds.

    A meaningful extension (``t * TIMEOUT_RETRY_MULTIPLIER``) that never lets the
    sum ``t + extended_timeout(t)`` exceed ``TOTAL_TIMEOUT_CAP``. ``TOTAL_TIMEOUT_CAP``
    is sized so the full multiplier always applies for ``t`` up to
    ``TIMEOUT_CEILING`` — the retry is always strictly longer than the attempt
    that just timed out, never clipped to it (#366 review). Returns 0 (no
    retry) when ``t`` is already at/over the cap.
    """
    return max(0, min(round(t * TIMEOUT_RETRY_MULTIPLIER), TOTAL_TIMEOUT_CAP - t))


def resolve_mode(
    cmd_config: AICommandConfig,
    default: DelegationMode = DelegationMode.PROMPT,
) -> DelegationMode:
    """Resolve the delegation mode from config, falling back to ``default``."""
    if cmd_config.mode:
        try:
            return DelegationMode(cmd_config.mode)
        except ValueError:
            logger.warning("delegation.invalid_mode", mode=cmd_config.mode, fallback=default.value)
    return default


def _parse_effort(raw: str | None) -> EffortLevel | None:
    """Convert a raw effort string to EffortLevel, or None."""
    if not raw:
        return None
    try:
        return EffortLevel(raw)
    except ValueError:
        return None


def _warn_on_inherited_sandbox(request: DelegationRequest) -> bool:
    """Warn immediately before a validated delegated runtime launches.

    Deps, standalone plan/code review and batch review all funnel through
    ``delegate()``, so this cross-cutting launch concern belongs here **once**
    rather than in each service — three copies would drift. Batch implementation
    is separate: it diagnoses once in ``batch.py`` before terminal brokers can
    drop the enclosing process's runtime markers.

    Warns and proceeds rather than blocking. wade cannot prove the delegated tool
    will fail — a runtime with credentials reachable from inside the sandbox may
    well succeed — so refusing to try would break sessions that work today. If it
    does fail, ``never_launched`` carries the classification onward.
    """
    return announce_inherited_sandbox(
        detect_parent_runtime(),
        resolved_sandbox=request.sandbox,
        operation=request.operation or "this delegated run",
        relaunch_command=request.relaunch_command,
    )


def _has_inherited_sandbox_profile_mismatch(request: DelegationRequest) -> bool:
    """Assess the requested profile without emitting remediation prematurely."""
    return requires_unsandboxed_relaunch(
        resolved_sandbox=request.sandbox,
        parent=detect_parent_runtime(),
    )


def delegate(request: DelegationRequest) -> DelegationResult:
    """Bounded workers observe knowledge; never inherit an author's authority."""
    operation_id = request.invocation_id or uuid.uuid4().hex
    request = request.model_copy(update={"invocation_id": operation_id})
    if request.cwd is not None and request.mode is not DelegationMode.PROMPT:
        from wade.services.knowledge_proposals import register_observer_operation

        try:
            register_observer_operation(
                request.cwd,
                operation_id,
                plan_filename=request.knowledge_plan_filename,
                task_ids=request.knowledge_task_ids,
                delegation_digest=request.knowledge_delegation_digest,
            )
        except (ValueError, OSError) as exc:
            return DelegationResult(
                success=False,
                feedback=f"Knowledge observer ownership failed before launch: {exc}",
                mode=request.mode,
                exit_code=1,
                never_launched=True,
            )
    keys = ("WADE_KNOWLEDGE_OBSERVER", "WADE_KNOWLEDGE_OPERATION_ID")
    saved = {key: os.environ.get(key) for key in keys}
    os.environ[keys[0]] = "1"
    os.environ[keys[1]] = operation_id
    try:
        result = _dispatch(request)
        if request.mode is DelegationMode.HEADLESS:
            summary = usage_summary(result)
            if summary:
                console.detail(summary)
            if result.usage_receipt_path:
                console.detail(f"Usage receipt: {result.usage_receipt_path}", markup=False)
        return result
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _dispatch(request: DelegationRequest) -> DelegationResult:
    """Dispatch a delegation request to the appropriate mode runner."""
    if request.mode == DelegationMode.PROMPT:
        return _delegate_prompt(request)

    # Preserve the resolved mismatch for the post-launch diagnostic, but do not
    # announce it until the mode/tool capability guards prove a runtime can
    # actually launch. A missing tool or headless-capability refusal cannot be
    # repaired by relaunching the enclosing session.
    profile_mismatch = _has_inherited_sandbox_profile_mismatch(request)

    # ``never_launched`` includes preflight refusals such as an unknown tool.
    # Record the narrower spawn boundary separately, so a user-controlled error
    # mentioning ``seatbelt`` cannot turn that configuration error into a false
    # inherited-sandbox diagnosis downstream.
    launch_attempted = False

    def before_launch() -> bool:
        nonlocal launch_attempted
        if launch_attempted:
            return False
        launch_attempted = True
        return _warn_on_inherited_sandbox(request)

    if request.mode == DelegationMode.HEADLESS:
        result = _delegate_headless(request, before_launch=before_launch)
    elif request.mode == DelegationMode.INTERACTIVE:
        result = _delegate_interactive(request, before_launch=before_launch)
    else:
        result = DelegationResult(
            success=False,
            feedback=f"Unknown delegation mode: {request.mode}",
            mode=request.mode,
            exit_code=1,
            never_launched=True,
        )
    result.launch_attempted = launch_attempted
    result.inherited_sandbox_profile_mismatch = profile_mismatch and launch_attempted
    result.relaunch_command = request.relaunch_command
    return result


def _delegate_prompt(request: DelegationRequest) -> DelegationResult:
    """Return the raw prompt text directly — no user-facing wrapper."""
    return DelegationResult(
        success=True,
        feedback=request.prompt,
        mode=DelegationMode.PROMPT,
    )


def _run_headless_once(
    adapter: AbstractAITool,
    request: HeadlessSessionRequest,
    before_launch: Callable[[], bool] | None = None,
) -> DelegationResult:
    """Use the public runtime; only a validated native start consumes a launch."""
    started = False

    def on_event(event: HeadlessEvent) -> None:
        nonlocal started
        if event.kind is HeadlessEventKind.STARTED and not started:
            started = True
            if before_launch:
                before_launch()

    try:
        native = adapter.run_headless_session(request, event_handler=on_event)
    except HeadlessPreflightError as exc:
        return DelegationResult(
            success=False,
            feedback=str(exc),
            mode=DelegationMode.HEADLESS,
            exit_code=1,
            never_launched=True,
        )
    except HeadlessTransportError as exc:
        native = exc.partial_result
        # Crossby's typed transport error includes a failed Popen after
        # preflight. A spawn was attempted even if no child/STARTED exists.
        # Keep that distinct from both preflight refusal and actual launch:
        # the old subprocess path also marked this attempt before Popen.
        if before_launch and not started:
            before_launch()
        return _headless_result(native, started=started, error=str(exc))
    return _headless_result(native, started=started)


def _headless_result(
    native: HeadlessSessionResult,
    *,
    started: bool,
    error: str | None = None,
) -> DelegationResult:
    diagnostics = "\n".join((*native.warnings, *native.denials))
    original_diagnostics = diagnostics
    diagnostics = "\n".join(diagnostics.splitlines()[-MAX_HEADLESS_STDERR_LINES:])
    diagnostics = diagnostics[-MAX_HEADLESS_STDERR_CHARS:]
    if diagnostics != original_diagnostics:
        diagnostics = "Native diagnostics (truncated):\n" + diagnostics
    succeeded = native.status is HeadlessTerminalStatus.SUCCEEDED and error is None
    text = native.final_text or ""
    return DelegationResult(
        success=succeeded,
        feedback=text
        if succeeded
        else (
            "\n\n".join(part for part in (text, error, diagnostics) if part)
            or (
                _NO_TIMEOUT_OUTPUT
                if native.status is HeadlessTerminalStatus.TIMED_OUT
                else "Headless session failed with no output"
            )
        ),
        mode=DelegationMode.HEADLESS,
        exit_code=native.exit_code if native.exit_code is not None else (0 if succeeded else 1),
        timed_out=native.status is HeadlessTerminalStatus.TIMED_OUT,
        cancelled=native.status is HeadlessTerminalStatus.CANCELLED,
        never_launched=not started,
        diagnostics=diagnostics if not text else "",
        usage=native.usage,
        usage_attempts=(
            DelegationUsageAttempt(
                attempt=1,
                status=native.status.value,
                session_id=native.session_id,
                usage=native.usage,
            ),
        )
        if started
        else (),
    )


def build_headless_request(
    request: DelegationRequest, adapter: AbstractAITool
) -> HeadlessSessionRequest:
    """Translate WADE's bounded execution policy into the native request."""
    session_cwd = request.cwd or Path.cwd()
    caps = adapter.capabilities()
    # Headless commands (deps, review_*) are read/analytical and never need an
    # autonomy grant, so the headless path always runs at ``default`` — any
    # configured permission mode is intentionally ignored here (see
    # KNOWLEDGE.md: headless-vs-autonomy). Forcing the DEFAULT tier keeps
    # yolo/auto/accept_edits all off, symmetric with the interactive path.
    # The built-in WADE rule is an interactive lifecycle convenience, not a
    # requirement that a read/analysis worker invoke WADE's closing commands.
    allowed_commands = tuple(
        pattern for pattern in request.allowed_commands if pattern != WADE_BASE_ALLOWLIST_PATTERN
    )
    trusted = [
        Path(path) for path in request.trusted_dirs if Path(path).resolve() != session_cwd.resolve()
    ]
    if caps.supports_trusted_dirs:
        trusted = list(dict.fromkeys([session_cwd, Path(tempfile.gettempdir()), *trusted]))
    # WADE's unrestricted default already means the native permission posture
    # for a tool with no OS sandbox. Crossby's True accepts TOOL_MANAGED there;
    # False instead requires an actual native sandbox-disable control. Translate
    # only this equivalent case, never a tool that confines writes or has a toggle.
    native_sandbox = request.sandbox or (
        caps.headless.sandbox_behavior is PlanRequestBehavior.TOOL_MANAGED
        and not caps.sandboxes_writes
        and not caps.supports_sandbox_toggle
    )
    return HeadlessSessionRequest(
        prompt=request.prompt,
        working_dir=session_cwd,
        model=request.model,
        effort=_parse_effort(request.effort),
        sandbox=native_sandbox,
        network_access=LAUNCH_NETWORK_ACCESS and caps.supports_network_access,
        trusted_dirs=tuple(trusted),
        command_policy=PlanCommandPolicy(allowed_commands=allowed_commands)
        if allowed_commands
        else None,
        timeout_seconds=request.timeout,
    )


def _delegate_headless(
    request: DelegationRequest,
    *,
    before_launch: Callable[[], bool] | None = None,
) -> DelegationResult:
    """Run AI non-interactively and capture stdout."""
    # The three guards below all return *before* a process exists, so each is
    # unambiguously "never launched" — no interpretation required.
    if not request.ai_tool:
        return DelegationResult(
            success=False,
            feedback="No AI tool specified for headless mode",
            mode=DelegationMode.HEADLESS,
            exit_code=1,
            never_launched=True,
        )

    try:
        tool = AIToolID(request.ai_tool)
        adapter = AbstractAITool.get(tool)
    except (ValueError, KeyError):
        return DelegationResult(
            success=False,
            feedback=f"Unknown AI tool: {request.ai_tool}",
            mode=DelegationMode.HEADLESS,
            exit_code=1,
            never_launched=True,
        )

    caps = adapter.capabilities()
    if not caps.supports_headless or not caps.headless_flag:
        return DelegationResult(
            success=False,
            feedback=f"AI tool {request.ai_tool} does not support headless mode",
            mode=DelegationMode.HEADLESS,
            exit_code=1,
            never_launched=True,
        )

    native_request = build_headless_request(request, adapter)
    target = request.capacity_target
    if target is not None and (
        tool != target.tool
        or native_request.model != target.model
        or native_request.effort != target.effort
        or native_request.working_dir.resolve() != target.working_dir
    ):
        return DelegationResult(
            success=False,
            feedback="The review launch does not match the approved capacity binding.",
            mode=DelegationMode.HEADLESS,
            exit_code=1,
            never_launched=True,
        )

    # First attempt at request.timeout; on timeout (never on a crash) retry once
    # at a longer budget. extended_timeout bounds the *sum* of both legs, so the
    # worst case is predictable (<= TOTAL_TIMEOUT_CAP) and matches the pre-run
    # advisory. A crash or non-zero exit returns immediately — no retry. An
    # explicit ai.<cmd>.timeout is honored verbatim with NO retry: it is the
    # escape hatch for a hard tool-timeout, so a retry that overshoots it would
    # defeat the purpose (and get killed by the harness anyway).
    attempts = [request.timeout]
    if not request.explicit_timeout:
        retry_timeout = extended_timeout(request.timeout)
        if retry_timeout > 0:
            attempts.append(retry_timeout)

    usage_attempts: list[DelegationUsageAttempt] = []
    partial = ""

    def accounted(result: DelegationResult, index: int) -> DelegationResult:
        usage_attempts.extend(
            item.model_copy(update={"attempt": index + 1}) for item in result.usage_attempts
        )
        result = result.model_copy(
            update={
                "usage_attempts": tuple(usage_attempts),
                "usage": combine_attempt_usage(tuple(usage_attempts)),
            }
        )
        path = save_usage_receipt(request, result)
        return result.model_copy(update={"usage_receipt_path": path})

    # A retry is only eligible after a real child timed out.  Keep that fact
    # through a later spawn/non-zero failure: the final failure is not an
    # unattempted delegation, and review receipts must continue to account for
    # the earlier timed-out pass.
    timed_out_before_final_attempt = False
    for index, budget in enumerate(attempts):
        is_last = index == len(attempts) - 1
        if index > 0:
            # Announce the retry so the orchestrator driving wade does not kill it
            # early — the pre-launch advisory already reserved this headroom.
            logger.warning(
                "delegation.headless_timeout_retry",
                tool=request.ai_tool,
                first_timeout=request.timeout,
                retry_timeout=budget,
            )
            console.warn(
                f"Headless session timed out after {request.timeout}s — retrying "
                f"once with a longer budget ({budget}s; worst-case total "
                f"{request.timeout + budget}s). Keep it in the foreground."
            )
        before = None
        if target is not None:
            try:
                (before,) = api.preview_capacity((target,))
            except (api.UsageHistoryError, OSError, ValueError) as exc:
                logger.warning("review.capacity_unavailable", reason=type(exc).__name__)
            if before is None or not eligible(before):
                result = DelegationResult(
                    success=False,
                    mode=DelegationMode.HEADLESS,
                    exit_code=1,
                    never_launched=not usage_attempts,
                    timed_out=timed_out_before_final_attempt,
                    feedback=(
                        "The approved review binding no longer has verified headroom. "
                        "Run a new capacity preview before approving a different binding."
                    ),
                )
                return accounted(result, index)
        attempt_id = uuid.uuid4().hex
        started_at = datetime.now(UTC)
        result = _run_headless_once(
            adapter,
            native_request.model_copy(update={"timeout_seconds": budget}),
            before_launch,
        )
        if result.usage_attempts:
            (native_attempt,) = result.usage_attempts
            record_provider_usage(
                attempt_id=attempt_id,
                workflow=request.usage_workflow,
                project=native_request.working_dir,
                working_dir=native_request.working_dir,
                tool=tool,
                model=native_request.model,
                effort=native_request.effort,
                started_at=started_at,
                outcome=native_attempt.status,
                usage=native_attempt.usage,
                source="crossby.headless_session",
                diff_lines=target.diff_lines if target else None,
                before=before,
            )
            result.usage_attempts = (
                native_attempt.model_copy(update={"provider_attempt_id": f"wade:{attempt_id}"}),
            )
        if result.timed_out:
            timed_out_before_final_attempt = True
            if result.feedback != _NO_TIMEOUT_OUTPUT and not result.diagnostics:
                partial = result.feedback
            elif partial:
                result = result.model_copy(
                    update={
                        "feedback": "\n\n".join(
                            part for part in (partial, result.diagnostics) if part
                        )
                    }
                )
            if not is_last:
                accounted(result, index)
                continue
            logger.warning(
                "delegation.headless_timeout",
                tool=request.ai_tool,
                timeout=budget,
                retried=index > 0,
            )
        if timed_out_before_final_attempt and not result.success:
            result = result.model_copy(update={"timed_out": True, "never_launched": False})
        return accounted(result, index)

    raise AssertionError("a headless delegation always has at least one attempt")


def _interactive_failure(exc: Exception, *, launched: bool) -> DelegationResult:
    """A failed interactive delegation, classified by whether a child ever existed.

    ``launched`` is the caller's judgement about the *launch boundary*, not about
    whether the AI session succeeded: a session that started and then failed is
    still an attempted one, and must never be reported as never-launched (that
    would record an ``UNATTEMPTED`` review outcome and offer sandbox-relaunch
    advice for a reviewer that actually ran).
    """
    return DelegationResult(
        success=False,
        feedback=(
            f"Interactive session failed after launch: {exc}"
            if launched
            else f"AI tool launch failed: {exc}"
        ),
        mode=DelegationMode.INTERACTIVE,
        exit_code=1,
        never_launched=not launched,
    )


def _delegate_interactive(
    request: DelegationRequest,
    *,
    before_launch: Callable[[], bool] | None = None,
) -> DelegationResult:
    """Launch AI interactively; block until done; read output from file."""
    session_cwd = request.cwd or Path.cwd()

    if not request.ai_tool:
        return DelegationResult(
            success=False,
            feedback="No AI tool specified for interactive mode",
            mode=DelegationMode.INTERACTIVE,
            exit_code=1,
            never_launched=True,
        )

    try:
        adapter = AbstractAITool.get(AIToolID(request.ai_tool))
    except (ValueError, KeyError):
        return DelegationResult(
            success=False,
            feedback=f"Unknown AI tool: {request.ai_tool}",
            mode=DelegationMode.INTERACTIVE,
            exit_code=1,
            never_launched=True,
        )

    # Set up output file for the AI to write results to. These are pre-launch
    # filesystem operations too: a read-only temp directory must not escape as a
    # traceback or be mistaken for an error from a child that never existed.
    output_file = request.output_file
    created_tmp = output_file is None
    tmp_dir: str | None = None
    try:
        if output_file is None:
            tmp_dir = tempfile.mkdtemp(prefix="wade-delegation-")
            output_file = Path(tmp_dir) / "delegation-output.txt"
        else:
            if not output_file.is_absolute():
                output_file = session_cwd / output_file
            output_file.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _interactive_failure(exc, launched=False)
    assert output_file is not None

    # Append output instruction to prompt
    output_instruction = (
        f"\n\n---\nWrite your output to: {output_file}\nWhen done, exit the session."
    )
    interactive_prompt = request.prompt + output_instruction

    defaults = [str(session_cwd), tempfile.gettempdir()]
    trusted = defaults + [d for d in request.trusted_dirs if d not in defaults]
    if tmp_dir:
        trusted.append(tmp_dir)
    elif str(output_file.parent) not in trusted:
        trusted.append(str(output_file.parent))

    # Only a failure *before the child process exists* is a launch failure, and
    # the distinction decides the remediation: a reviewer that never started
    # earns "restore the runtime", one that ran and then failed must not. Two
    # things separate them here — where the failing call sits, and the shape of
    # the exception:
    #
    # - Anything up to and including the spawn that raises ``OSError`` (missing
    #   binary, denied exec, unwritable artefact) started nothing.
    # - ``adapter.launch`` *blocks until the child exits* for most runtimes, so
    #   an adapter that checks the exit status raises ``CalledProcessError`` —
    #   and a bounded one ``TimeoutExpired`` — from a session that very much ran.
    #   Every ``subprocess.SubprocessError`` variant carries a child that was
    #   created, so it is classified as launched even though the call never
    #   returned (#481 review).
    # - Everything after the adapter returns (the confirm prompt, reading the
    #   output file) is post-launch by position, whatever it raises.
    try:
        try:
            deliver_prompt_if_needed(adapter, interactive_prompt)
        except (OSError, subprocess.SubprocessError) as e:
            # Clipboard fallback for tools without initial-message support; it
            # runs entirely before the spawn, so nothing has started yet.
            return _interactive_failure(e, launched=False)

        try:
            if before_launch is not None:
                before_launch()
            adapter.launch(
                working_dir=session_cwd,
                model=request.model,
                prompt=interactive_prompt,
                trusted_dirs=trusted,
                allowed_commands=request.allowed_commands or None,
                effort=_parse_effort(request.effort),
                # Same as the headless path: grant a linked worktree's git metadata
                # for sandboxed git writes, and inherit the caller's profile.
                network_access=LAUNCH_NETWORK_ACCESS,
                sandbox=request.sandbox,
                **permission_mode_launch_kwargs(request.permission_mode),
            )
        except OSError as e:
            return _interactive_failure(e, launched=False)
        except subprocess.SubprocessError as e:
            return _interactive_failure(e, launched=True)

        # Non-blocking tools return immediately — wait for user
        if not adapter.capabilities().blocks_until_exit:
            console.empty()
            if not prompts.confirm("Have you finished the session?", default=True):
                return DelegationResult(
                    success=False,
                    feedback="Interactive session cancelled by user",
                    mode=DelegationMode.INTERACTIVE,
                    exit_code=1,
                    cancelled=True,
                )

        # Read output file after AI exits (must happen before temp dir cleanup)
        if output_file.is_file():
            text = output_file.read_text(encoding="utf-8").strip()
            if text:
                return DelegationResult(
                    success=True,
                    feedback=text,
                    mode=DelegationMode.INTERACTIVE,
                    exit_code=0,
                )

        return DelegationResult(
            success=False,
            feedback="No output file found after interactive session",
            mode=DelegationMode.INTERACTIVE,
            exit_code=1,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return _interactive_failure(e, launched=True)
    finally:
        if created_tmp and tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
