"""FIXES.html: every finding and failing scenario, each with a Copy prompt button.

Same look as the ChaosLLM report. One self-contained file: opens offline, nothing is uploaded.
"""

from __future__ import annotations

import html
import json

from ..report import _CSS
from .finders import Finding
from .prompts import Failure, failure_prompt, finding_prompt

_EXTRA_CSS = """
.item{padding:26px 0;border-bottom:1px solid var(--rule);display:grid;grid-template-columns:1fr auto;gap:8px 24px}
.item:first-of-type{border-top:2px solid var(--ink)}
.item h3{font:600 21px/1.2 var(--display);margin:0}.item .body{grid-column:1 / -1;max-width:74ch}
.where{font:13px var(--mono);color:var(--ink-2)}.state{font-size:13px;font-weight:600;white-space:nowrap}
.state.fail{color:var(--fail)}.state.pass{color:var(--pass)}.state.part{color:var(--part)}
.actions{grid-column:1 / -1;display:flex;gap:18px;align-items:center;flex-wrap:wrap}
button{font:600 14px var(--body);background:var(--ink);color:var(--paper);border:0;border-radius:6px;
padding:10px 18px;cursor:pointer}button:hover{opacity:.88}
.summary{display:flex;gap:28px;margin:28px 0 8px;font-size:14px;color:var(--ink-2)}
.summary b{display:block;font:700 44px/1 var(--display);color:var(--ink);font-variant-numeric:tabular-nums}
"""


def _item(title: str, state: tuple[str, str], where: str, code: str, message: str, prompt: str, i: int) -> str:
    e = html.escape
    code_html = f"<pre>{e(code)}</pre>" if code else ""
    return (
        f"<article class='item'><div><h3>{e(title)}</h3><div class='where'>{e(where)}</div></div>"
        f"<div class='state {state[1]}'>{e(state[0])}</div>"
        f"<div class='body'>{code_html}<p>{e(message)}</p></div>"
        f"<div class='actions'><button type='button' data-i='{i}'>Copy prompt</button>"
        f"<details><summary>Read the prompt</summary><pre>{e(prompt)}</pre></details></div></article>"
    )


def to_html(findings: list[Finding], unexplained: list[Failure], project: str = "this project",
            app_command: str | None = None, test_command: str | None = None) -> str:
    prompts: list[str] = []
    items: list[str] = []
    for f in findings:
        p = finding_prompt(f, project, app_command, test_command)
        if f.confirmed_by:
            state = ("Confirmed by a chaos run", "fail")
        else:
            state = ("Likely" if f.confidence == "high" else "Worth a look", "part")
        where = f"{f.file}, line {f.line}" + (f", in {f.function}" if f.function else "")
        items.append(_item(f.title, state, where, f.code, f.message, p, len(prompts)))
        prompts.append(p)
    for u in unexplained:
        p = failure_prompt(u, project, app_command, test_command)
        items.append(_item(u.title, (u.verdict.replace("_", " ").capitalize(), "fail"), "Location not found yet",
                           u.detail[-600:], "No code pattern explains this failure, so the prompt asks your coding "
                           "agent to find where it happens first.", p, len(prompts)))
        prompts.append(p)
    confirmed = sum(1 for f in findings if f.confirmed_by)
    body = "".join(items) or "<p class='lede'>Nothing to fix: no fragile code and no failing scenarios.</p>"
    data = json.dumps(prompts).replace("</", "<\\/")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>ChaosLLM fixes for {html.escape(project)}</title><style>{_CSS}{_EXTRA_CSS}</style></head><body><main>"
        f"<h1>Fixes for {html.escape(project)}</h1>"
        "<p class='lede'>Each item is one place where the app breaks when its AI API misbehaves. Copy its prompt into "
        "Claude Code, Cursor, Copilot or Codex. Every prompt ends with the checks that prove the fix worked.</p>"
        f"<div class='summary'><span><b>{len(findings)}</b>in the code</span><span><b>{confirmed}</b>confirmed by "
        f"a chaos run</span><span><b>{len(unexplained)}</b>failures still to locate</span></div>"
        f"{body}<footer>Made with ChaosLLM. Nothing on this page leaves your computer.</footer></main><script>"
        f"const P={data};"
        "document.querySelectorAll('button[data-i]').forEach(b=>b.addEventListener('click',async()=>{"
        "const t=P[+b.dataset.i];try{await navigator.clipboard.writeText(t)}"
        "catch(e){const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();"
        "document.execCommand('copy');a.remove()}b.textContent='Copied';"
        "setTimeout(()=>b.textContent='Copy prompt',1800)}))</script></body></html>"
    )
