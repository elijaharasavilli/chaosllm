"""chaosllm.yaml: the resilience rules of a project, checked on every pull request by `chaosllm check`.

    app: python agent.py
    expect: 'ANSWER: \\w'
    rules:
      min_score: 90
      must_pass: [rate_limit_burst, hang]
      never: [crashed, hung]
"""

from __future__ import annotations

import datetime as dt
import difflib
from dataclasses import asdict, dataclass, field
from typing import Any

from .scenarios import SCENARIOS, resolve

DEFAULT_FILE = "chaosllm.yaml"
VERDICTS = {"crashed": "CRASHED", "hung": "HUNG", "wrong_output": "WRONG_OUTPUT",
            "failed_gracefully": "FAILED_GRACEFULLY"}


class ContractError(ValueError):
    """The rules file has a mistake. The message says where and how to fix it."""


@dataclass
class Waiver:
    """One scenario that may fail for now, with a reason and a last day."""

    scenario: str
    reason: str
    until: dt.date


@dataclass
class Contract:
    app: str
    expect: str | None = None
    timeout: float = 60.0
    scenarios: str | list[str] = "all"
    env: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    search: list[str] = field(default_factory=list)
    mcp: list[str] = field(default_factory=list)
    replay: str | None = None
    shell: bool = False
    min_score: float = 0.0
    must_pass: list[str] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    max_seconds: float | None = None
    max_wasted_calls: int | None = None
    waivers: list[Waiver] = field(default_factory=list)


@dataclass
class RuleResult:
    rule: str
    ok: bool
    detail: str


# --------------------------------------------------------------------------- reading the file


def _keys(data: dict[str, Any], known: list[str], where: str) -> None:
    for key in data:
        if key not in known:
            near = difflib.get_close_matches(str(key), known, 1)
            hint = f" Did you mean '{near[0]}'?" if near else f" Known: {', '.join(known)}."
            raise ContractError(f"{where}unknown setting '{key}'.{hint}")


def _map(data: Any, where: str) -> dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ContractError(f"'{where}' must be a list of name: value lines")
    return data


def _pairs(data: Any, where: str) -> list[str]:
    """{'WEATHER_URL': 'https://...'} as ['WEATHER_URL=https://...']. An empty value means: already set."""
    return [f"{k}={v}" if v not in (None, "") else str(k) for k, v in _map(data, where).items()]


def _number(data: dict[str, Any], key: str, default: Any, low: float = 0.0, high: float = float("inf")) -> Any:
    value = data.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        limits = f"from {low:g} to {high:g}" if high != float("inf") else f"of at least {low:g}"
        raise ContractError(f"'{key}' must be a number {limits}, got {value!r}")
    return value


def _names(value: Any, key: str, known: list[str]) -> list[str]:
    items = [x.strip() for x in value.split(",")] if isinstance(value, str) else value or []
    if not isinstance(items, list):
        raise ContractError(f"'{key}' must be a list, like [{known[0]}]")
    for item in items:
        if item not in known:
            near = difflib.get_close_matches(str(item), known, 1)
            raise ContractError(f"'{key}' has an unknown name '{item}'."
                                + (f" Did you mean '{near[0]}'?" if near else " See 'chaosllm list'."))
    return items


def _waivers(items: Any) -> list[Waiver]:
    if items is not None and not isinstance(items, list):
        raise ContractError("'allow' must be a list of entries with scenario, reason and until")
    out = []
    for item in items or []:
        entry = _map(item, "allow")
        _keys(entry, ["scenario", "reason", "until"], "in 'allow': ")
        [name] = _names([entry.get("scenario")], "allow", list(SCENARIOS))
        until, reason = entry.get("until"), str(entry.get("reason") or "").strip()
        if isinstance(until, str):
            try:
                until = dt.date.fromisoformat(until)
            except ValueError:
                until = None
        if isinstance(until, dt.datetime):
            until = until.date()
        if not reason or not isinstance(until, dt.date):
            raise ContractError(f"'allow' for {name} needs a reason and a last day, like until: 2027-03-01")
        out.append(Waiver(name, reason, until))
    return out


def parse(text: str) -> Contract:
    import yaml
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise ContractError(f"not valid YAML{f' (line {mark.line + 1})' if mark else ''}: "
                            f"{getattr(e, 'problem', None) or e}") from None
    if not isinstance(data, dict):
        raise ContractError("the file is empty; it needs at least 'app: python agent.py'")
    _keys(data, ["version", "app", "expect", "timeout", "scenarios", "env", "tools", "search", "mcp", "replay", "shell",
                 "rules"], "")
    if data.get("version", 1) != 1:
        raise ContractError(f"version {data['version']} is not known; this ChaosLLM reads version 1")
    if not isinstance(data.get("app"), str) or not data["app"].strip():
        raise ContractError("'app' is missing: the command that starts your app, like app: python agent.py")
    scenarios = data.get("scenarios", "all")
    try:
        resolve(scenarios)
    except (KeyError, TypeError) as e:
        raise ContractError(f"in 'scenarios': {e.args[0] if e.args else e}") from None
    rules = _map(data.get("rules"), "rules")
    _keys(rules, ["min_score", "must_pass", "never", "max_seconds", "max_wasted_calls", "allow"], "in 'rules': ")
    return Contract(
        app=data["app"].strip(), expect=data.get("expect"), timeout=_number(data, "timeout", 60, 0.1),
        scenarios=scenarios, env=[f"{k}={v}" for k, v in _map(data.get("env"), "env").items()],
        tools=_pairs(data.get("tools"), "tools"), search=_pairs(data.get("search"), "search"),
        mcp=_pairs(data.get("mcp"), "mcp"),
        replay=data.get("replay"), shell=data.get("shell") is True,
        min_score=_number(rules, "min_score", 0, 0, 100),
        must_pass=_names(rules.get("must_pass"), "must_pass", list(SCENARIOS)),
        never=_names(rules.get("never"), "never", list(VERDICTS)),
        max_seconds=_number(rules, "max_seconds", None), max_wasted_calls=_number(rules, "max_wasted_calls", None),
        waivers=_waivers(rules.get("allow")))


def load(path: str) -> Contract:
    try:
        with open(path, encoding="utf-8-sig") as f:  # -sig: Windows editors can add a hidden first character
            return parse(f.read())
    except FileNotFoundError:
        raise ContractError(f"{path} not found. Create one with: chaosllm init") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ContractError(f"could not read {path}: {e}") from None
    except ContractError as e:
        raise ContractError(f"{path}: {e}") from None


# --------------------------------------------------------------------------- checking a report


def evaluate(contract: Contract, report: dict[str, Any], today: dt.date | None = None) -> list[RuleResult]:
    """Check every rule against a JSON report (Report.to_dict())."""
    today = today or dt.date.today()
    if report.get("aborted"):
        return [RuleResult("the app works without chaos", False, str(report["aborted"]))]
    results = {r["name"]: r for r in report.get("results") or []}
    allowed = {w.scenario for w in contract.waivers if w.until >= today}
    out = [RuleResult(f"score is at least {contract.min_score:g}", report.get("score", 0) >= contract.min_score,
                      f"score {report.get('score', 0):g}")]
    if contract.must_pass:
        out.append(_must_pass(contract.must_pass, results, allowed))
    for word in contract.never:
        bad = [r["title"] for n, r in results.items() if r["verdict"] == VERDICTS[word] and n not in allowed]
        out.append(RuleResult(f"never {word.replace('_', ' ')}", not bad, ", ".join(bad) or "none"))
    if contract.max_seconds is not None:
        slow = max(results.values(), key=lambda r: r["seconds"], default={"seconds": 0, "title": "-"})
        out.append(RuleResult(f"no run longer than {contract.max_seconds:g} s",
                              slow["seconds"] <= contract.max_seconds, f"{slow['title']}: {slow['seconds']:g} s"))
    if contract.max_wasted_calls is not None:
        n = report.get("wasted_calls", 0)
        out.append(RuleResult(f"at most {contract.max_wasted_calls} wasted calls", n <= contract.max_wasted_calls,
                              f"{n} wasted"))
    out += [_waiver_result(w, results.get(w.scenario), today) for w in contract.waivers]
    return out


def _must_pass(names: list[str], results: dict[str, Any], allowed: set[str]) -> RuleResult:
    bad = []
    for name in names:
        r = results.get(name)
        if name in allowed or (r and r["passed"]):
            continue
        why = "did not run" if r is None else "was not triggered" if r["verdict"] == "NOT_TRIGGERED" else "failed"
        bad.append(f"{name} {why}")
    return RuleResult(f"must pass: {', '.join(names)}", not bad, ", ".join(bad) or "all passed")


def _waiver_result(w: Waiver, result: dict[str, Any] | None, today: dt.date) -> RuleResult:
    passes = bool(result and result["passed"])
    if w.until < today and not passes:
        return RuleResult(f"allowed failure: {w.scenario}", False, f"the exception ended on {w.until} ({w.reason})")
    note = "passes now, so this exception can be removed" if passes else f"until {w.until} ({w.reason})"
    return RuleResult(f"allowed failure: {w.scenario}", True, note)


def verdict(file: str, results: list[RuleResult]) -> dict[str, Any]:
    """What goes into the JSON report, for the pull request comment."""
    return {"file": file, "ok": all(r.ok for r in results), "results": [asdict(r) for r in results]}


# --------------------------------------------------------------------------- a first file

TEMPLATE = """# The resilience rules of this project. Check them with: chaosllm check
version: 1

app: {app}
{expect}timeout: 60          # seconds before one run counts as hung
scenarios: all       # all, quick, or a list (see: chaosllm list)

# Web tools and document search your app uses: the variable your app reads, and the real address.
# tools:
#   WEATHER_URL: https://api.example.com
# search:
#   QDRANT_URL: http://localhost:6333
# mcp:                # MCP servers behind a web address
#   WEATHER_MCP_URL: http://localhost:8000/mcp

# Answer from a recording of a real run (make it with: chaosllm record "..." -o agent.recording.json)
# replay: agent.recording.json

rules:
  min_score: {score}
  must_pass: [rate_limit_burst, hang]
  never: [hung]
  # max_seconds: 60
  # max_wasted_calls: 60
  # allow:             # a failure you accept for now
  #   - scenario: model_retired
  #     reason: only one model until the new account is ready
  #     until: {until}
"""


def template(app: str, expect: str, min_score: float, today: dt.date | None = None) -> str:
    def quoted(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"  # YAML single quotes: nothing else needs escaping
    until = (today or dt.date.today()) + dt.timedelta(days=60)
    return TEMPLATE.format(app=quoted(app), expect=f"expect: {quoted(expect)}\n" if expect else "",
                           score=f"{min_score:g}", until=until)
