"""The command line's arguments: one small function per command. The commands themselves are in cli.py."""

from __future__ import annotations

import argparse

from . import __version__


def _tool_options(sp: argparse.ArgumentParser) -> None:
    """Web tools and document search: --tool and --search."""
    sp.add_argument("--tool", action="append", default=[], metavar="NAME=URL",
                    help="also break a web tool: the env var your app reads and the real address, "
                         "e.g. --tool WEATHER_URL=https://api.example.com; repeatable")
    sp.add_argument("--search", action="append", default=[], metavar="NAME=URL",
                    help="the same for a document search or vector database, e.g. --search QDRANT_URL=http://localhost:6333")
    sp.add_argument("--mcp", action="append", default=[], metavar="NAME=URL",
                    help="the same for an MCP server behind a web address, e.g. --mcp WEATHER_MCP_URL=http://localhost:8000/mcp")


def _proxy_options(sp: argparse.ArgumentParser) -> None:
    """Options shared by run and serve: how the fake or real API behaves."""
    sp.add_argument("--mode", choices=["mock", "passthrough"], default="mock",
                    help="mock = built-in fake LLM (free, default); passthrough = forward to a real API")
    sp.add_argument("--upstream", help="real API base URL for passthrough, e.g. https://api.openai.com/v1")
    sp.add_argument("--hang-seconds", type=float, default=300.0, help="how long a hung call stays silent")
    sp.add_argument("--slow-seconds", type=float, default=4.0, help="extra latency in slow_model")
    sp.add_argument("--retry-after", type=float, default=1.0, help="Retry-After seconds sent with 429s")
    sp.add_argument("--seed", type=int, default=7, help="seed for chaos_monkey randomness")


def _add_run(sub) -> None:
    r = sub.add_parser("run", help="run your app under each scenario and score it")
    r.add_argument("command", help='how to start your app, e.g. "python agent.py"')
    r.add_argument("-s", "--scenarios", default="all", help="all | quick | mcp | web | rag | everything | comma list (see 'chaosllm list')")
    r.add_argument("-t", "--timeout", type=float, default=60.0, help="seconds before a run counts as hung")
    r.add_argument("-e", "--env", action="append", default=[],
                   help="extra env var for your app; {url} becomes the proxy URL, e.g. -e MY_BASE_URL={url}")
    r.add_argument("--expect", help="regex the app's stdout must contain for a run to count as recovered")
    _tool_options(r)
    r.add_argument("--replay", metavar="FILE", help="answer from a recording made with 'chaosllm record'")
    r.add_argument("-o", "--report", action="append", help="write report (.html, .md or .json); repeatable")
    r.add_argument("--fail-under", type=float, default=0.0, help="exit 1 if the score is below this (for CI)")
    r.add_argument("--badge", action="append",
                   help="write a score badge (.svg, or .json for shields.io); repeatable")
    r.add_argument("--cwd", help="working directory for the app")
    r.add_argument("--no-baseline", action="store_true", help="skip the no-chaos sanity run")
    r.add_argument("--shell", action="store_true",
                   help="run the command through your shell (only needed for pipes, && or redirects)")
    _proxy_options(r)


def _add_record(sub) -> None:
    rc = sub.add_parser("record", help="save one real run, to chaos-test it again later with no key and no cost",
                        description="Runs your app once with no chaos and saves every AI answer, embedding and web "
                                    "tool reply. Your keys are not saved. Then: chaosllm run ... --replay FILE")
    rc.add_argument("command", help='how to start your app, e.g. "python agent.py"')
    rc.add_argument("--upstream", help="the real AI API, e.g. https://api.openai.com/v1 (without it the built-in "
                                       "fake LLM answers, and only your web tools are real)")
    rc.add_argument("-o", "--output", default="agent.recording.json", help="where to save it")
    rc.add_argument("--force", action="store_true", help="overwrite an existing recording")
    _tool_options(rc)
    rc.add_argument("-t", "--timeout", type=float, default=300.0, help="stop after this many seconds")
    rc.add_argument("-e", "--env", action="append", default=[], help="extra env var for your app, like run -e")
    rc.add_argument("--expect", help="regex the app's stdout must contain")
    rc.add_argument("--cwd", help="working directory for the app")
    rc.add_argument("--shell", action="store_true", help="run the command through your shell")


def _add_check(sub) -> None:
    ch = sub.add_parser("check", help="run the app and check it against the rules in chaosllm.yaml (for CI)",
                        description="Exit code 0: every rule is kept. 1: a rule is broken. 2: the run could not start.")
    ch.add_argument("file", nargs="?", default="chaosllm.yaml", help="the rules file (default: chaosllm.yaml)")
    ch.add_argument("-r", "--from-report", help="check an existing JSON report instead of running the app")
    ch.add_argument("-o", "--report", action="append", help="write report (.html, .md or .json); repeatable")
    ch.add_argument("--badge", action="append", help="write a score badge (.svg or .json); repeatable")


def _add_init(sub) -> None:
    ini = sub.add_parser("init", help="add chaosllm.yaml and a GitHub workflow that checks it on every push")
    ini.add_argument("--command", default="python agent.py", help='how to start your app, e.g. "python agent.py"')
    ini.add_argument("--fail-under", type=float, default=70.0, help="fail the build below this score")
    ini.add_argument("--expect", default="", help="regex the app's output must contain")
    ini.add_argument("--dir", default=".", help="project folder (default: current folder)")
    ini.add_argument("--force", action="store_true", help="overwrite existing files")


def _add_mcp(sub) -> None:
    mc = sub.add_parser("mcp", help="wrap an MCP server so ChaosLLM can break its tool calls",
                        description="Start your MCP server through ChaosLLM: chaosllm mcp -- python my_server.py. "
                                    "It passes everything through until 'chaosllm run' turns on an MCP scenario.")
    mc.add_argument("--url", help="the address of an MCP server over HTTP, instead of a command")
    mc.add_argument("--port", type=int, default=0, help="with --url: the local port (default: a free one)")
    mc.add_argument("--scenario", help="force one MCP scenario by hand (normally set by 'chaosllm run')")
    mc.add_argument("server", nargs=argparse.REMAINDER, help="your MCP server command, after --")


def _add_pr_comment(sub) -> None:
    pc = sub.add_parser("pr-comment", help="post the score on the GitHub pull request (used by the Action)")
    pc.add_argument("report", help="the JSON report from 'chaosllm run -o chaos-report.json'")


def _add_scan(sub) -> None:
    sc = sub.add_parser("scan", help="find fragile AI-call code (no timeout, unchecked choices[0], ...)")
    sc.add_argument("path", nargs="?", default=".", help="project folder or .py file (default: .)")
    sc.add_argument("--include-tests", action="store_true", help="also scan test files")
    sc.add_argument("--include-examples", action="store_true",
                    help="also scan examples/, docs/, scripts/ and similar folders")
    sc.add_argument("--json", action="store_true", help="print findings as JSON")
    sc.add_argument("--fail-on-findings", action="store_true", help="exit 1 if anything is found (for CI)")


def _add_fix(sub) -> None:
    fx = sub.add_parser("fix", help="write a fix prompt for every finding and failing scenario",
                        description="Scans the code, links it to a chaos report if given, and writes "
                                    "FIX-PROMPTS.md: one ready-to-paste prompt per problem for your coding agent.")
    fx.add_argument("path", nargs="?", default=".", help="project folder (default: .)")
    fx.add_argument("-r", "--report", help="JSON report from 'chaosllm run -o report.json' (confirms findings)")
    fx.add_argument("--app", help='command that starts the app, e.g. "python agent.py" (used in the checks)')
    fx.add_argument("--test", help='the project\'s test command, e.g. "pytest -q" (used in the checks)')
    fx.add_argument("--project", help="project name used in the prompts")
    fx.add_argument("-o", "--output", default="FIX-PROMPTS.md", help="where to write the prompts")
    fx.add_argument("--html", help="also write a page with a Copy button per prompt, e.g. FIXES.html")
    fx.add_argument("--confirmed-only", action="store_true", help="only findings a chaos run confirmed")
    fx.add_argument("--include-tests", action="store_true", help="also scan test files")
    fx.add_argument("--include-examples", action="store_true",
                    help="also scan examples/, docs/, scripts/ and similar folders")
    fx.add_argument("--prompt-only", action="store_true", help="only write prompts (the default)")
    fx.add_argument("--apply", action="store_true",
                    help="also let a model write each fix, and keep it only if it is proven (needs a model key)")
    fx.add_argument("--provider", choices=["gemini", "groq", "openai", "ollama"],
                    help="fixer model provider (default: the first with a key: GEMINI_API_KEY, GROQ_API_KEY...)")
    fx.add_argument("--model", help="fixer model name (or CHAOSLLM_FIX_MODEL)")
    fx.add_argument("--base-url", help="any OpenAI-compatible API for the fixer (or CHAOSLLM_FIX_BASE_URL)")
    fx.add_argument("--api-key-env", help="name of the env var holding the fixer's key")
    fx.add_argument("--only", help="only these rules, comma separated (e.g. timeout,tool_json)")
    fx.add_argument("--limit", type=int, default=5, help="fix at most this many findings (default 5)")
    fx.add_argument("--max-attempts", type=int, default=3, help="tries per finding (default 3)")
    fx.add_argument("--out", default=".chaosllm/fixes", help="where verified patches go")
    fx.add_argument("-t", "--timeout", type=float, default=60.0, help="seconds before a chaos run counts as hung")


def _add_verify(sub) -> None:
    ve = sub.add_parser("verify", help="prove a fix: run the tests and the chaos scenarios again, compare",
                        description="Runs your tests and the scenarios from an earlier report again. Passes only "
                                    "if the tests pass, a failing scenario now passes and nothing regressed.")
    ve.add_argument("--before", required=True, help="JSON report from before the fix")
    ve.add_argument("--app", required=True, help='command that starts the app, e.g. "python agent.py"')
    ve.add_argument("--test", help='the project\'s test command, e.g. "pytest -q"')
    ve.add_argument("-s", "--scenarios", help="comma list (default: every scenario in the before report)")
    ve.add_argument("-t", "--timeout", type=float, default=60.0, help="seconds before a run counts as hung")
    ve.add_argument("-e", "--env", action="append", default=[], help="extra env var for your app, like run -e")
    ve.add_argument("--expect", help="regex the app's stdout must contain, like run --expect")
    _tool_options(ve)
    ve.add_argument("--replay", metavar="FILE", help="answer from a recording, like run --replay (tools, search and "
                    "replay are taken from the before report when not given)")
    ve.add_argument("--cwd", help="working directory for the app and the tests")
    ve.add_argument("--shell", action="store_true", help="run the app through your shell")
    ve.add_argument("-o", "--output", help="write the new JSON report here")
    ve.add_argument("--evidence", help="write the before/after table for the pull request (.md)")


def _add_cost(sub) -> None:
    co = sub.add_parser("cost", help="estimate what the failing scenarios would cost in production")
    co.add_argument("report", help="JSON report from 'chaosllm run -o report.json'")
    co.add_argument("--tasks-per-day", type=float, default=1000.0)
    co.add_argument("--incident-rate", type=float, default=0.01, help="share of tasks hitting each failure")
    co.add_argument("--cost-per-call", type=float, default=0.002, help="USD per AI call")
    co.add_argument("--hang-seconds", type=float, default=600.0,
                    help="how long a real hang lasts without a timeout (OpenAI/Anthropic SDK default: 600)")


def _add_agent(sub) -> None:
    sub.add_parser("agent", help="MCP server for coding agents (Claude Code, Cursor...): scan, chaos_run, "
                        "fix_prompts, verify",
                        description="Speaks MCP over stdio. Example: claude mcp add chaosllm -- chaosllm agent")


def _add_bench(sub) -> None:
    be = sub.add_parser("bench", help="ResilienceBench: how well a model fixes planted resilience bugs",
                        description="Each case is a small project with one planted bug and a hidden check the "
                                    "fixer never sees. Compare models on the same cases.")
    be.add_argument("--list", action="store_true", help="list the cases")
    be.add_argument("--cases", help="only these cases, comma separated")
    be.add_argument("--provider", choices=["gemini", "groq", "openai", "ollama"])
    be.add_argument("--model")
    be.add_argument("--base-url")
    be.add_argument("--api-key-env")
    be.add_argument("--max-attempts", type=int, default=3)
    be.add_argument("-o", "--output", action="append",
                    help="write results (.md or .json); repeatable. A .md also gets a .json next to it for --resume")
    be.add_argument("--resume", metavar="JSON",
                    help="keep the answered cases of an earlier run (its .json) and run only the skipped ones")
    be.add_argument("--retry-rounds", type=int, default=1,
                    help="how often to try again the cases where the model didn't answer (default 1)")
    be.add_argument("--retry-wait", type=float, default=60.0, help="seconds to wait before trying again (default 60)")


def _add_list(sub) -> None:
    sub.add_parser("list", help="show all scenarios")


def _add_serve(sub) -> None:
    sv = sub.add_parser("serve", help="run the chaos proxy by hand and watch requests live")
    sv.add_argument("-s", "--scenario", default="rate_limit_burst", help="scenario name(s), comma separated")
    sv.add_argument("-p", "--port", type=int, default=8900)
    sv.add_argument("--open", action="store_true", help="open the live dashboard in your browser")
    _proxy_options(sv)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="chaosllm", description="Chaos testing for LLM apps and AI agents.")
    p.add_argument("--version", action="version", version=f"chaosllm {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    for add in (_add_run, _add_record, _add_check, _add_init, _add_mcp, _add_pr_comment, _add_scan, _add_fix, _add_verify,
                _add_cost, _add_agent, _add_bench, _add_list, _add_serve):
        add(sub)
    return p
