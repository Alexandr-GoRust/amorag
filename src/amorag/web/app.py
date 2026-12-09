"""Веб-интерфейс AMORAG (FastAPI): тонкие ручки над сервисным слоем.

№10 release-gate: бизнес-логика фактов переехала в amorag.service
(FactService) — ручки только проверяют доступ, вызывают сервис и мапят
FactError → HTTP (404/422). Сервис переиспользуется без HTTP (боты, CLI,
тесты). Запуск: amorag-web (entry point), python -m amorag.web.app
или uvicorn amorag.web.app:create_app --factory.

Env: QDRANT_URL, AMORAG_COLLECTION, AMORAG_WEB_TOKEN, AMORAG_WEB_HOST (по умолчанию
127.0.0.1), AMORAG_WEB_PORT (по умолчанию 6480), AMORAG_WEB_WRITABLE=1 (запись без
токена, только loopback).

Безопасность: без AMORAG_WEB_TOKEN сервер читает только с loopback и работает в
read-only (мутации 403). С токеном — все запросы требуют заголовок X-Web-Token.
Каждый ответ несёт защитные заголовки (SECURITY_HEADERS: Content-Security-Policy
разрешает только свои ресурсы, nosniff, запрет встраивания чужими сайтами) —
и ответ 500 на необработанное исключение тоже: слой стоит снаружи приложения.
Политика разрешает встроенные скрипты и стили ('unsafe-inline'), поэтому это
дополнительный слой защиты, а не замена экранированию данных.
Встроенные /docs, /redoc, /openapi.json выключены.
"""
import hmac
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp

from .. import __version__
from ..service import AUTHOR_RULES, FactError, FactService, Invalid, NotFound
from ..store import QdrantStore

logger = logging.getLogger("amorag.web")


class FactIn(BaseModel):
    text: str
    tag: str = "manual"
    tags: list = []
    author: str = ""


class FactUpdate(BaseModel):
    text: str
    tag: str = "manual"
    tags: list = []
    author: str = ""


class SupersedeIn(BaseModel):
    text: str = ""
    tag: str = ""
    author: str = ""


def _no_cache() -> dict:
    """HTML-страницы не кешировать: иначе после обновления кода браузер
    показывает старую версию (эвристический кеш FileResponse)."""
    return {"Cache-Control": "no-store, must-revalidate"}


# Защитные заголовки — на каждом ответе (страницы, API, статика, ошибки, включая
# ответ 500 на необработанное исключение).
# CSP разрешает только собственные ресурсы: внешний скрипт, стиль, изображение
# или сетевой запрос браузер блокирует. Это дополнительный слой защиты, а не
# замена экранированию: 'unsafe-inline' нужна, пока скрипты и стили страниц
# встроены в HTML, и встроенный чужой код политика не останавливает. 'unsafe-eval'
# нет — в статике его не используют (проверяет test_security_gate.py).
SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'self'"
    ),
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class SecurityHeaders:
    """Чистый ASGI-слой: добавляет SECURITY_HEADERS к каждому ответу.

    Ставится снаружи приложения (create_app), а не через add_middleware: ответ
    на необработанное исключение формирует Starlette за пределами стека
    подключаемых слоёв и иначе остаётся без заголовков.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _dimension_fail_fast(exc: Exception) -> bool:
    """M-07: RuntimeError про размерность коллекции → fail-fast (True);
    недоступность инфры → degraded (False)."""
    msg = str(exc)
    return "размерностью" in msg or "dimension" in msg.lower()


# Слабые/дефолтные токены отклоняются: `change-me` из шаблона или короче 16 символов
# означают «владелец не настроил», а такой токен равноценен отсутствию защиты.
WEAK_TOKENS = {"change-me", "changeme", "secret", "token", "password"}


def validate_web_token(token: str) -> str:
    """Пустой токен разрешён (loopback + read-only). Непустой должен быть сильным."""
    if not token:
        return ""
    if token.lower() in WEAK_TOKENS or len(token) < 16:
        raise SystemExit(
            "AMORAG_WEB_TOKEN задан, но слабый (дефолт из шаблона или короче 16 символов). "
            "Сгенерируйте сильный: openssl rand -hex 32"
        )
    return token


def create_app(store: QdrantStore | None = None) -> ASGIApp:
    """Приложение в защитной обёртке (для тестов: свой QdrantStore с тестовой
    коллекцией).

    SecurityHeaders стоит снаружи FastAPI: ответ 500 на необработанное
    исключение формирует Starlette за пределами стека подключаемых слоёв,
    поэтому слой, добавленный через add_middleware, его не видит.
    """
    return SecurityHeaders(_create_fastapi(store))


def _create_fastapi(store: QdrantStore | None = None) -> FastAPI:
    """Приложение FastAPI с ручками — без защитной обёртки."""
    if store is None:
        store = QdrantStore(
            url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
        )
    token = validate_web_token(os.environ.get("AMORAG_WEB_TOKEN", "").strip())
    # AMORAG_WEB_WRITABLE=1 — запись без токена (только для loopback-использования)
    writable_no_token = os.environ.get("AMORAG_WEB_WRITABLE", "").strip() == "1"

    svc = FactService(store)

    # Встроенные /docs, /redoc и /openapi.json выключены: они не проверяли токен
    # и грузили Swagger UI со стороннего хоста. Описание HTTP-ручек — docs/API.md.
    app = FastAPI(title="amorag-web", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)
    # M-07: несовместимость размерности = fail-fast; недоступность инфры = degraded
    try:
        probe = store.embedder.embed("startup dimension probe")
        store.ensure_collection(expected_dim=len(probe))
    except Exception as e:
        if _dimension_fail_fast(e):
            raise SystemExit(f"AMORAG: {e}")  # несовместимая коллекция — не стартуем
        logger.warning("dim check пропущен (инфра недоступна): %s", e)
    readonly = not token and not writable_no_token

    def _guard(request: Request, write: bool = False) -> None:
        if readonly:
            if write:
                raise HTTPException(403, "read-only: задайте AMORAG_WEB_TOKEN для записи")
            return
        supplied = request.headers.get("X-Web-Token", "")
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            raise HTTPException(401, "invalid or missing X-Web-Token")

    def _svc(fn, *args, **kwargs):
        """Вызов сервиса с маппингом FactError → HTTP (404/422)."""
        try:
            return fn(*args, **kwargs)
        except (NotFound, Invalid) as e:
            raise HTTPException(e.status, e.message) from e

    @app.get("/api/facts")
    def list_facts(
        request: Request,
        q: str = "",
        tag: str = "",
        author: str = "",
        status: str = "active",  # all | active | old | untagged
        sort: str = "",          # date_desc | date_asc | name | tag | author | score
        limit: int = 100,
        offset: int = 0,
    ):
        _guard(request)
        return _svc(svc.list_facts, q=q, tag=tag, author=author, status=status,
                    sort=sort, limit=limit, offset=offset)

    @app.get("/api/meta")
    def meta(request: Request):
        _guard(request)
        summary = _svc(svc.meta_summary)
        return {**summary,
                "readonly": readonly, "version": __version__,
                "author_rules": AUTHOR_RULES,
                "qdrant": store.url.replace("http://", "").replace("https://", ""),
                "collection": store.collection,
                "embedder": getattr(store.embedder, "model", "")}

    # объявлен в схеме OpenAPI (CountResponse); регистрируется ДО /api/facts/{fact_id},
    # иначе слово «count» попадает в маршрут с идентификатором
    @app.get("/api/facts/count")
    def count_facts(request: Request):
        _guard(request)
        return {"count": store.count_facts(), "collection": store.collection}

    @app.get("/api/facts/{fact_id}")
    def get_fact(fact_id: str, request: Request):
        _guard(request)
        return _svc(svc.get_fact, fact_id)

    @app.post("/api/facts")
    def add_fact(f: FactIn, request: Request):
        _guard(request, write=True)
        return _svc(svc.create_fact, f.text, tags=f.tags, tag=f.tag, author=f.author)

    @app.put("/api/facts/{fact_id}")
    def update_fact(fact_id: str, f: FactUpdate, request: Request):
        _guard(request, write=True)
        return _svc(svc.update_fact, fact_id, text=f.text, tags=f.tags,
                    tag=f.tag, author=f.author)

    @app.post("/api/facts/{fact_id}/supersede")
    def supersede_fact(fact_id: str, f: SupersedeIn, request: Request):
        _guard(request, write=True)
        return _svc(svc.supersede_fact, fact_id, text=f.text, tag=f.tag,
                    author=f.author)

    @app.post("/api/facts/bulk-delete")
    def bulk_delete(body: dict, request: Request):
        _guard(request, write=True)
        return _svc(svc.bulk_delete, body.get("ids") or [])

    @app.post("/api/facts/bulk-tag")
    def bulk_tag(body: dict, request: Request):
        """Массовая работа с тегами: mode=replace (перезаписать все) | add (добавить) | remove (убрать)."""
        _guard(request, write=True)
        return _svc(svc.bulk_tag, body.get("ids") or [],
                    tag=body.get("tag") or "", mode=body.get("mode") or "replace")

    @app.post("/api/facts/bulk-author")
    def bulk_author(body: dict, request: Request):
        _guard(request, write=True)
        return _svc(svc.bulk_author, body.get("ids") or [],
                    author=body.get("author") or "")

    @app.delete("/api/facts/{fact_id}")
    def delete_fact(fact_id: str, request: Request):
        _guard(request, write=True)
        return _svc(svc.delete_fact, fact_id)

    # ── статика фронта ──
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    def index():
        return FileResponse(static_dir / "index.html", headers=_no_cache())

    @app.get("/graph")
    def graph_page():
        return FileResponse(static_dir / "graph.html", headers=_no_cache())

    @app.get("/classic")
    def classic_page():
        return FileResponse(static_dir / "classic.html", headers=_no_cache())

    @app.get("/api/graph")
    def graph_data(request: Request):
        """Все факты в лёгком виде для canvas-графа: точки, теги, счётчики."""
        _guard(request)
        return _svc(svc.graph_nodes)

    return app


def main() -> None:
    import uvicorn

    host = os.environ.get("AMORAG_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("AMORAG_WEB_PORT", "6480"))
    writable_no_token = os.environ.get("AMORAG_WEB_WRITABLE", "").strip() == "1"
    if host not in ("127.0.0.1", "localhost"):
        # 0.0.0.0 нужен только в контейнере; снаружи порт всё равно закрывает
        # маппинг портов, но защита от «случайно без токена» остаётся
        token = os.environ.get("AMORAG_WEB_TOKEN", "").strip()
        if not token:
            raise SystemExit(
                "Слушать не-localhost (контейнер) можно только с AMORAG_WEB_TOKEN. "
                "Задайте AMORAG_WEB_TOKEN в .env рядом с docker-compose.yml."
            )
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
