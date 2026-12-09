"""Vector store: Qdrant + обвязка."""
import logging
import os
import threading

log = logging.getLogger("amorag.store")
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# Импорты на уровне модуля, а не лениво внутри методов: MCP выполняет sync-tools
# в threadpool, и два параллельных вызова одновременно начинали импортировать
# qdrant_client. Второй поток видел частично инициализированный qdrant_client.http
# и падал с ImportError («partially initialized module ... circular import»).
from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.exceptions import UnexpectedResponse

from .embedder import OllamaEmbedder
from .netutil import client_kwargs


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Единый лимит длины текста факта для всех адаптеров (CLI/MCP/Web/TG), M-05.
MAX_TEXT_LEN = 4000


def _friendly_dim_error(e: Exception) -> str:
    """M-07: 400 от Qdrant про размерность → понятное действие для пользователя."""
    msg = str(e)
    if "dimension" in msg.lower():
        return (
            "коллекция создана с другой размерностью эмбеддинга. "
            "Смена embedder требует полной пере-векторизации: "
            "export фактов (amorag export), пересоздать коллекцию, "
            "заново импортировать (amorag import). Подробно: scripts/migrate_collection.py"
        )
    return msg


class QdrantStore:
    """Обвязка над Qdrant. Создаёт коллекцию если нет.

    Payload факта: memory (текст) + source (способ записи) + agent (кто записал)
    + created_at/updated_at (автоматически) + tag (опционально).
    Жизненный цикл: supersede() выводит факт из выдачи (superseded_by=<id> замены).
    """

    def __init__(
        self,
        url: str = "",
        collection: str = "",
        embedder: Optional[OllamaEmbedder] = None,
        timeout: int = 30,
    ):
        # в контейнере Qdrant доступен по имени сервиса — URL задаётся через env
        self.url = url or os.environ.get("QDRANT_URL") or "http://127.0.0.1:6333"
        # единая точка резолва имени коллекции: аргумент → AMORAG_COLLECTION → QDRANT_COLLECTION → amorag
        self.collection = (
            collection
            or os.environ.get("AMORAG_COLLECTION")
            or os.environ.get("QDRANT_COLLECTION")
            or "amorag"
        )
        self.embedder = embedder or OllamaEmbedder()
        self._indexes_ensured = False  # DEV-M-01: индексы обеспечиваются один раз
        self._client = None
        self._client_lock = threading.Lock()
        self._timeout = timeout

    def _get_client(self):
        # Двойная проверка под Lock: клиент создаётся ровно один раз, даже если
        # несколько tools вызваны одновременно.
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    self._client = QdrantClient(
                        url=self.url, timeout=self._timeout, **client_kwargs(self.url)
                    )
        return self._client

    def ensure_collection(self, expected_dim: int = 0) -> None:
        """Создаёт коллекцию при отсутствии; при expected_dim>0 сверяет размерность
        существующей (M-07: startup compatibility check с понятной ошибкой)."""
        client = self._get_client()
        names = {c.name for c in client.get_collections().collections}
        if self.collection in names and expected_dim:
            info = client.get_collection(self.collection)
            actual = None
            cfg = getattr(info.config, "params", None)
            vectors = getattr(cfg, "vectors", None)
            if isinstance(vectors, int):
                actual = vectors
            elif vectors is not None and getattr(vectors, "size", None):
                # одиночный VectorParams: размер в .size
                actual = vectors.size
            elif vectors is not None and getattr(vectors, "params", None):
                vec = getattr(vectors, "vectors", {}) or {}
                first = next(iter(vec.values()), None)
                actual = getattr(getattr(first, "params", None), "size", None) if first else getattr(vectors.params, "size", None)
            if actual and actual != expected_dim:
                raise RuntimeError(
                    f"коллекция создана с другой размерностью: ожидалось {expected_dim}, "
                    f"фактически {actual}. Смена embedder требует полной пере-векторизации: "
                    "export фактов, пересоздать коллекцию, import (см. scripts/migrate_collection.py)")
            # DEV-M-01: существующая коллекция (upgrade v0.6.0 →) тоже получает
            # payload-индексы — раньше ранний return их пропускал
            self._ensure_payload_indexes()
            return
        if self.collection in names:
            self._ensure_payload_indexes()
            return
        try:
            client.create_collection(
                collection_name=self.collection,
                vectors_config=models.VectorParams(size=self.embedder.dim, distance=models.Distance.COSINE),
            )
        except Exception:
            # Ответ мог потеряться по таймауту, а коллекция — создаться на сервере
            # (наблюдалось: ReadTimeout при фактическом создании, следующий вызов
            # ловил 409 «already exists»). Проверяем фактическое состояние.
            names = {c.name for c in client.get_collections().collections}
            if self.collection not in names:
                raise
        self._ensure_payload_indexes()

    def _ensure_payload_indexes(self) -> None:
        """Payload-индексы для server-side фильтрации (№7, DEV-M-01).

        Вызывается и для новой, и для существующей коллекции (upgrade).
        Idempotent: повторное создание существующего индекса — no-op сервера;
        сбой одного индекса деградирует в debug-лог, не в ошибку.
        Стоимость: после первого успешного прохода — 0 HTTP-запросов (флаг),
        иначе проверка схемы и создание только отсутствующих.
        """
        if getattr(self, "_indexes_ensured", False):
            return
        client = self._get_client()
        schemas = [
            ("agent", models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=False)),
            ("tags", models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=False)),
            ("superseded", models.BoolIndexParams(type=models.BoolIndexType.BOOL)),
            ("created_at", models.DatetimeIndexParams(type=models.DatetimeIndexType.DATETIME)),
        ]
        try:
            existing = set((client.get_collection(self.collection).payload_schema or {}).keys())
        except Exception as exc:  # noqa: BLE001 — инфра недоступна, повторим позже
            log.debug("payload index schema check: %s", exc)
            return
        failed = False
        for field, schema in schemas:
            if field in existing:
                continue
            try:
                client.create_payload_index(
                    collection_name=self.collection, field_name=field, field_schema=schema
                )
            except Exception as exc:  # noqa: BLE001 — индекс не критичен для работы
                failed = True  # флаг не ставится: следующий ensure повторит попытку
                log.debug("payload index %s: %s", field, exc)
        if not failed:
            self._indexes_ensured = True

    @staticmethod
    def normalize_tags_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        """Мульти-теги: tags[] — истина, tag — первый тег (совместимость CLI/MCP).

        - tags=[a, b] → tags=[a, b], tag=a
        - только tag=x → tags=[x], tag=x
        - ничего → без изменений (факты без тега допустимы)
        """
        p = dict(payload)
        raw = p.get("tags")
        if isinstance(raw, str):
            raw = [s.strip() for s in raw.split(",") if s.strip()]
        if isinstance(raw, list):
            tags = [str(s).strip() for s in raw if str(s).strip()]
        else:
            tags = []
        if not tags and isinstance(p.get("tag"), str) and p["tag"].strip():
            tags = [p["tag"].strip()]
        if tags:
            p["tags"] = tags
            p["tag"] = tags[0]
        elif "tags" in p:
            p["tags"] = []
        return p

    def upsert(self, text: str, payload: Dict[str, Any], point_id: Optional[str] = None) -> str:
        """Embed + upsert. Возвращает point_id.

        Автоматически проставляет created_at (при апдейте по point_id сохраняет
        исходный) и updated_at; теги нормализует к tags[] + tag (первый).
        """
        import uuid
        text = (text or "").strip()
        if not text:
            raise ValueError("text: текст факта не может быть пустым")
        if len(text) > MAX_TEXT_LEN:
            raise ValueError(f"text: не длиннее {MAX_TEXT_LEN} символов (пришло {len(text)})")
        client = self._get_client()
        self.ensure_collection()
        try:
            vector = self.embedder.embed(text)
        except Exception as e:
            raise RuntimeError(f"embedder: не удалось получить эмбеддинг ({e})") from e
        pid = point_id or str(uuid.uuid4())
        now = _now()
        payload = self.normalize_tags_payload(payload)
        enriched = {"memory": text, "updated_at": now, **payload}
        # при апдейте по id — сохранить исходный created_at
        if point_id:
            try:
                old = client.retrieve(
                    collection_name=self.collection, ids=[point_id], with_payload=True
                )
                if old and old[0].payload and old[0].payload.get("created_at"):
                    enriched.setdefault("created_at", old[0].payload["created_at"])
            except Exception as e:
                log.warning("upsert: не удалось сохранить created_at для %s: %s", point_id, e)
        enriched.setdefault("created_at", now)
        client.upsert(
            collection_name=self.collection,
            points=[models.PointStruct(id=pid, vector=vector, payload=enriched)],
        )
        return pid

    @staticmethod
    def _facts_filter(
        include_superseded: bool = True,
        status: str = "",
        tag: str = "",
        author: str = "",
    ) -> Optional[models.Filter]:
        """Общий фильтр фактов (№7): статус/тег/автор считаются Qdrant'ом.

        status: ""|all — без статус-фильтра; active — без superseded;
        old — только superseded; untagged — нет ни tag, ни tags.
        """
        must, must_not = [], []
        if status == "old":
            must.append(models.FieldCondition(key="superseded", match=models.MatchValue(value=True)))
        elif status == "untagged":
            # DEV-H-02 канон «без тега»: (tag отсутствует ИЛИ tag=="") И
            # (tags отсутствует ИЛИ tags==[]). Пустая строка и пустой массив
            # для Qdrant — существующие значения, IsEmpty их не матчит,
            # поэтому каждое условие — min_should из IsEmpty + матч пустого.
            must.append(models.Filter(min_should=models.MinShould(conditions=[
                models.IsEmptyCondition(is_empty=models.PayloadField(key="tag")),
                models.FieldCondition(key="tag", match=models.MatchValue(value="")),
            ], min_count=1)))
            must.append(models.Filter(min_should=models.MinShould(conditions=[
                models.IsEmptyCondition(is_empty=models.PayloadField(key="tags")),
                models.FieldCondition(key="tags", match=models.MatchValue(value="")),
            ], min_count=1)))
        elif not include_superseded or status == "active":
            must_not.append(models.FieldCondition(key="superseded", match=models.MatchValue(value=True)))
        if tag:
            # DEV-H-01: legacy-факты хранят тег только в `tag` (без tags[]) —
            # матчим оба поля, достаточно одного (проверено на probe)
            must.append(models.Filter(min_should=models.MinShould(conditions=[
                models.FieldCondition(key="tags", match=models.MatchValue(value=tag)),
                models.FieldCondition(key="tag", match=models.MatchValue(value=tag)),
            ], min_count=1)))
        if author:
            must.append(models.FieldCondition(key="agent", match=models.MatchValue(value=author)))
        if not must and not must_not:
            return None
        return models.Filter(must=must or None, must_not=must_not or None)

    def count_facts(self, status: str = "", tag: str = "", author: str = "") -> int:
        """Точное число фактов по фильтру (server-side, №7)."""
        self.ensure_collection()
        client = self._get_client()
        qf = self._facts_filter(include_superseded=True, status=status, tag=tag, author=author)
        r = client.count(collection_name=self.collection, exact=True, count_filter=qf)
        return int(r.count)

    def search(
        self,
        query: str,
        limit: int = 5,
        include_superseded: bool = False,
        status: str = "",
        tag: str = "",
        author: str = "",
    ) -> List[Dict[str, Any]]:
        """Семантический поиск (cosine). По умолчанию superseded-факты скрыты.

        limit зажимается в 1..200 (M-05: единый лимит для всех адаптеров).
        """
        limit = max(1, min(int(limit or 5), 200))
        client = self._get_client()
        self.ensure_collection()
        vector = self.embedder.embed(query)
        query_filter = self._facts_filter(
            include_superseded=include_superseded, status=status, tag=tag, author=author
        )
        try:
            results = client.query_points(
                collection_name=self.collection,
                query=vector,
                limit=limit,
                with_payload=True,
                query_filter=query_filter,
            )
        except Exception as e:
            raise RuntimeError(_friendly_dim_error(e)) from e
        hits = []
        for p in results.points:
            payload = dict(p.payload or {})
            payload["_id"] = p.id
            payload["_score"] = p.score
            hits.append(payload)
        return hits

    def count(self) -> int:
        # ensure_collection делает метод безопасным на пустой базе (fresh-start):
        # без него первый count() по несуществующей коллекции падал 404
        self.ensure_collection()
        client = self._get_client()
        r = client.count(collection_name=self.collection, exact=True)
        return int(r.count)

    def delete(self, point_id: str) -> None:
        """Полное удаление точки (для тестового мусора; для знаний — supersede)."""
        client = self._get_client()
        client.delete(
            collection_name=self.collection,
            points_selector=models.PointIdsList(points=[point_id]),
        )

    def get(self, point_id: str) -> Optional[Dict[str, Any]]:
        """Один факт по id (payload + _id) или None.

        Идентификатор, который не может быть точкой Qdrant (не UUID и не целое),
        тоже означает «не найден»: интерфейс отвечает 404, а не ошибкой 500.
        """
        client = self._get_client()
        try:
            points = client.retrieve(
                collection_name=self.collection, ids=[point_id], with_payload=True
            )
        except UnexpectedResponse as e:
            if e.status_code == 400 and b"not a valid point ID" in (e.content or b""):
                return None
            raise
        if not points:
            return None
        p = points[0]
        payload = dict(p.payload or {})
        payload["_id"] = p.id
        return payload

    def scroll_facts(
        self,
        limit: int = 100,
        offset: Any = None,
        include_superseded: bool = False,
        status: str = "",
        tag: str = "",
        author: str = "",
    ):
        """Страница фактов (без вектора поиска). Возвращает (items, next_offset).

        items: payload-словари с ключом _id. Порядок — внутренний порядок Qdrant;
        для отображения сортируй по created_at на вызывающей стороне.
        """
        client = self._get_client()
        self.ensure_collection()
        scroll_filter = self._facts_filter(
            include_superseded=include_superseded, status=status, tag=tag, author=author
        )
        points, next_offset = client.scroll(
            collection_name=self.collection,
            scroll_filter=scroll_filter,
            limit=limit,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        items = []
        for p in points:
            payload = dict(p.payload or {})
            payload["_id"] = p.id
            items.append(payload)
        return items, next_offset

    def delete_collection(self) -> None:
        """Удаляет коллекцию целиком (тестовые коллекции; прод — только по команде)."""
        client = self._get_client()
        client.delete_collection(collection_name=self.collection)

    def _find_replacement(self, old_id: str, expected_text: str) -> Optional[Dict[str, Any]]:
        """Существующая замена для old_id (supersedes==old_id) с ТЕМ ЖЕ текстом.

        Текст сравнивается намеренно: идемпотентен только ретрай той же замены;
        осознанная замена другим текстом создаёт новую запись.
        """
        client = self._get_client()
        # полный перебор кандидатов (не только первые 5): история замен может быть длинной
        offset = None
        while True:
            points, offset = client.scroll(
                collection_name=self.collection,
                scroll_filter=models.Filter(
                    must=[models.FieldCondition(
                        key="supersedes", match=models.MatchValue(value=old_id),
                    )],
                ),
                limit=64,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for p in points:
                if p.payload and (p.payload.get("memory") or "").strip() == expected_text.strip():
                    payload = dict(p.payload)
                    payload["_id"] = p.id
                    return payload
            if offset is None or not points:
                return None

    def supersede(
        self,
        old_id: str,
        new_text: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Выводит факт old_id из выдачи. Если new_text задан — создаёт замену.

        Старому факту ставит superseded=True + superseded_by=<new_id> (если замена
        задана), новому — supersedes=<old_id>. Возвращает id замены или None.

        H-06 (устойчивость): old_id обязан существовать (иначе ValueError);
        повторный вызов с тем же текстом замены не создаёт дубль — возвращается
        уже существующая замена (идемпотентность при ретраях и таймаутах).
        """
        client = self._get_client()
        old = self.get(old_id)
        if old is None:
            raise ValueError(f"supersede: факт {old_id} не найден")
        now = _now()
        new_id: Optional[str] = None
        if new_text is not None:
            # идемпотентность v2 (H-06 failure window): сначала ищем УЖЕ созданную
            # замену по фильтру supersedes==old_id — покрывает сбой между upsert()
            # замены и set_payload() старого факта (retry не создаёт дубль).
            existing = self._find_replacement(old_id, new_text)
            if existing is not None:
                # заменить отсутствующую пометку старого факта (repair) и вернуть
                client.set_payload(
                    collection_name=self.collection,
                    payload={"superseded": True, "superseded_by": existing["_id"],
                             "updated_at": now},
                    points=[old_id],
                )
                return existing["_id"]
            # идемпотентность v1: пометка уже стоит и текст совпадает — не дублируем
            prev_by = old.get("superseded_by")
            if old.get("superseded") and prev_by:
                prev = self.get(prev_by)
                if prev and (prev.get("memory") or "").strip() == new_text.strip():
                    return prev_by
            new_payload = {"supersedes": old_id, **(payload or {})}
            # H-06 concurrent: детерминированный id замены (uuid5 от old_id+текст).
            # Два конкурентных вызова создают ОДИН И ТОТ ЖЕ point — дубль
            # физически невозможен, upsert последнего просто перезапишет первого.
            import hashlib
            import uuid as _uuid
            digest = hashlib.sha256(
                (old_id + "\x00" + new_text.strip()).encode("utf-8")
            ).hexdigest()
            new_id = str(_uuid.uuid5(_uuid.NAMESPACE_URL,
                                     "amorag:supersede:" + digest))
            new_id = self.upsert(new_text, new_payload, point_id=new_id)
        patch: Dict[str, Any] = {"superseded": True, "updated_at": now}
        if new_id:
            patch["superseded_by"] = new_id
        client.set_payload(
            collection_name=self.collection,
            payload=patch,
            points=[old_id],
        )
        return new_id
