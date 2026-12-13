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
        os.system("")  # turns on ANSI colours in Windows terminals
    return hasattr(stream, "isatty") and stream.isatty()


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
    head = f"{icon} {status:<4} {r.title:<28} {LABEL.get(r.verdict, r.verdict):<18} {r.seconds:>6.1f}s"
    extra = [c.name for c in r.checks if not c.ok]
    if extra:
        head += "  (" + ", ".join(extra) + ")"
    return _c(head, verdict_color(r), color)


def to_text(rep: Report, color: bool | None = None) -> str:
    color = _color_ok() if color is None else color
    out = []
    if rep.aborted:
        out.append(_c("✘ Baseline failed: " + rep.aborted, "31", color))
        if rep.baseline:
            if rep.baseline.stderr_tail:
                out.append("\n--- app stderr (last lines) ---\n" + rep.baseline.stderr_tail)
            if rep.baseline.stdout_tail:
                out.append("\n--- app stdout (last lines) ---\n" + rep.baseline.stdout_tail)
        return "\n".join(out)
    for r in rep.results:
        out.append(line(r, color))
    failed = [r for r in rep.results if r.counted and not r.passed]
    if failed:
        out.append("")
        out.append(_c("How to fix", "1", color))
        for r in failed:
            out.append(f"  • {r.title}: {r.fix}")
    out.append("")
    if rep.apis:
        out.append(_c("API: " + ", ".join(rep.apis), "90", color))
    if rep.total_calls:
        out.append(_c(f"Calls: {rep.total_calls} total, {rep.wasted_calls} wasted (no usable answer), "
                      f"{rep.extra_calls} more than a healthy run needs", "90", color))
    if rep.tool_calls:
        out.append(_c(f"MCP tool calls: {rep.tool_calls} total, {rep.tool_wasted} wasted", "90", color))
    skipped = len(rep.results) - len(rep.counted)
    score = f"Resilience score: {rep.score:g}/100  (grade {rep.grade})  ·  {rep.passed}/{len(rep.counted)} passed"
    if skipped:
        score += f"  ·  {skipped} not triggered"
    out.append(_c(score, "1;32" if rep.grade in "AB" else "1;33" if rep.grade == "C" else "1;31", color))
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
    return "\n".join(md) + "\n"


def to_json(rep: Report) -> str:
    return json.dumps(rep.to_dict(), indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------- html

_CSS = """
:root{--bg:#0B0B0C;--panel:#141416;--line:#26262a;--text:#f4f4f2;--muted:#9a9a9f;--lime:#C6F432;
--amber:#f5b83d;--red:#ff6b5e;--grey:#6b6b70}
@media (prefers-color-scheme: light){:root:not([data-theme="dark"]){--bg:#f7f7f4;--panel:#fff;--line:#e4e4df;
--text:#111;--muted:#5f5f63;--lime:#4f7a00;--amber:#a86b00;--red:#c4362a;--grey:#8a8a8f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.55 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:40px 16px 64px}
.eyebrow{font:12px ui-monospace,Consolas,monospace;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
h1{font-size:34px;letter-spacing:-.02em;margin:6px 0 4px}h1 em{color:var(--lime);font-style:italic}
.meta{color:var(--muted);font-size:13px;overflow-wrap:anywhere}
.top{display:grid;grid-template-columns:auto 1fr;gap:28px;align-items:center;margin:28px 0;
background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:22px}
.ring{width:132px;height:132px;border-radius:50%;display:grid;place-items:center;
background:conic-gradient(var(--c) calc(var(--p)*1%),var(--line) 0)}
.ring div{width:104px;height:104px;border-radius:50%;background:var(--panel);display:grid;place-items:center;text-align:center}
.ring b{font-size:34px;line-height:1}.ring small{color:var(--muted);font-size:12px}
.counts{display:flex;flex-wrap:wrap;gap:10px}.counts span{border:1px solid var(--line);border-radius:999px;padding:4px 12px;font-size:13px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font:12px ui-monospace,Consolas,monospace;color:var(--muted);text-transform:uppercase;letter-spacing:.08em}
.badge{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;white-space:nowrap}
.pass{background:color-mix(in srgb,var(--lime) 18%,transparent);color:var(--lime)}
.part{background:color-mix(in srgb,var(--amber) 18%,transparent);color:var(--amber)}
.fail{background:color-mix(in srgb,var(--red) 18%,transparent);color:var(--red)}
.skip{background:color-mix(in srgb,var(--grey) 20%,transparent);color:var(--grey)}
details{margin-top:6px}summary{cursor:pointer;color:var(--muted);font-size:13px}
.fix{border-left:3px solid var(--lime);padding:6px 10px;margin:8px 0;background:color-mix(in srgb,var(--lime) 6%,transparent)}
pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;font-size:12px;max-height:220px;white-space:pre-wrap;word-break:break-word}
.wrap{overflow-x:auto}footer{margin-top:28px;color:var(--muted);font-size:13px}
@media (max-width:640px){.top{grid-template-columns:1fr;justify-items:center;text-align:center}.hide-sm{display:none}}
"""


def _badge(r: ScenarioResult) -> str:
    cls = "skip" if r.verdict == NOT_TRIGGERED else "pass" if r.passed else "part" if r.points else "fail"
    return f'<span class="badge {cls}">{html.escape(LABEL.get(r.verdict, r.verdict))}</span>'


def to_html(rep: Report) -> str:
    e = html.escape
    color = "var(--lime)" if rep.grade in ("A", "B") else "var(--amber)" if rep.grade == "C" else "var(--red)"
    rows = []
    for r in rep.results:
        checks = "".join(
            f"<li>{'✔' if c.ok else '✘'} {e(c.name)}: {e(c.detail)}</li>" for c in r.checks)
        out = ""
        if r.stderr_tail:
            out += f"<p class='eyebrow'>app stderr</p><pre>{e(r.stderr_tail)}</pre>"
        if r.stdout_tail:
            out += f"<p class='eyebrow'>app stdout</p><pre>{e(r.stdout_tail)}</pre>"
        fix = "" if r.passed or r.verdict == NOT_TRIGGERED else f"<div class='fix'><b>Fix:</b> {e(r.fix)}</div>"
        rows.append(
            f"<tr><td><b>{e(r.title)}</b><div class='meta'>{e(r.what)}</div>{fix}"
            f"<details><summary>Details</summary>{'<ul>' + checks + '</ul>' if checks else ''}"
            f"<p class='meta'>Outcomes: {e(json.dumps(r.stats.get('outcomes', {})))}</p>{out}</details></td>"
            f"<td class='hide-sm'>{e(r.expect)}</td><td>{_badge(r)}</td>"
            f"<td class='hide-sm'>{r.stats.get('requests', 0)}</td><td class='hide-sm'>{r.seconds:g}s</td></tr>")
    if rep.aborted:
        body = f"<div class='fix'><b>Baseline failed.</b> {e(rep.aborted)}</div>"
        if rep.baseline and (rep.baseline.stderr_tail or rep.baseline.stdout_tail):
            body += f"<pre>{e(rep.baseline.stderr_tail or rep.baseline.stdout_tail)}</pre>"
    else:
        n_fail = sum(1 for r in rep.counted if not r.passed)
        n_skip = len(rep.results) - len(rep.counted)
        body = f"""
<section class="top"><div class="ring" style="--p:{rep.score};--c:{color}"><div><span><b>{rep.grade}</b><br>
<small>{rep.score:g}/100</small></span></div></div>
<div><p class="eyebrow">Resilience score</p><div class="counts"><span>✔ {rep.passed} passed</span>
<span>✘ {n_fail} failed</span><span>– {n_skip} not triggered</span><span>{len(rep.results)} scenarios</span>
<span>{rep.total_calls} calls, {rep.wasted_calls} wasted</span>{f"<span>{rep.tool_calls} MCP tool calls, {rep.tool_wasted} wasted</span>" if rep.tool_calls else ""}</div>
<p class="meta">Each scenario runs your app once through a proxy that injects one kind of failure.
Recovered = finished anyway. Failed gracefully = clear error, no crash, no hang.</p></div></section>
<div class="wrap"><table><thead><tr><th>Scenario</th><th class="hide-sm">Expected</th><th>Result</th>
<th class="hide-sm">Requests</th><th class="hide-sm">Time</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ChaosLLM report</title>
<style>{_CSS}</style></head><body><main>
<p class="eyebrow">ChaosLLM · resilience report</p><h1>How does your app <em>fail?</em></h1>
<p class="meta">Target: <code>{e(rep.target)}</code> · mode {e(rep.mode)}{e(" · API: " + ", ".join(rep.apis)) if rep.apis else ""} · {e(rep.started_at)}</p>
{body}
<footer>Generated by ChaosLLM. Re-run after each fix to watch the score climb.</footer>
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
