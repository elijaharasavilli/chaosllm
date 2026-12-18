"""Prove a fix: run the project's tests and the chaos scenarios again, compare with the report from before.

A fix only counts when the tests pass, at least one failing scenario now passes, and nothing that passed
before fails now. The result doubles as the evidence table for the pull request.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

from ..runner import split_command


@dataclass
class TestRun:
    command: str
    passed: bool
    exit_code: int | None
    seconds: float
    tail: str


@dataclass
class Change:
    scenario: str
    title: str
    before: str
    after: str
    before_passed: bool
    after_passed: bool

    @property
    def kind(self) -> str:
        if not self.before_passed and self.after_passed:
            return "fixed"
        if self.before_passed and not self.after_passed:
            return "regressed"
        if not self.after_passed:
            return "still failing"
        return "still passing"


@dataclass
class Verdict:
    score_before: float
    score_after: float
    changes: list[Change] = field(default_factory=list)
    tests: TestRun | None = None

    @property
    def fixed(self) -> list[Change]:
        return [c for c in self.changes if c.kind == "fixed"]

    @property
    def regressed(self) -> list[Change]:
        return [c for c in self.changes if c.kind == "regressed"]

    @property
    def ok(self) -> bool:
        tests_ok = self.tests is None or self.tests.passed
        return tests_ok and bool(self.fixed) and not self.regressed

    @property
    def reason(self) -> str:
        if self.tests is not None and not self.tests.passed:
            return "the project's tests fail"
        if self.regressed:
            return "something that passed before fails now: " + ", ".join(c.title for c in self.regressed)
        if not self.fixed:
            return "no failing scenario passes yet"
        return "verified: " + ", ".join(c.title for c in self.fixed) + " fixed, no regressions"


def run_tests(command: str, cwd: str | None = None, timeout: float = 1800.0,
              env: dict[str, str] | None = None) -> TestRun:
    started = time.monotonic()
    try:
        p = subprocess.run(split_command(command), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)
        out = (p.stdout or "") + (p.stderr or "")
        return TestRun(command, p.returncode == 0, p.returncode, time.monotonic() - started, out[-2000:])
    except subprocess.TimeoutExpired:
        return TestRun(command, False, None, time.monotonic() - started, f"timed out after {timeout:g} s")
    except (OSError, ValueError) as e:
        return TestRun(command, False, None, time.monotonic() - started, str(e))


def compare(before: dict[str, Any], after: dict[str, Any], tests: TestRun | None = None) -> Verdict:
    prev = {r["name"]: r for r in before.get("results", []) if r.get("verdict") != "NOT_TRIGGERED"}
    now = {r["name"]: r for r in after.get("results", []) if r.get("verdict") != "NOT_TRIGGERED"}
    changes = []
    for name, b in prev.items():
        a = now.get(name)
        if a is None:
            continue
        changes.append(Change(name, b.get("title", name), b.get("verdict", "?"), a.get("verdict", "?"),
                              bool(b.get("passed")), bool(a.get("passed"))))
    return Verdict(float(before.get("score", 0.0)), float(after.get("score", 0.0)), changes, tests)


def evidence_markdown(v: Verdict, app_command: str | None = None) -> str:
    """The before/after table for a pull request description."""
    lines = [
        "### Resilience check (ChaosLLM)",
        "",
        f"Score: **{v.score_before:g} → {v.score_after:g}** / 100",
        "",
        "| Scenario | Before | After |",
        "|---|---|---|",
    ]
    order = {"fixed": 0, "regressed": 1, "still failing": 2, "still passing": 3}
    for c in sorted(v.changes, key=lambda c: order[c.kind]):
        mark = {"fixed": " ✅", "regressed": " ❌"}.get(c.kind, "")
        lines.append(f"| {c.title} | {c.before} | {c.after}{mark} |")
    if v.tests is not None:
        lines += ["", f"Tests: `{v.tests.command}` {'passed' if v.tests.passed else 'FAILED'} "
                      f"({v.tests.seconds:.0f} s)."]
    names = ",".join(c.scenario for c in v.changes)
    if app_command:
        lines += ["", f"Reproduce: `pip install chaosllm`, then `chaosllm run \"{app_command}\" -s {names}`."]
    else:
        lines += ["", f"Reproduce: `pip install chaosllm`, then `chaosllm run \"<app command>\" -s {names}`."]
    return "\n".join(lines) + "\n"
