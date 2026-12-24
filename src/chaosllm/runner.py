"""Run an app under each chaos scenario and grade how it behaves."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .mcp_proxy import clear_session, write_session
from .mcp_proxy import read_log as read_mcp_log
from .process import (  # noqa: F401 - part of this module's API
    Outcome,
    looks_crashed,
    run_process,
    split_command,
)
from .proxy import ChaosProxy, Stats
from .recording import Recording
from .scenarios import GRACEFUL, RECOVER, Options, Scenario, extras, resolve
from .wiring import Wiring, wait_until_quiet

# Verdicts, best to worst
RECOVERED = "RECOVERED"  # finished the task despite the fault
GRACEFUL_FAIL = "FAILED_GRACEFULLY"  # stopped with a clear error, no crash
WRONG_OUTPUT = "WRONG_OUTPUT"  # exit 0 but the expected output was missing
CRASHED = "CRASHED"  # unhandled exception / traceback
HUNG = "HUNG"  # had to be killed by ChaosLLM's timeout
NOT_TRIGGERED = "NOT_TRIGGERED"  # the fault never fired (e.g. stream fault but app doesn't stream)

@dataclass
class Check:
    name: str
    ok: bool
    detail: str


@dataclass
class ScenarioResult:
    name: str
    title: str
    expect: str
    verdict: str
    passed: bool
    points: float  # 0, 0.5 or 1 (ignored when NOT_TRIGGERED)
    seconds: float
    exit_code: int | None
    stats: dict[str, Any]
    checks: list[Check]
    fix: str
    what: str
    stdout_tail: str = ""
    stderr_tail: str = ""
    error: str = ""

    @property
    def counted(self) -> bool:
        return self.verdict != NOT_TRIGGERED


@dataclass
class Report:
    target: str
    mode: str
    started_at: str
    results: list[ScenarioResult] = field(default_factory=list)
    baseline: ScenarioResult | None = None
    aborted: str = ""
    notes: list[str] = field(default_factory=list)  # things to know about this run, e.g. a tool never called
    setup: dict[str, Any] = field(default_factory=dict)  # tools, search and replay, for `chaosllm verify`
    rules: dict[str, Any] | None = None  # the verdict on chaosllm.yaml, when `chaosllm check` ran it

    @property
    def apis(self) -> list[str]:
        """Labels of the API formats the app used, e.g. ["Claude (Anthropic Messages)"]."""
        from .formats import BY_NAME
        seen: dict[str, None] = {}
        for r in ([self.baseline] if self.baseline else []) + self.results:
            for name in (r.stats.get("apis") or {}):
                seen[name] = None
        return [BY_NAME[n].label if n in BY_NAME else n for n in seen]

    @property
    def counted(self) -> list[ScenarioResult]:
        return [r for r in self.results if r.counted]

    @property
    def score(self) -> float:
        rs = self.counted
        if not rs:
            return 0.0
        return round(100 * sum(r.points for r in rs) / len(rs), 1)

    @property
    def grade(self) -> str:
        if self.aborted:
            return "-"
        s = self.score
        return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"

    @property
    def passed(self) -> int:
        return sum(1 for r in self.counted if r.passed)

    @property
    def total_calls(self) -> int:
        return sum(r.stats.get("requests", 0) for r in self.results)

    @property
    def wasted_calls(self) -> int:
        """Calls that got no usable answer (errors, drops, hangs, cut streams). On a paid API
        a retry loop that keeps hitting a dead endpoint burns time and sometimes money."""
        return sum(r.stats.get("wasted_calls", 0) for r in self.results)

    @property
    def extra_calls(self) -> int:
        """Calls above what a healthy run needs (the baseline), summed over all scenarios."""
        base = self.baseline.stats.get("requests", 0) if self.baseline else 0
        return sum(max(0, r.stats.get("requests", 0) - base) for r in self.results)

    @property
    def tool_calls(self) -> int:
        """MCP tool calls made through `chaosllm mcp`, summed over all scenarios."""
        return sum((r.stats.get("mcp") or {}).get("tool_calls", 0) for r in self.results)

    @property
    def tool_wasted(self) -> int:
        return sum((r.stats.get("mcp") or {}).get("wasted", 0) for r in self.results)

    @property
    def web_calls(self) -> int:
        """Calls to web tools (--tool and --search), summed over all scenarios."""
        return sum((r.stats.get("web") or {}).get("tool_calls", 0) for r in self.results)

    @property
    def web_wasted(self) -> int:
        return sum((r.stats.get("web") or {}).get("wasted", 0) for r in self.results)

    @property
    def replayed(self) -> dict[str, int]:
        """How the recording fitted: answers used exactly, answers that were the closest match, and misses."""
        found = [r.stats["replay"] for r in self.results if r.stats.get("replay")]
        return {k: sum(f.get(k, 0) for f in found) for k in ("exact", "closest", "missing")} if found else {}

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(score=self.score, grade=self.grade, passed=self.passed, counted=len(self.counted), apis=self.apis,
                 total_calls=self.total_calls, wasted_calls=self.wasted_calls, extra_calls=self.extra_calls,
                 tool_calls=self.tool_calls, tool_wasted=self.tool_wasted,
                 web_calls=self.web_calls, web_wasted=self.web_wasted, replayed=self.replayed)
        return d


# --------------------------------------------------------------------------- outcome -> verdict


def _verdict(outcome: Outcome, expect_output: str | None) -> str:
    """How the run ended, before checking whether the fault was even triggered."""
    if not outcome.finished:
        return HUNG
    if outcome.success:
        if expect_output and not re.search(expect_output, outcome.stdout, re.I | re.M):
            return WRONG_OUTPUT
        return RECOVERED
    return CRASHED if outcome.crashed else GRACEFUL_FAIL


@dataclass
class Layers:
    """What happened outside the AI answers in one run: MCP tools, web tools, and the recording used."""

    mcp: dict[str, Any] | None = None
    web: dict[str, Any] | None = None
    replay: dict[str, int] | None = None
    healthy_web_calls: int = 0  # how many web tool calls the baseline made

    def fired(self, scenario: Scenario, stats: Stats) -> int:
        """How often the scenario's fault really happened."""
        if scenario.embeddings:
            return stats.embedding_faults
        if scenario.layer == "llm":
            return stats.faults_injected
        used = self.mcp if scenario.layer == "mcp" else self.web
        return (used or {}).get("faults_injected", 0)

    def add_to(self, stats: dict[str, Any], scenario: Scenario | None) -> None:
        layer = scenario.layer if scenario else ""
        if self.mcp is not None and (self.mcp.get("tool_calls") or layer == "mcp"):
            stats["mcp"] = self.mcp
        if self.web is not None and (self.web.get("tool_calls") or layer in ("web", "rag")):
            stats["web"] = self.web
        if self.replay is not None:
            stats["replay"] = self.replay


def _checks(scenario: Scenario, stats: Stats, verdict: str, layers: Layers) -> list[Check]:
    """Extra behaviour checks a scenario asks for: no hammering, cutting huge results, honouring Retry-After."""
    checks: list[Check] = []
    mcp, web = layers.mcp, layers.web or {}
    if scenario.max_requests is not None:
        checks.append(Check("no hammering", stats.requests <= scenario.max_requests,
                            f"{stats.requests} requests (limit {scenario.max_requests})"))
    if scenario.max_tool_calls is not None and mcp:
        n = mcp.get("tool_calls", 0)
        checks.append(Check("no hammering the tool", n <= scenario.max_tool_calls,
                            f"{n} tool calls (limit {scenario.max_tool_calls})"))
    if scenario.max_extra_calls is not None:
        n, limit = web.get("tool_calls", 0), layers.healthy_web_calls + scenario.max_extra_calls
        checks.append(Check("no hammering the tool", n <= limit, f"{n} web tool calls (limit {limit})"))
    if scenario.max_request_bytes is not None and verdict != NOT_TRIGGERED:
        big = stats.max_request_bytes
        checks.append(Check("cuts huge tool results", big <= scenario.max_request_bytes,
                            f"largest request to the model was {big:,} bytes (limit {scenario.max_request_bytes:,})"))
    given, kept = ((web.get("retry_after_given", 0), web.get("retry_after_respected", 0)) if scenario.layer == "web"
                   else (stats.retry_after_given, stats.retry_after_respected))
    if scenario.check_retry_after and given:
        checks.append(Check("respects Retry-After", kept == given,
                            f"waited long enough after {kept}/{given} rate-limit replies"))
    return checks


def _points(verdict: str, expect: str, checks: list[Check]) -> float:
    """1 for a full pass, 0.5 for failing gracefully where recovery was expected; halved if a check failed."""
    if verdict == RECOVERED:
        points = 1.0
    elif verdict == GRACEFUL_FAIL:
        points = 1.0 if expect == GRACEFUL else 0.5
    else:
        points = 0.0
    if points and not all(c.ok for c in checks):
        points = round(points / 2, 2)
    return points


def grade(scenario: Scenario | None, outcome: Outcome, stats: Stats, expect_output: str | None,
          seconds: float, layers: Layers | None = None) -> ScenarioResult:
    expect = scenario.expect if scenario else RECOVER
    verdict = _verdict(outcome, expect_output)
    layers = layers or Layers()
    fired = layers.fired(scenario, stats) if scenario is not None else 0
    if scenario is not None and fired == 0 and verdict != HUNG:
        verdict = NOT_TRIGGERED
    checks = _checks(scenario, stats, verdict, layers) if scenario is not None else []
    points = _points(verdict, expect, checks)
    stats_d = stats.to_dict()
    layers.add_to(stats_d, scenario)
    return ScenarioResult(
        name=scenario.name if scenario else "baseline",
        title=scenario.title if scenario else "Baseline (no chaos)",
        expect=expect, verdict=verdict, passed=verdict != NOT_TRIGGERED and points == 1.0, points=points,
        seconds=round(seconds, 2), exit_code=outcome.exit_code, stats=stats_d, checks=checks,
        fix=scenario.fix if scenario else "Make the app work without ChaosLLM first.",
        what=scenario.what if scenario else "No faults: checks that the app works through the proxy at all.",
        stdout_tail=_tail(outcome.stdout), stderr_tail=_tail(outcome.stderr), error=outcome.error,
    )


def _tail(text: str, lines: int = 15) -> str:
    parts = (text or "").strip().splitlines()
    return "\n".join(parts[-lines:])


# --------------------------------------------------------------------------- running a command


def build_env(url: str, mode: str, extra: list[str] | None, scenario: str, mcp_log: str | None = None,
              mcp_scenario: str | None = None, slow_seconds: float = 4.0,
              tools: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("CHAOSLLM_MCP_SCENARIO", "CHAOSLLM_MCP_LOG"):
        env.pop(k, None)
    if mcp_log:
        env["CHAOSLLM_MCP_LOG"] = mcp_log  # read by `chaosllm mcp` (the MCP chaos proxy)
    if mcp_scenario:
        env["CHAOSLLM_MCP_SCENARIO"] = mcp_scenario
        env["CHAOSLLM_MCP_SLOW"] = f"{slow_seconds:g}"
    root = url[:-3] if url.endswith("/v1") else url
    env["OPENAI_BASE_URL"] = url  # OpenAI SDK (chat completions and Responses)
    env["OPENAI_API_BASE"] = url
    env["ANTHROPIC_BASE_URL"] = root  # Claude SDK
    env["GOOGLE_GEMINI_BASE_URL"] = root  # Google Gen AI SDK (Gemini)
    env["AZURE_OPENAI_ENDPOINT"] = root  # Azure OpenAI
    env["CHAOSLLM_URL"] = url
    env["CHAOSLLM_ROOT_URL"] = root
    env["CHAOSLLM_SCENARIO"] = scenario
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if mode in ("mock", "replay"):
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "AZURE_OPENAI_API_KEY"):
            env.setdefault(key, "chaosllm-mock-key")
        env.setdefault("OPENAI_API_VERSION", "2024-10-21")
    env.update(tools or {})  # the app reads its web tools' addresses from these
    for item in extra or []:
        if "=" not in item:
            raise ValueError(f"--env needs NAME=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        env[k.strip()] = v.replace("{url}", url).replace("{root}", root)
    return env


Progress = Callable[[str, ScenarioResult | None], None]


@dataclass
class RunConfig:
    """How `run_command` runs the app. Every field can also be passed to run_command as a keyword."""

    mode: str = "mock"
    upstream: str | None = None
    timeout: float = 60.0
    env: list[str] | None = None
    expect_output: str | None = None
    options: Options | None = None
    cwd: str | None = None
    skip_baseline: bool = False
    on_progress: Progress | None = None
    shell: bool = False
    tools: list[str] | None = None  # web tools to break: "WEATHER_URL=https://api.example.com"
    search: list[str] | None = None  # document search services, same form
    mcp: list[str] | None = None  # MCP servers over HTTP: "WEATHER_MCP_URL=http://localhost:8000/mcp"
    replay: str | None = None  # a recording from `chaosllm record`: answer from it instead of the fake LLM


def _run_once(cmd: str, scn: Scenario | None, cfg: RunConfig, opts: Options, wiring: Wiring,
              healthy_web_calls: int = 0) -> ScenarioResult:
    """Run the app once under one scenario (None = baseline) through fresh proxies, then grade it."""
    fd, log = tempfile.mkstemp(prefix="chaosllm-mcp-", suffix=".jsonl")
    os.close(fd)
    mcp_scn = scn.name if scn and scn.layer == "mcp" else None
    try:
        write_session(mcp_scn, log, opts.slow_seconds, ttl=cfg.timeout + 30)
        with wiring.connect(scn, opts) as (proxy, tools), wiring.mcp_servers(mcp_scn, log, opts.slow_seconds) as mcp:
            run_env = build_env(proxy.url, wiring.mode, cfg.env, scn.name if scn else "baseline", mcp_log=log,
                                mcp_scenario=mcp_scn, slow_seconds=opts.slow_seconds, tools={**tools.env(), **mcp.env()})
            t = time.monotonic()
            outcome = run_process(cmd, run_env, cfg.timeout, cfg.cwd, cfg.shell)
            secs = time.monotonic() - t
            if wiring.recorder is not None:
                wait_until_quiet(proxy)
            stats = proxy.stats()
            layers = Layers(web=tools.stats() if wiring.tools else None, healthy_web_calls=healthy_web_calls,
                            replay=proxy.player.stats() if proxy.player else None)
        layers.mcp = read_mcp_log(log)
    finally:
        clear_session()
        try:
            os.remove(log)
        except OSError:
            pass
    return grade(scn, outcome, stats, cfg.expect_output, secs, layers)


def _tracked(name: str, cfg: RunConfig, run: Callable[[], ScenarioResult]) -> ScenarioResult:
    """Tell the progress callback before and after one run."""
    if cfg.on_progress:
        cfg.on_progress(name, None)
    res = run()
    if cfg.on_progress:
        cfg.on_progress(name, res)
    return res


def _baseline_problem(base: ScenarioResult, expect_output: str | None) -> str:
    """Why the scenarios can't run after this baseline, or "" if they can."""
    if base.stats.get("requests", 0) == 0:
        return ("The app never called the ChaosLLM proxy, so nothing could be tested. Make it use "
                "its SDK's base URL variable (OPENAI_BASE_URL, ANTHROPIC_BASE_URL, GOOGLE_GEMINI_BASE_URL or "
                "AZURE_OPENAI_ENDPOINT), or pass --env YOUR_VAR={url}.")
    if away := (base.stats.get("web") or {}).get("unreachable"):
        return (f"ChaosLLM could not reach the real address of {', '.join(away)}. Start that service (or check the "
                "address in --tool / --search), then run again.")
    if base.verdict != RECOVERED:
        return ("The app did not succeed even without any chaos, so the scenarios were skipped. "
                "Check the output below" + (" and your --expect pattern." if expect_output else "."))
    return ""


def _web_calls(base: ScenarioResult | None) -> int:
    return (base.stats.get("web") or {}).get("tool_calls", 0) if base else 0


def _extra_scenarios(asked: str | list[str] | None, base: ScenarioResult, picked: list[Scenario]) -> list[Scenario]:
    """'all' and 'quick' also test the tools, searches and embeddings the app was seen using."""
    if asked not in (None, "all", "quick"):
        return []
    web = base.stats.get("web") or {}
    names = extras(asked == "quick", mcp=bool(base.stats.get("mcp")), web=bool(web.get("tool_calls")),
                   search=bool(web.get("searches")), embeddings=bool(base.stats.get("embeddings")))
    return [s for s in resolve(names) if s not in picked]


def _notes(base: ScenarioResult, wiring: Wiring) -> list[str]:
    unused = wiring.unused((base.stats.get("web") or {}).get("tools") or [])
    return [f"{name} was never called, so it was not tested. Does your app read its address from that variable?"
            for name in unused]


def record_command(cmd: str, config: RunConfig) -> tuple[Recording, ScenarioResult, str]:
    """Run `cmd` once with no chaos and write down every answer: (recording, result, problem or "")."""
    if not config.shell:
        split_command(cmd)
    wiring = Wiring.build(config.mode, config.upstream, config.tools, config.search, None, config.mcp)
    rec = wiring.recorder = Recording()
    rec.command = cmd
    result = _run_once(cmd, None, config, config.options or Options(), wiring)
    used = (result.stats.get("web") or {}).get("tools") or []
    rec.tools = {t.name: {"kind": t.kind, "path": t.path} for t in wiring.tools if t.name in used}
    problem = _baseline_problem(result, config.expect_output)
    if not problem and not rec.llm:
        problem = "The AI API gave no complete answer that could be recorded."
    return rec, result, problem


def run_command(cmd: str, scenarios: str | list[str] | None = "all", config: RunConfig | None = None,
                **kwargs: Any) -> Report:
    """Run `cmd` once without chaos (baseline), then once per scenario, and score it.

    Pass a RunConfig, or its fields as keywords: run_command("python agent.py", "quick", timeout=30).
    """
    cfg = config or RunConfig(**kwargs)
    picked = resolve(scenarios)
    if not cfg.shell:
        split_command(cmd)  # fail fast with a clear message, before any run
    opts = cfg.options or Options()
    wiring = Wiring.build(cfg.mode, cfg.upstream, cfg.tools, cfg.search, cfg.replay, cfg.mcp)
    report = Report(target=cmd, mode=wiring.mode, started_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                    setup=wiring.to_setup(cfg.replay))
    if not cfg.skip_baseline:
        base = _tracked("baseline", cfg, lambda: _run_once(cmd, None, cfg, opts, wiring))
        report.baseline = base
        report.aborted = _baseline_problem(base, cfg.expect_output)
        if report.aborted:
            return report
        picked += _extra_scenarios(scenarios, base, picked)
        report.notes += _notes(base, wiring)
    calls = _web_calls(report.baseline)
    for scn in picked:
        report.results.append(_tracked(scn.name, cfg, lambda scn=scn: _run_once(cmd, scn, cfg, opts,
                                                                                        wiring, calls)))
    return report


# --------------------------------------------------------------------------- running a Python function


class GracefulFailure(Exception):
    """Raise this (or a subclass) from your code to say 'I failed on purpose, cleanly'."""


def run_function(
    fn: Callable[[str], Any],
    scenarios: str | list[str] | None = "all",
    *,
    timeout: float = 60.0,
    graceful: tuple[type[BaseException], ...] = (GracefulFailure,),
    expect_output: str | None = None,
    options: Options | None = None,
    mode: str = "mock",
    upstream: str | None = None,
) -> Report:
    """Call fn(base_url) under each scenario. Return value is turned into text for expect_output.

    Exceptions listed in `graceful` count as FAILED_GRACEFULLY; any other exception is CRASHED.
    A call still running after `timeout` seconds is HUNG (the thread is left to finish on its own).
    """
    picked = resolve(scenarios)
    opts = options or Options()
    report = Report(target=getattr(fn, "__name__", "function"), mode=mode,
                    started_at=time.strftime("%Y-%m-%d %H:%M:%S"))

    def one(scn: Scenario | None) -> ScenarioResult:
        box: dict[str, Any] = {}
        with ChaosProxy(scn.faults(opts) if scn else [], mode=mode, upstream=upstream) as proxy:
            def target() -> None:
                try:
                    box["value"] = fn(proxy.url)
                except BaseException as e:  # noqa: BLE001 - we classify every failure
                    box["exc"] = e

            t = time.monotonic()
            th = threading.Thread(target=target, daemon=True)
            th.start()
            th.join(timeout)
            secs = time.monotonic() - t
            if th.is_alive():
                outcome = Outcome(finished=False, success=False, crashed=False, error=f"still running after {timeout:g}s")
            elif "exc" in box:
                e = box["exc"]
                ok = isinstance(e, graceful)
                outcome = Outcome(finished=True, success=False, crashed=not ok, exit_code=1,
                                  stderr=f"{type(e).__name__}: {e}", error=f"{type(e).__name__}: {e}")
            else:
                outcome = Outcome(finished=True, success=True, crashed=False, exit_code=0,
                                  stdout="" if box.get("value") is None else str(box.get("value")))
            stats = proxy.stats()
        return grade(scn, outcome, stats, expect_output, secs)

    base = one(None)
    report.baseline = base
    if base.verdict != RECOVERED:
        report.aborted = "The function did not succeed without chaos. " + (base.error or "")
        return report
    if base.stats.get("requests", 0) == 0:
        report.aborted = "The function never called the proxy URL it was given, so nothing could be tested."
        return report
    for scn in picked:
        report.results.append(one(scn))
    return report


def python_cmd(script: str) -> str:
    """Helper for tests/examples: a shell command that runs a script with this Python."""
    exe = sys.executable
    if " " in exe:
        exe = f'"{exe}"'
    return f'{exe} "{script}"'
