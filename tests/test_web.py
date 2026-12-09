"""Тесты веб-интерфейса: API поверх QdrantStore.

Гоняются на отдельной коллекции amorag_test_web (fixture создаёт и удаляет её).
Требуют живую инфру (Qdrant + Ollama) — как остальные lifecycle-тесты.
"""
import os

import pytest

COLLECTION = "amorag_test_web"

VALID_AUTHOR = "Александр Бельшин"


def _headers(app_state):
    tok = app_state.get("token")
    return {"X-Web-Token": tok} if tok else {}


@pytest.fixture()
def client(monkeypatch):
    """TestClient на изолированной коллекции; read-only выключен токеном."""
    # канон после H-04: QdrantStore резолвит AMORAG_COLLECTION; ставим обе для обратной совместимости
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    monkeypatch.setenv("AMORAG_WEB_TOKEN", "0f5a" * 8)  # сильный: слабые отклоняются на старте (H-03)
    # свежая коллекция
    from amorag.store import QdrantStore

    store = QdrantStore(collection=COLLECTION)
    store.ensure_collection()
    yield _make_client()
    store.delete_collection()


def _make_client():
    from fastapi.testclient import TestClient

    from amorag.web import create_app

    app = create_app()
    return TestClient(app), {"token": os.environ.get("AMORAG_WEB_TOKEN", "")}


def _add(client_h, text, tag="test-web", author=VALID_AUTHOR):
    c, st = client_h
    r = c.post(
        "/api/facts",
        json={"text": text, "tag": tag, "author": author},
        headers=_headers(st),
    )
    assert r.status_code == 200, r.text
    return r.json()


# ── №7: server-side фильтрация/пагинация ──────────────────────────────────


@pytest.fixture()
def fast_embed(monkeypatch):
    """Замокать embed: фильтрация/пагинация не зависят от вектора, а 300+
    фактов через живой Ollama делают тест медленным."""
    from amorag.embedder import OllamaEmbedder

    monkeypatch.setattr(OllamaEmbedder, "embed", lambda self, text: [0.001] * self.dim)


def _seed_direct(client_h, texts_tags_authors):
    """Факты напрямую через store.upsert (embed замокан fast_embed)."""
    import os

    from amorag.store import QdrantStore

    store = QdrantStore(collection=os.environ.get("AMORAG_COLLECTION", "amorag_test_web"))
    ids = []
    for text, tag, author in texts_tags_authors:
        payload = {"source": "web", "created_at": "2026-11-05T00:00:00Z", "agent": author}
        if tag:
            payload["tags"] = [tag]
            payload["tag"] = tag
        ids.append(store.upsert(text, payload))
    return store, ids


AUTH_A, AUTH_B, AUTH_C = "Агент Альфа", "Агент Бета", "Агент Гамма"


def _seed_mixed(client_h):
    """12 фактов: 3 автора × 2 тега, 2 untagged, 2 superseded (из них 1 untagged)."""
    facts = []
    for i in range(4):
        facts.append((f"факт релиза номер {i}", "release", AUTH_A))
    for i in range(2):
        facts.append((f"правило работы номер {i}", "rule", AUTH_B))
    for i in range(2):
        facts.append((f"факт беты без тега {i}", "", AUTH_B))
    for i in range(2):
        facts.append((f"факт гаммы без тега {i}", "", AUTH_C))
    facts.append(("устаревший факт релиза", "release", AUTH_A))
    facts.append(("устаревший без тега", "", AUTH_C))
    store, ids = _seed_direct(client_h, facts)
    # два последних — реальные старые: supersede без текста только
    # помечает superseded=true, замену не создаёт
    store.supersede(ids[-1])
    store.supersede(ids[-2])
    return store, ids


def test_list_filter_status_old_is_server_side(client, fast_embed):
    _seed_mixed(client)
    c, st = client
    r = c.get("/api/facts?status=old", headers=_headers(st))
    d = r.json()
    assert d["total"] == 2
    assert all(i.get("superseded") for i in d["items"])


def test_list_filter_author_and_tag(client, fast_embed):
    _seed_mixed(client)
    c, st = client
    d = c.get("/api/facts?status=all&author=" + AUTH_B, headers=_headers(st)).json()
    assert d["total"] == 4
    assert all((i.get("agent") or "") == AUTH_B for i in d["items"])

    d = c.get("/api/facts?status=all&tag=release", headers=_headers(st)).json()
    # release: 4 активных + 1 старый = 5
    assert d["total"] == 5
    assert all("release" in (i.get("tags") or []) for i in d["items"])


def test_list_filter_untagged(client, fast_embed):
    _seed_mixed(client)
    c, st = client
    d = c.get("/api/facts?status=untagged", headers=_headers(st)).json()
    assert d["total"] == 5  # 4 активных без тега + 1 старый без тега
    assert all(not (i.get("tag") or "") for i in d["items"])


def test_list_pagination_total_stable(client, fast_embed):
    _seed_mixed(client)
    c, st = client
    d1 = c.get("/api/facts?limit=3&offset=0", headers=_headers(st)).json()
    d2 = c.get("/api/facts?limit=3&offset=6", headers=_headers(st)).json()
    assert d1["total"] == d2["total"] == 10  # активных
    assert len(d2["items"]) == 3
    ids1 = {i["id"] for i in d1["items"]}
    ids2 = {i["id"] for i in d2["items"]}
    assert not ids1 & ids2  # страницы не пересекаются


def test_search_filter_is_server_side(client, fast_embed):
    """Поиск с фильтром автора: все хиты от нужного автора, top-K не «съеден»."""
    _seed_mixed(client)
    c, st = client
    r = c.get("/api/facts?q=номер&author=" + AUTH_A + "&limit=2", headers=_headers(st))
    d = r.json()
    assert d["total"] == 4
    assert len(d["items"]) == 2
    assert all((i.get("agent") or "") == AUTH_A for i in d["items"])


def test_list_truncated_false_on_300_facts(client, fast_embed):
    from amorag.store import QdrantStore

    store, _ = _seed_direct(client, [(f"массовый факт {i}", "release", AUTH_A) for i in range(300)])
    c, st = client
    d = c.get("/api/facts?status=active&limit=100", headers=_headers(st)).json()
    assert d["total"] == 300
    assert d["truncated"] is False
    assert len(d["items"]) == 100


def test_empty_list(client):
    c, st = client
    r = c.get("/api/facts", headers=_headers(st))
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_add_and_list(client):
    c, st = client
    fact = _add(client, "Факт про тестирование веб-интерфейса")
    assert fact["id"]
    r = c.get("/api/facts", headers=_headers(st))
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == fact["id"]
    assert items[0]["agent"] == VALID_AUTHOR
    assert items[0]["source"] == "web"


def test_add_validates_author(client):
    c, st = client
    for bad in ["123456", "", "  ", "x", "<script>", "a" * 41, "две\nстроки", "Олег!"]:
        r = c.post(
            "/api/facts",
            json={"text": "текст", "tag": "test-web", "author": bad},
            headers=_headers(st),
        )
        assert r.status_code == 422, f"автор {bad!r} должен быть отклонён"
    # валидные проходят
    for good in ["gorust49", "Ann-Marie O'Neil", "А.С. Пушкин", "xo"]:
        r = c.post(
            "/api/facts",
            json={"text": "текст", "tag": "test-web", "author": good},
            headers=_headers(st),
        )
        assert r.status_code == 200, f"автор {good!r} должен проходить"


def test_add_validates_text(client):
    c, st = client
    r = c.post(
        "/api/facts",
        json={"text": "   ", "tag": "test-web", "author": VALID_AUTHOR},
        headers=_headers(st),
    )
    assert r.status_code == 422


def test_missing_author_rejected(client):
    c, st = client
    r = c.post("/api/facts", json={"text": "текст", "tag": "test-web"}, headers=_headers(st))
    assert r.status_code == 422


def test_search(client):
    c, st = client
    _add(client, "AMORAG MCP write-операции возвращают ошибку при таймауте", tag="amorag-mcp")
    _add(client, "Obsidian хранилище заметок для агентов", tag="env")
    r = c.get("/api/facts", params={"q": "таймаут write"}, headers=_headers(st))
    items = r.json()["items"]
    assert len(items) >= 1
    top = items[0]
    assert "таймаут" in top["text"].lower() or top["tag"] == "amorag-mcp"
    assert top["score"] is not None


def test_meta_counts(client):
    c, st = client
    _add(client, "Факт один", tag="env", author="Алиса")
    _add(client, "Факт два", tag="gotcha", author="Боб")
    r = c.get("/api/meta", headers=_headers(st))
    meta = r.json()
    assert meta["counts"]["all"] == 2
    assert meta["counts"]["active"] == 2
    assert meta["tags"] == {"env": 1, "gotcha": 1}
    assert meta["authors"] == {"Алиса": 1, "Боб": 1}


def test_filter_by_tag_and_author(client):
    c, st = client
    _add(client, "Факт Алисы про Qdrant", tag="env", author="Алиса")
    _add(client, "Факт Боба про Ollama", tag="env", author="Боб")
    r = c.get("/api/facts", params={"tag": "env"}, headers=_headers(st))
    assert len(r.json()["items"]) == 2
    r = c.get("/api/facts", params={"author": "Алиса"}, headers=_headers(st))
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["agent"] == "Алиса"
    # фильтры вместе
    r = c.get(
        "/api/facts", params={"tag": "env", "author": "Боб"}, headers=_headers(st)
    )
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["agent"] == "Боб"


def test_update_keeps_created_at(client):
    c, st = client
    fact = _add(client, "Первоначальный текст факта")
    created = client[0].get(f"/api/facts/{fact['id']}", headers=_headers(client[1])).json()["created_at"]
    r = c.put(
        f"/api/facts/{fact['id']}",
        json={"text": "Изменённый текст факта", "tag": "env"},
        headers=_headers(st),
    )
    assert r.status_code == 200
    r = c.get(f"/api/facts/{fact['id']}", headers=_headers(st))
    body = r.json()
    assert body["text"] == "Изменённый текст факта"
    assert body["created_at"] == created, "created_at должен сохраняться при правке"
    assert body["updated_at"] >= created


def test_supersede_hides_from_active(client):
    c, st = client
    fact = _add(client, "Устаревающий факт")
    r = c.post(
        f"/api/facts/{fact['id']}/supersede",
        json={},
        headers=_headers(st),
    )
    assert r.status_code == 200
    active = c.get("/api/facts", params={"status": "active"}, headers=_headers(st))
    assert active.json()["items"] == []
    old = c.get("/api/facts", params={"status": "old"}, headers=_headers(st))
    assert len(old.json()["items"]) == 1
    meta = c.get("/api/meta", headers=_headers(st)).json()
    assert meta["counts"]["all"] == 1 and meta["counts"]["old"] == 1


def test_delete(client):
    c, st = client
    fact = _add(client, "Факт на удаление")
    r = c.delete(f"/api/facts/{fact['id']}", headers=_headers(st))
    assert r.status_code == 200
    r = c.get(f"/api/facts/{fact['id']}", headers=_headers(st))
    assert r.status_code == 404


def test_auth_required_when_token_set(client):
    c, st = client
    # без заголовка — 401 на чтение и мутацию
    assert c.get("/api/facts").status_code == 401
    assert c.post("/api/facts", json={"text": "x", "tag": "t", "author": "Олег"}).status_code == 401
    # с неверным токеном — тоже 401
    assert c.get("/api/facts", headers={"X-Web-Token": "wrong"}).status_code == 401


def test_readonly_without_token(monkeypatch):
    """Без AMORAG_WEB_TOKEN: чтение открыто (только 127.0.0.1), мутации 403."""
    # канон после H-04: QdrantStore резолвит AMORAG_COLLECTION; ставим обе для обратной совместимости
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    monkeypatch.delenv("AMORAG_WEB_TOKEN", raising=False)
    from amorag.store import QdrantStore

    store = QdrantStore(collection=COLLECTION)
    store.ensure_collection()
    try:
        c, st = _make_client()
        assert c.get("/api/facts").status_code == 200
        r = c.post("/api/facts", json={"text": "x", "tag": "t", "author": "Олег"})
        assert r.status_code == 403
    finally:
        store.delete_collection()


def test_delete_collection_method_exists():
    """store.delete_collection существует (используется фикстурой и чисткой)."""
    from amorag.store import QdrantStore

    assert hasattr(QdrantStore, "delete_collection")


def test_writable_without_token(monkeypatch):
    """AMORAG_WEB_WRITABLE=1: запись открыта без токена (loopback-режим)."""
    # канон после H-04: QdrantStore резолвит AMORAG_COLLECTION; ставим обе для обратной совместимости
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    monkeypatch.delenv("AMORAG_WEB_TOKEN", raising=False)
    monkeypatch.setenv("AMORAG_WEB_WRITABLE", "1")
    from amorag.store import QdrantStore

    store = QdrantStore(collection=COLLECTION)
    store.ensure_collection()
    try:
        c, st = _make_client()
        r = c.post("/api/facts", json={"text": "факт без токена", "tag": "test-web", "author": "Олег"})
        assert r.status_code == 200, r.text
        items = c.get("/api/facts").json()["items"]
        assert len(items) == 1 and items[0]["agent"] == "Олег"
    finally:
        store.delete_collection()


def test_untagged_filter(client):
    """Фильтр «Без тега»: факт с тегом не попадает (новые факты всегда с тегом,
    пустой tag превращается в manual; untagged — про legacy-факты без тега)."""
    c, st = client
    _add(client, "С тегом env", tag="env", author="Алиса")
    r = c.get("/api/facts", params={"status": "untagged"}, headers=_headers(st))
    assert r.json()["items"] == []
    r = c.get("/api/facts", params={"status": "active"}, headers=_headers(st))
    assert len(r.json()["items"]) == 1


def test_bulk_operations(client):
    c, st = client
    a = _add(client, "Факт А для bulk", tag="env", author="Алиса")
    b = _add(client, "Факт Б для bulk", tag="gotcha", author="Боб")
    ids = [a["id"], b["id"]]
    h = _headers(st)
    # массовая смена тега
    r = c.post("/api/facts/bulk-tag", json={"ids": ids, "tag": "release"}, headers=h)
    assert r.status_code == 200 and r.json()["updated"] == 2
    items = {i["id"]: i for i in c.get("/api/facts", headers=h).json()["items"]}
    assert items[a["id"]]["tag"] == "release" and items[b["id"]]["tag"] == "release"
    # массовая смена автора
    r = c.post("/api/facts/bulk-author", json={"ids": ids, "author": "gorust49"}, headers=h)
    assert r.status_code == 200 and r.json()["updated"] == 2
    items = {i["id"]: i for i in c.get("/api/facts", headers=h).json()["items"]}
    assert items[a["id"]]["agent"] == "gorust49" and items[b["id"]]["agent"] == "gorust49"
    # массовое удаление
    r = c.post("/api/facts/bulk-delete", json={"ids": ids}, headers=h)
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert c.get("/api/facts", headers=h).json()["items"] == []


def test_bulk_validates(client):
    c, st = client
    h = _headers(st)
    assert c.post("/api/facts/bulk-tag", json={"ids": ["x"], "tag": ""}, headers=h).status_code == 422
    assert c.post("/api/facts/bulk-author", json={"ids": ["x"], "author": "123456"}, headers=h).status_code == 422
    assert c.post("/api/facts/bulk-delete", json={"ids": []}, headers=h).status_code == 422


def test_update_changes_author_and_keeps_status(client):
    c, st = client
    fact = _add(client, "Правка с сохранением статуса", tag="env", author="Алиса")
    h = _headers(st)
    # пометить устаревшим
    c.post(f"/api/facts/{fact['id']}/supersede", json={}, headers=h)
    # правка не должна реанимировать факт и терять автора
    r = c.put(f"/api/facts/{fact['id']}", json={"text": "Правка устаревшего", "tag": "env", "author": "Боб"},
              headers=h)
    assert r.status_code == 200
    body = c.get(f"/api/facts/{fact['id']}", headers=h).json()
    assert body["superseded"] is True, "правка не должна снимать superseded"
    assert body["agent"] == "Боб"


def test_multi_tags_add_remove(client):
    """Мульти-теги: добавление с tags[], bulk add/remove, фильтр по вхождению."""
    c, st = client
    h = _headers(st)
    r = c.post("/api/facts", json={"text": "Мульти-теги факт", "tags": ["env", "gotcha"],
                                   "author": "Алиса"}, headers=h)
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    body = c.get(f"/api/facts/{fid}", headers=h).json()
    assert body["tags"] == ["env", "gotcha"]
    assert body["tag"] == "env", "первый тег дублируется в tag для совместимости CLI/MCP"
    # bulk add
    c.post("/api/facts/bulk-tag", json={"ids": [fid], "tag": "release", "mode": "add"}, headers=h)
    assert c.get(f"/api/facts/{fid}", headers=h).json()["tags"] == ["env", "gotcha", "release"]
    # bulk remove
    c.post("/api/facts/bulk-tag", json={"ids": [fid], "tag": "env", "mode": "remove"}, headers=h)
    assert c.get(f"/api/facts/{fid}", headers=h).json()["tags"] == ["gotcha", "release"]
    # фильтр по вхождению
    r = c.get("/api/facts", params={"tag": "gotcha"}, headers=h)
    assert fid in [i["id"] for i in r.json()["items"]]
    # meta: факт учитывается в обоих тегах
    meta = c.get("/api/meta", headers=h).json()
    assert meta["tags"]["gotcha"] == 1 and meta["tags"]["release"] == 1
    c.delete(f"/api/facts/{fid}", headers=h)


def test_update_tags_replace(client):
    c, st = client
    fact = _add(client, "Теги через правку", tag="env", author="Алиса")
    h = _headers(st)
    r = c.put(f"/api/facts/{fact['id']}",
              json={"text": "Теги через правку", "tags": ["release", "manual"], "author": "Алиса"},
              headers=h)
    assert r.status_code == 200
    body = c.get(f"/api/facts/{fact['id']}", headers=h).json()
    assert body["tags"] == ["release", "manual"]


def test_classic_theme_page(client):
    """Переключатель тем: /classic отдаёт старый интерфейс; в обоих есть взаимные ссылки."""
    c, st = client
    h = _headers(st)
    r = c.get("/classic", headers=h)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    body = r.text
    assert 'id="segUi"' in body                     # ряд «Интерфейс» в настройках классики
    assert "Галактика" in body and "location.href='/'" in body
    r2 = c.get("/", headers=h)
    assert r2.status_code == 200
    assert 'id="sClassic"' in r2.text               # ряд «Интерфейс» в настройках AMORAG
    assert "location.href='/classic'" in r2.text


# ── идентификатор, который не может быть точкой: 404, а не 500 ─────────────


def test_count_endpoint_matches_openapi(client, fast_embed):
    """GET /api/facts/count объявлен в схеме (CountResponse) и отвечает числом всех
    записей, включая погашшие; слово count не попадает в /api/facts/{fact_id}."""
    c, st = client
    _add(client, "первый факт для счёта")
    second = _add(client, "второй факт для счёта")
    r = c.post(f"/api/facts/{second['id']}/supersede", json={"text": "замена второго факта"},
               headers=_headers(st))
    assert r.status_code == 200, r.text
    r = c.get("/api/facts/count", headers=_headers(st))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 3 and body["collection"] == COLLECTION


def test_invalid_fact_id_is_404_not_500(client):
    """Не-UUID не может быть точкой Qdrant: каждый маршрут с {fact_id} отвечает
    «не найдено». До исправления такие адреса отдавали ошибку 500."""
    c, st = client
    h = _headers(st)
    for bad in ("count", "not-a-uuid", "123"):
        # слово count — это отдельный маршрут (см. предыдущий тест); остальные GET — «не найдено»
        if bad != "count":
            assert c.get(f"/api/facts/{bad}", headers=h).status_code == 404, bad
        assert c.put(f"/api/facts/{bad}", json={"text": "правка"}, headers=h).status_code == 404, bad
        assert c.post(f"/api/facts/{bad}/supersede", json={"text": "замена"}, headers=h).status_code == 404, bad
        assert c.delete(f"/api/facts/{bad}", headers=h).status_code == 404, bad
