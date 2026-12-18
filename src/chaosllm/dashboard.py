"""Live dashboard served by the proxy at /_chaos (one self-contained page, no internet needed)."""

from __future__ import annotations

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ChaosLLM live</title>
<style>
:root{--bg:#0D1820;--panel:#132430;--line:#26404F;--text:#E4EAE8;--muted:#93A4AE;--accent:#E4EAE8;--ok:#46C7A3;--amber:#E2A54A;--bad:#FF7466;--grey:#6F8290;--blue:#7FB3D5;--on-accent:#0D1820}
@media (prefers-color-scheme: light){:root{--bg:#F3F5F4;--panel:#FFFFFF;--line:#D5DCDF;--text:#0F1C26;--muted:#4A5A66;--accent:#0F1C26;--ok:#0B7A63;--amber:#A66A00;--bad:#C23A2E;--grey:#8A969E;--blue:#1D5F8A;--on-accent:#FFFFFF}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 16px 56px}
.eyebrow{font:12px ui-monospace,Consolas,monospace;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
h1{font-size:28px;margin:4px 0 2px;letter-spacing:-.02em}h1 em{color:var(--accent)}
.meta{color:var(--muted);font-size:13px;overflow-wrap:anywhere}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:20px 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.card b{display:block;font-size:30px;line-height:1.1}.card span{color:var(--muted);font-size:13px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px;margin:14px 0}
.strip{display:flex;gap:3px;flex-wrap:wrap;min-height:22px}.strip i{width:12px;height:22px;border-radius:3px;background:var(--ok)}
.strip i.err{background:var(--bad)}.strip i.slow{background:var(--amber)}.strip i.live{background:var(--blue);animation:p 1s infinite}
@keyframes p{50%{opacity:.35}}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:7px 6px;border-bottom:1px solid var(--line)}
th{font:11px ui-monospace,Consolas,monospace;color:var(--muted);text-transform:uppercase;letter-spacing:.08em}
.o{border-radius:999px;padding:1px 9px;font-size:12px;font-weight:600}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--amber)}.run{color:var(--blue)}
.wrap{overflow-x:auto}code{font:12px ui-monospace,Consolas,monospace}
ul{margin:6px 0 0;padding-left:18px}
</style></head><body><main>
<p class="eyebrow">ChaosLLM · live</p><h1>Watching your app <em>get hit</em></h1>
<p class="meta" id="meta">connecting…</p>
<div class="cards">
<div class="card"><b id="c-req">0</b><span>requests</span></div>
<div class="card"><b id="c-ok">0</b><span>healthy answers</span></div>
<div class="card"><b id="c-flt">0</b><span>faults injected</span></div>
<div class="card"><b id="c-was">0</b><span>wasted calls</span></div>
<div class="card"><b id="c-rps">0</b><span>max requests / second</span></div>
</div>
<div class="panel"><p class="eyebrow">Last 80 calls (green ok, red failed, amber slow or broken, blue still waiting)</p><div class="strip" id="strip"></div></div>
<div class="panel"><p class="eyebrow">Faults loaded</p><ul id="faults"></ul></div>
<div class="panel wrap"><p class="eyebrow">Recent requests</p>
<table><thead><tr><th>#</th><th>API</th><th>Model</th><th>Result</th><th>Time</th><th>Fault</th></tr></thead><tbody id="rows"></tbody></table></div>
<p class="meta">Retry-After given <b id="c-ra">0</b>, respected <b id="c-rr">0</b>. This page only reads; nothing here changes your app.</p>
</main><script>
const $=id=>document.getElementById(id);
function cls(r){if(r.outcome==="in_progress")return"run";if(r.outcome==="200")return r.fault?"warn":"ok";return"bad"}
function el(tag,text,c){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(c)e.className=c;return e}
async function tick(){
  try{
    const s=await (await fetch("/_chaos/state",{cache:"no-store"})).json();
    $("meta").textContent="mode "+s.mode+(s.upstream?" · upstream "+s.upstream:"")+" · up "+Math.round(s.uptime)+"s · refreshing every second";
    const t=s.stats;$("c-req").textContent=t.requests;$("c-ok").textContent=t.healthy_answers;
    $("c-flt").textContent=t.faults_injected;$("c-was").textContent=t.wasted_calls;$("c-rps").textContent=t.max_requests_per_second;
    $("c-ra").textContent=t.retry_after_given;$("c-rr").textContent=t.retry_after_respected;
    const f=$("faults");f.replaceChildren();
    if(!s.faults.length)f.appendChild(el("li","none (healthy proxy)"));
    s.faults.forEach(x=>f.appendChild(el("li",x)));
    const strip=$("strip");strip.replaceChildren();
    s.records.slice(-80).forEach(r=>{const i=el("i");const c=cls(r);if(c==="bad")i.className="err";else if(c==="warn")i.className="slow";else if(c==="run")i.className="live";i.title="#"+r.n+" "+r.outcome;strip.appendChild(i)});
    const rows=$("rows");rows.replaceChildren();
    s.records.slice(-25).reverse().forEach(r=>{
      const tr=el("tr");tr.appendChild(el("td",r.n));tr.appendChild(el("td",r.api));tr.appendChild(el("td",r.model||"-"));
      tr.appendChild(el("td",r.outcome==="in_progress"?"waiting…":r.outcome,"o "+cls(r)));
      tr.appendChild(el("td",(r.outcome==="in_progress"?"":(r.finished-r.started).toFixed(2)+"s")));
      tr.appendChild(el("td",r.fault||""));rows.appendChild(tr)});
  }catch(e){$("meta").textContent="proxy not reachable… retrying"}
}
tick();setInterval(tick,1000);
</script></body></html>
"""
