"""Тесты этапа 1 ревью: H-06 идемпотентный supersede, M-05 единая валидация текста.

Гоняются на отдельной коллекции amorag_test_stage1 (fixture создаёт и удаляет).
"""
import pytest

COLLECTION = "amorag_test_stage1"


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("AMORAG_COLLECTION", COLLECTION)
    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield s
    s.delete_collection()


def test_supersede_missing_fact_raises(store):
    """H-06: замена несуществующего факта — ошибка, а не молчаливый no-op."""
    with pytest.raises(ValueError, match="не найден"):
        store.supersede("00000000-0000-0000-0000-000000000000", "текст замены")


def test_supersede_retry_is_idempotent(store):
    """H-06: повторный supersede с тем же текстом не создаёт второй замены."""
    pid = store.upsert("оригинальный факт", {"source": "pytest", "tags": ["stage1"]})
    first = store.supersede(pid, "замена факта", {"source": "pytest", "tags": ["stage1"]})
    assert first
    # ретрай (таймаут после создания замены, но до пометки старого)
    second = store.supersede(pid, "замена факта", {"source": "pytest", "tags": ["stage1"]})
    assert second == first, "повторный вызов создал дубль замены"
    hits = store.search("замена факта", limit=10, include_superseded=True)
    same = [h for h in hits if h["memory"] == "замена факта"]
    assert len(same) == 1, f"ожидалась 1 замена, найдено {len(same)}"


def test_supersede_different_text_creates_new(store):
    """H-06: другой текст замены — это новая замена, не идемпотентный ретрай."""
    pid = store.upsert("оригинал два", {"source": "pytest", "tags": ["stage1"]})
    first = store.supersede(pid, "замена v1", {"source": "pytest", "tags": ["stage1"]})
    second = store.supersede(pid, "замена v2", {"source": "pytest", "tags": ["stage1"]})
    assert first != second


def test_upsert_empty_text_rejected(store):
    """M-05: пустой текст отклоняется единой валидацией store."""
    with pytest.raises(ValueError, match="пустым"):
        store.upsert("   ", {"source": "pytest"})


def test_upsert_too_long_text_rejected(store):
    """M-05: лимит длины один для всех адаптеров."""
    from amorag.store import MAX_TEXT_LEN

    with pytest.raises(ValueError, match="не длиннее"):
        store.upsert("x" * (MAX_TEXT_LEN + 1), {"source": "pytest"})


def test_search_contract_has_no_user_id():
    """M-01: user_id удалён из публичного контракта поиска (single-trust-domain)."""
    import inspect

    from amorag.store import QdrantStore

    sig = inspect.signature(QdrantStore.search)
    assert "user_id" not in sig.parameters


def test_cli_no_user_id_flag():
    """M-01: CLI больше не объявляет --user-id (no-op-параметр вводил в заблуждение)."""
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "src" / "amorag" / "cli.py").read_text(
        encoding="utf-8"
    )
    assert not re.search(r'add_argument\("--user-id"', src)


def test_supersede_failure_window_retry_single_replacement(store, monkeypatch):
    """H-06 failure window: set_payload упал после создания замены → retry
    находит существующую замену по supersedes и не создаёт дубль."""
    calls = {"n": 0}
    real_set_payload = store._get_client().set_payload

    def flaky_set_payload(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected network failure")
        return real_set_payload(*a, **kw)

    monkeypatch.setattr(store._get_client(), "set_payload", flaky_set_payload)

    pid = store.upsert("оригинал для сбоя", {"source": "pytest", "tags": ["stage1"]})
    # первый вызов: замена создаётся, затем set_payload падает — клиент видит ошибку
    with pytest.raises(RuntimeError):
        store.supersede(pid, "замена при сбое", {"source": "pytest", "tags": ["stage1"]})
    # НО замена уже в базе (создана до сбоя) — fault injection это и моделирует
    first = store._find_replacement(pid, "замена при сбое")
    assert first, "замена не создалась до сбоя — тест перестал моделировать failure window"
    first = first["_id"]
    # retry: должен найти существующую замену, пометить старый и вернуть ТОТ ЖЕ id
    second = store.supersede(pid, "замена при сбое", {"source": "pytest", "tags": ["stage1"]})
    assert second == first, "retry создал вторую замену (failure window не закрыт)"
    hits = store.search("замена при сбое", limit=10, include_superseded=True)
    same = [h for h in hits if h["memory"] == "замена при сбое"]
    assert len(same) == 1, f"замен в базе: {len(same)}, должна быть 1"


def test_supersede_concurrent_calls_single_replacement(store):
    """H-06 concurrent: два конкурентных supersede → ОДНА замена (детерминированный id).

    Детерминированный point_id (uuid5 от old_id+текст) делает дубль физически
    невозможным: оба потока пишут в одну и ту же точку.
    """
    import threading

    pid = store.upsert("конкурентный оригинал", {"source": "pytest", "tags": ["stage1"]})
    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()  # одновременно
        results.append(store.supersede(
            pid, "конкурентная замена", {"source": "pytest", "tags": ["stage1"]}))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert len(results) == 4
    assert len(set(results)) == 1, f"конкурентные вызовы вернули разные id: {results}"
    hits = store.search("конкурентная замена", limit=50, include_superseded=True)
    same = [h for h in hits if h["memory"] == "конкурентная замена"]
    assert len(same) == 1, f"замен в базе: {len(same)}, должна быть 1"
