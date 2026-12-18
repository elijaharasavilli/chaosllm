"""What the failing scenarios would cost in production, with every assumption shown.

From a ChaosLLM JSON report: extra AI calls per incident (compared with the healthy baseline), time the
user waited, and whether the task was lost. Multiplied by your traffic and an incident rate you choose.
These are estimates for prioritising fixes, not bills.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DAYS = 30


@dataclass
class Assumptions:
    tasks_per_day: float = 1000.0  # how many times a day your app runs this task
    incident_rate: float = 0.01  # share of tasks that hit this kind of failure (1% = 0.01)
    cost_per_call: float = 0.002  # USD per AI call (set it from your real token usage)
    hang_seconds: float = 600.0  # a real hang without a timeout: the OpenAI/Anthropic SDK default


@dataclass
class CostLine:
    scenario: str
    title: str
    verdict: str
    extra_calls_per_incident: int
    seconds_per_incident: float
    lost_task: bool
    extra_calls_month: float
    usd_month: float
    hours_waited_month: float
    tasks_lost_month: float


def estimate(report: dict[str, Any], a: Assumptions | None = None) -> list[CostLine]:
    a = a or Assumptions()
    base = report.get("baseline") or {}
    base_calls = (base.get("stats") or {}).get("requests", 0)
    base_secs = float(base.get("seconds") or 0.0)
    incidents_month = a.tasks_per_day * a.incident_rate * DAYS
    lines = []
    for r in report.get("results", []):
        if r.get("passed") or r.get("verdict") == "NOT_TRIGGERED":
            continue
        calls = (r.get("stats") or {}).get("requests", 0)
        extra = max(0, calls - base_calls)
        secs = max(0.0, float(r.get("seconds") or 0.0) - base_secs)
        if r.get("verdict") == "HUNG":  # the test stopped it early; in production it waits the real default
            secs = max(secs, a.hang_seconds)
        lost = r.get("expect") == "recover" or r.get("verdict") in {"CRASHED", "HUNG"}
        lines.append(CostLine(
            scenario=r.get("name", "?"), title=r.get("title", "?"), verdict=r.get("verdict", "?"),
            extra_calls_per_incident=extra, seconds_per_incident=round(secs, 1), lost_task=lost,
            extra_calls_month=extra * incidents_month,
            usd_month=extra * incidents_month * a.cost_per_call,
            hours_waited_month=secs * incidents_month / 3600,
            tasks_lost_month=incidents_month if lost else 0.0))
    return sorted(lines, key=lambda c: (c.usd_month, c.hours_waited_month, c.tasks_lost_month), reverse=True)


def to_markdown(lines: list[CostLine], a: Assumptions) -> str:
    if not lines:
        return "No failing scenarios, so no cost to estimate.\n"
    out = [
        "## What these failures would cost",
        "",
        f"Assumptions: {a.tasks_per_day:g} tasks a day, {a.incident_rate:.1%} of them hit each failure, "
        f"${a.cost_per_call:g} per AI call, {DAYS} days, a hang lasts {a.hang_seconds:g} s (the SDK default when "
        "no timeout is set). Change them with --tasks-per-day, --incident-rate, --cost-per-call and "
        "--hang-seconds. These are estimates to decide what to fix first.",
        "",
        "| Failure | Result | Extra calls / incident | Wait / incident | Tasks lost / month | "
        "Wasted $ / month | User hours waited / month |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for c in lines:
        out.append(f"| {c.title} | {c.verdict} | {c.extra_calls_per_incident} | {c.seconds_per_incident:g} s | "
                   f"{c.tasks_lost_month:,.0f} | ${c.usd_month:,.2f} | {c.hours_waited_month:,.1f} |")
    total_usd = sum(c.usd_month for c in lines)
    total_h = sum(c.hours_waited_month for c in lines)
    total_lost = sum(c.tasks_lost_month for c in lines)
    out += ["", f"**Total:** about {total_lost:,.0f} failed tasks, ${total_usd:,.2f} of wasted calls and "
                f"{total_h:,.1f} hours of users waiting, every month."]
    return "\n".join(out) + "\n"
