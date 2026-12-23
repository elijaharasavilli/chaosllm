"""Turn a Report into terminal text, Markdown, JSON or a single-file HTML page."""

from __future__ import annotations

import html
import json
import os
import sys

from .runner import (
    CRASHED,
    GRACEFUL_FAIL,
    HUNG,
    NOT_TRIGGERED,
    RECOVERED,
    WRONG_OUTPUT,
    Report,
    ScenarioResult,
)

ICON = {RECOVERED: "✔", GRACEFUL_FAIL: "◐", WRONG_OUTPUT: "✘", CRASHED: "✘", HUNG: "⏳", NOT_TRIGGERED: "–"}
LABEL = {RECOVERED: "recovered", GRACEFUL_FAIL: "failed gracefully", WRONG_OUTPUT: "wrong output",
         CRASHED: "crashed", HUNG: "hung", NOT_TRIGGERED: "not triggered"}


# --------------------------------------------------------------------------- terminal


def _color_ok(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.name == "nt":
        _windows_ansi()
    return hasattr(stream, "isatty") and stream.isatty()


def _windows_ansi() -> None:
    """Turn on ANSI colours in the Windows console (no shell needed)."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # standard output
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except (AttributeError, OSError):
        pass


def _c(text: str, code: str, on: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if on else text


def verdict_color(r: ScenarioResult) -> str:
    if r.verdict == NOT_TRIGGERED:
        return "90"
    if r.passed:
        return "32"
    if r.points > 0:
        return "33"
    return "31"


def _icon(r: ScenarioResult) -> str:
    if r.verdict in (NOT_TRIGGERED, HUNG):
        return ICON[r.verdict]
    if r.passed:
        return "◐" if r.verdict == GRACEFUL_FAIL else "✔"
    return "◐" if r.points else "✘"


def line(r: ScenarioResult, color: bool = False) -> str:
    icon = _icon(r)
    status = "PASS" if r.passed else ("SKIP" if r.verdict == NOT_TRIGGERED else "FAIL")
    head = f"{icon} {status:<4} {r.title:<35} {LABEL.get(r.verdict, r.verdict):<18} {r.seconds:>6.1f}s"
    extra = [c.name for c in r.checks if not c.ok]
    if extra:
        head += "  (" + ", ".join(extra) + ")"
    return _c(head, verdict_color(r), color)


def _aborted_text(rep: Report, color: bool) -> str:
    out = [_c("✘ Baseline failed: " + rep.aborted, "31", color)]
    if rep.baseline and rep.baseline.stderr_tail:
        out.append("\n--- app stderr (last lines) ---\n" + rep.baseline.stderr_tail)
    if rep.baseline and rep.baseline.stdout_tail:
        out.append("\n--- app stdout (last lines) ---\n" + rep.baseline.stdout_tail)
    return "\n".join(out)


def _usage_lines(rep: Report, color: bool) -> list[str]:
    out = []
    if rep.apis:
        out.append(_c("API: " + ", ".join(rep.apis), "90", color))
    if rep.total_calls:
        out.append(_c(f"Calls: {rep.total_calls} total, {rep.wasted_calls} wasted (no usable answer), "
                      f"{rep.extra_calls} more than a healthy run needs", "90", color))
    if rep.tool_calls:
        out.append(_c(f"MCP tool calls: {rep.tool_calls} total, {rep.tool_wasted} wasted", "90", color))
    if rep.web_calls:
        out.append(_c(f"Web tool calls: {rep.web_calls} total, {rep.web_wasted} wasted", "90", color))
    if rep.replayed:
        out.append(_c("Replay: " + _replay_text(rep), "90", color))
    out += [_c(f"Note: {n}", "33", color) for n in rep.notes]
    return out


def _replay_text(rep: Report) -> str:
    n = rep.replayed
    return (f"{n['exact']} answers as recorded, {n['closest']} closest match, {n['missing']} not in the recording")


def _score_line(rep: Report, color: bool) -> str:
    skipped = len(rep.results) - len(rep.counted)
    score = f"Resilience score: {rep.score:g}/100  (grade {rep.grade})  ·  {rep.passed}/{len(rep.counted)} passed"
    if skipped:
        score += f"  ·  {skipped} not triggered"
    return _c(score, "1;32" if rep.grade in "AB" else "1;33" if rep.grade == "C" else "1;31", color)


def to_text(rep: Report, color: bool | None = None) -> str:
    color = _color_ok() if color is None else color
    if rep.aborted:
        return _aborted_text(rep, color)
    out = [line(r, color) for r in rep.results]
    failed = [r for r in rep.results if r.counted and not r.passed]
    if failed:
        out += ["", _c("How to fix", "1", color)] + [f"  • {r.title}: {r.fix}" for r in failed]
    out.append("")
    out += _usage_lines(rep, color)
    out.append(_score_line(rep, color))
    return "\n".join(out)


# --------------------------------------------------------------------------- markdown / json


def to_markdown(rep: Report) -> str:
    md = ["# ChaosLLM resilience report", "",
          f"- **Target:** `{rep.target}`", f"- **Mode:** {rep.mode}", f"- **Run at:** {rep.started_at}"]
    if rep.apis:
        md.append(f"- **API:** {', '.join(rep.apis)}")
    if rep.aborted:
        md += ["", f"**Baseline failed:** {rep.aborted}"]
        return "\n".join(md) + "\n"
    if rep.total_calls:
        md.append(f"- **Calls:** {rep.total_calls} total, {rep.wasted_calls} wasted (no usable answer), "
                  f"{rep.extra_calls} more than a healthy run needs")
    if rep.tool_calls:
        md.append(f"- **MCP tool calls:** {rep.tool_calls} total, {rep.tool_wasted} wasted")
    if rep.web_calls:
        md.append(f"- **Web tool calls:** {rep.web_calls} total, {rep.web_wasted} wasted")
    if rep.replayed:
        md.append(f"- **Replay:** {_replay_text(rep)}")
    md += [f"- **Note:** {n}" for n in rep.notes]
    md += [f"- **Score:** {rep.score:g}/100 (grade **{rep.grade}**), {rep.passed}/{len(rep.counted)} passed", "",
           "| Scenario | Expected | Result | Requests | Time |", "|---|---|---|---|---|"]
    for r in rep.results:
        status = "✅" if r.passed else ("➖" if r.verdict == NOT_TRIGGERED else ("🟡" if r.points else "❌"))
        md.append(f"| {r.title} | {r.expect} | {status} {LABEL.get(r.verdict, r.verdict)} | "
                  f"{r.stats.get('requests', 0)} | {r.seconds:g}s |")
    failed = [r for r in rep.results if r.counted and not r.passed]
    if failed:
        md += ["", "## How to fix", ""]
        md += [f"- **{r.title}**: {r.fix}" for r in failed]
    return "\n".join(md + _rules_markdown(rep.rules)) + "\n"


def _rules_markdown(rules: dict | None) -> list[str]:
    """The table for chaosllm.yaml, shared with the pull request comment."""
    if not rules:
        return []
    md = ["", f"### Rules in `{rules['file']}`: {'all kept ✅' if rules['ok'] else 'broken ❌'}", "",
          "| Rule | | Detail |", "|---|---|---|"]
    return md + [f"| {r['rule']} | {'✅' if r['ok'] else '❌'} | {str(r['detail']).replace('|', chr(92) + '|')} |"
                 for r in rules["results"]]


def to_json(rep: Report) -> str:
    return json.dumps(rep.to_dict(), indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------- html

_CSS = """
:root{--paper:#F3F5F4;--sheet:#FFFFFF;--ink:#0F1C26;--ink-2:#4A5A66;--rule:#D5DCDF;--rule-2:#E7ECEC;
--pass:#0B7A63;--part:#A66A00;--fail:#C23A2E;--skip:#8A969E;
--display:Bahnschrift,"DIN Alternate","DIN Next","D-DIN","Barlow Semi Condensed","Roboto Condensed","Arial Narrow",sans-serif;
--body:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif;
--mono:"Cascadia Code","SF Mono",Menlo,Consolas,monospace}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--paper:#0D1820;--sheet:#132430;--ink:#E4EAE8;
--ink-2:#93A4AE;--rule:#26404F;--rule-2:#1B3140;--pass:#46C7A3;--part:#E2A54A;--fail:#FF7466;--skip:#6F8290}}
*{box-sizing:border-box}html{background:var(--paper)}
body{margin:0;color:var(--ink);font:15px/1.6 var(--body);-webkit-font-smoothing:antialiased}
main{max-width:1000px;margin:0 auto;padding:56px 24px 72px}
h1{font:600 40px/1.05 var(--display);letter-spacing:-.01em;margin:0 0 10px;font-stretch:condensed}
h2{font:600 20px/1.2 var(--display);margin:40px 0 12px}
.lede{font-size:17px;color:var(--ink-2);max-width:62ch;margin:0}
.meta{color:var(--ink-2);font-size:13px;overflow-wrap:anywhere}
code{font:13px var(--mono);background:var(--rule-2);padding:1px 6px;border-radius:4px;color:var(--ink)}
.head{display:grid;grid-template-columns:1fr auto;gap:32px;align-items:end;padding-bottom:28px;border-bottom:2px solid var(--ink)}
.grade{text-align:right;font-family:var(--display);line-height:.82}
.grade b{display:block;font-size:132px;font-weight:700;letter-spacing:-.04em;color:var(--g)}
.grade span{font-size:20px;color:var(--ink-2);font-variant-numeric:tabular-nums}
.trace{display:flex;gap:3px;margin:28px 0 10px;height:46px;align-items:stretch}
.trace i{flex:1;border-radius:2px;background:var(--c);position:relative;min-width:6px}
.trace i.skip{background:repeating-linear-gradient(135deg,var(--skip) 0 2px,transparent 2px 6px);opacity:.55}
.trace i.part{height:60%;align-self:flex-end}.trace i.fail{height:30%;align-self:flex-end}
.key{display:flex;flex-wrap:wrap;gap:6px 22px;font-size:13px;color:var(--ink-2)}
.key b{color:var(--ink);font-variant-numeric:tabular-nums;font-weight:600}
.key i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px;background:var(--c)}
table{width:100%;border-collapse:collapse;margin-top:8px}
th,td{text-align:left;padding:14px 10px;border-bottom:1px solid var(--rule);vertical-align:top}
th{font:600 13px var(--display);color:var(--ink-2);border-bottom:1px solid var(--ink)}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.res{font-weight:600;white-space:nowrap}.res::before{content:"";display:inline-block;width:8px;height:8px;
border-radius:2px;margin-right:8px;background:currentColor;vertical-align:1px}
.pass{color:var(--pass)}.part{color:var(--part)}.fail{color:var(--fail)}.skip{color:var(--skip)}
.title{font-weight:600}
.fix{margin:10px 0 2px;padding:2px 0 2px 14px;border-left:2px solid var(--ink)}
details{margin-top:8px}summary{cursor:pointer;color:var(--ink-2);font-size:13px}
summary:focus-visible,a:focus-visible,button:focus-visible{outline:2px solid var(--ink);outline-offset:3px;border-radius:2px}
pre{background:var(--sheet);border:1px solid var(--rule);border-radius:6px;padding:12px 14px;overflow:auto;
font:12.5px/1.55 var(--mono);max-height:260px;white-space:pre-wrap;word-break:break-word}
.wrap{overflow-x:auto}footer{margin-top:40px;padding-top:16px;border-top:1px solid var(--rule);color:var(--ink-2);font-size:13px}
@media (max-width:680px){main{padding:32px 16px}.head{grid-template-columns:1fr}.grade{text-align:left}
.grade b{font-size:96px}.hide-sm{display:none}h1{font-size:32px}}
"""

def _cls(r: ScenarioResult) -> str:
    if r.verdict == NOT_TRIGGERED:
        return "skip"
    return "pass" if r.passed else "part" if r.points else "fail"


def _badge(r: ScenarioResult) -> str:
    return f'<span class="res {_cls(r)}">{html.escape(LABEL.get(r.verdict, r.verdict))}</span>'


def _rules_html(rules: dict | None) -> str:
    if not rules:
        return ""
    e = html.escape
    rows = "".join(f"<tr><td>{e(r['rule'])}</td><td><span class='res {'pass' if r['ok'] else 'fail'}'>"
                   f"{'kept' if r['ok'] else 'broken'}</span></td><td class='meta'>{e(str(r['detail']))}</td></tr>"
                   for r in rules["results"])
    return (f"<h2>Rules in {e(rules['file'])}</h2><div class='wrap'><table><thead><tr><th>Rule</th><th>Result</th>"
            f"<th>Detail</th></tr></thead><tbody>{rows}</tbody></table></div>")


def to_html(rep: Report) -> str:
    e = html.escape
    rows, trace = [], []
    for r in rep.results:
        cls = _cls(r)
        trace.append(f"<i class='{cls}' style='--c:var(--{cls})' title='{e(r.title)}: "
                     f"{e(LABEL.get(r.verdict, r.verdict))}'></i>")
        checks = "".join(f"<li>{'✔' if c.ok else '✘'} {e(c.name)}: {e(c.detail)}</li>" for c in r.checks)
        out = ""
        if r.stderr_tail:
            out += f"<p class='meta'>What the app printed to stderr:</p><pre>{e(r.stderr_tail)}</pre>"
        if r.stdout_tail:
            out += f"<p class='meta'>What the app printed:</p><pre>{e(r.stdout_tail)}</pre>"
        fix = "" if r.passed or r.verdict == NOT_TRIGGERED else f"<div class='fix'><b>Fix.</b> {e(r.fix)}</div>"
        rows.append(
            f"<tr><td><div class='title'>{e(r.title)}</div><div class='meta'>{e(r.what)}</div>{fix}"
            f"<details><summary>Details</summary>{'<ul>' + checks + '</ul>' if checks else ''}"
            f"<p class='meta'>Outcomes: {e(json.dumps(r.stats.get('outcomes', {})))}</p>{out}</details></td>"
            f"<td class='hide-sm'>{e(r.expect)}</td><td>{_badge(r)}</td>"
            f"<td class='num hide-sm'>{r.stats.get('requests', 0)}</td><td class='num hide-sm'>{r.seconds:.1f} s</td></tr>")
    apis = f" through the {e(', '.join(rep.apis))} API" if rep.apis else ""
    lede = (f"How <code>{e(rep.target)}</code> held up when its AI calls failed on purpose, "
            f"one failure at a time{apis}.")
    if rep.aborted:
        body = f"<div class='fix'><b>The app didn't work even without failures.</b> {e(rep.aborted)}</div>"
        if rep.baseline and (rep.baseline.stderr_tail or rep.baseline.stdout_tail):
            body += f"<pre>{e(rep.baseline.stderr_tail or rep.baseline.stdout_tail)}</pre>"
        grade = ""
    else:
        g = "pass" if rep.grade in ("A", "B") else "part" if rep.grade == "C" else "fail"
        grade = (f"<div class='grade' style='--g:var(--{g})' aria-label='Grade {rep.grade}, score {rep.score:g} of 100'>"
                 f"<b>{rep.grade}</b><span>{rep.score:g} / 100</span></div>")
        n_fail = sum(1 for r in rep.counted if not r.passed)
        n_skip = len(rep.results) - len(rep.counted)
        mcp = (f"<span><b>{rep.tool_calls}</b> MCP tool calls, {rep.tool_wasted} wasted</span>"
               if rep.tool_calls else "")
        if rep.web_calls:
            mcp += f"<span><b>{rep.web_calls}</b> web tool calls, {rep.web_wasted} wasted</span>"
        notes = "".join(f"<p class='meta'>{e(n)}</p>" for n in rep.notes)
        if rep.replayed:
            notes = f"<p class='meta'>Replayed a recorded run: {e(_replay_text(rep))}.</p>" + notes
        body = f"""
<div class="trace" role="img" aria-label="One bar per scenario: tall means it passed">{''.join(trace)}</div>
<div class="key"><span><i style="--c:var(--pass)"></i><b>{rep.passed}</b> passed</span>
<span><i style="--c:var(--fail)"></i><b>{n_fail}</b> failed</span>
<span><i style="--c:var(--skip)"></i><b>{n_skip}</b> not triggered</span>
<span><b>{rep.total_calls}</b> AI calls, {rep.wasted_calls} wasted</span>{mcp}</div>{notes}{_rules_html(rep.rules)}
<h2>Scenarios</h2>
<div class="wrap"><table><thead><tr><th>Scenario</th><th class="hide-sm">Expected</th><th>Result</th>
<th class="hide-sm">Calls</th><th class="hide-sm">Time</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="meta">Recovered means the app finished the task anyway. Failed gracefully means it stopped with a clear
error: no crash, no hang.</p>"""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ChaosLLM resilience report</title>
<style>{_CSS}</style></head><body><main>
<header class="head"><div><h1>Resilience report</h1><p class="lede">{lede}</p>
<p class="meta">Mode: {e(rep.mode)}. Run on {e(rep.started_at)}.</p></div>{grade}</header>
{body}
<footer>Made with ChaosLLM. Run it again after each fix and watch the grade change.</footer>
</main></body></html>"""

def write(rep: Report, path: str) -> None:
    lower = path.lower()
    if lower.endswith(".html") or lower.endswith(".htm"):
        text = to_html(rep)
    elif lower.endswith(".json"):
        text = to_json(rep)
    elif lower.endswith(".md"):
        text = to_markdown(rep)
    else:
        raise ValueError("report path must end with .html, .json or .md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
