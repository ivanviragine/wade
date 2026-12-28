"""The models and effort levels each AI tool offers. Every selector reads this one answer."""

from __future__ import annotations

import threading
import time
import warnings
from functools import lru_cache

from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID, EffortLevel

from wade.models.preferences import ToolChoices

# Recording warnings changes process-wide state, and the page server runs threads.
_WARNINGS = threading.Lock()
_READING = threading.Lock()  # Two pages share one answer, so neither keeps an emptier one.


def _takes(adapter: AbstractAITool, model: str | None, effort: EffortLevel) -> bool:
    """Whether a launch keeps this effort. Crossby warns when it swaps or drops one."""
    with _WARNINGS, warnings.catch_warnings(record=True) as adjusted:
        warnings.simplefilter("always")
        try:
            used = adapter.resolve_effort_model(model, effort)
        except ValueError:
            return False
    if adjusted:
        return False
    # A tool passes a flag, rewrites the model ID, or the ID already names the level.
    return bool(adapter.effort_args(effort)) or used != model or f"-{effort.value}" in (model or "")


@lru_cache(maxsize=2 * len(AIToolID))
def _registry(tool: AIToolID, minute: int) -> ToolChoices:
    # Some tools list their models live, and only once someone has signed in. Ask again each
    # minute. A tool that hangs can take five seconds, too long to repeat for every request.
    adapter = AbstractAITool.get(tool)
    caps = adapter.capabilities()
    efforts = tuple(caps.supported_efforts) if caps.supports_effort else ()

    def taken(model: str | None) -> tuple[EffortLevel, ...]:
        return tuple(effort for effort in efforts if _takes(adapter, model, effort))

    models = adapter.get_models() if caps.supports_model_flag else []
    return ToolChoices(
        installed=False,
        supports_model=caps.supports_model_flag,
        efforts=efforts,
        default_efforts=taken(None),
        models={model.id: taken(model.id) for model in models},
    )


def catalog() -> dict[AIToolID, ToolChoices]:
    installed = AbstractAITool.detect_installed()
    minute = int(time.monotonic() // 60)
    with _READING:
        return {
            tool: _registry(tool, minute).model_copy(update={"installed": tool in installed})
            for tool in AIToolID
        }


def interactive() -> list[AIToolID]:
    """Installed tools that can hold a conversation in this terminal."""
    found = []
    for tool in AbstractAITool.detect_installed():
        caps = AbstractAITool.get(tool).capabilities()
        if caps.supports_initial_message and caps.blocks_until_exit:
            found.append(tool)
    return found
