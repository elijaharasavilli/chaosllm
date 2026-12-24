// Draws the results of case-studies/leaderboard.py (site/leaderboard.json). No numbers live in this file.
const board = document.querySelector("#board"), picked = document.querySelector("#picked");
const MARK = {
  RECOVERED: ["ok", "recovered"], FAILED_GRACEFULLY: ["clear", "stopped with a clear error"], WRONG_OUTPUT: ["blank", "gave an empty or wrong answer"],
  HUNG: ["wait", "was still waiting when the test ended"], CRASHED: ["crash", "crashed"], NOT_TRIGGERED: ["none", "never met this failure, so it doesn't count"],
};
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const day = (iso) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

function say(framework, r, button) {
  board.querySelector("[aria-pressed=true]")?.setAttribute("aria-pressed", "false");
  button.setAttribute("aria-pressed", "true");
  const [, words] = MARK[r.verdict], time = r.verdict === "NOT_TRIGGERED" ? "" : ` It took ${r.seconds} s.`;
  picked.replaceChildren(el("b", { textContent: r.title }), `: ${framework.name} ${words}.${time}${r.passed || r.verdict === "NOT_TRIGGERED" ? "" : " No points."}`);
}

function change(f) {
  const h = f.history, last = h.at(-1), before = h.findLast((x) => x.score !== last.score);
  return before ? `, ${last.score > before.score ? "up" : "down"} from ${before.score} with ${before.version}` : "";
}

function draw(data) {
  const tests = data.frameworks[0].results;
  const head = el("tr", {}, el("th", {}, el("b", { className: "sr", textContent: "" })), el("th"), ...tests.map((t) => el("th", { scope: "col" }, el("span", { textContent: t.title.replace(/ \(.*\)$/, "") }))));
  const rows = data.frameworks.map((f) => {
    const marks = tests.map((t) => {
      const r = f.results.find((x) => x.name === t.name);
      if (!r) return el("td");
      const [cls, words] = MARK[r.verdict];
      const b = el("button", { type: "button", ariaLabel: `${r.title}: ${words}` }, el("i", { className: `m ${cls}` }));
      b.setAttribute("aria-pressed", "false");
      b.onclick = () => say(f, r, b);
      return el("td", {}, b);
    });
    const note = f.problem ? ` New test failed on ${f.problem}` : "";
    const name = el("th", { scope: "row" }, el("a", { href: f.url, textContent: f.name }), el("small", { textContent: `${f.version}, ${day(f.date)}${change(f)}.${note}` }));
    const row = el("tr", {}, name, el("td", { className: "score" }, `${f.score}`, el("small", { textContent: f.grade })));
    if (matchMedia("(max-width: 760px)").matches) row.append(el("td", { className: "marks" }, ...marks.map((m) => el("span", {}, ...m.childNodes))));
    else row.append(...marks);
    return row;
  });
  board.replaceChildren(el("table", {}, el("thead", {}, head), el("tbody", {}, ...rows)));
}

try {
  const data = await (await fetch("site/leaderboard.json", { cache: "no-cache" })).json();
  draw(data);
  let phone = matchMedia("(max-width: 760px)");
  phone.addEventListener("change", () => draw(data));
} catch (e) {
  console.error(e);
  board.replaceChildren(el("p", { className: "fine", textContent: "The results did not load. Please open the page again." }));
}
