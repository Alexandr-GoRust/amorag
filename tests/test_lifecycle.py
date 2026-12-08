"""Lifecycle tests: agent, таймстемпы, update по id, supersede, delete.

Гоняются против живого Qdrant (127.0.0.1:6333) в изолированной коллекции
amorag_test — создаётся и удаётся тестом. Prod-коллекция amorag не затрагивается.
"""
import time

import pytest

from amorag.store import QdrantStore

COLLECTION = "amorag_test"


@pytest.fixture()
def store():
    import qdrant_client

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield s
    qdrant_client.QdrantClient(url="http://127.0.0.1:6333").delete_collection(COLLECTION)


def _add(s, text, agent="test-agent", tag="env", point_id=None):
    return s.upsert(
        text,
        payload={"source": "pytest", "agent": agent, "tag": tag},
        point_id=point_id,
    )


def test_add_records_agent_and_timestamps(store):
    pid = _add(store, "факт про harness2 поднят minimax-code")
    hit = [h for h in store.search("harness2", limit=5) if h["_id"] == pid][0]
    assert hit["agent"] == "test-agent"
    assert hit["created_at"]
    assert hit["updated_at"]


def test_update_by_id_preserves_created_at(store):
    pid = _add(store, "факт версия один")
    time.sleep(1.1)
    _add(store, "факт версия два исправленная", point_id=pid)
    hit = [h for h in store.search("факт версия", limit=5) if h["_id"] == pid][0]
    assert hit["memory"] == "факт версия два исправленная"
    assert hit["created_at"] < hit["updated_at"]


def test_supersede_hides_old_and_links_replacement(store):
    old_id = _add(store, "harness2 используется в проекте")
    new_id = store.supersede(
        old_id,
        new_text="harness2 отменён, используется harness3",
        payload={"source": "pytest", "agent": "hermes", "tag": "env"},
    )
    visible = {h["_id"] for h in store.search("harness", limit=10)}
    assert old_id not in visible
    assert new_id in visible

    all_hits = {h["_id"]: h for h in store.search("harness", limit=10, include_superseded=True)}
    assert all_hits[old_id]["superseded"] is True
    assert all_hits[old_id]["superseded_by"] == new_id
    assert all_hits[new_id]["supersedes"] == old_id


def test_supersede_without_replacement_marks_only(store):
    pid = _add(store, "одиночный устаревший факт")
    assert store.supersede(pid) is None
    visible = {h["_id"] for h in store.search("одиночный", limit=5)}
    assert pid not in visible


def test_delete_removes_point(store):
    pid = _add(store, "мусорный факт на удаление")
    n_before = store.count()
    store.delete(pid)
    assert store.count() == n_before - 1
