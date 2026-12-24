"""Command line: chaosllm run | record | check | scan | fix | cost | list | serve | init | mcp | pr-comment."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__
from . import badge as B
from . import report as R
from .cli_args import build_parser
from .initcmd import init as init_workflow
from .proxy import ChaosProxy
from .runner import ScenarioResult, run_command
from .scenarios import GROUPS, QUICK_SET, SCENARIOS, Options, resolve


def _utf8_console() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _options(a: argparse.Namespace) -> Options:
    return Options(hang_seconds=a.hang_seconds, slow_seconds=a.slow_seconds, retry_after=a.retry_after, seed=a.seed)


def _run_args_error(a: argparse.Namespace) -> str:
    """The reason the run can't start, or "" if the arguments are fine."""
    if a.mode == "passthrough" and not a.upstream:
        return "--mode passthrough needs --upstream (e.g. https://api.openai.com/v1)"
    if a.mode == "passthrough" and a.replay:
        return "--replay answers from a recording, so it can't be used with --mode passthrough"
    return ""


def _progress_printer(color: bool):
    """Live progress for `chaosllm run`: a fading "…" line while a scenario runs, then its result."""

    def running(name: str) -> None:
        if color:
            label = "baseline (no chaos)" if name == "baseline" else SCENARIOS[name].title
            print(R._c(f"  … {label}", "90", color), end="\r", flush=True)

    def baseline(res: ScenarioResult) -> None:
        ok = res.verdict == "RECOVERED"
        print(R._c("✔ baseline: app works through the proxy" if ok else "✘ baseline failed", "32" if ok else "31", color))
        if ok:
            print()

    def progress(name: str, res: ScenarioResult | None) -> None:
        if res is None:
            running(name)
            return
        if color:
            print(" " * 70, end="\r")
        if name == "baseline":
            baseline(res)
        else:
            print(R.line(res, color))

    return progress


def _write_outputs(rep, a: argparse.Namespace) -> None:
    """--report and --badge files. A file that can't be written is reported, never fatal."""
    for kind, paths, writer in (("report", a.report, R.write), ("badge", a.badge, B.write)):
        for path in paths or []:
            try:
                writer(rep, path)
                print(f"{kind} written: {path}")
            except (OSError, ValueError) as e:
                print(f"could not write {kind} {path}: {e}", file=sys.stderr)


def _print_summary(rep, color: bool) -> None:
    # Results were already printed live, so only the summary part is printed here.
    summary = R.to_text(rep, color).split("\n")
    if not rep.aborted:
        summary = summary[len(rep.results):]
    print("\n".join(summary).strip("\n"))


def cmd_run(a: argparse.Namespace) -> int:
    try:
        picked = resolve(a.scenarios)
    except KeyError as e:
        print(f"error: {e.args[0]}", file=sys.stderr)
        return 2
    if problem := _run_args_error(a):
        print(f"error: {problem}", file=sys.stderr)
        return 2
    color = R._color_ok()
    plus = " (+ the ones for the tools your app uses)" if a.scenarios in ("all", "quick") else ""
    mode = f"replay of {a.replay}" if a.replay else a.mode
    print(R._c(f"ChaosLLM {__version__}", "1", color) + f"  ·  {len(picked)} scenarios{plus}  ·  mode {mode}"
          f"  ·  timeout {a.timeout:g}s each")
    print(f"Target: {a.command}\n")
    try:
        # Keywords stay keywords, so 'all' and 'quick' can add the MCP scenarios when the app uses MCP.
        which = a.scenarios if a.scenarios in GROUPS else [s.name for s in picked]
        rep = run_command(a.command, which, mode=a.mode, upstream=a.upstream,
                          timeout=a.timeout, env=a.env, expect_output=a.expect, options=_options(a),
                          cwd=a.cwd, skip_baseline=a.no_baseline, on_progress=_progress_printer(color), shell=a.shell,
                          tools=a.tool, search=a.search, mcp=a.mcp, replay=a.replay)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped.")
        return 130
    _print_summary(rep, color)
    _write_outputs(rep, a)
    if rep.aborted:
        return 2
    return 1 if rep.score < a.fail_under else 0


def cmd_record(a: argparse.Namespace) -> int:
    from .runner import RunConfig, record_command
    if os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} already exists (use --force to record it again)", file=sys.stderr)
        return 2
    cfg = RunConfig(mode="passthrough" if a.upstream else "mock", upstream=a.upstream, timeout=a.timeout, env=a.env,
                    expect_output=a.expect, cwd=a.cwd, shell=a.shell, tools=a.tool, search=a.search, mcp=a.mcp)
    print(f"Recording one run of: {a.command}  ({a.upstream or 'built-in fake LLM'})\n")
    try:
        rec, result, problem = record_command(a.command, cfg)
        if not problem:
            rec.save(a.output)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if problem:
        print(f"Not saved. {problem.replace('so the scenarios were skipped', 'so there is nothing to record')}",
              file=sys.stderr)
        print(result.stderr_tail or result.stdout_tail or result.error, file=sys.stderr)
        return 2
    parts = [f"{len(rec.llm)} AI answer(s)"]
    parts += [f"{len(rec.embeddings)} embedding(s)"] * bool(rec.embeddings)
    parts += [f"{len(rec.http)} web tool call(s) to {', '.join(rec.tools)}"] * bool(rec.http)
    print(f"Saved {a.output}: {', '.join(parts)}.")
    print("API keys are not in it, but your prompts and answers are. Read it before you commit it.\n")
    print(f'Next:  chaosllm run "{a.command}" --replay {a.output}')
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    from . import contract as K
    from .fix.prompts import load_report
    color = R._color_ok()
    try:
        rules = K.load(a.file)
        if a.from_report:
            rep, data = None, load_report(a.from_report)
        else:
            print(R._c(f"ChaosLLM {__version__} check", "1", color) + f"  ·  {a.file}\nTarget: {rules.app}\n")
            rep = run_command(rules.app, rules.scenarios, timeout=rules.timeout, env=rules.env,
                              expect_output=rules.expect, on_progress=_progress_printer(color), shell=rules.shell,
                              tools=rules.tools, search=rules.search, mcp=rules.mcp, replay=rules.replay)
            data = rep.to_dict()
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped.")
        return 130
    results = K.evaluate(rules, data)
    if rep is not None:
        rep.rules = K.verdict(a.file, results)
        _print_summary(rep, color)
        _write_outputs(rep, a)
    print("\n" + R._c(f"Rules in {a.file}", "1", color))
    for r in results:
        print(R._c(f"  {'✔' if r.ok else '✘'} {r.rule}", "32" if r.ok else "31", color) + f"  ({r.detail})")
    broken = sum(not r.ok for r in results)
    print("\n" + (R._c("✔ Every rule is kept.", "1;32", color) if not broken else
                  R._c(f"✘ {broken} rule(s) broken.", "1;31", color)))
    if data.get("aborted"):
        return 2
    return 1 if broken else 0


def cmd_init(a: argparse.Namespace) -> int:
    try:
        files = init_workflow(a.command, a.fail_under, a.expect, a.dir, a.force)
    except (FileExistsError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for f in files:
        print(f"created {f}")
    print("\nNext: open chaosllm.yaml and check that it fits your app, then run:\n"
          "  chaosllm check\n"
          "Commit both files and push. Every push will now be checked.")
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
    for layer, title, flag in (("web", "web tool", "--tool"), ("rag", "document search", "--search")):
        found = [s for s in SCENARIOS.values() if s.layer == layer]
        print(f"\n{len(found)} {title} scenarios  (added automatically with {flag} NAME=URL; or -s {layer})\n")
        for s in found:
            print(f"{s.name:<22} expect {s.expect:<9} {s.what}")
    return 0


def cmd_pr_comment(a: argparse.Namespace) -> int:
    from .prcomment import main as pr_main
    return pr_main(a.report)


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_proxy import _settings
    from .mcp_proxy import main as mcp_main
    if a.url:
        from .mcp_http import serve
        scenario, log, slow = _settings()
        try:
            return serve(a.url, a.port, a.scenario or scenario, log, slow)
        except (ValueError, OSError) as e:
            print(f"chaosllm mcp: {e}", file=sys.stderr)
            return 2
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
    same = before.get("setup") or {}  # the web tools and recording of the earlier run, unless given again
    try:
        after_rep = run_command(a.app, names.split(","), timeout=a.timeout, cwd=a.cwd, shell=a.shell,
                                expect_output=a.expect, env=a.env, tools=a.tool or same.get("tools"),
                                search=a.search or same.get("search"), mcp=a.mcp or same.get("mcp"),
                                replay=a.replay or same.get("replay"))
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
    done = []
    if a.resume:
        try:
            with open(a.resume, encoding="utf-8") as fh:
                old_model, version, done = Bm.from_json(fh.read())
        except (OSError, ValueError) as e:
            print(f"error: can't read {a.resume}: {e}", file=sys.stderr)
            return 2
        if old_model != label:
            print(f"error: {a.resume} is a run of {old_model}, not {label}. Results of two models can't be "
                  "mixed: use the same --provider/--model.", file=sys.stderr)
            return 2
        if version != Bm.BENCH_VERSION:
            print(f"note: {a.resume} used bench v{version}; its answered cases are kept, but the cases changed in "
                  f"v{Bm.BENCH_VERSION}, so a fresh run is the fairest.")
    keep = {r.name for r in done if not r.skipped}
    todo = [c.name for c in Bm.CASES if (not names or c.name in names) and c.name not in keep]
    print(f"ResilienceBench v{Bm.BENCH_VERSION} with {label}  ·  {len(todo)} case(s) to run"
          + (f", {len(keep)} kept from {a.resume}" if a.resume else "") + "\n")
    color = R._color_ok()

    def show(r):
        if r.skipped:
            mark = R._c("⏭ skipped", "36", color)
        else:
            mark = R._c("✔ correct", "32", color) if r.correct else (
                R._c("verified, hidden check failed", "33", color) if r.verified else R._c("✘ not fixed", "31", color))
        print(f"{r.name:<28} {mark}  ({r.attempts} attempt(s), {r.seconds:g} s) {r.note}")

    def retry(n, wait):
        print(f"\nthe model didn't answer {n} case(s): trying them again in {wait:g} s\n")

    rep = Bm.run_bench(lambda m: chat(cfg, m), label, names, a.max_attempts, cfg.usage, show, done=done,
                       retry_rounds=a.retry_rounds, retry_wait=a.retry_wait, on_retry=retry)
    rep.tokens_in, rep.tokens_out = cfg.usage["prompt_tokens"], cfg.usage["completion_tokens"]
    md = Bm.to_markdown(rep)
    print("\n" + md)
    outputs = list(a.output or [])
    if outputs and not any(p.endswith(".json") for p in outputs):
        outputs.append(str(Path(outputs[0]).with_suffix(".json")))  # so --resume works later
    for path in outputs:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(Bm.to_json(rep) if path.endswith(".json") else md)
        print(f"written: {path}")
    left = [r for r in rep.results if r.skipped and not r.skipped.startswith("needs")]
    if left:
        saved = next((p for p in outputs if p.endswith(".json")), None)
        why = "the quota is used up, try again after it resets" if any(r.skipped == "quota" for r in left) else \
            "the model didn't answer, try again later"
        print(f"\n{len(left)} case(s) skipped ({why}). To finish them and keep everything else:")
        if saved:
            print(f"  chaosllm bench {_bench_model_args(a)}--resume {saved} -o {outputs[0]}")
        else:
            print("  run again with -o bench.md, then use --resume bench.json")
    return 0


def _bench_model_args(a: argparse.Namespace) -> str:
    """The same model flags again, for the --resume hint."""
    out = ""
    for flag, val in (("--provider", a.provider), ("--model", a.model), ("--base-url", a.base_url),
                      ("--api-key-env", a.api_key_env)):
        if val:
            out += f"{flag} {val} "
    return out


def cmd_agent(a: argparse.Namespace) -> int:
    from .fix.agent_server import main as agent_main
    return agent_main()


COMMANDS = {
    "run": cmd_run, "record": cmd_record, "check": cmd_check, "init": cmd_init, "mcp": cmd_mcp, "pr-comment": cmd_pr_comment, "scan": cmd_scan,
    "fix": cmd_fix, "verify": cmd_verify, "cost": cmd_cost, "agent": cmd_agent, "bench": cmd_bench,
    "list": cmd_list, "serve": cmd_serve,
}


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    return COMMANDS[args.cmd](args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

