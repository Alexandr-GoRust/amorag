"""Локальные службы (Qdrant, Ollama) не ходят через прокси.

Причина: qdrant-client и ollama создают httpx-клиенты, которые берут прокси из
переменных окружения И из системных настроек (macOS), причём системный список
исключений не учитывают. При настроенном системном прокси запросы к 127.0.0.1
уходили в прокси и зависали до таймаута, как только прокси был выключен.

Проверяем без сети: аргументы конструкторов (подмена классов клиентов) и то,
что аргумент действительно доходит до внутреннего httpx-клиента библиотек.
"""

from __future__ import annotations

import httpx
import pytest

from amorag import embedder as embedder_mod
from amorag import store as store_mod
from amorag.netutil import client_kwargs, is_loopback


class _Recording:
    """Заглушка конструктора клиента: запоминает полученные аргументы."""

    last = None

    def __init__(self, **kwargs):
        type(self).last = kwargs


@pytest.fixture()
def recording(monkeypatch):
    _Recording.last = None
    monkeypatch.setattr(store_mod, "QdrantClient", _Recording)
    monkeypatch.setattr(embedder_mod.ollama, "Client", _Recording)
    return _Recording


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://127.0.0.1:6333", True),
        ("127.0.0.1:6333", True),
        ("http://127.5.4.3:1", True),
        ("http://localhost:11434", True),
        ("localhost", True),
        ("http://LOCALHOST:11434", True),
        ("http://[::1]:6333", True),
        ("[::1]:6333", True),
        ("http://qdrant:6333", False),
        ("http://ollama:11434", False),
        ("http://10.0.0.5:6333", False),
        ("http://192.168.1.7:6333", False),
        ("https://abc123.eu-central.gcp.cloud.qdrant.io:6333", False),
        ("http://qdrant.internal", False),
        ("http://localhost.example.com", False),
        ("http://127.0.0.1.evil.com", False),
        ("http://127.0.0.999", False),
        ("http://[::ffff:127.0.0.1]:6333", True),
        ("http://[::ffff:7f00:1]:6333", True),
        ("http://localhost.:6333", True),
        ("", False),
        ("http://[::1", False),  # битый адрес — не локальный
    ],
)
def test_is_loopback(url, expected):
    assert is_loopback(url) is expected


def _embedder():
    """Настоящий OllamaEmbedder: клиент создаётся лениво, сеть не нужна."""
    return embedder_mod.OllamaEmbedder(base_url="http://127.0.0.1:11434")


def test_client_kwargs_loopback_disables_env_proxies():
    assert client_kwargs("http://127.0.0.1:6333") == {"trust_env": False}


def test_client_kwargs_external_keeps_library_defaults():
    # Для внешних адресов прокси работают как раньше: ничего не переопределяем.
    assert client_kwargs("https://abc.eu-central.gcp.cloud.qdrant.io:6333") == {}


def test_store_loopback_client_ignores_proxies(recording, monkeypatch):
    monkeypatch.delenv("QDRANT_URL", raising=False)
    store = store_mod.QdrantStore(url="http://127.0.0.1:6333", embedder=_embedder())
    store._get_client()
    assert recording.last == {"url": "http://127.0.0.1:6333", "timeout": 30, "trust_env": False}


def test_store_default_url_is_loopback(recording, monkeypatch):
    # Адрес по умолчанию — этот же компьютер, прокси не нужен.
    monkeypatch.delenv("QDRANT_URL", raising=False)
    store = store_mod.QdrantStore(embedder=_embedder())
    store._get_client()
    assert recording.last["url"] == "http://127.0.0.1:6333"
    assert recording.last["trust_env"] is False


def test_store_external_client_keeps_proxy_behaviour(recording, monkeypatch):
    monkeypatch.setenv("QDRANT_URL", "https://abc.eu-central.gcp.cloud.qdrant.io:6333")
    store = store_mod.QdrantStore(embedder=_embedder())
    store._get_client()
    assert "trust_env" not in recording.last


def test_store_container_service_name_keeps_proxy_behaviour(recording):
    # В контейнере Qdrant доступен по имени сервиса — это не loopback.
    store = store_mod.QdrantStore(url="http://qdrant:6333", embedder=_embedder())
    store._get_client()
    assert "trust_env" not in recording.last


def test_embedder_loopback_client_ignores_proxies(recording, monkeypatch):
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    emb = embedder_mod.OllamaEmbedder(base_url="http://127.0.0.1:11434")
    emb._get_client()
    assert recording.last == {"host": "http://127.0.0.1:11434", "trust_env": False}


def test_embedder_env_url_is_loopback(recording, monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://localhost:11434")
    emb = embedder_mod.OllamaEmbedder()
    emb._get_client()
    assert recording.last == {"host": "http://localhost:11434", "trust_env": False}


def test_embedder_external_client_keeps_proxy_behaviour(recording):
    emb = embedder_mod.OllamaEmbedder(base_url="http://ollama:11434")
    emb._get_client()
    assert "trust_env" not in recording.last


def _inner_httpx(obj, depth=0, seen=None):
    """Найти httpx-клиент внутри объекта библиотеки (обход атрибутов)."""
    seen = seen if seen is not None else set()
    if id(obj) in seen or depth > 5:
        return None
    seen.add(id(obj))
    if isinstance(obj, httpx.Client):
        return obj
    for name in ("_client", "client", "openapi_client", "rest", "_http", "_transport"):
        child = getattr(obj, name, None)
        if child is not None and not isinstance(child, (str, bytes, int, float, bool, type(None))):
            found = _inner_httpx(child, depth + 1, seen)
            if found is not None:
                return found
    return None


def test_real_qdrant_client_has_no_proxy_mounts():
    # Аргумент доходит до httpx: у клиента нет смонтированных прокси.
    import inspect

    url = "http://127.0.0.1:1"
    kwargs = dict(url=url, timeout=5, **client_kwargs(url))
    if "check_compatibility" in inspect.signature(store_mod.QdrantClient.__init__).parameters:
        kwargs["check_compatibility"] = False  # без фоновой проверки версии сервера
    client = store_mod.QdrantClient(**kwargs)
    try:
        inner = _inner_httpx(client)
        if inner is None:
            pytest.skip("внутреннее устройство qdrant-client изменилось")
        assert inner.trust_env is False
        assert not inner._mounts
    finally:
        client.close()


def test_real_ollama_client_ignores_proxies():
    client = embedder_mod.ollama.Client(
        host="http://127.0.0.1:1", **client_kwargs("http://127.0.0.1:1")
    )
    assert client._client.trust_env is False
    assert not client._client._mounts
