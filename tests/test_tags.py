"""Мульти-теги: tags[] — истина, tag — первый тег (store/CLI/MCP-контракт)."""
import os
import subprocess
import sys

import pytest

COLLECTION = "amorag_test_tags"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# CLI запускается тем же интерпретатором, что и тесты (переносимость: без
# привязки к ~/.local/share/... — H-10); editable-установка даёт модуль в venv.
CLI_CMD = [__import__("sys").executable, "-m", "amorag.cli"]


@pytest.fixture()
def store():
    os.environ["QDRANT_COLLECTION"] = COLLECTION
    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield s
    s.delete_collection()


def test_tags_list_wins_over_tag(store):
    """tags[] приоритетнее: tag синхронизируется с первым элементом."""
    pid = store.upsert("факт про теги", {"tags": ["alpha", "beta"], "tag": "ignored", "agent": "t"})
    item = store.get(pid)
    assert item["tags"] == ["alpha", "beta"]
    assert item["tag"] == "alpha"


def test_single_tag_becomes_tags(store):
    """Одиночный tag (CLI/MCP-совместимость) → tags=[x]."""
    pid = store.upsert("одиночный тег", {"tag": "solo", "agent": "t"})
    item = store.get(pid)
    assert item["tags"] == ["solo"]
    assert item["tag"] == "solo"


def test_tags_as_csv_string(store):
    """Строка с запятыми разбирается в список."""
    pid = store.upsert("строковые теги", {"tags": "a, b ,c", "agent": "t"})
    item = store.get(pid)
    assert item["tags"] == ["a", "b", "c"]


def test_empty_tags_kept_empty(store):
    """Без тегов — ключ tags отсутствует/пуст (факты без тега допустимы)."""
    pid = store.upsert("без тегов", {"agent": "t"})
    item = store.get(pid)
    assert not item.get("tags")


def test_cli_add_multiple_tags(store):
    """CLI: --tag a --tag b → в базе tags=[a, b] (+ совместимый tag=a)."""
    env = dict(os.environ, QDRANT_COLLECTION=COLLECTION, AMORAG_AGENT="test")
    r = subprocess.run(
        CLI_CMD + ["add",
         "cli факт с двумя тегами", "--tag", "one", "--tag", "two"],
        capture_output=True, text=True, env=env, cwd=ROOT, timeout=120,
    )
    assert r.returncode == 0, r.stderr
    assert "tags=one,two" in r.stdout
    hits = store.search("cli факт с двумя тегами", limit=1)
    assert hits, "факт не найден в поиске"
    assert hits[0]["tags"] == ["one", "two"]
    assert hits[0]["tag"] == "one"
