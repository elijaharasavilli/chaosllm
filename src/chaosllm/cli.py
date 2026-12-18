"""Command line: chaosllm run | scan | fix | cost | list | serve | init | mcp | pr-comment."""

from __future__ import annotations

import argparse
import sys
import time

from . import __version__
from . import badge as B
from . import report as R
from .initcmd import init as init_workflow
from .proxy import ChaosProxy
from .runner import ScenarioResult, run_command
from .scenarios import QUICK_SET, SCENARIOS, Options, resolve


def _utf8_console() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _options(a: argparse.Namespace) -> Options:
    return Options(hang_seconds=a.hang_seconds, slow_seconds=a.slow_seconds, retry_after=a.retry_after, seed=a.seed)


def cmd_run(a: argparse.Namespace) -> int:
    try:
        picked = resolve(a.scenarios)
    except KeyError as e:
        print(f"error: {e.args[0]}", file=sys.stderr)
        return 2
    if a.mode == "passthrough" and not a.upstream:
        print("error: --mode passthrough needs --upstream (e.g. https://api.openai.com/v1)", file=sys.stderr)
        return 2
    color = R._color_ok()
    plus = " (+ MCP ones if your app uses chaosllm mcp)" if a.scenarios in ("all", "quick") else ""
    print(R._c(f"ChaosLLM {__version__}", "1", color) + f"  ·  {len(picked)} scenarios{plus}  ·  mode {a.mode}"
          f"  ·  timeout {a.timeout:g}s each")
    print(f"Target: {a.command}\n")

    def progress(name: str, res: ScenarioResult | None) -> None:
        if res is None:
            if not color:
                return
            label = "baseline (no chaos)" if name == "baseline" else SCENARIOS[name].title
            print(R._c(f"  … {label}", "90", color), end="\r", flush=True)
            return
        if color:
            print(" " * 70, end="\r")
        if name == "baseline":
            ok = res.verdict == "RECOVERED"
            print(R._c(f"{'✔' if ok else '✘'} baseline: app works through the proxy" if ok else
                       "✘ baseline failed", "32" if ok else "31", color))
            if ok:
                print()
            return
        print(R.line(res, color))

    try:
        # Keywords stay keywords, so 'all' and 'quick' can add the MCP scenarios when the app uses MCP.
        which = a.scenarios if a.scenarios in ("all", "quick", "mcp", "everything") else [s.name for s in picked]
        rep = run_command(a.command, which, mode=a.mode, upstream=a.upstream,
                          timeout=a.timeout, env=a.env, expect_output=a.expect, options=_options(a),
                          cwd=a.cwd, skip_baseline=a.no_baseline, on_progress=progress, shell=a.shell)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped.")
        return 130

    text = R.to_text(rep, color)
    # results were already printed live; print only the summary part
    summary = text.split("\n")
    if not rep.aborted:
        summary = summary[len(rep.results):]
    print("\n".join(summary).strip("\n"))
    for path in a.report or []:
        try:
            R.write(rep, path)
            print(f"report written: {path}")
        except (OSError, ValueError) as e:
            print(f"could not write report {path}: {e}", file=sys.stderr)
    for path in a.badge or []:
        try:
            B.write(rep, path)
            print(f"badge written: {path}")
        except (OSError, ValueError) as e:
            print(f"could not write badge {path}: {e}", file=sys.stderr)
    if rep.aborted:
        return 2
    return 1 if rep.score < a.fail_under else 0


def cmd_init(a: argparse.Namespace) -> int:
    try:
        files = init_workflow(a.command, a.fail_under, a.expect, a.dir, a.force)
    except (FileExistsError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for f in files:
        print(f"created {f}")
    print("\nNext: commit it and push. Every push will now be chaos-tested.\n"
          "To check by hand first, run:\n"
          f'  chaosllm run "{a.command}" --fail-under {a.fail_under:g}')
    return 0


def cmd_list(a: argparse.Namespace) -> int:
    llm = [s for s in SCENARIOS.values() if s.layer == "llm"]
    mcp = [s for s in SCENARIOS.values() if s.layer == "mcp"]
    print(f"{len(llm)} AI API scenarios  (quick set: {', '.join(QUICK_SET)})\n")
    for s in llm:
        print(f"{s.name:<22} expect {s.expect:<9} {s.what}")
    print(f"\n{len(mcp)} MCP tool scenarios  (added automatically when your app uses 'chaosllm mcp'; "
          "or -s mcp)\n")
    for s in mcp:
        print(f"{s.name:<22} expect {s.expect:<9} {s.what}")
    return 0


def cmd_pr_comment(a: argparse.Namespace) -> int:
    from .prcomment import main as pr_main
    return pr_main(a.report)


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_proxy import main as mcp_main
    server = list(a.server)
    if server and server[0] == "--":
        server = server[1:]
    return mcp_main(server, a.scenario)


def cmd_serve(a: argparse.Namespace) -> int:
    faults = []
    try:
        for s in resolve(a.scenario):
            faults += s.faults(_options(a))
    except KeyError as e:
        print(f"error: {e.args[0]}", file=sys.stderr)
        return 2
    try:
        proxy = ChaosProxy(faults, mode=a.mode, upstream=a.upstream, port=a.port).start()
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"ChaosLLM proxy on {proxy.url}  (mode {a.mode}; Ctrl+C to stop)")
    print(f"Live dashboard:      {proxy.dashboard_url}")
    if a.open:
        import webbrowser
        webbrowser.open(proxy.dashboard_url)
    for f in faults:
        print(f"  fault: {f.describe()}")
    print("\nPoint your app at it, then use it normally:")
    print(f"  OpenAI / Responses:  OPENAI_BASE_URL={proxy.url}")
    print(f"  Claude:              ANTHROPIC_BASE_URL={proxy.root_url}")
    print(f"  Gemini:              GOOGLE_GEMINI_BASE_URL={proxy.root_url}")
    print(f"  Azure OpenAI:        AZURE_OPENAI_ENDPOINT={proxy.root_url}\n")
    seen = 0
    try:
        while True:
            time.sleep(0.2)
            recs = list(proxy.records)
            for r in recs[seen:]:
                tag = f"  ← {r.fault}" if r.fault else ""
                print(f"#{r.n:<3} {r.api:<9} {r.model or '-':<26} {r.outcome:<10} {r.finished - r.started:6.2f}s{tag}")
            seen = len(recs)
    except KeyboardInterrupt:
        st = proxy.stats()
        print(f"\n{st.requests} requests, {st.faults_injected} faults injected.")
    finally:
        proxy.stop()
    return 0


def _print_findings(findings, color: bool) -> None:
    for f in findings:
        mark = R._c("✔ confirmed", "31", color) if f.confirmed_by else R._c(f.confidence, "90", color)
        where = f"{f.file}:{f.line}"
        print(f"{R._c(f.severity.upper(), '31' if f.severity == 'high' else '33', color):<6} {where:<40} "
              f"{f.title}  [{mark}]")
        print(f"       {f.message}")


def cmd_scan(a: argparse.Namespace) -> int:
    import json as _json

    from .fix import scan_path
    findings = scan_path(a.path, include_tests=a.include_tests, include_examples=a.include_examples)
    if a.json:
        print(_json.dumps([f.to_dict() for f in findings], indent=2))
        return 1 if findings and a.fail_on_findings else 0
    color = R._color_ok()
    print(R._c(f"ChaosLLM {__version__} scan", "1", color) + f"  ·  {a.path}\n")
    if not findings:
        print("No fragile AI-call patterns found. Run `chaosllm run` to test the behaviour too.")
        return 0
    _print_findings(findings, color)
    high = sum(1 for f in findings if f.severity == "high")
    print(f"\n{len(findings)} finding(s), {high} high. Next: `chaosllm fix {a.path}` writes a fix prompt for each.")
    return 1 if a.fail_on_findings else 0


def cmd_fix(a: argparse.Namespace) -> int:
    from .fix import all_prompts_markdown, failures_from_report, link, rank, scan_path
    from .fix.prompts import load_report
    color = R._color_ok()
    findings = scan_path(a.path, include_tests=a.include_tests, include_examples=a.include_examples)
    unexplained = []
    if a.report:
        try:
            unexplained = link(findings, failures_from_report(load_report(a.report)), a.app)
        except (OSError, ValueError) as e:
            print(f"error: could not read report {a.report}: {e}", file=sys.stderr)
            return 2
    findings = rank(findings)
    if a.confirmed_only:
        findings = [f for f in findings if f.confirmed_by]
    text = all_prompts_markdown(findings, unexplained, project=a.project or "this project",
                                app_command=a.app, test_command=a.test)
    try:
        with open(a.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        if a.html:
            from .fix.html import to_html
            with open(a.html, "w", encoding="utf-8") as fh:
                fh.write(to_html(findings, unexplained, a.project or "this project", a.app, a.test))
    except OSError as e:
        print(f"error: could not write: {e}", file=sys.stderr)
        return 2
    print(R._c(f"ChaosLLM {__version__} fix", "1", color) + f"  ·  {a.path}\n")
    _print_findings(findings, color)
    for u in unexplained:
        print(f"{R._c('FAIL', '31', color):<6} {u.title:<40} {u.verdict} (no code pattern found: the prompt asks "
              "the agent to locate it)")
    total = len(findings) + len(unexplained)
    print(f"\n{total} fix prompt(s) written to {a.output}. Paste one at a time into your coding agent;")
    print("each prompt ends with the checks the agent must run before it is done.")
    if a.html:
        print(f"page with Copy buttons: {a.html}")
    if not a.apply:
        return 0
    return _auto_fix(a, findings, color)


def _auto_fix(a: argparse.Namespace, findings, color: bool) -> int:
    from pathlib import Path

    from .fix.llm import FixModelError, chat, config_from
    from .fix.patcher import fix_finding, write_outputs
    from .fix.prompts import load_report
    try:
        cfg = config_from(a.provider, a.model, a.base_url, a.api_key_env)
    except FixModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    root = Path(a.path)
    if not root.is_dir():
        print("error: --apply needs a project folder", file=sys.stderr)
        return 2
    picked = [f for f in findings if not a.only or f.rule in a.only.split(",")][: a.limit]
    if not picked:
        print("Nothing to fix automatically.")
        return 0
    before = load_report(a.report) if a.report else None
    print(f"\nFixing {len(picked)} finding(s) with {cfg.name} ({', '.join(cfg.models) or '?'}); every fix is "
          "tested in a throwaway copy, your files are not touched.\n")

    def chaos_for(f):
        if not (a.app and before and f.confirmed_by):
            return None
        scen = [s for s in f.scenarios if s in f.confirmed_by] or f.scenarios

        def run(box):
            env = [f"PYTHONPATH={box.env()['PYTHONPATH']}"]
            return run_command(a.app, scen, timeout=a.timeout, cwd=str(box.path), env=env).to_dict()
        return run

    ok = 0
    for f in picked:
        print(f"→ {f.file}:{f.line}  {f.title}")
        res = fix_finding(root, f, lambda m: chat(cfg, m), test_command=a.test or "python -m pytest -q",
                          max_attempts=a.max_attempts, chaos=chaos_for(f), before=before)
        for at in res.attempts:
            mark = R._c("✔", "32", color) if at.ok else R._c("✘", "31", color)
            print(f"   {mark} attempt {at.number}: {at.stage}: {at.message.splitlines()[0][:150]}")
        if res.ok:
            path = write_outputs(res, a.out)
            ok += 1
            print(R._c(f"   verified fix: {path}  (apply with: git apply {path})", "32", color))
    u = cfg.usage
    print(f"\n{ok}/{len(picked)} verified fix(es) in {a.out}. Model calls: {u['calls']}, tokens: "
          f"{u['prompt_tokens']} in / {u['completion_tokens']} out.")
    print("Read each patch and its .PR.md before you use it.")
    return 0 if ok else 1


def cmd_cost(a: argparse.Namespace) -> int:
    from .fix.cost import Assumptions, estimate, to_markdown
    from .fix.prompts import load_report
    try:
        rep = load_report(a.report)
    except (OSError, ValueError) as e:
        print(f"error: could not read report {a.report}: {e}", file=sys.stderr)
        return 2
    asm = Assumptions(a.tasks_per_day, a.incident_rate, a.cost_per_call, a.hang_seconds)
    print(to_markdown(estimate(rep, asm), asm))
    return 0


def cmd_verify(a: argparse.Namespace) -> int:
    import json as _json

    from .fix.prompts import load_report
    from .fix.verify import compare, evidence_markdown, run_tests
    color = R._color_ok()
    try:
        before = load_report(a.before)
    except (OSError, ValueError) as e:
        print(f"error: could not read report {a.before}: {e}", file=sys.stderr)
        return 2
    names = a.scenarios or ",".join(r["name"] for r in before.get("results", [])
                                    if r.get("verdict") != "NOT_TRIGGERED")
    if not names:
        print("error: the report has no scenarios to check again", file=sys.stderr)
        return 2
    print(R._c(f"ChaosLLM {__version__} verify", "1", color) + f"  ·  {a.app}\n")
    tests = None
    if a.test:
        print(f"Running tests: {a.test} ...")
        tests = run_tests(a.test, cwd=a.cwd)
        print(R._c("✔ tests pass" if tests.passed else "✘ tests fail", "32" if tests.passed else "31", color)
              + f"  ({tests.seconds:.0f} s)")
        if not tests.passed:
            print(tests.tail[-800:])
    print(f"Running chaos scenarios again: {names}")
    try:
        after_rep = run_command(a.app, names.split(","), timeout=a.timeout, cwd=a.cwd, shell=a.shell,
                                expect_output=a.expect, env=a.env)
    except (ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    after = after_rep.to_dict()
    if a.output:
        with open(a.output, "w", encoding="utf-8") as fh:
            fh.write(_json.dumps(after, indent=2, ensure_ascii=False))
    v = compare(before, after, tests)
    print()
    for c in v.changes:
        col = {"fixed": "32", "regressed": "31", "still failing": "33"}.get(c.kind, "90")
        print(f"{R._c(c.kind.upper(), col, color):<14} {c.title:<32} {c.before} → {c.after}")
    print(f"\nScore {v.score_before:g} → {v.score_after:g}.  " +
          R._c(("✔ " if v.ok else "✘ ") + v.reason, "32" if v.ok else "31", color))
    if a.evidence:
        with open(a.evidence, "w", encoding="utf-8") as fh:
            fh.write(evidence_markdown(v, a.app))
        print(f"evidence for the pull request written: {a.evidence}")
    return 0 if v.ok else 1


def cmd_bench(a: argparse.Namespace) -> int:
    from .fix import bench as Bm
    from .fix.llm import FixModelError, chat, config_from
    if a.list:
        for c in Bm.CASES:
            print(f"{c.name:<28} {c.rule}")
        return 0
    try:
        cfg = config_from(a.provider, a.model, a.base_url, a.api_key_env)
    except FixModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    names = a.cases.split(",") if a.cases else None
    unknown = set(names or []) - {c.name for c in Bm.CASES}
    if unknown:
        print(f"error: unknown case(s): {', '.join(sorted(unknown))} (see chaosllm bench --list)", file=sys.stderr)
        return 2
    label = f"{cfg.name}: {cfg.models[0] if cfg.models else '?'}"
    print(f"ResilienceBench with {label}  ·  {len(names or Bm.CASES)} case(s)\n")
    color = R._color_ok()

    def show(r):
        mark = R._c("✔ correct", "32", color) if r.correct else (
            R._c("verified, hidden check failed", "33", color) if r.verified else R._c("✘ not fixed", "31", color))
        print(f"{r.name:<28} {mark}  ({r.attempts} attempt(s), {r.seconds:g} s) {r.note}")

    rep = Bm.run_bench(lambda m: chat(cfg, m), label, names, a.max_attempts, cfg.usage, show)
    rep.tokens_in, rep.tokens_out = cfg.usage["prompt_tokens"], cfg.usage["completion_tokens"]
    md = Bm.to_markdown(rep)
    print("\n" + md)
    for path in a.output or []:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(Bm.to_json(rep) if path.endswith(".json") else md)
        print(f"written: {path}")
    return 0


def cmd_agent(a: argparse.Namespace) -> int:
    from .fix.agent_server import main as agent_main
    return agent_main()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="chaosllm", description="Chaos testing for LLM apps and AI agents.")
    p.add_argument("--version", action="version", version=f"chaosllm {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--mode", choices=["mock", "passthrough"], default="mock",
                        help="mock = built-in fake LLM (free, default); passthrough = forward to a real API")
        sp.add_argument("--upstream", help="real API base URL for passthrough, e.g. https://api.openai.com/v1")
        sp.add_argument("--hang-seconds", type=float, default=300.0, help="how long a hung call stays silent")
        sp.add_argument("--slow-seconds", type=float, default=4.0, help="extra latency in slow_model")
        sp.add_argument("--retry-after", type=float, default=1.0, help="Retry-After seconds sent with 429s")
        sp.add_argument("--seed", type=int, default=7, help="seed for chaos_monkey randomness")

    r = sub.add_parser("run", help="run your app under each scenario and score it")
    r.add_argument("command", help='how to start your app, e.g. "python agent.py"')
    r.add_argument("-s", "--scenarios", default="all", help="all | quick | mcp | everything | comma list (see 'chaosllm list')")
    r.add_argument("-t", "--timeout", type=float, default=60.0, help="seconds before a run counts as hung")
    r.add_argument("-e", "--env", action="append", default=[],
                   help="extra env var for your app; {url} becomes the proxy URL, e.g. -e MY_BASE_URL={url}")
    r.add_argument("--expect", help="regex the app's stdout must contain for a run to count as recovered")
    r.add_argument("-o", "--report", action="append", help="write report (.html, .md or .json); repeatable")
    r.add_argument("--fail-under", type=float, default=0.0, help="exit 1 if the score is below this (for CI)")
    r.add_argument("--badge", action="append",
                   help="write a score badge (.svg, or .json for shields.io); repeatable")
    r.add_argument("--cwd", help="working directory for the app")
    r.add_argument("--no-baseline", action="store_true", help="skip the no-chaos sanity run")
    r.add_argument("--shell", action="store_true",
                   help="run the command through your shell (only needed for pipes, && or redirects)")
    common(r)
    r.set_defaults(fn=cmd_run)

    ini = sub.add_parser("init", help="add a GitHub workflow that chaos-tests your app on every push")
    ini.add_argument("--command", default="python agent.py", help='how to start your app, e.g. "python agent.py"')
    ini.add_argument("--fail-under", type=float, default=70.0, help="fail the build below this score")
    ini.add_argument("--expect", default="", help="regex the app's output must contain")
    ini.add_argument("--dir", default=".", help="project folder (default: current folder)")
    ini.add_argument("--force", action="store_true", help="overwrite an existing workflow")
    ini.set_defaults(fn=cmd_init)

    mc = sub.add_parser("mcp", help="wrap an MCP server so ChaosLLM can break its tool calls",
                        description="Start your MCP server through ChaosLLM: chaosllm mcp -- python my_server.py. "
                                    "It passes everything through until 'chaosllm run' turns on an MCP scenario.")
    mc.add_argument("--scenario", help="force one MCP scenario by hand (normally set by 'chaosllm run')")
    mc.add_argument("server", nargs=argparse.REMAINDER, help="your MCP server command, after --")
    mc.set_defaults(fn=cmd_mcp)

    pc = sub.add_parser("pr-comment", help="post the score on the GitHub pull request (used by the Action)")
    pc.add_argument("report", help="the JSON report from 'chaosllm run -o chaos-report.json'")
    pc.set_defaults(fn=cmd_pr_comment)

    sc = sub.add_parser("scan", help="find fragile AI-call code (no timeout, unchecked choices[0], ...)")
    sc.add_argument("path", nargs="?", default=".", help="project folder or .py file (default: .)")
    sc.add_argument("--include-tests", action="store_true", help="also scan test files")
    sc.add_argument("--include-examples", action="store_true",
                    help="also scan examples/, docs/, scripts/ and similar folders")
    sc.add_argument("--json", action="store_true", help="print findings as JSON")
    sc.add_argument("--fail-on-findings", action="store_true", help="exit 1 if anything is found (for CI)")
    sc.set_defaults(fn=cmd_scan)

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
    fx.set_defaults(fn=cmd_fix)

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
    ve.add_argument("--cwd", help="working directory for the app and the tests")
    ve.add_argument("--shell", action="store_true", help="run the app through your shell")
    ve.add_argument("-o", "--output", help="write the new JSON report here")
    ve.add_argument("--evidence", help="write the before/after table for the pull request (.md)")
    ve.set_defaults(fn=cmd_verify)

    co = sub.add_parser("cost", help="estimate what the failing scenarios would cost in production")
    co.add_argument("report", help="JSON report from 'chaosllm run -o report.json'")
    co.add_argument("--tasks-per-day", type=float, default=1000.0)
    co.add_argument("--incident-rate", type=float, default=0.01, help="share of tasks hitting each failure")
    co.add_argument("--cost-per-call", type=float, default=0.002, help="USD per AI call")
    co.add_argument("--hang-seconds", type=float, default=600.0,
                    help="how long a real hang lasts without a timeout (OpenAI/Anthropic SDK default: 600)")
    co.set_defaults(fn=cmd_cost)

    ag = sub.add_parser("agent", help="MCP server for coding agents (Claude Code, Cursor...): scan, chaos_run, "
                        "fix_prompts, verify",
                        description="Speaks MCP over stdio. Example: claude mcp add chaosllm -- chaosllm agent")
    ag.set_defaults(fn=cmd_agent)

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
    be.add_argument("-o", "--output", action="append", help="write results (.md or .json); repeatable")
    be.set_defaults(fn=cmd_bench)

    ls = sub.add_parser("list", help="show all scenarios")
    ls.set_defaults(fn=cmd_list)

    sv = sub.add_parser("serve", help="run the chaos proxy by hand and watch requests live")
    sv.add_argument("-s", "--scenario", default="rate_limit_burst", help="scenario name(s), comma separated")
    sv.add_argument("-p", "--port", type=int, default=8900)
    sv.add_argument("--open", action="store_true", help="open the live dashboard in your browser")
    common(sv)
    sv.set_defaults(fn=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

