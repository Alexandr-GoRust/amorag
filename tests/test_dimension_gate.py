"""№3 release-gate: startup dimension gate — несовместимая коллекция даёт понятный отказ.

Тесты на отдельной коллекции amorag_test_dim (fixture создаёт/удаляет).
"""
import pytest

COLLECTION = "amorag_test_dim"


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield s
    s.delete_collection()


def test_ensure_collection_rejects_wrong_dimension(store):
    """M-07: коллекция с чужой размерностью → понятный RuntimeError с действием."""
    from qdrant_client import QdrantClient
    from qdrant_client.http import models

    client = store._get_client()
    # пересоздать коллекцию с заведомо чужой размерностью (4 вместо 768)
    client.delete_collection(store.collection)
    client.create_collection(
        collection_name=store.collection,
        vectors_config=models.VectorParams(size=4, distance=models.Distance.COSINE),
    )
    with pytest.raises(RuntimeError) as exc:
        store.ensure_collection(expected_dim=768)
    msg = str(exc.value)
    assert "размерностью" in msg or "dimension" in msg.lower()
    # понятное действие: пере-векторизация через export/import
    assert "export" in msg


def test_ensure_collection_accepts_matching_dimension(store):
    """M-07: совпадающая размерность проходит без ошибки."""
    store.ensure_collection(expected_dim=768)  # не должно падать


def test_web_fail_fast_on_dimension_mismatch():
    """M-07: web при несовместимой размерности — fail-fast, инфра-ошибка — degraded."""
    import amorag.web.app as web_app

    # _dimension_fail_fast: RuntimeError про размерность → SystemExit (True);
    # недоступность инфры → degraded (False)
    assert web_app._dimension_fail_fast(RuntimeError(
        "коллекция создана с другой размерностью эмбеддинга")) is True
    assert web_app._dimension_fail_fast(RuntimeError("Connection refused")) is False
    assert web_app._dimension_fail_fast(ValueError("любое")) is False
