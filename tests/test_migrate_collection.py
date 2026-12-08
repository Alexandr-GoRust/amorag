"""Сценарий переноса коллекции (scripts/migrate_collection.py): точки копируются как есть,
пустая существующая цель — не препятствие, непустая — отказ без изменений.

Гоняется на отдельных тестовых коллекциях amorag_test_mig_src / amorag_test_mig_dst.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "migrate_collection.py"
SRC = "amorag_test_mig_src"
DST = "amorag_test_mig_dst"


def _drop(name):
    from amorag.store import QdrantStore

    s = QdrantStore(collection=name)
    names = {c.name for c in s._get_client().get_collections().collections}
    if name in names:
        s.delete_collection()


@pytest.fixture()
def src():
    from amorag.store import QdrantStore

    s = QdrantStore(collection=SRC)
    s.ensure_collection()
    s.upsert("факт для переноса", {"source": "pytest", "tags": ["mig"]})
    yield s
    s.delete_collection()


def _run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=180)


def test_copies_points_as_is(src):
    try:
        r = _run("--source", SRC, "--target", DST)
        assert r.returncode == 0, r.stderr
        assert "VERIFICATION: количество совпадает" in r.stdout
        from amorag.store import QdrantStore

        assert QdrantStore(collection=DST).count() == 1
    finally:
        _drop(DST)


def test_empty_existing_target_is_accepted(src):
    """Приложение при первом старте уже создало пустую коллекцию нового имени —
    перенос идёт в неё, а не требует удалять коллекцию руками."""
    from amorag.store import QdrantStore

    QdrantStore(collection=DST).ensure_collection()
    try:
        r = _run("--source", SRC, "--target", DST)
        assert r.returncode == 0, r.stderr
        assert "уже существует и пуста" in r.stdout
        assert QdrantStore(collection=DST).count() == 1
    finally:
        _drop(DST)


def test_non_empty_target_is_rejected(src):
    """Непустая цель — отказ до записи: данные не смешиваются."""
    from amorag.store import QdrantStore

    t = QdrantStore(collection=DST)
    t.ensure_collection()
    t.upsert("чужой факт", {"source": "pytest", "tags": ["mig"]})
    try:
        r = _run("--source", SRC, "--target", DST)
        assert r.returncode == 1
        assert "не пуста" in r.stderr
        assert t.count() == 1, "непустая цель была изменена"
    finally:
        _drop(DST)
