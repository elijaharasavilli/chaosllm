// The crash maths behind the website. Run with: node --test tests/site.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../docs/site/crash.js", import.meta.url), "utf8");
const { cells, pose, rng, wreck } = await import(`data:text/javascript,${encodeURIComponent(source)}`);
const area = (p) => Math.abs(p.reduce((s, a, i) => { const b = p[(i + 1) % p.length]; return s + a[0] * b[1] - b[0] * a[1]; }, 0) / 2);
const HERO = { w: 860, h: 520, count: 150, seed: 29, power: 1.02, reach: 0.86, iy: 0.4, top: -100, bottom: 560 };

test("the pieces make exactly the whole sheet, with no holes and no overlaps", () => {
  for (const seed of [1, 29, 77, 101]) {
    const total = wreck({ ...HERO, seed }).reduce((s, p) => s + area(p.poly), 0);
    assert.ok(Math.abs(total - 860 * 520) < 1, `seed ${seed}: ${total}`);
  }
});

test("before the crash every piece is in its own place, unturned and full size", () => {
  for (const p of wreck(HERO)) {
    const q = pose(p, 0);
    assert.deepEqual([q.x, q.y, q.sx, q.sy, q.turn + 0], [p.cx, p.cy, 1, 1, 0]);
  }
});

test("after the crash the loose pieces stay between ceiling and floor", () => {
  for (const p of wreck(HERO)) {
    const y = pose(p, 1).y;
    if (p.t > 0.03) assert.ok(y > -100 && y < 560);
  }
});

test("the same seed is the same crash, another seed is another crash", () => {
  assert.deepEqual(wreck(HERO), wreck(HERO));
  assert.notDeepEqual(wreck(HERO)[0], wreck({ ...HERO, seed: 30 })[0]);
  assert.equal(rng(5)(), rng(5)());
});

test("one point gets the whole box, and nothing is ever NaN", () => {
  assert.equal(area(cells([[3, 4]], 10, 20)[0]), 200);
  assert.ok(!JSON.stringify(wreck({ w: 100, h: 60, count: 26, seed: 2, reach: 1 })).includes("null"));
});
