"""Command line: chaosllm run | list | serve."""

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

