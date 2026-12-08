"""Тесты сервисного слоя (№10 release-gate): FactService без HTTP.

Проверяют бизнес-логику напрямую (не через FastAPI): контракты create/update/
supersede/bulk/meta/graph и маппинг ошибок (NotFound/Invalid). Требуют живую
инфру (Qdrant + Ollama), как остальные lifecycle-тесты.
"""

import os

import pytest

COLLECTION = "amorag_test_service"

AUTHOR = "Александр Бельшин"


@pytest.fixture()
def svc(monkeypatch):
    """FactService на изолированной коллекции; embed замокан (быстро)."""
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    from amorag.embedder import OllamaEmbedder

    monkeypatch.setattr(OllamaEmbedder, "embed", lambda self, text: [0.001] * self.dim)
    from amorag.service import FactService
    from amorag.store import QdrantStore

    store = QdrantStore(collection=COLLECTION)
    store.ensure_collection()
    service = FactService(store)
    yield service
    store.delete_collection()


def test_create_requires_valid_author(svc):
    from amorag.service import Invalid

    with pytest.raises(Invalid):
        svc.create_fact("факт без автора", author="")
    with pytest.raises(Invalid):
        svc.create_fact("факт с цифрами", author="123456")
    out = svc.create_fact("корректный факт", tags=["rule"], author=AUTHOR)
    assert out["id"]


def test_create_list_view_contract(svc):
    svc.create_fact("факт про сервисный слой", tags=["rule"], author=AUTHOR)
    d = svc.list_facts(status="active", limit=10)
    assert d["total"] == 1
    item = d["items"][0]
    # контракт UI: short_id/text/tags/score — как прежде (№10: без изменений)
    assert item["text"] == "факт про сервисный слой"
    assert item["short_id"] == item["id"][:8]
    assert item["tags"] == ["rule"]
    assert item["agent"] == AUTHOR
    assert "score" in item


def test_update_merges_lifecycle_fields(svc):
    created = svc.create_fact("до правки", tags=["rule"], author=AUTHOR)
    fid = created["id"]
    svc.supersede_fact(fid, text="замена", author=AUTHOR)
    # правка старого факта не должна потерять superseded-статус
    svc.update_fact(fid, text="до правки (уточнение)", tags=["rule"], author=AUTHOR)
    got = svc.get_fact(fid)
    assert got["superseded"] is True
    assert got["text"] == "до правки (уточнение)"


def test_get_fact_not_found(svc):
    from amorag.service import NotFound

    with pytest.raises(NotFound):
        svc.get_fact("00000000-0000-0000-0000-000000000000")


def test_bulk_operations(svc):
    ids = [svc.create_fact(f"массовый факт {i}", tags=["rule"], author=AUTHOR)["id"]
           for i in range(3)]
    out = svc.bulk_tag(ids, tag="rca", mode="replace")
    assert out == {"updated": 3}
    for i in ids:
        assert svc.get_fact(i)["tags"] == ["rca"]

    out = svc.bulk_author(ids, author="Тестовый Агент")
    assert out == {"updated": 3}
    for i in ids:
        assert svc.get_fact(i)["agent"] == "Тестовый Агент"

    out = svc.bulk_delete(ids)
    assert out == {"deleted": 3}
    assert svc.list_facts(status="active", limit=10)["total"] == 0

    from amorag.service import Invalid

    with pytest.raises(Invalid):
        svc.bulk_tag([], tag="x", mode="replace")
    with pytest.raises(Invalid):
        svc.bulk_tag(ids[:1], tag="", mode="replace")
    with pytest.raises(Invalid):
        svc.bulk_tag(ids[:1], tag="x", mode="wrong")


def test_meta_summary_counts(svc):
    svc.create_fact("факт с тегом", tags=["rule"], author=AUTHOR)
    # факт без тега: create всегда даёт fallback-тег (manual), поэтому напрямую
    svc.store.upsert("факт без тега", {"agent": AUTHOR, "source": "web",
                                       "created_at": "2026-11-05T00:00:00Z"})
    d = svc.meta_summary()
    assert d["counts"]["all"] == 2
    assert d["counts"]["active"] == 2
    assert d["counts"]["old"] == 0
    assert d["counts"]["untagged"] == 1
    assert d["truncated"] is False


def test_graph_nodes_shape(svc):
    svc.create_fact("узел графа", tags=["rule"], author=AUTHOR)
    d = svc.graph_nodes()
    assert d["truncated"] is False
    node = d["nodes"][0]
    assert node["preview"] == "узел графа"
    assert "sx" in node and "sy" in node
    assert d["tags"].get("rule") == 1
