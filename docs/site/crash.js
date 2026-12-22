// The crash test engine. It breaks a sheet of code into pieces (a Voronoi diagram, denser near the
// impact) and moves every piece from "whole" (k = 0) to "wrecked" (k = 1). No libraries, no DOM.

/** Small seeded random generator, so every visitor sees the same crash. */
export function rng(seed) {
  let s = seed | 0;
  return () => {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Voronoi cells of the points inside a w x h box: start with the box, cut it by each neighbour's halfway line. */
export function cells(points, w, h) {
  return points.map(([px, py], i) => {
    let poly = [[0, 0], [w, 0], [w, h], [0, h]];
    const others = points.map(([x, y], j) => ({ x, y, j, d: (x - px) ** 2 + (y - py) ** 2 })).filter((o) => o.j !== i && o.d > 0).sort((a, b) => a.d - b.d);
    for (const o of others) {
      const reach = Math.max(...poly.map(([x, y]) => (x - px) ** 2 + (y - py) ** 2));
      if (o.d > 4 * reach) break; // too far away to cut anything
      const nx = o.x - px, ny = o.y - py, c = (o.x * o.x + o.y * o.y - px * px - py * py) / 2;
      const side = ([x, y]) => x * nx + y * ny - c;
      const out = [];
      poly.forEach((a, k) => {
        const b = poly[(k + 1) % poly.length], sa = side(a), sb = side(b);
        if (sa <= 0) out.push(a);
        if (sa < 0 !== sb < 0 && sa !== sb) { const t = sa / (sa - sb); out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
      });
      poly = out;
      if (poly.length < 3) return [];
    }
    return poly;
  });
}

/** The pieces of a w x h sheet that hit something with its right edge, and where each one ends up. */
export function wreck({ w, h, count, seed, power = 1, reach = 0.8, iy = 0.46, spread = 1, top = -Infinity, bottom = Infinity }) {
  const R = rng(seed), hitY = h * iy, far = w * reach, pts = [];
  while (pts.length < count) {
    const r = Math.pow(R(), 1.7) * w * 1.15, a = Math.PI * (0.5 + R());
    const x = w + Math.cos(a) * r, y = hitY + Math.sin(a) * r;
    if (x >= 0 && x <= w && y >= 0 && y <= h) pts.push([x, y]);
  }
  for (let k = 0; k < count * 0.12; k++) pts.push([R() * w * 0.5, R() * h]);
  const pieces = [];
  for (const poly of cells(pts, w, h)) {
    if (poly.length < 3) continue;
    const cx = poly.reduce((s, p) => s + p[0], 0) / poly.length, cy = poly.reduce((s, p) => s + p[1], 0) / poly.length;
    const near = Math.max(0, 1 - Math.hypot(cx - w, (cy - hitY) * 1.1) / far); // 1 at the impact, 0 far away
    const t = Math.pow(near, 1.25) * power;
    const z = t * (R() * 1.5 - 0.45), scale = 1 + Math.max(-0.35, z * 0.55);
    const dx = -t * (R() * 0.42 + 0.04) * w * spread * 0.75;
    let y = cy + (((cy - hitY) / h) * 1.5 + (R() - 0.5) * 0.7) * t * h * 1.05 * spread;
    const turn = (R() - 0.5) * t * 4, tilt = Math.cos(R() * 1.25 * Math.min(1, t * 1.4)), axis = R() * Math.PI;
    if (t > 0.03) { // stay between the ceiling and the floor
      const size = Math.max(...poly.map((p) => Math.hypot(p[0] - cx, p[1] - cy))) * scale;
      y = Math.max(top + size * (1 + R() * 0.25), Math.min(bottom - size * (0.8 + R() * 0.35), y));
    }
    pieces.push({ poly, cx, cy, dx, dy: y - cy, turn, tilt, axis, scale, z, t, near, light: (R() - 0.45) * Math.min(1, t * 1.6) });
  }
  return pieces.sort((a, b) => a.z - b.z);
}

/** Where one piece is at moment k (0 = whole, 1 = wrecked). Pieces near the impact leave first. */
export function pose(p, k) {
  const wait = (1 - p.near) * 0.22, u = Math.min(1, Math.max(0, (k - wait) / (1 - wait)));
  const e = u >= 1 ? 1 : 1 - Math.pow(2, -9 * u);
  return { x: p.cx + p.dx * e, y: p.cy + p.dy * e, sx: 1 + (p.scale * p.tilt - 1) * e, sy: 1 + (p.scale - 1) * e, turn: p.turn * e, axis: p.axis, e };
}
