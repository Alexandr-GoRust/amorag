/* Проверка graph-layout.js (№8): эквивалентность grid-отталкивания наивному
 * попарному + производительность на 5000 точках × 160 итераций.
 * Запуск: node tests/browser/layout_check.mjs — exit 1 при провале. */
import { createRequire } from "module";
import GraphLayout from "../../src/amorag/web/static/graph-layout.js";

function naive(pts) {
  for (let i = 0; i < pts.length; i++)
    for (let j = i + 1; j < pts.length; j++) {
      const a = pts[i], b = pts[j];
      let dx = b.x - a.x, dy = b.y - a.y;
      const d2 = dx * dx + dy * dy;
      if (d2 < 100) {
        const d = Math.sqrt(d2) || 0.5;
        const f = (10 - d) / d * 0.18;
        dx *= f; dy *= f;
        a.vx -= dx; a.vy -= dy; b.vx += dx; b.vy += dy;
      }
    }
}

function mkPts(n) {
  const pts = [];
  let seed = 42;
  const rnd = () => (seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31;
  for (let i = 0; i < n; i++) pts.push({ x: rnd() * 600, y: rnd() * 600, vx: 0, vy: 0 });
  return pts;
}

// 1. эквивалентность
const A = mkPts(300);
const B = mkPts(300).map(p => ({ ...p }));
GraphLayout.repulsionGrid(A);
naive(B);
let maxD = 0;
for (let i = 0; i < A.length; i++) {
  maxD = Math.max(maxD, Math.abs(A[i].vx - B[i].vx), Math.abs(A[i].vy - B[i].vy));
}
console.log("эквивалентность max |дv|:", maxD.toFixed(12));
if (maxD >= 1e-9) { console.error("FAIL: сила отличается от наивной"); process.exit(1); }

// 2. производительность
const big = mkPts(5000).map(p => ({ ...p, mt: "c1" }));
const centers = { c1: { x: 300, y: 300 } };
const t0 = performance.now();
GraphLayout.relaxCluster(big, centers, 160);
const ms = performance.now() - t0;
console.log("relaxCluster 5000 x 160:", Math.round(ms), "мс");
if (ms >= 3000) { console.error("FAIL: медленнее 3с"); process.exit(1); }
console.log("PASS");
