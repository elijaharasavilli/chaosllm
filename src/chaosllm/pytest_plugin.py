"""pytest plugin (auto-loaded after `pip install chaosllm`).

def test_my_agent_survives_rate_limits(chaosllm):
    with chaosllm("rate_limit_burst") as proxy:
        answer = my_agent.ask("hi", base_url=proxy.url)
    assert answer
    assert proxy.stats().retry_after_respected == proxy.stats().retry_after_given
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

from . import proxy as _proxy
from .proxy import ChaosProxy


@pytest.fixture
def chaosllm() -> Iterator[Callable[..., ChaosProxy]]:
    started: list[ChaosProxy] = []

    def factory(scenario: str | list[str] | None = None, **kwargs) -> ChaosProxy:
        p = _proxy(scenario, **kwargs)
        started.append(p)
        return p

    yield factory
    for p in started:
        p.stop()
