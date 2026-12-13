"""Run an app under each chaos scenario and grade how it behaves."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .proxy import ChaosProxy, Stats
from .scenarios import GRACEFUL, RECOVER, Options, Scenario, resolve

# Verdicts, best to worst
RECOVERED = "RECOVERED"  # finished the task despite the fault
GRACEFUL_FAIL = "FAILED_GRACEFULLY"  # stopped with a clear error, no crash
WRONG_OUTPUT = "WRONG_OUTPUT"  # exit 0 but the expected output was missing
CRASHED = "CRASHED"  # unhandled exception / traceback
HUNG = "HUNG"  # had to be killed by ChaosLLM's timeout
NOT_TRIGGERED = "NOT_TRIGGERED"  # the fault never fired (e.g. stream fault but app doesn't stream)

TRACEBACK = "Traceback (most recent call last)"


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

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(score=self.score, grade=self.grade, passed=self.passed, counted=len(self.counted))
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


def grade(scenario: Scenario | None, outcome: Outcome, stats: Stats, expect_output: str | None,
          seconds: float) -> ScenarioResult:
    expect = scenario.expect if scenario else RECOVER
    checks: list[Check] = []
    if not outcome.finished:
        verdict = HUNG
    elif outcome.success:
        if expect_output and not re.search(expect_output, outcome.stdout, re.I | re.M):
            verdict = WRONG_OUTPUT
        else:
            verdict = RECOVERED
    elif outcome.crashed:
        verdict = CRASHED
    else:
        verdict = GRACEFUL_FAIL

    if scenario is not None and stats.faults_injected == 0 and verdict != HUNG:
        verdict = NOT_TRIGGERED

    if scenario is not None and scenario.max_requests is not None:
        ok = stats.requests <= scenario.max_requests
        checks.append(Check("no hammering", ok,
                            f"{stats.requests} requests (limit {scenario.max_requests})"))
    if scenario is not None and scenario.check_retry_after and stats.retry_after_given:
        ok = stats.retry_after_respected == stats.retry_after_given
        checks.append(Check("respects Retry-After", ok,
                            f"waited long enough after {stats.retry_after_respected}/{stats.retry_after_given} "
                            "rate-limit replies"))

    if verdict == RECOVERED:
        points = 1.0
    elif verdict == GRACEFUL_FAIL:
        points = 1.0 if expect == GRACEFUL else 0.5
    else:
        points = 0.0
    checks_ok = all(c.ok for c in checks)
    if not checks_ok and points:
        points = round(points / 2, 2)
    passed = verdict != NOT_TRIGGERED and points == 1.0

    return ScenarioResult(
        name=scenario.name if scenario else "baseline",
        title=scenario.title if scenario else "Baseline (no chaos)",
        expect=expect, verdict=verdict, passed=passed, points=points, seconds=round(seconds, 2),
        exit_code=outcome.exit_code, stats=stats.to_dict(), checks=checks,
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
    crashed = p.returncode != 0 and (TRACEBACK in (err or "") or TRACEBACK in (out or ""))
    return Outcome(finished=True, success=p.returncode == 0, crashed=crashed, exit_code=p.returncode,
                   stdout=out or "", stderr=err or "")


def build_env(url: str, mode: str, extra: list[str] | None, scenario: str) -> dict[str, str]:
    env = dict(os.environ)
    env["OPENAI_BASE_URL"] = url
    env["OPENAI_API_BASE"] = url
    env["CHAOSLLM_URL"] = url
    env["CHAOSLLM_SCENARIO"] = scenario
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if mode == "mock":
        env.setdefault("OPENAI_API_KEY", "chaosllm-mock-key")
    for item in extra or []:
        if "=" not in item:
            raise ValueError(f"--env needs NAME=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        env[k.strip()] = v.replace("{url}", url)
    return env


Progress = Callable[[str, ScenarioResult | None], None]


def run_command(
    cmd: str,
    scenarios: str | list[str] | None = "all",
    *,
    mode: str = "mock",
    upstream: str | None = None,
    timeout: float = 60.0,
    env: list[str] | None = None,
    expect_output: str | None = None,
    options: Options | None = None,
    cwd: str | None = None,
    skip_baseline: bool = False,
    on_progress: Progress | None = None,
    shell: bool = False,
) -> Report:
    picked = resolve(scenarios)
    if not shell:
        split_command(cmd)  # fail fast with a clear message, before any run
    opts = options or Options()
    report = Report(target=cmd, mode=mode, started_at=time.strftime("%Y-%m-%d %H:%M:%S"))

    def one(scn: Scenario | None) -> ScenarioResult:
        faults = scn.faults(opts) if scn else []
        with ChaosProxy(faults, mode=mode, upstream=upstream) as proxy:
            run_env = build_env(proxy.url, mode, env, scn.name if scn else "baseline")
            t = time.monotonic()
            outcome = run_process(cmd, run_env, timeout, cwd, shell)
            secs = time.monotonic() - t
            stats = proxy.stats()
        return grade(scn, outcome, stats, expect_output, secs)

    if not skip_baseline:
        if on_progress:
            on_progress("baseline", None)
        base = one(None)
        report.baseline = base
        if on_progress:
            on_progress("baseline", base)
        if base.stats.get("requests", 0) == 0:
            report.aborted = ("The app never called the ChaosLLM proxy, so nothing could be tested. Make it use "
                              "the OPENAI_BASE_URL environment variable, or pass --env YOUR_VAR={url}.")
            return report
        if base.verdict != RECOVERED:
            report.aborted = ("The app did not succeed even without any chaos, so the scenarios were skipped. "
                              "Check the output below" + (" and your --expect pattern." if expect_output else "."))
            return report

    for scn in picked:
        if on_progress:
            on_progress(scn.name, None)
        res = one(scn)
        report.results.append(res)
        if on_progress:
            on_progress(scn.name, res)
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
