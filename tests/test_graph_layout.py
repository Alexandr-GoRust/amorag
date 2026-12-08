"""№8 release-gate: раскладка графа через пространственную сетку.

graph.html использует graph-layout.js: отталкивание ближних соседей ищется
по сетке (O(N*k)) вместо попарного перебора (O(N^2) * итерации). Тест гоняет
node-скрипт: эквивалентность силы наивной версии + 5000 точек x 160 итераций
быстрее 3с. Пропускается, если node недоступен.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "tests/browser/layout_check.mjs"


def test_grid_layout_equivalent_and_fast():
    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен")
    r = subprocess.run([node, str(SCRIPT)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"layout_check упал: {r.stdout}\n{r.stderr}"
    assert "PASS" in r.stdout
