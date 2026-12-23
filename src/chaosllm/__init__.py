"""ChaosLLM: chaos testing for LLM apps and AI agents."""

from ._version import __version__
from .faults import (  # noqa: E402
    Always,
    Calls,
    Delay,
    Drop,
    ErrorReply,
    EveryOther,
    Fault,
    FirstN,
    Hang,
    Mutate,
    OnFirstModel,
    Probability,
    TruncateStream,
    WithTools,
)
from .proxy import ChaosProxy  # noqa: E402
from .recording import Player, Recording  # noqa: E402
from .runner import GracefulFailure, Report, run_command, run_function  # noqa: E402
from .scenarios import SCENARIOS, Options, Scenario, resolve  # noqa: E402
from .tool_proxy import Tool, ToolChaos  # noqa: E402


def proxy(scenario: str | list[str] | None = None, **kwargs) -> ChaosProxy:
    """ChaosProxy for one or more built-in scenarios (None = no faults).

    with chaosllm.proxy("rate_limit_burst") as p:
        client = OpenAI(base_url=p.url, api_key="x")
    """
    options = kwargs.pop("options", None)
    faults = []
    if scenario:
        for s in resolve(scenario):
            faults += s.faults(options)
    return ChaosProxy(faults, **kwargs)


__all__ = [
    "Always", "Calls", "ChaosProxy", "Delay", "Drop", "ErrorReply", "EveryOther", "Fault", "FirstN",
    "GracefulFailure", "Hang", "Mutate", "OnFirstModel", "Options", "Player", "Probability", "Recording", "Report", "SCENARIOS",
    "Scenario", "Tool", "ToolChaos", "TruncateStream", "WithTools", "proxy", "resolve", "run_command", "run_function", "__version__",
]
