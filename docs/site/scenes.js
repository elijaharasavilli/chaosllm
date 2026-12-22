// Draws the crash scenes on <canvas>: a sheet of code, a wall, and what is left of the sheet.
import { pose, rng, wreck } from "./crash.js";

export const INK = "#0f1c26", PAPER = "#f3f5f4", RED = "#c23a2e", HOT = "#e0442f", GREEN = "#0b7a63", AMBER = "#a55a10", GREY = "#2b3f4c";
const MONO = '"JetBrains Mono", ui-monospace, monospace', HEAD = '"Barlow Condensed", "Arial Narrow", sans-serif';
export const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const WALL = { crashed: RED, "wrong output": RED, recovered: GREEN, hung: AMBER, "not triggered": GREY };

/** The quartered circle that is stuck on crash test cars. */
export function marker(c, x, y, r, ink = INK, light = "#fff") {
  c.save(); c.translate(x, y);
  c.beginPath(); c.arc(0, 0, r, 0, 7); c.fillStyle = light; c.fill(); c.lineWidth = r * 0.12; c.strokeStyle = ink; c.stroke();
  c.fillStyle = ink;
  for (const a of [-Math.PI / 2, Math.PI / 2]) { c.beginPath(); c.moveTo(0, 0); c.arc(0, 0, r, a, a + Math.PI / 2); c.fill(); }
  c.restore();
}

/** Split a line of Python into [text, colour] parts. */
export function paint(line) {
  const out = [];
  const re = /("[^"]*")|\b(while|if|not|for|in|break|from|import|def|return|try|except|as|raise|or|else|elif)\b/g;
  let at = 0;
  for (const m of line.matchAll(re)) {
    if (m.index > at) out.push([line.slice(at, m.index), "#e4eae8"]);
    out.push([m[0], m[1] ? "#8fd3bd" : "#f0897c"]);
    at = m.index + m[0].length;
  }
  if (at < line.length) out.push([line.slice(at), "#e4eae8"]);
  return out;
}

function off(w, h, ratio, draw) {
  const el = document.createElement("canvas");
  el.width = Math.ceil(w * ratio); el.height = Math.ceil(h * ratio);
  const c = el.getContext("2d"); c.scale(ratio, ratio); draw(c);
  return el;
}

/** A sheet of real code. */
export function codeSheet(ratio, { w, h, lines, from, name, size, gap, left, top, bar, hot = [], bg = INK, numbers = true, dots = [] }) {
  return off(w, h, ratio, (c) => {
    c.fillStyle = bg; c.fillRect(0, 0, w, h);
    lines.forEach((l, i) => {
      const y = top + i * gap;
      if (hot.includes(from + i)) { c.fillStyle = "rgba(194,58,46,.55)"; c.fillRect(0, y - gap * 0.72, w, gap + 0.5); }
      if (numbers) { c.font = `${size * 0.8}px ${MONO}`; c.fillStyle = "#6d838f"; c.textAlign = "right"; c.fillText(String(from + i), left - 14 * (size / 17), y); }
      c.font = `${size}px ${MONO}`; c.textAlign = "left";
      let x = left;
      for (const [t, colour] of paint(l)) { c.fillStyle = colour; c.fillText(t, x, y); x += c.measureText(t).width; }
    });
    c.fillStyle = "#182a36"; c.fillRect(0, 0, w, bar);
    c.font = `${size * 0.84}px ${MONO}`; c.fillStyle = "#c4d1d7"; c.textAlign = "left"; c.fillText(name, bar * 0.45, bar * 0.65);
    for (const [x, y, r] of dots) marker(c, x, y, r);
  });
}

/** A small sheet with bars instead of words. `ink` makes it dark. */
export function barSheet(ratio, { w, h, seed, ink = false, blank = false }) {
  const R = rng(seed);
  return off(w, h, ratio, (c) => {
    c.fillStyle = ink ? INK : PAPER; c.fillRect(0, 0, w, h);
    c.fillStyle = ink ? "#2b4250" : "#c9d3d6"; c.fillRect(0, 0, w, h * 0.13);
    for (let k = 0; k < 7; k++) {
      const len = 0.3 + R() * 0.42;
      if (blank) continue;
      c.fillStyle = k === 3 ? (ink ? "#f0897c" : RED) : ink ? (k === 5 ? "#8fd3bd" : "#b9c6cb") : "#5d717c";
      c.fillRect(w * (0.07 + (k % 3) * 0.05), h * (0.22 + k * 0.105), w * len, h * 0.045);
    }
  });
}

/** Draw the pieces of a sheet at moment k. */
export function drawPieces(c, sheet, w, h, pieces, k) {
  const rx = sheet.width / w, ry = sheet.height / h;
  for (const p of pieces) {
    const q = pose(p, k);
    c.save();
    c.translate(q.x, q.y); c.rotate(q.axis); c.scale(q.sx, q.sy); c.rotate(q.turn - q.axis); c.translate(-p.cx, -p.cy);
    const path = new Path2D();
    let x0 = w, y0 = h, x1 = 0, y1 = 0;
    p.poly.forEach(([x, y], i) => { if (i) path.lineTo(x, y); else path.moveTo(x, y); x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); });
    path.closePath();
    if (p.t > 0.03 && q.e > 0.02) { c.save(); c.translate((w / 280) * q.e, (w / 210) * q.e); c.fillStyle = "#050b0f"; c.fill(path); c.restore(); }
    c.save(); c.clip(path); c.drawImage(sheet, x0 * rx, y0 * ry, Math.max(1, (x1 - x0) * rx), Math.max(1, (y1 - y0) * ry), x0, y0, x1 - x0, y1 - y0); c.restore();
    c.fillStyle = `rgba(${p.light > 0 ? "255,255,255" : "0,0,0"},${Math.min(0.42, Math.abs(p.light) * 0.55) * q.e})`; c.fill(path);
    c.strokeStyle = `rgba(127,149,160,${(p.t > 0.01 ? 0.5 : 0.18) * Math.min(1, q.e * 4)})`; c.lineWidth = Math.max(0.5, w / 1100); c.stroke(path);
    c.restore();
  }
}

const easeIn = (t) => t * t;
/** Where the sheet is before it hits (1 = far left, 0 = at the wall). */
const FLY = 0.24;
const clamp = (v) => Math.min(1, Math.max(0, v));

/** One crash: sheet, wall and verdict, for a moment t from 0 to 1. Used by the big scene and all small ones. */
export function drawRun(c, s, t) {
  const { x, y, w, h, tilt, sheet, pieces, verdict, wallX, far } = s;
  const fly = clamp(t / FLY), hit = clamp((t - FLY) / (1 - FLY));
  if (verdict === "not triggered") {
    c.setLineDash([5, 5]); c.strokeStyle = "#9fb0b9"; c.lineWidth = 1.5; c.strokeRect(x, y, w, h); c.setLineDash([]);
    return;
  }
  const from = -(1 - easeIn(fly)) * far;
  const put = (dx, alpha = 1, turn = tilt) => { c.save(); c.globalAlpha = alpha; c.translate(x + dx + w / 2, y + h / 2); c.rotate((turn * Math.PI) / 180); c.translate(-w / 2, -h / 2); };
  if (verdict === "hung") { // it never arrives and never comes back
    const near = -(1 - (1 - Math.pow(1 - clamp(t / 0.6), 3))) * far;
    for (let k = 3; k; k--) { put(near - k * w * 0.058, 0.12 + 0.06 * (3 - k), 0); c.drawImage(sheet, 0, 0, w, h); c.restore(); }
    put(near, 1, 0); c.drawImage(sheet, 0, 0, w, h); c.restore();
    return;
  }
  if (verdict === "crashed") { put(from); if (hit) drawPieces(c, sheet, w, h, pieces, hit); else c.drawImage(sheet, 0, 0, w, h); c.restore(); return; }
  // recovered: it hits, bounces back a little and keeps one crack; wrong output: it arrives empty
  const bounce = hit ? -Math.sin(Math.min(1, hit * 2.2) * Math.PI) * w * 0.12 * (1 - hit) : 0;
  put(from + bounce, 1, tilt * clamp(hit * 3));
  c.drawImage(sheet, 0, 0, w, h);
  if (verdict === "wrong output") { c.globalAlpha = clamp(hit * 2.5); c.drawImage(s.blank, 0, 0, w, h); }
  if (verdict === "recovered" && hit > 0) {
    c.strokeStyle = s.crack || INK; c.lineWidth = Math.max(1.5, w / 170); c.beginPath(); c.moveTo(w, h * 0.4); c.lineTo(w * 0.9, h * 0.45); c.lineTo(w * 0.95, h * 0.5); c.lineTo(w * 0.82, h * 0.6); c.stroke();
  }
  c.restore();
}
export { FLY, WALL, HEAD, MONO, clamp };

/** A canvas that keeps its size, draws `scene(c, width, height, t)` and can play it from t = 0 to 1. */
export class Stage {
  constructor(el, ratio, ms, setup) {
    Object.assign(this, { el, ms, setup, ratio, t: 0, raf: 0 });
    new ResizeObserver(() => { if (this.fit()) this.paint(); }).observe(el);
    this.fit();
  }
  fit() {
    const w = this.el.clientWidth;
    if (!w || w === this.w) return false;
    this.w = w; this.h = Math.round(typeof this.ratio === "function" ? this.ratio(w) : w * this.ratio);
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.el.width = Math.round(w * this.dpr); this.el.height = Math.round(this.h * this.dpr); this.el.style.height = `${this.h}px`;
    this.scene = null;
    return true;
  }
  paint() {
    if (!this.w) return;
    this.scene ||= this.setup(this.w, this.h, this.dpr);
    const c = this.el.getContext("2d");
    c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0); c.clearRect(0, 0, this.w, this.h);
    this.scene(c, this.t);
  }
  /** Forget the drawn scene, for example after another failure was picked. */
  reset() { this.scene = null; }
  end() { cancelAnimationFrame(this.raf); this.t = 1; this.paint(); }
  play(wait = 0) {
    cancelAnimationFrame(this.raf);
    if (calm()) return this.end();
    this.t = 0; this.paint();
    const start = performance.now() + wait;
    const step = (now) => {
      this.t = clamp((now - start) / this.ms); this.paint();
      if (this.t < 1) this.raf = requestAnimationFrame(step);
    };
    this.raf = requestAnimationFrame(step);
  }
}
export { wreck, rng };
