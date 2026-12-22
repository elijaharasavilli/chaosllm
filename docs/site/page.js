// The ChaosLLM landing page: which crash plays where. The drawing is in scenes.js, the maths in crash.js.
import { AMBER, FLY, GREEN, HEAD, HOT, INK, MONO, PAPER, RED, Stage, WALL, barSheet, clamp, codeSheet, drawPieces, drawRun, marker, rng, wreck } from "./scenes.js";

const $ = (q, el = document) => el.querySelector(q), $$ = (q, el = document) => [...el.querySelectorAll(q)];
// The code on the page is the code in examples/ (tests/test_site.py checks that)
const TUTORIAL = $$("#code li").map((li) => li.textContent.replace(/\n$/, ""));
const FIRST = 25; // the line number of TUTORIAL[0]
const LOOP = TUTORIAL.slice(29 - FIRST);
const ROBUST = $("#robust-code").textContent.split("\n");

/** Run `fn` the first time the element is on screen. */
function onSight(el, fn, margin = "0px 0px -18% 0px") {
  const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); fn(); } }, { rootMargin: margin });
  io.observe(el);
}
const fitText = (c, text, width, size, font = HEAD, weight = 700) => { c.font = `${weight} ${size}px ${font}`; return Math.min(size, (size * width) / c.measureText(text).width); };

/* ---------- the big crash ---------- */
const picks = $$(".pick");
let pick = picks[0].dataset;
const hero = new Stage($("#crash"), (w) => (w < 700 ? w * 1.29 : w * 0.542), 1900, (W, H, dpr) => {
  const small = W < 700, k = small ? W / 390 : W / 1440;
  const w = (small ? 330 : 860) * k, h = (small ? 300 : 520) * k, x = (small ? -40 : 64) * k, y = (small ? 78 : 170) * k, wallX = (small ? 262 : 966) * k, floor = H - 1;
  const { code, error, verdict } = pick, seed = (small ? 11 : 29) + picks.findIndex((p) => p.dataset === pick) * 6;
  const sheet = codeSheet(dpr, { w, h, lines: small ? LOOP.slice(0, 11) : LOOP, from: 29, name: "examples/tutorial_agent.py", size: (small ? 11.5 : 18) * k, gap: (small ? 20 : 32) * k, left: (small ? 70 : 72) * k, top: (small ? 56 : 80) * k, bar: (small ? 30 : 44) * k,
    hot: pick.lines.split(",").map(Number), dots: [[(small ? 250 : 710) * k, (small ? 260 : 440) * k, (small ? 17 : 36) * k]] });
  const pieces = wreck({ w, h, count: small ? 70 : 150, seed, power: 1.02, reach: small ? 0.95 : 0.86, iy: 0.4, top: (small ? -62 : -100) * k, bottom: floor - y - 6 * k });
  const R = rng(5), speed = Array.from({ length: small ? 14 : 26 }, () => [y + R() * h, (small ? 60 : 150) * k + R() * (small ? 90 : 330) * k, 0.08 + R() * 0.25, (1 + R() * 3) * k]);
  const B = rng(9), hitX = wallX + 4 * k, hitY = y + h * 0.4;
  const burst = Array.from({ length: small ? 22 : 44 }, () => { const a = Math.PI * (0.5 + B()), r = ((small ? 10 : 26) + B() * 30) * k; return [a, r, r + ((small ? 50 : 120) + B() * (small ? 90 : 270)) * k, (1 + B() * 3.2) * k, 0.35 + B() * 0.6]; });
  const wallTop = (small ? 18 : 90) * k, face = WALL[verdict], dark = { [RED]: "#8e261d", [GREEN]: "#064c3d", [AMBER]: "#6d3a08" }[face], light = { [RED]: HOT, [GREEN]: "#10977b", [AMBER]: "#c87420" }[face];
  const run = { x, y, w, h, tilt: small ? -3 : -3.5, sheet, pieces, verdict, wallX, far: x + w + 60 * k, crack: PAPER };
  return (c, t) => {
    const hit = clamp((t - FLY) / (1 - FLY)), shake = verdict !== "hung" && hit > 0 && hit < 0.25 ? Math.sin(hit * 120) * 5 * k * (1 - hit * 4) : 0;
    c.globalAlpha = 1;
    for (const [sy, len, a, lw] of speed) { c.strokeStyle = `rgba(15,28,38,${a})`; c.lineWidth = lw; c.beginPath(); c.moveTo(0, sy); c.lineTo(len * (0.4 + 0.6 * clamp(t * 4)), sy); c.stroke(); }
    c.save(); c.translate(shake, 0);
    c.fillStyle = face; c.fillRect(wallX, wallTop, W - wallX + 20, floor - wallTop);
    c.fillStyle = dark; c.beginPath(); c.moveTo(wallX, wallTop); c.lineTo(wallX - (small ? 12 : 26) * k, wallTop + (small ? 10 : 20) * k); c.lineTo(wallX - (small ? 12 : 26) * k, floor); c.lineTo(wallX, floor); c.fill();
    c.fillStyle = light; c.fillRect(wallX, wallTop, W - wallX + 20, (small ? 7 : 12) * k);
    const pad = (small ? 10 : 38) * k, room = W - wallX - pad * 2, size = fitText(c, code, room, (small ? 84 : 306) * k), base = (small ? 190 : 440) * k;
    c.font = `700 ${size}px ${HEAD}`; c.fillStyle = "#fff"; c.textAlign = "left"; c.fillText(code, wallX + pad, base);
    const es = fitText(c, error, room, (small ? 11 : 21) * k, MONO, 400);
    c.font = `${es}px ${MONO}`; c.fillText(error, wallX + pad + 2 * k, base + (small ? 24 : 52) * k);
    c.restore();
    if (hit > 0 && verdict === "crashed") {
      const grow = 1 - Math.pow(1 - hit, 4);
      for (const [a, r0, r1, lw, al] of burst) { c.strokeStyle = `rgba(224,68,47,${al})`; c.lineWidth = lw; c.beginPath(); c.moveTo(hitX + Math.cos(a) * r0, hitY + Math.sin(a) * r0); c.lineTo(hitX + Math.cos(a) * (r0 + (r1 - r0) * grow), hitY + Math.sin(a) * (r0 + (r1 - r0) * grow)); c.stroke(); }
    }
    drawRun(c, run, t);
    if (hit > 0 && hit < 0.12 && verdict !== "hung") { c.fillStyle = `rgba(255,255,255,${0.5 * (1 - hit / 0.12)})`; c.fillRect(0, 0, W, H); }
  };
});
function choose(el) {
  picks.forEach((p) => p.setAttribute("aria-pressed", String(p === el)));
  pick = el.dataset;
  $("#at-start").textContent = pick.start; $("#at-mid b").textContent = pick.calls; $("#at-mid span").textContent = pick.mid;
  $("#at-end b").textContent = pick.time; $("#at-end span").textContent = pick.verdict; $("#at-end").dataset.verdict = pick.verdict;
  $("#crash").setAttribute("aria-label", `A sheet of agent code hits a wall marked ${pick.code}. Result: ${pick.verdict}, ${pick.time}.`);
  hero.reset(); hero.play();
}
picks.forEach((p) => p.addEventListener("click", () => choose(p)));

/* ---------- 24 small crashes ---------- */
$$(".shot").forEach((el, i) => {
  const { code, verdict } = el.dataset;
  const stage = new Stage($("canvas", el), 0.62, 1300, (W, H, dpr) => {
    const w = W * 0.6, h = H * 0.56, wallX = W * 0.72, R = rng(i + 3);
    for (let k = 0; k < 7; k++) R();
    const iy = 0.3 + R() * 0.4, tilt = verdict === "crashed" ? -6 + R() * 8 : verdict === "recovered" ? -2 : 0;
    const run = { x: W * 0.09, y: H * 0.2, w, h, tilt, wallX, far: W * 0.75, verdict, sheet: barSheet(dpr, { w, h, seed: i + 3 }), blank: barSheet(dpr, { w, h, seed: i + 3, blank: true }), pieces: verdict === "crashed" ? wreck({ w, h, count: 26, seed: i * 7 + 2, power: 1.05, reach: 1, iy }) : [] };
    return (c, t) => {
      c.fillStyle = "#1a2d3a"; c.fillRect(0, 0, W, H);
      c.strokeStyle = "#3f5563"; c.lineWidth = 1; c.beginPath(); c.moveTo(0, H * 0.86); c.lineTo(W, H * 0.86);
      for (let k = 0; k <= 20; k++) { c.moveTo((k * W) / 20, H * 0.86); c.lineTo((k * W) / 20, H * 0.86 + (k % 5 ? 4 : 8)); }
      c.stroke();
      c.fillStyle = WALL[verdict]; c.fillRect(wallX, H * 0.08, W - wallX, H * 0.78);
      const size = fitText(c, code, (W - wallX) * 0.78, W * 0.13);
      c.font = `700 ${size}px ${HEAD}`; c.fillStyle = "#fff"; c.textAlign = "center"; c.fillText(code, (wallX + W) / 2, H * 0.47 + size * 0.35);
      drawRun(c, run, t);
    };
  });
  stage.paint();
  onSight(el, () => stage.play((i % 6) * 110), "0px 0px -8% 0px");
  el.addEventListener("click", () => stage.play());
});

/* ---------- 33.3 against 100 ---------- */
const bad = new Stage($("#bad canvas"), (w) => (w < 520 ? w * 0.62 : w * 0.6), 1500, (W, H, dpr) => {
  const small = W < 520, k = W / (small ? 390 : 720), w = (small ? 250 : 430) * k, h = (small ? 170 : 300) * k, x = (small ? 78 : 170) * k, y = (small ? 32 : 60) * k;
  const sheet = codeSheet(dpr, { w, h, lines: LOOP, from: 29, name: "tutorial_agent.py", size: (small ? 8.5 : 14) * k, gap: (small ? 14 : 23.5) * k, left: (small ? 40 : 56) * k, top: (small ? 38 : 62) * k, bar: (small ? 22 : 34) * k });
  const run = { x, y, w, h, tilt: 5, sheet, pieces: wreck({ w, h, count: 60, seed: 77, power: 1.2, reach: 1.05, iy: 0.5, spread: 0.95, top: -y + 4, bottom: h + 40 * k }), verdict: "crashed", far: W };
  return (c, t) => drawRun(c, run, t);
});
const good = new Stage($("#good canvas"), (w) => (w < 520 ? w * 0.62 : w * 0.6), 1500, (W, H, dpr) => {
  const small = W < 520, k = W / (small ? 390 : 720), w = (small ? 270 : 470) * k, h = (small ? 190 : 330) * k, x = (small ? 24 : 56) * k, y = (small ? 20 : 46) * k;
  const sheet = codeSheet(dpr, { w, h, lines: ROBUST, from: 1, numbers: false, name: "robust_agent.py", size: (small ? 8.5 : 13) * k, gap: (small ? 14 : 24) * k, left: (small ? 24 : 34) * k, top: (small ? 38 : 62) * k, bar: (small ? 22 : 34) * k, dots: [[w - (small ? 26 : 44) * k, h - (small ? 26 : 44) * k, (small ? 14 : 24) * k]] });
  const R = rng(21), ix = x + w, iy = y + h * 0.55;
  const cracks = Array.from({ length: 13 }, () => { let a = R() * 6.28, px = ix, py = iy; const line = [[px, py]]; for (let j = 0; j < 4; j++) { a += (R() - 0.5) * 0.9; const l = ((small ? 14 : 34) + R() * (small ? 26 : 60)) * k; px += Math.cos(a) * l; py += Math.sin(a) * l; line.push([px, py]); } return line; });
  return (c, t) => {
    const fly = clamp(t / FLY), hit = clamp((t - FLY) / (1 - FLY)), n = 1 - Math.pow(1 - hit, 5);
    c.strokeStyle = "#064c3d"; c.lineWidth = (small ? 1.5 : 3) * k; c.lineJoin = "round";
    if (hit) for (const l of cracks) { c.beginPath(); l.forEach(([px, py], j) => { const f = clamp(n * 4 - j + 1), q = l[Math.max(0, j - 1)]; if (j) c.lineTo(q[0] + (px - q[0]) * f, q[1] + (py - q[1]) * f); else c.moveTo(px, py); }); c.stroke(); }
    c.save(); c.translate(x - (1 - fly * fly) * W + w / 2, y + h / 2); c.rotate((-2 * Math.PI) / 180); c.translate(-w / 2, -h / 2);
    c.fillStyle = "#064c3d"; c.fillRect(10 * k, 14 * k, w, h); c.drawImage(sheet, 0, 0, w, h); c.restore();
  };
});
for (const [stage, el] of [[bad, "#bad"], [good, "#good"]]) onSight($(`${el} canvas`), () => stage.play());

/* ---------- the four real apps ---------- */
$$(".app").forEach((el, i) => {
  const power = Number(el.dataset.damage);
  const stage = new Stage($("canvas", el), 0.63, 1200, (W, H, dpr) => {
    const w = W * 0.78, h = w * 0.667, x = W * 0.07, y = (H - h) / 2, sheet = barSheet(dpr, { w, h, seed: 60 + i, ink: true });
    const pieces = power ? wreck({ w, h, count: power > 0.5 ? 34 : 9, seed: 40 + i, power, reach: power > 0.5 ? 1 : 0.55, iy: 0.5, spread: 0.7, top: -y, bottom: h + y }) : [];
    return (c, t) => {
      c.save(); c.translate(x + w / 2, y + h / 2); c.rotate(((i % 2 ? -3 : 2) * Math.PI) / 180); c.translate(-w / 2, -h / 2);
      if (power) drawPieces(c, sheet, w, h, pieces, t);
      else { c.drawImage(sheet, 0, 0, w, h); marker(c, w * 0.96, h * 0.9, W * 0.08, GREEN); }
      c.restore();
    };
  });
  stage.paint(); onSight(el, () => stage.play(200));
});

/* ---------- the last crash ---------- */
const last = new Stage($("#last"), (w) => (w < 700 ? w * 0.78 : w * 0.95), 2200, (W, H, dpr) => {
  const small = W < 450, w = W * 0.8, h = w * 0.56, y = H * 0.26, x = W * 0.12, k = w / 760;
  const sheet = codeSheet(dpr, { w, h, lines: LOOP, from: 29, name: "your_agent.py", bg: "#203644", size: 17 * k, gap: 28 * k, left: 66 * k, top: 78 * k, bar: 42 * k });
  const pieces = wreck({ w, h, count: small ? 60 : 110, seed: 101, power: 1.4, reach: 1.3, iy: 0.5, spread: 1.05, top: -y + 4, bottom: H - y - 4 });
  return (c, t) => { c.save(); c.translate(x + w / 2, y + h / 2); c.rotate(-0.1); c.translate(-w / 2, -h / 2); drawPieces(c, sheet, w, h, pieces, t); c.restore(); };
});
onSight($("#last"), () => last.play(250));

/* ---------- copy buttons ---------- */
$$(".cmd button").forEach((b) => b.addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("code", b.parentElement).textContent); b.textContent = "Copied"; } catch { b.textContent = "Press Ctrl+C"; getSelection().selectAllChildren($("code", b.parentElement)); }
  setTimeout(() => { b.textContent = "Copy"; }, 1800);
}));

// Canvas text needs the fonts first; everything else on the page is already readable.
const fonts = ["700 40px 'Barlow Condensed'", "16px 'JetBrains Mono'"].map((f) => document.fonts.load(f));
Promise.race([Promise.all(fonts), new Promise((ok) => setTimeout(ok, 1500))]).finally(() => choose(picks[0]));
document.fonts.ready.then(() => document.documentElement.classList.add("ready"));
