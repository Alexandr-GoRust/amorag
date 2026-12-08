/* Graph layout helpers (№8 release-gate: раскладка графа без O(N²)).
 *
 * Кластерная релаксация: притяжение точек к центру кластера + отталкивание
 * ближних соседей. Наивное попарное отталкивание — O(N² × итерации): на 10k
 * фактов это миллиарды сравнений. Отталкивание действует только в радиусе 10,
 * поэтому ищем соседей через пространственную сетку (ячейка 10×10) — O(N × k).
 *
 * Подключение: <script src="/static/graph-layout.js"></script> → window.GraphLayout.
 * Тестируется в node без браузера (UMD: window или module.exports).
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.GraphLayout = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var CELL = 10;       // размер ячейки = радиус действия отталкивания
  var RADIUS2 = 100;   // d2 < 100 — как в прежней раскладке
  var FORCE = 0.18;    // коэффициент силы отталкивания
  var RANGE = 10;      // дальность силы (согласована с прежней: 10 - d)

  /* Отталкивание ближних соседей через сетку. Эквивалент наивной
   * пары-пары (сила симметрична), но каждая упорядоченная пара
   * рассматривается один раз. */
  function repulsionGrid(pts) {
    var grid = new Map();
    for (var i = 0; i < pts.length; i++) {
      var p = pts[i];
      var key = Math.floor(p.x / CELL) + ":" + Math.floor(p.y / CELL);
      var cell = grid.get(key);
      if (!cell) { cell = []; grid.set(key, cell); }
      cell.push(p);
    }
    for (var j = 0; j < pts.length; j++) {
      var a = pts[j];
      var cx = Math.floor(a.x / CELL), cy = Math.floor(a.y / CELL);
      for (var gx = cx - 1; gx <= cx + 1; gx++) {
        for (var gy = cy - 1; gy <= cy + 1; gy++) {
          var bucket = grid.get(gx + ":" + gy);
          if (!bucket) continue;
          for (var k = 0; k < bucket.length; k++) {
            var b = bucket[k];
            if (b === a) continue;
            var dx = b.x - a.x, dy = b.y - a.y;
            var d2 = dx * dx + dy * dy;
            if (d2 >= RADIUS2) continue;
            var d = Math.sqrt(d2) || 0.5;
            var f = (RANGE - d) / d * FORCE;
            dx *= f; dy *= f;
            /* только текущей точке: пара встретится дважды (a→b и b→a),
             * суммарно получится ровно та же симметричная сила, что в наивной
             * попарной версии (эквивалентность проверена тестом) */
            a.vx -= dx; a.vy -= dy;
          }
        }
      }
    }
  }

  /* Релаксация: притяжение к центру кластера + grid-отталкивание. */
  function relaxCluster(pts, centers, iterations) {
    for (var it = 0; it < iterations; it++) {
      for (var i = 0; i < pts.length; i++) {
        var p = pts[i];
        var c = centers[p.mt];
        p.vx += (c.x - p.x) * 0.02;
        p.vy += (c.y - p.y) * 0.02;
        p.vx *= 0.85; p.vy *= 0.85;
      }
      repulsionGrid(pts);
      for (var j = 0; j < pts.length; j++) {
        pts[j].x += pts[j].vx;
        pts[j].y += pts[j].vy;
      }
    }
  }

  return { repulsionGrid: repulsionGrid, relaxCluster: relaxCluster, CELL: CELL };
});
