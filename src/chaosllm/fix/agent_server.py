"""`chaosllm agent`: an MCP server (stdio, no extra dependencies) for coding agents.

Add it to Claude Code, Cursor, Codex or any MCP client, and the agent can run the whole loop itself:
scan → run chaos → read the fix prompt → edit the code → verify → repeat until it passes.

    claude mcp add chaosllm -- chaosllm agent
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from .._version import __version__

PROTOCOL = "2025-06-18"
REPORT_DIR = ".chaosllm"

INSTRUCTIONS = (
    "ChaosLLM finds and proves fixes for how an AI app breaks when its LLM API misbehaves (rate limits, "
    "outages, hangs, empty or broken replies, broken tool calls). Loop: 1) scan the project for fragile "
    "code, 2) chaos_run the app to see real failures (saves a report), 3) fix_prompts for exact "
    "instructions, 4) edit the code and add a regression test, 5) verify against the saved report. Only "
    "call a fix done when verify says 'verified'. Never change unrelated code."
)

TOOLS: list[dict[str, Any]] = [
    {"name": "scan", "description": "Find fragile AI-call code (no timeout, unchecked choices[0], unguarded "
     "tool JSON, endless retries...). Returns findings with file, line, rule and the scenarios that expose it.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "project folder or file (default: current folder)"},
         "include_tests": {"type": "boolean"}, "include_examples": {"type": "boolean"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "chaos_run", "description": "Run the app once per failure scenario through the chaos proxy (a "
     "built-in fake LLM, free) and score how it survives. Saves the JSON report for fix_prompts and verify.",
     "inputSchema": {"type": "object", "required": ["command"], "properties": {
         "command": {"type": "string", "description": "how to start the app, e.g. 'python agent.py'"},
         "scenarios": {"type": "string", "description": "all | quick | web | rag | comma list (default quick)"},
         "timeout": {"type": "number", "description": "seconds before a run counts as hung (default 30)"},
         "tools": {"type": "array", "items": {"type": "string"}, "description": "web tools to break too: "
                   "NAME=https://address, where NAME is the env var the app reads"},
         "mcp": {"type": "array", "items": {"type": "string"}, "description": "MCP servers over HTTP to break, "
                 "as NAME=http://localhost:8000/mcp"},
         "search": {"type": "array", "items": {"type": "string"},
                    "description": "document search or vector database, same form"},
         "replay": {"type": "string", "description": "a recording from 'chaosllm record' to answer from"},
         "cwd": {"type": "string"}, "report": {"type": "string", "description": "where to save the report"}}}},
    {"name": "fix_prompts", "description": "Exact fix instructions for each finding and failing scenario: "
     "where, what's wrong, the known fix, rules, and the checks that prove it.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "report": {"type": "string"},
         "app_command": {"type": "string"}, "test_command": {"type": "string"},
         "confirmed_only": {"type": "boolean"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "verify", "description": "Prove a fix: run the tests and the scenarios from the earlier report "
     "again. 'verified' only if the tests pass, a failing scenario now passes and nothing regressed. Returns "
     "the before/after table for the pull request.",
     "inputSchema": {"type": "object", "required": ["app_command"], "properties": {
         "app_command": {"type": "string"}, "before": {"type": "string"},
         "test_command": {"type": "string"}, "scenarios": {"type": "string"},
         "timeout": {"type": "number"}, "cwd": {"type": "string"}}}},
    {"name": "list_scenarios", "description": "All chaos scenarios with what they do and the expected "
     "behaviour.", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
]


def _report_path(cwd: str | None, given: str | None = None) -> str:
    if given:
        return given
    return str(Path(cwd or ".") / REPORT_DIR / "last-report.json")


def tool_scan(args: dict[str, Any]) -> str:
    from .finders import scan_path
    found = scan_path(args.get("path") or ".", bool(args.get("include_tests")), bool(args.get("include_examples")))
    if not found:
        return "No fragile AI-call patterns found. Next: chaos_run the app to test its behaviour too."
    return json.dumps([f.to_dict() for f in found], indent=1)


def tool_chaos_run(args: dict[str, Any]) -> str:
    from .. import report as R
    from ..runner import run_command
    from ..scenarios import GROUPS
    which = args.get("scenarios") or "quick"
    cwd = args.get("cwd")
    rep = run_command(args["command"], which if which in GROUPS else which.split(","),
                      timeout=float(args.get("timeout") or 30), cwd=cwd, tools=args.get("tools"),
                      search=args.get("search"), mcp=args.get("mcp"), replay=args.get("replay"))
    path = _report_path(cwd, args.get("report"))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    R.write(rep, path)
    return R.to_text(rep, False) + f"\nReport saved: {path} (use it with fix_prompts and verify)."


def tool_fix_prompts(args: dict[str, Any]) -> str:
    from .finders import scan_path
    from .prompts import all_prompts_markdown, failures_from_report, link, load_report, rank
    path = args.get("path") or "."
    findings = scan_path(path)
    report = args.get("report") or _report_path(path if Path(path).is_dir() else None)
    unexplained = []
    if os.path.exists(report):
        unexplained = link(findings, failures_from_report(load_report(report)), args.get("app_command"))
    findings = rank(findings)
    if args.get("confirmed_only"):
        findings = [f for f in findings if f.confirmed_by]
    return all_prompts_markdown(findings, unexplained, app_command=args.get("app_command"),
                                test_command=args.get("test_command"))


def tool_verify(args: dict[str, Any]) -> str:
    from ..runner import run_command
    from .prompts import load_report
    from .verify import compare, evidence_markdown, run_tests
    cwd = args.get("cwd")
    before_path = args.get("before") or _report_path(cwd)
    before = load_report(before_path)
    names = args.get("scenarios") or ",".join(r["name"] for r in before.get("results", [])
                                               if r.get("verdict") != "NOT_TRIGGERED")
    tests = run_tests(args["test_command"], cwd=cwd) if args.get("test_command") else None
    after = run_command(args["app_command"], names.split(","), timeout=float(args.get("timeout") or 30),
                        cwd=cwd, **(before.get("setup") or {})).to_dict()
    v = compare(before, after, tests)
    head = ("VERIFIED: " if v.ok else "NOT VERIFIED: ") + v.reason
    tail = f"\n\nTest output (end):\n{tests.tail[-1500:]}" if tests and not tests.passed else ""
    return f"{head}\n\n{evidence_markdown(v, args['app_command'])}{tail}"


def tool_list(_: dict[str, Any]) -> str:
    from ..scenarios import SCENARIOS
    return "\n".join(f"{s.name} ({s.layer}, expect {s.expect}): {s.what} Fix: {s.fix}" for s in SCENARIOS.values())


HANDLERS = {"scan": tool_scan, "chaos_run": tool_chaos_run, "fix_prompts": tool_fix_prompts,
            "verify": tool_verify, "list_scenarios": tool_list}


def handle(msg: dict[str, Any]) -> dict[str, Any] | None:
    """One JSON-RPC message in, one reply out (None for notifications)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None  # notification (e.g. notifications/initialized)

    def ok(result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        asked = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        return ok({"protocolVersion": asked, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "chaosllm", "version": __version__}, "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        fn = HANDLERS.get(name)
        if fn is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name!r}"}}
        try:
            text = fn(args)
            return ok({"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:  # tool errors go back to the agent as text it can act on
            detail = "".join(traceback.format_exception_only(type(e), e)).strip()
            return ok({"content": [{"type": "text", "text": f"{name} failed: {detail}"}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def main() -> int:
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None,
                                            "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = handle(msg) if isinstance(msg, dict) else None
        if reply is not None:
            sys.stdout.buffer.write((json.dumps(reply) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    return 0
