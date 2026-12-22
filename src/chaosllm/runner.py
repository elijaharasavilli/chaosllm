"""Run an app under each chaos scenario and grade how it behaves."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .mcp_proxy import clear_session, write_session
from .mcp_proxy import read_log as read_mcp_log
from .proxy import ChaosProxy, Stats
from .scenarios import GRACEFUL, MCP_QUICK_SET, MCP_SET, RECOVER, Options, Scenario, resolve

# Verdicts, best to worst
RECOVERED = "RECOVERED"  # finished the task despite the fault
GRACEFUL_FAIL = "FAILED_GRACEFULLY"  # stopped with a clear error, no crash
WRONG_OUTPUT = "WRONG_OUTPUT"  # exit 0 but the expected output was missing
CRASHED = "CRASHED"  # unhandled exception / traceback
HUNG = "HUNG"  # had to be killed by ChaosLLM's timeout
NOT_TRIGGERED = "NOT_TRIGGERED"  # the fault never fired (e.g. stream fault but app doesn't stream)

TRACEBACK = "Traceback (most recent call last)"
_NODE_STACK = re.compile(r"^\s+at .+:\d+:\d+\)?\s*$", re.M)  # "    at run (file:///app/agent.mjs:12:9)"
_GO_PANIC = re.compile(r"^panic: .*\n(.*\n)*?goroutine \d+", re.M)


def looks_crashed(text: str) -> bool:
    """An unhandled error: a Python traceback, a Node.js stack trace or a Go panic."""
    return TRACEBACK in text or bool(_NODE_STACK.search(text)) or bool(_GO_PANIC.search(text))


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

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(score=self.score, grade=self.grade, passed=self.passed, counted=len(self.counted), apis=self.apis,
                 total_calls=self.total_calls, wasted_calls=self.wasted_calls, extra_calls=self.extra_calls,
                 tool_calls=self.tool_calls, tool_wasted=self.tool_wasted)
        return d


# --------------------------------------------------------------------------- outcome -> verdict


@dataclass
class Outcome:
    """What happened when the app ran (independent of how it was run)."""

    finished: bool  # False = killed by timeout
    success: bool  # exit code 0 / function returned
    crashed: bool  # traceback / unexpected exception
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    error: str = ""


def _verdict(outcome: Outcome, expect_output: str | None) -> str:
    """How the run ended, before checking whether the fault was even triggered."""
    if not outcome.finished:
        return HUNG
    if outcome.success:
        if expect_output and not re.search(expect_output, outcome.stdout, re.I | re.M):
            return WRONG_OUTPUT
        return RECOVERED
    return CRASHED if outcome.crashed else GRACEFUL_FAIL


def _checks(scenario: Scenario, stats: Stats, verdict: str, mcp: dict[str, Any] | None) -> list[Check]:
    """Extra behaviour checks a scenario asks for: no hammering, cutting huge results, honouring Retry-After."""
    checks: list[Check] = []
    if scenario.max_requests is not None:
        checks.append(Check("no hammering", stats.requests <= scenario.max_requests,
                            f"{stats.requests} requests (limit {scenario.max_requests})"))
    if scenario.max_tool_calls is not None and mcp:
        n = mcp.get("tool_calls", 0)
        checks.append(Check("no hammering the tool", n <= scenario.max_tool_calls,
                            f"{n} tool calls (limit {scenario.max_tool_calls})"))
    if scenario.max_request_bytes is not None and verdict != NOT_TRIGGERED:
        big = stats.max_request_bytes
        checks.append(Check("cuts huge tool results", big <= scenario.max_request_bytes,
                            f"largest request to the model was {big:,} bytes (limit {scenario.max_request_bytes:,})"))
    if scenario.check_retry_after and stats.retry_after_given:
        ok = stats.retry_after_respected == stats.retry_after_given
        checks.append(Check("respects Retry-After", ok,
                            f"waited long enough after {stats.retry_after_respected}/{stats.retry_after_given} "
                            "rate-limit replies"))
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
          seconds: float, mcp: dict[str, Any] | None = None) -> ScenarioResult:
    expect = scenario.expect if scenario else RECOVER
    verdict = _verdict(outcome, expect_output)
    is_mcp = scenario is not None and scenario.layer == "mcp"
    fired = (mcp or {}).get("faults_injected", 0) if is_mcp else stats.faults_injected
    if scenario is not None and fired == 0 and verdict != HUNG:
        verdict = NOT_TRIGGERED
    checks = _checks(scenario, stats, verdict, mcp) if scenario is not None else []
    points = _points(verdict, expect, checks)
    stats_d = stats.to_dict()
    if mcp is not None and (mcp.get("tool_calls") or is_mcp):
        stats_d["mcp"] = mcp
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


def _kill_tree(p: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            p.kill()
        except OSError:
            pass


_SHELL_TOKENS = {"|", "||", "&&", "&", ";", ">", ">>", "<", "2>", "2>&1", "1>"}


def split_command(cmd: str) -> list[str]:
    """Turn "python app.py --flag 'two words'" into an argument list, without a shell.

    Raises ValueError for an empty command, or one that needs shell features (pipes, &&, redirects),
    so the user can pass --shell on purpose instead.
    """
    if os.name == "nt":
        parts = shlex.split(cmd, posix=False)
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    else:
        parts = shlex.split(cmd)
    if not parts:
        raise ValueError("the command is empty")
    if any(p in _SHELL_TOKENS for p in parts):
        raise ValueError(f"{cmd!r} uses shell features (pipes, &&, redirects). Add --shell to run it through "
                         "your shell, or put it in a script.")
    if os.name == "nt":
        found = shutil.which(parts[0])  # finds npm.cmd, uv.exe and other launchers on PATH
        if found:
            parts[0] = found
    return parts


def run_process(cmd: str, env: dict[str, str], timeout: float, cwd: str | None = None,
                shell: bool = False) -> Outcome:
    """Run the app. No shell unless asked for, so the command string is never interpreted twice."""
    args: str | list[str] = cmd if shell else split_command(cmd)
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen(args, shell=shell, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **kwargs)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return Outcome(finished=False, success=False, crashed=False, exit_code=None, stdout=out or "",
                       stderr=err or "", error=f"killed after {timeout:g}s timeout")
    crashed = p.returncode != 0 and (looks_crashed(err or "") or looks_crashed(out or ""))
    return Outcome(finished=True, success=p.returncode == 0, crashed=crashed, exit_code=p.returncode,
                   stdout=out or "", stderr=err or "")


def build_env(url: str, mode: str, extra: list[str] | None, scenario: str, mcp_log: str | None = None,
              mcp_scenario: str | None = None, slow_seconds: float = 4.0) -> dict[str, str]:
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
    if mode == "mock":
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "AZURE_OPENAI_API_KEY"):
            env.setdefault(key, "chaosllm-mock-key")
        env.setdefault("OPENAI_API_VERSION", "2024-10-21")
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


def _run_once(cmd: str, scn: Scenario | None, cfg: RunConfig, opts: Options) -> ScenarioResult:
    """Run the app once under one scenario (None = baseline) through a fresh proxy, then grade it."""
    faults = scn.faults(opts) if scn else []
    fd, log = tempfile.mkstemp(prefix="chaosllm-mcp-", suffix=".jsonl")
    os.close(fd)
    mcp_scn = scn.name if scn and scn.layer == "mcp" else None
    try:
        write_session(mcp_scn, log, opts.slow_seconds, ttl=cfg.timeout + 30)
        with ChaosProxy(faults, mode=cfg.mode, upstream=cfg.upstream) as proxy:
            run_env = build_env(proxy.url, cfg.mode, cfg.env, scn.name if scn else "baseline", mcp_log=log,
                                mcp_scenario=mcp_scn, slow_seconds=opts.slow_seconds)
            t = time.monotonic()
            outcome = run_process(cmd, run_env, cfg.timeout, cfg.cwd, cfg.shell)
            secs = time.monotonic() - t
            stats = proxy.stats()
        mcp = read_mcp_log(log)
    finally:
        clear_session()
        try:
            os.remove(log)
        except OSError:
            pass
    return grade(scn, outcome, stats, cfg.expect_output, secs, mcp)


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
    if base.verdict != RECOVERED:
        return ("The app did not succeed even without any chaos, so the scenarios were skipped. "
                "Check the output below" + (" and your --expect pattern." if expect_output else "."))
    return ""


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
    report = Report(target=cmd, mode=cfg.mode, started_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    if not cfg.skip_baseline:
        base = _tracked("baseline", cfg, lambda: _run_once(cmd, None, cfg, opts))
        report.baseline = base
        report.aborted = _baseline_problem(base, cfg.expect_output)
        if report.aborted:
            return report
        # The app calls MCP tools through `chaosllm mcp`: test the tool layer too.
        if base.stats.get("mcp") and scenarios in (None, "all", "quick"):
            extra = MCP_QUICK_SET if scenarios == "quick" else MCP_SET
            picked = picked + [s for s in resolve(extra) if s not in picked]
    for scn in picked:
        report.results.append(_tracked(scn.name, cfg, lambda scn=scn: _run_once(cmd, scn, cfg, opts)))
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
