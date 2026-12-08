"""H-09: disaster-recovery тест — export → удаление коллекции → import → сверка.

Гоняется на отдельной коллекции amorag_test_dr (fixture создаёт и удаляет).
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

COLLECTION = "amorag_test_dr"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield s
    s.delete_collection()


def _cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "amorag.cli", *args],
        capture_output=True, text=True, timeout=180,
        env={"PATH": "/usr/bin:/bin", "AMORAG_COLLECTION": COLLECTION},
    )


def test_backup_restore_roundtrip(store, tmp_path):
    """H-09: export → удаление → import в новую коллекцию → count/search/lifecycle живы."""
    a = store.upsert("факт А для dr", {"source": "pytest", "tags": ["dr"]})
    b = store.upsert("факт Б для dr", {"source": "pytest", "tags": ["dr"]})
    repl = store.supersede(a, "факт А заменён", {"source": "pytest", "tags": ["dr"]})

    backup = tmp_path / "backup.jsonl"
    r = _cli("export", str(backup))
    assert r.returncode == 0, r.stderr
    lines = [json.loads(l) for l in backup.read_text(encoding="utf-8").splitlines() if l.strip()]
    # первая строка — заголовок формата (v1, число фактов)
    header, facts = lines[0], lines[1:]
    assert header["_format"] == "amorag-backup" and header["version"] == 1
    assert header["count"] == 3
    assert len(facts) == 3

    # restore в НОВУЮ коллекцию (полная потеря исходной)
    restored_collection = f"{COLLECTION}_restored"
    r = _cli("import", str(backup), "--collection", restored_collection)
    assert r.returncode == 0, r.stderr
    assert "imported 3" in r.stdout

    from amorag.store import QdrantStore

    s2 = QdrantStore(collection=restored_collection)
    s2.ensure_collection()
    try:
        assert s2.count() == 3
        # поиск работает (векторы пере-созданы import'ом)
        hits = s2.search("факт Б для dr", limit=3)
        assert hits and hits[0]["memory"] == "факт Б для dr"
        # id и lifecycle-связки сохранены
        old = s2.get(a)
        assert old and old.get("superseded") is True
        assert old.get("superseded_by") == repl
        rp = s2.get(repl)
        assert rp and rp.get("supersedes") == a
    finally:
        s2.delete_collection()


# ─── проверка файла до первой записи (аудит AMO-P2-01) ───

GOOD_HEADER = {"_format": "amorag-backup", "version": 1, "count": 3}


def _write_backup(path, header, rows):
    lines = [json.dumps(header, ensure_ascii=False)] + [json.dumps(r, ensure_ascii=False) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fact(memory):
    return {"id": None, "memory": memory, "payload": {"source": "pytest", "tags": ["dr"]}}


def _names(store):
    return [c.name for c in store._get_client().get_collections().collections]


def _count_then_drop(collection):
    from amorag.store import QdrantStore

    s = QdrantStore(collection=collection)
    try:
        return s._get_client().count(collection, exact=True).count
    finally:
        s.delete_collection()


@pytest.mark.parametrize("fmt,declared,rows", [
    ("foreign-backup", 3, [_fact("a"), _fact("b"), _fact("c")]),   # чужой заголовок, полный файл
    ("amorag-backup", 5, [_fact("a"), _fact("b")]),                # усечён: заявлено 5, в файле 2
    ("amorag-backup", 3, [_fact("a")]),                            # усечён до одной записи
])
def test_import_rejects_bad_file_before_any_write(store, tmp_path, request, fmt, declared, rows):
    """Неизвестный заголовок или усечённый файл — exit 1, и целевая коллекция даже не создана."""
    # своё имя коллекции на каждый вариант: поломанный код может оставить коллекцию после предыдущего
    target = "amorag_test_dr_" + request.node.name.split("[", 1)[1].rstrip("]")
    bad = tmp_path / "bad.jsonl"
    _write_backup(bad, {"_format": fmt, "version": 1, "count": declared}, rows)
    r = _cli("import", str(bad), "--collection", target)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ничего не записано" in r.stdout
    assert target not in _names(store), "целевая коллекция создана — запись началась"


def test_import_rejects_newer_backup_version_before_any_write(store, tmp_path):
    target = "amorag_test_dr_newer"
    bad = tmp_path / "newer.jsonl"
    _write_backup(bad, {"_format": "amorag-backup", "version": 2, "count": 1}, [_fact("a")])
    r = _cli("import", str(bad), "--collection", target)
    assert r.returncode == 1 and "ничего не записано" in r.stdout
    assert target not in _names(store)


def test_import_rejects_broken_line_before_any_write(store, tmp_path):
    target = "amorag_test_dr_broken"
    bad = tmp_path / "broken.jsonl"
    _write_backup(bad, GOOD_HEADER, [_fact("a")])
    with open(bad, "a", encoding="utf-8") as fh:
        fh.write("{это не json\n")
    r = _cli("import", str(bad), "--collection", target)
    assert r.returncode == 1 and "ничего не записано" in r.stdout
    assert target not in _names(store)


def test_import_full_file_restores_everything(store, tmp_path):
    target = "amorag_test_dr_ok"
    good = tmp_path / "good.jsonl"
    _write_backup(good, GOOD_HEADER, [_fact("a"), _fact("b"), _fact("c")])
    r = _cli("import", str(good), "--collection", target)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "imported 3 facts, skipped 0" in r.stdout
    assert _count_then_drop(target) == 3


def test_import_unwritable_row_is_failure_not_silent_skip(store, tmp_path):
    """Запись, которую не удалось восстановить, — ошибка (exit 1), а не тихий пропуск."""
    target = "amorag_test_dr_skip"
    bad = tmp_path / "skip.jsonl"
    _write_backup(bad, {"_format": "amorag-backup", "version": 1, "count": 2}, [_fact("a"), _fact("")])
    r = _cli("import", str(bad), "--collection", target)
    assert r.returncode == 1
    assert "imported 1 facts, skipped 1" in r.stdout
    assert _count_then_drop(target) == 1
