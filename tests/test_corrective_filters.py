"""Регрессионные тесты corrective patch по аудиту DEV_22CAB4F.

DEV-H-01: legacy-факт (tag без tags[]) находится фильтром tag.
DEV-H-02: untagged — отсутствующие поля, tag="", tags=[] (канон «нет тега»).
DEV-M-01: индексы создаются и на существующей коллекции; сбой создания
          индекса не порождает NameError.
DEV-M-02: холодный list не вызывает PCA.
"""

import os

import pytest
from qdrant_client import models

COLLECTION = "amorag_test_corrective"


@pytest.fixture()
def svc(monkeypatch):
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    from amorag.embedder import OllamaEmbedder

    monkeypatch.setattr(OllamaEmbedder, "embed", lambda self, text: [0.001] * self.dim)
    from amorag.service import FactService
    from amorag.store import QdrantStore

    store = QdrantStore(collection=COLLECTION)
    store.ensure_collection()
    service = FactService(store)
    yield service, store
    store.delete_collection()


# ── DEV-H-01: legacy tag ─────────────────────────────────────────────────

def _legacy_id(store):
    pts, _ = store._get_client().scroll(COLLECTION, limit=10, with_payload=True)
    for p in pts:
        if (p.payload or {}).get("tag") == "legacy":
            return p.id
    raise AssertionError("legacy-факт не найден в коллекции")


def _raw_upsert(store, memory, payload):
    """Запись RAW payload через qdrant client — без нормализации upsert().

    Аудит DEV-H-01: fixture должен быть как у старых данных (только tag,
    без tags[]), а store.upsert() при записи добавляет tags[] — тест должен
    проверять именно сырые legacy-записи.
    """
    import uuid
    client = store._get_client()
    client.upsert(COLLECTION, points=[models.PointStruct(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, memory)),
        vector=[0.001] * store.embedder.dim, payload={"memory": memory, **payload})],
        wait=True)


def test_legacy_single_tag_found_by_tag_filter(svc):
    """RAW legacy-факт (только tag="legacy", БЕЗ tags[]) находится фильтром tag."""
    service, store = svc
    _raw_upsert(store, "legacy-факт", {"agent": "тестер", "tag": "legacy",
                                       "source": "web",
                                       "created_at": "2026-11-08T00:00:00Z"})
    # fixture действительно сырой: tags в payload нет
    raw = store.get(_legacy_id(store))
    assert "tags" not in raw, "fixture нормализован — тест не покрывает legacy"
    d = service.list_facts(status="all", tag="legacy", limit=10)
    assert d["total"] == 1
    assert d["items"][0]["tags"] == ["legacy"]


def test_legacy_single_tag_found_by_search_filter(svc):
    _, store = svc
    _raw_upsert(store, "legacy-факт про релиз", {"agent": "тестер", "tag": "legacy",
                                                 "source": "web",
                                                 "created_at": "2026-11-08T00:00:00Z"})
    d = svc[0].list_facts(q="релиз", tag="legacy", author="тестер", limit=10)
    assert d["total"] == 1


# ── DEV-H-02: untagged — все варианты «без тега» ──────────────────────────

def test_untagged_covers_missing_empty_string_empty_list(svc):
    """Канон untagged: поля отсутствуют, tag="", tags=[] — все видны."""
    _, store = svc
    # RAW payload'ы: все состояния legacy/normalized без нормализации upsert()
    _raw_upsert(store, "нет полей", {"agent": "тестер", "source": "web",
                                     "created_at": "2026-11-08T00:00:00Z"})
    _raw_upsert(store, "tag пустая строка", {"agent": "тестер", "tag": "", "tags": [],
                                             "source": "web",
                                             "created_at": "2026-11-08T00:00:00Z"})
    _raw_upsert(store, "tags пустой массив", {"agent": "тестер", "tags": [],
                                              "source": "web",
                                              "created_at": "2026-11-08T00:00:00Z"})
    _raw_upsert(store, "только tag пустой", {"agent": "тестер", "tag": "",
                                             "source": "web",
                                             "created_at": "2026-11-08T00:00:00Z"})
    _raw_upsert(store, "с тегом", {"agent": "тестер", "tag": "rule", "tags": ["rule"],
                                   "source": "web", "created_at": "2026-11-08T00:00:00Z"})
    d = svc[0].list_facts(status="untagged", limit=10)
    assert d["total"] == 4  # все 4 варианта «без тега»
    assert all(not (i.get("tag") or "") for i in d["items"])
    # и meta согласован с list
    meta = svc[0].meta_summary()
    assert meta["counts"]["untagged"] == 4


def test_bulk_remove_last_tag_fact_visible_in_untagged(svc):
    """Сценарий аудита: удалить последний тег → факт виден в untagged."""
    service, store = svc
    fid = service.create_fact("факт с тегом", tags=["rule"], author="Тестер")["id"]
    service.bulk_tag([fid], tag="rule", mode="remove")
    d = service.list_facts(status="untagged", limit=10)
    assert d["total"] == 1
    assert d["items"][0]["id"] == fid


# ── DEV-M-01: индексы ─────────────────────────────────────────────────────

def test_indexes_created_for_existing_collection(svc):
    """ensure_collection на существующей коллекции доводит индексы (upgrade).

    Эмулируется новый процесс (флаг _indexes_ensured сброшен) поверх базы без
    индексов — прежний код ранним return их не создавал (DEV-M-01)."""
    service, store = svc
    store._get_client().delete_payload_index(COLLECTION, "agent")
    store._get_client().delete_payload_index(COLLECTION, "tags")
    store._indexes_ensured = False  # новый процесс / новая установка поверх базы
    store.ensure_collection()
    schema = store._get_client().get_collection(COLLECTION).payload_schema or {}
    assert "agent" in schema and "tags" in schema


def test_index_creation_failure_degrades_and_retries(svc, monkeypatch):
    """Сбой create_payload_index: деградация без исключения (в т.ч. NameError),
    флаг _indexes_ensured НЕ ставится — следующий ensure повторяет попытку
    (замечание аудита: прежний код запрещал ретрай до перезапуска)."""
    from qdrant_client import QdrantClient

    service, store = svc
    store.ensure_collection()
    store._indexes_ensured = False
    store._get_client().delete_payload_index(COLLECTION, "agent")
    store._get_client().delete_payload_index(COLLECTION, "tags")

    real = QdrantClient.create_payload_index
    calls = {"n": 0}

    def boom(self, **kwargs):
        calls["n"] += 1
        raise RuntimeError("fault injection")

    monkeypatch.setattr(QdrantClient, "create_payload_index", boom)
    store.ensure_collection()  # деградация, не исключение
    assert calls["n"] >= 2     # boom реально достигнут (2 отсутствующих индекса)
    assert store._indexes_ensured is False  # флаг не ставится при сбое

    # сбой убран — следующий ensure доводит индексы и ставит флаг
    monkeypatch.setattr(QdrantClient, "create_payload_index", real)
    store.ensure_collection()
    schema = store._get_client().get_collection(COLLECTION).payload_schema or {}
    assert "agent" in schema and "tags" in schema
    assert store._indexes_ensured is True


# ── DEV-M-02: PCA вне list ────────────────────────────────────────────────

def test_cold_list_does_not_compute_pca(svc, monkeypatch):
    service, store = svc
    store.upsert("факт для холодного списка", {"agent": "тестер", "tags": ["rule"],
                                               "tag": "rule", "source": "web",
                                               "created_at": "2026-11-08T00:00:00Z"})
    calls = {"n": 0}
    real = service._pca_projection

    def counting():
        calls["n"] += 1
        return real()

    monkeypatch.setattr(service, "_pca_projection", counting)
    assert service._pca_ts == 0.0  # кэш холодный
    d = service.list_facts(status="active", limit=10)
    assert d["total"] == 1
    assert calls["n"] == 0  # PCA не вызван
