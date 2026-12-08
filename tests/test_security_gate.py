"""Регресс-тесты security gate (C-01, H-01..H-04).

Проверяют исходники и поведение, которое можно проверить без браузера:
- esc() в web-страницах экранирует кавычки (C-01)
- нет сырых данных факта в inline onclick (C-01)
- слабые токены отклоняются validate_web_token (H-03)
- compose публикует web только на 127.0.0.1 (H-03)
- .env.example не содержит известного токена (H-03)
- защитные заголовки (CSP, nosniff) на каждом ответе web; /docs закрыт
- статика не использует eval/new Function (CSP выдаётся без 'unsafe-eval')
- openapi версия = версия пакета (M-06)
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
STATIC = REPO / "src" / "amorag" / "web" / "static"


def _js_of(html_name: str) -> str:
    html = (STATIC / html_name).read_text(encoding="utf-8")
    m = re.search(r"<script>(.*)</script>", html, re.S)
    assert m, f"в {html_name} нет <script>"
    return m.group(1)


def test_esc_escapes_quotes_in_both_pages():
    """C-01: экранирование кавычек — без него значения в HTML-атрибутах ломаются."""
    for name in ("index.html", "graph.html"):
        js = _js_of(name)
        assert "&quot;" in js and "&#39;" in js, f"{name}: esc не экранирует кавычки"


def test_no_raw_tag_interpolation_in_graph_hint():
    """C-01: тег факта не вставляется в innerHTML без esc."""
    js = _js_of("graph.html")
    assert '${tg}</span>' not in js
    assert '${esc(tg)}</span>' in js


def test_no_fact_id_in_inline_handlers():
    """C-01: id факта не попадает в inline onclick (JS-инъекция через imported id)."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"onclick=\"[^\"$]*\$", html), \
        "интерполяция в inline onclick: HTML-esc не является JS-esc (&#39; декодируется обратно)"


def test_no_data_interpolation_in_any_inline_handler():
    """C-01: ни один inline handler не содержит ${...} — только dataset + делегирование."""
    for name in ("index.html", "graph.html"):
        html = (STATIC / name).read_text(encoding="utf-8")
        bad = re.findall(r"on(?:click|mouseover|error|load)=\"[^\"]*\$\{", html)
        assert not bad, f"{name}: данные в inline handlers: {bad[:3]}"


def test_esc_check_is_meaningful():
    """C-01: прежняя проверка esc содержала 'or True' и всегда проходила."""
    js = _js_of("index.html")
    assert "&amp;" in js and "&lt;" in js


def test_validate_web_token_rejects_weak():
    """H-03: change-me/короткий токен не принимаются, сильный проходит, пустой = read-only."""
    from amorag.web.app import validate_web_token
    with pytest.raises(SystemExit):
        validate_web_token("change-me")
    with pytest.raises(SystemExit):
        validate_web_token("short")
    assert validate_web_token("") == ""
    assert validate_web_token("a" * 32) == "a" * 32


def test_compose_publishes_web_on_loopback_only():
    """H-03: порт web в compose привязан к 127.0.0.1."""
    text = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    m = re.search(r'-\s*"([^"]*):8088"', text)
    assert m, "не найден маппинг порта web"
    assert m.group(1).startswith("127.0.0.1"), f"web опубликован на {m.group(1)!r}"


def test_env_example_has_no_default_token():
    """H-03: в шаблоне нет известного токена; пустое значение = явный выбор."""
    text = (REPO / ".env.example").read_text(encoding="utf-8")
    m = re.search(r"^AMORAG_WEB_TOKEN=(.*)$", text, re.M)
    assert m, "AMORAG_WEB_TOKEN отсутствует в .env.example"
    assert m.group(1).strip() in ("",), "в шаблоне не должно быть дефолтного токена"
    assert "change-me" not in text


def test_openapi_version_matches_package():
    """M-06: версия в openapi не отстаёт от версии пакета."""
    from amorag import __version__
    text = (REPO / "docs" / "openapi.yaml").read_text(encoding="utf-8")
    m = re.search(r"^\s*version:\s*(\S+)", text, re.M)
    assert m and m.group(1) == __version__, f"openapi version {m.group(1) if m else '?'} != пакет {__version__}"


def test_store_resolves_collection_env(monkeypatch):
    """H-04: QdrantStore резолвит AMORAG_COLLECTION/QDRANT_COLLECTION сам.

    Фикстурный monkeypatch обязателен: ручной MonkeyPatch без финализации
    оставлял AMORAG_COLLECTION в os.environ процесса и ломал следующий за этим
    файлом subprocess-тест CLI (факт писал в чужую коллекцию).
    """
    import importlib
    import amorag.store as store_mod
    importlib.reload(store_mod)
    monkeypatch.setenv("AMORAG_COLLECTION", "amorag_env_test")
    monkeypatch.delenv("QDRANT_COLLECTION", raising=False)
    s = store_mod.QdrantStore(embedder=None)
    assert s.collection == "amorag_env_test"
    monkeypatch.setenv("QDRANT_COLLECTION", "qdr_env_test")
    s2 = store_mod.QdrantStore(embedder=None)
    assert s2.collection == "amorag_env_test"  # AMORAG_COLLECTION приоритетнее QDRANT_COLLECTION
    s3 = store_mod.QdrantStore(collection="explicit", embedder=None)
    assert s3.collection == "explicit"


class _StubEmbedder:
    model = "stub-embedder"

    def embed(self, text: str) -> list:
        return [0.0, 0.0, 0.0, 0.0]


class _StubStore:
    """Минимум хранилища, чтобы собрать приложение без Qdrant и Ollama."""

    url = "http://127.0.0.1:6333"
    collection = "amorag_test_headers"
    embedder = _StubEmbedder()

    def ensure_collection(self, expected_dim=None):
        return None


class _BrokenStore(_StubStore):
    """Хранилище, у которого чтение падает необработанным исключением."""

    def scroll_facts(self, *args, **kwargs):
        raise RuntimeError("авария хранилища для проверки")


def _app_without_infra(monkeypatch, token: str = "", store=None):
    from amorag.web.app import create_app

    monkeypatch.setenv("AMORAG_WEB_TOKEN", token)
    monkeypatch.delenv("AMORAG_WEB_WRITABLE", raising=False)
    return create_app(store=store or _StubStore())  # type: ignore[arg-type]


@pytest.mark.parametrize("path", ["/", "/classic", "/graph", "/static/logo.png", "/no-such-page"])
def test_security_headers_on_every_response(monkeypatch, path):
    """Защитные заголовки есть на страницах, статике и страницах ошибок."""
    from fastapi.testclient import TestClient

    client = TestClient(_app_without_infra(monkeypatch))
    headers = client.get(path).headers
    csp = headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    for directive in ("connect-src 'self'", "object-src 'none'", "base-uri 'none'",
                      "form-action 'self'", "frame-ancestors 'self'",
                      "img-src 'self' data:"):  # data: — значки-фон в стилях страниц
        assert directive in csp, directive
    assert "unsafe-eval" not in csp and "*" not in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert headers["referrer-policy"] == "no-referrer"


def test_security_headers_on_api_error(monkeypatch):
    """Ответ API с отказом доступа тоже несёт заголовки."""
    from fastapi.testclient import TestClient

    client = TestClient(_app_without_infra(monkeypatch, token="a" * 32))
    response = client.get("/api/facts")
    assert response.status_code == 401
    assert "default-src 'self'" in response.headers.get("content-security-policy", "")


def test_security_headers_on_unhandled_error(monkeypatch):
    """Необработанное исключение: ответ 500 формирует Starlette снаружи стека
    подключаемых слоёв — заголовки обязаны быть и на нём."""
    from fastapi.testclient import TestClient

    app = _app_without_infra(monkeypatch, store=_BrokenStore())
    # как у настоящего сервера: исключение превращается в ответ 500
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/facts")
    assert response.status_code == 500
    headers = response.headers
    assert "default-src 'self'" in headers.get("content-security-policy", "")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_builtin_docs_disabled(monkeypatch, path):
    """Встроенные страницы документации не проверяли токен — закрыты."""
    from fastapi.testclient import TestClient

    client = TestClient(_app_without_infra(monkeypatch, token="a" * 32))
    assert client.get(path).status_code == 404


def test_static_needs_no_unsafe_eval():
    """CSP выдаётся без 'unsafe-eval': как только статика начнёт его использовать,
    страницы сломаются — ловим здесь, а не в браузере."""
    pattern = re.compile(r"\beval\s*\(|new\s+Function\s*\(|set(?:Timeout|Interval)\s*\(\s*['\"]")
    for name in ("index.html", "classic.html", "graph.html", "lucide.min.js", "graph-layout.js"):
        assert not pattern.search((STATIC / name).read_text(encoding="utf-8")), name
