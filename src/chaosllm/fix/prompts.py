"""Fix prompts: ready-to-paste instructions for a coding agent (Claude Code, Cursor, Copilot, Codex...).

A good fix prompt says exactly what broke, where, the known right fix, the rules, and a check the agent
must run itself before it calls the job done. Works with no API key at all.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..scenarios import SCENARIOS
from .finders import Finding
from .recipes import RECIPES

RULES = (
    "Make the smallest change that fixes this. Keep the public API and the happy-path behaviour the same.",
    "Follow the project's existing style, error types and logging. Don't add new dependencies.",
    "Add a regression test next to the existing tests that fails before your change and passes after it. "
    "Use a fake/mock client or a local stub server; the test must not call a real AI API.",
    "Don't touch unrelated code, formatting or files.",
)


@dataclass
class Failure:
    """A failing scenario from a ChaosLLM JSON report."""

    scenario: str
    title: str
    verdict: str
    seconds: float
    detail: str  # error / stderr tail


def failures_from_report(report: dict[str, Any]) -> list[Failure]:
    out = []
    for r in report.get("results", []):
        if r.get("passed") or r.get("verdict") == "NOT_TRIGGERED":
            continue
        detail = (r.get("error") or r.get("stderr_tail") or r.get("stdout_tail") or "").strip()
        out.append(Failure(r.get("name", "?"), r.get("title", r.get("name", "?")), r.get("verdict", "?"),
                           float(r.get("seconds") or 0.0), detail[-1500:]))
    return out


def load_report(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def app_files(command: str | None) -> set[str]:
    """File names of the .py files in the app command, e.g. {"agent.py"} for "python agent.py"."""
    if not command:
        return set()
    return {Path(p.strip("'\"")).name for p in command.split() if p.strip("'\"").endswith(".py")}


def link(findings: list[Finding], failures: Iterable[Failure], app_command: str | None = None) -> list[Failure]:
    """Mark findings confirmed by failing scenarios; return failures no finding explains.

    A finding is only confirmed if the failure can point at its file: the file shows up in the failure's
    traceback, or (no traceback, e.g. a hang) it is the file the app command runs. With neither, every
    finding of the matching kind counts.
    """
    entry = app_files(app_command)
    unexplained = []
    for fail in failures:
        kind = [f for f in findings if fail.scenario in f.scenarios]
        in_trace = [f for f in kind if Path(f.file).name in fail.detail]
        if in_trace:
            hits = in_trace
        elif entry:
            hits = [f for f in kind if Path(f.file).name in entry]
        else:
            hits = kind
        for f in hits:
            if fail.scenario not in f.confirmed_by:
                f.confirmed_by.append(fail.scenario)
        if not hits:
            unexplained.append(fail)
    return unexplained


def rank(findings: list[Finding]) -> list[Finding]:
    """Confirmed first, then high severity, then high confidence, then file order."""
    return sorted(findings, key=lambda f: (not f.confirmed_by, f.severity != "high", f.confidence != "high",
                                           f.file, f.line))


def _check_lines(scenarios: Iterable[str], app_command: str | None, test_command: str | None) -> list[str]:
    names = ",".join(dict.fromkeys(scenarios))
    lines = []
    if test_command:
        lines.append(f"`{test_command}` passes (all existing tests plus your new one).")
    else:
        lines.append("The project's existing test suite passes, plus your new regression test.")
    if app_command:
        lines.append(f"`chaosllm run \"{app_command}\" -s {names}` shows these scenarios as RECOVERED "
                     "(or FAILED GRACEFULLY where that is the expected result), with no new failures.")
    else:
        lines.append(f"If you can run the app, `chaosllm run \"<command that starts the app>\" -s {names}` "
                     "shows these scenarios passing.")
    return lines


def finding_prompt(f: Finding, project: str = "this project", app_command: str | None = None,
                   test_command: str | None = None) -> str:
    r = RECIPES[f.rule]
    where = f"`{f.file}` line {f.line}" + (f" (in `{f.function}`)" if f.function else "")
    seen = ""
    if f.confirmed_by:
        titles = ", ".join(SCENARIOS[s].title if s in SCENARIOS else s for s in f.confirmed_by)
        seen = f"\nChaosLLM reproduced this: the app failed the {titles} scenario(s).\n"
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(r.steps, 1))
    avoid = "".join(f"\n- Avoid: {a}" for a in r.avoid)
    rules = "\n".join(f"- {x}" for x in RULES) + avoid
    checks = "\n".join(f"- {c}" for c in _check_lines(r.scenarios, app_command, test_command))
    return (
        f"## Fix: {r.title} — {where}\n\n"
        f"You are fixing a reliability bug in {project}.\n\n"
        f"**Where:** {where}\n\n```python\n{f.code}\n```\n\n"
        f"**What's wrong:** {f.message}\n\n"
        f"**Why it matters:** {r.problem}\n{seen}\n"
        f"**How to fix it:**\n{steps}\n\n"
        f"Example of the fixed pattern (adapt it, don't paste blindly):\n\n```python\n{r.example}\n```\n\n"
        f"**Regression test:** {r.test_idea}\n\n"
        f"**Rules:**\n{rules}\n\n"
        f"**Done only when:**\n{checks}\n\n"
        "Finish with a short summary: what you changed, the test you added, and the check results."
    )


def failure_prompt(fail: Failure, project: str = "this project", app_command: str | None = None,
                   test_command: str | None = None) -> str:
    """A failing scenario that no static finding explains: ask the agent to locate it first."""
    sc = SCENARIOS.get(fail.scenario)
    what = sc.what if sc else ""
    fix = sc.fix if sc else ""
    detail = f"\n```text\n{fail.detail}\n```\n" if fail.detail else ""
    checks = "\n".join(f"- {c}" for c in _check_lines([fail.scenario], app_command, test_command))
    return (
        f"## Fix: {fail.title} ({fail.verdict})\n\n"
        f"You are fixing a reliability bug in {project}. ChaosLLM injected this failure into the AI API "
        f"calls and the app ended as {fail.verdict} after {fail.seconds:.1f} s.\n\n"
        f"**What ChaosLLM did:** {what}\n\n**What the app printed:**{detail or ' (nothing captured)'}\n"
        f"**Expected behaviour:** {fix}\n\n"
        "**First, find where the app makes the AI call and handles its errors** (follow the traceback "
        "above if there is one). Then fix it there.\n\n"
        "**Rules:**\n" + "\n".join(f"- {x}" for x in RULES) + "\n\n"
        f"**Done only when:**\n{checks}\n\n"
        "Finish with a short summary: what you changed, the test you added, and the check results."
    )


def all_prompts_markdown(findings: list[Finding], unexplained: list[Failure], project: str = "this project",
                         app_command: str | None = None, test_command: str | None = None) -> str:
    head = [
        "# Fix prompts (ChaosLLM)",
        "",
        "Paste one section at a time into your coding agent (Claude Code, Cursor, Copilot, Codex...). "
        "Each one says what broke, where, the known fix, and a check the agent must run before it is done.",
        "",
    ]
    if not findings and not unexplained:
        head.append("Nothing to fix: no fragile patterns found and no failing scenarios. 🎉")
        return "\n".join(head) + "\n"
    head.append(f"{len(findings)} code finding(s), {sum(1 for f in findings if f.confirmed_by)} confirmed by "
                f"a chaos run; {len(unexplained)} failing scenario(s) without a located cause.\n")
    parts = [finding_prompt(f, project, app_command, test_command) for f in rank(findings)]
    parts += [failure_prompt(u, project, app_command, test_command) for u in unexplained]
    return "\n".join(head) + "\n" + "\n\n---\n\n".join(parts) + "\n"
