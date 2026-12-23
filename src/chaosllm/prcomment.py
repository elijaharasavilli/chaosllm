"""Post the resilience score as one pull request comment, updated on every push, with the change shown.

Used by the GitHub Action (`chaosllm pr-comment chaos-report.json`). It needs GITHUB_TOKEN with
`pull-requests: write`. If posting fails (a pull request from a fork has a read-only token), it prints
a warning and the job still passes or fails on the score alone.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from .report import _rules_markdown

MARKER = "<!-- chaosllm-score:{score} -->"
_MARKER_RE = re.compile(r"<!-- chaosllm-score:([0-9.]+|none) -->")


def previous_score(body: str) -> float | None:
    m = _MARKER_RE.search(body or "")
    if not m or m.group(1) == "none":
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _num(x: float) -> str:
    return f"{x:g}"


def _change(score: float, previous: float | None) -> str:
    if previous is None:
        return ""
    diff = round(score - previous, 1)
    if diff > 0:
        return f"  ·  up {_num(diff)} from {_num(previous)} ⬆️"
    if diff < 0:
        return f"  ·  down {_num(-diff)} from {_num(previous)} ⬇️"
    return "  ·  no change"


def _facts(rep: dict[str, Any], counted: list[dict[str, Any]]) -> str:
    passed = sum(1 for r in counted if r.get("passed"))
    facts = [f"{passed}/{len(counted)} scenarios passed"]
    if rep.get("total_calls"):
        facts.append(f"{rep['total_calls']} AI calls, {rep.get('wasted_calls', 0)} wasted")
    if rep.get("tool_calls"):
        facts.append(f"{rep['tool_calls']} MCP tool calls, {rep.get('tool_wasted', 0)} wasted")
    if rep.get("web_calls"):
        facts.append(f"{rep['web_calls']} web tool calls, {rep.get('web_wasted', 0)} wasted")
    return "  ·  ".join(facts)


def _failed_table(failed: list[dict[str, Any]]) -> list[str]:
    if not failed:
        return ["", "Every scenario passed. 🎉"]
    lines = ["", "| Failed scenario | Result | How to fix |", "|---|---|---|"]
    for r in failed:
        fix = str(r.get("fix", "")).replace("|", "\\|")
        lines.append(f"| {r.get('title')} | {str(r.get('verdict', '')).lower().replace('_', ' ')} | {fix} |")
    return lines


def build(rep: dict[str, Any], previous: float | None = None, run_url: str | None = None) -> str:
    """Markdown for the comment. `rep` is the JSON report (Report.to_dict())."""
    if rep.get("aborted"):
        lines = [MARKER.format(score="none"), "### ChaosLLM: the app failed before any chaos ❌", "",
                 str(rep["aborted"])]
        if run_url:
            lines += ["", f"[Open the run]({run_url})"]
        return "\n".join(lines) + "\n"
    score, grade = float(rep.get("score", 0)), rep.get("grade", "-")
    icon = "✅" if grade in ("A", "B") else "⚠️" if grade == "C" else "❌"
    head = f"### ChaosLLM resilience score: **{_num(score)}/100 ({grade})** {icon}" + _change(score, previous)
    counted = [r for r in rep.get("results") or [] if r.get("verdict") != "NOT_TRIGGERED"]
    lines = [MARKER.format(score=_num(score)), head, "", _facts(rep, counted)]
    lines += _failed_table([r for r in counted if not r.get("passed")])
    lines += _rules_markdown(rep.get("rules"))
    if run_url:
        lines += ["", f"[Full report in the job summary]({run_url})"]
    return "\n".join(lines) + "\n"


def post(body_md: str, *, token: str, repo: str, pr: int, api: str = "https://api.github.com",
         client: httpx.Client | None = None) -> str:
    """Create the comment, or update ours if it is already there. Returns 'created' or 'updated'."""
    own = client is None
    client = client or httpx.Client(timeout=30)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    base = api.rstrip("/")
    try:
        existing = None
        for page in range(1, 11):  # up to 1000 comments
            r = client.get(f"{base}/repos/{repo}/issues/{pr}/comments", headers=headers,
                           params={"per_page": 100, "page": page})
            r.raise_for_status()
            batch = r.json()
            for c in batch:
                if _MARKER_RE.search(c.get("body") or ""):
                    existing = c
            if len(batch) < 100:
                break
        if existing:
            r = client.patch(f"{base}/repos/{repo}/issues/comments/{existing['id']}", headers=headers,
                             json={"body": body_md})
            r.raise_for_status()
            return "updated"
        r = client.post(f"{base}/repos/{repo}/issues/{pr}/comments", headers=headers, json={"body": body_md})
        r.raise_for_status()
        return "created"
    finally:
        if own:
            client.close()


def find_previous(*, token: str, repo: str, pr: int, api: str, client: httpx.Client) -> float | None:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    r = client.get(f"{api.rstrip('/')}/repos/{repo}/issues/{pr}/comments", headers=headers,
                   params={"per_page": 100})
    r.raise_for_status()
    for c in r.json():
        s = previous_score(c.get("body") or "")
        if s is not None:
            return s
    return None


def main(report_path: str) -> int:
    """Entry point for `chaosllm pr-comment`. Never fails the job: problems become warnings."""
    def warn(msg: str) -> int:
        print(f"::warning::ChaosLLM PR comment skipped: {msg}")
        return 0

    try:
        with open(report_path, encoding="utf-8") as f:
            rep = json.load(f)
    except (OSError, ValueError) as e:
        return warn(f"could not read {report_path}: {e}")
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not (token and repo and event_path):
        return warn("not running in a GitHub pull request (GITHUB_TOKEN, GITHUB_REPOSITORY or the event is missing)")
    try:
        with open(event_path, encoding="utf-8") as f:
            pr = int((json.load(f).get("pull_request") or {})["number"])
    except (OSError, ValueError, KeyError, TypeError):
        return warn("this run is not for a pull request")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    server, run_id = os.environ.get("GITHUB_SERVER_URL", "https://github.com"), os.environ.get("GITHUB_RUN_ID")
    run_url = f"{server}/{repo}/actions/runs/{run_id}" if run_id else None
    try:
        with httpx.Client(timeout=30) as client:
            prev = find_previous(token=token, repo=repo, pr=pr, api=api, client=client)
            what = post(build(rep, prev, run_url), token=token, repo=repo, pr=pr, api=api, client=client)
    except httpx.HTTPStatusError as e:
        hint = " Give the workflow 'permissions: pull-requests: write'." if e.response.status_code in (401, 403) else ""
        return warn(f"GitHub answered {e.response.status_code}.{hint}")
    except httpx.HTTPError as e:
        return warn(f"could not reach GitHub: {e}")
    print(f"ChaosLLM PR comment {what}.")
    return 0
