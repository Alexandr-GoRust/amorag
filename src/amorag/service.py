"""Сервисный слой AMORAG (№10 release-gate): бизнес-логика без транспорта.

Все операции над фактами живут здесь — FastAPI-ручки (web/app.py) тонкие:
валидация формы → вызов сервиса → маппинг ошибок в HTTP. Сервис можно
использовать без HTTP (боты, CLI, тесты) — зависимости только от QdrantStore
и стандартной библиотеки.

Ошибки: NotFound (нет факта) и Invalid (некорректные данные) — транспорт
отображает их в 404/422.
"""

from __future__ import annotations

import math
import random
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .store import QdrantStore

from .store import MAX_TEXT_LEN as _STORE_MAX_TEXT_LEN

MAX_TEXT_LEN = _STORE_MAX_TEXT_LEN  # единый лимит из store (M-05)
MAX_SCAN_PAGES = 50
# Правила автора — ЕДИНОЕ правило для подсказки UI, тоста и серверной валидации.
AUTHOR_RULES = (
    "Автор: 2–40 символов — буквы (кириллица/латиница), цифры, пробел, "
    "дефис, точка, подчёркивание, апостроф; минимум одна буква"
)


class FactError(Exception):
    """Базовая ошибка сервиса: транспорт мапит в HTTP-статус."""

    status = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFound(FactError):
    status = 404


class Invalid(FactError):
    status = 422


import re

AUTHOR_RE = re.compile(r"[\w .'-]{2,40}", re.UNICODE)


def valid_author(v: str) -> str:
    """Нормализованный автор или '' (пусто). Некорректное — Invalid.

    Точная семантика прежней web-валидации: AUTHOR_RE.fullmatch + хотя бы
    одна буква.
    """
    v = (v or "").strip()
    if not AUTHOR_RE.fullmatch(v):
        raise Invalid(AUTHOR_RULES)
    if not any(c.isalpha() for c in v):
        raise Invalid(AUTHOR_RULES)
    return v


def validate_text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise Invalid("text: введите текст факта")
    if len(text) > MAX_TEXT_LEN:
        raise Invalid(f"text: не длиннее {MAX_TEXT_LEN} символов")
    return text


def _tags_of(payload: dict) -> list:
    """Все теги факта: tags[] — истина; legacy — одиночный tag. Порядок сохраняется."""
    raw = payload.get("tags")
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if payload.get("tag"):
        return [str(payload["tag"]).strip()]
    return []


def _normalize_tags(raw) -> list:
    """Список тегов из ввода: strip, без дублей, ≤64 символа, максимум 8 тегов."""
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        s = str(x).strip()
        if s and len(s) <= 64 and s not in out:
            out.append(s)
    return out[:8]


def _payload_with_tags(payload: dict, tags: list) -> dict:
    """Пишет tags[] и первый тег в tag (совместимость с CLI/MCP)."""
    p = dict(payload)
    p["tags"] = tags
    p["tag"] = tags[0] if tags else ""
    return p


def _fact_view(payload: dict, coords=None) -> dict:
    """Payload Qdrant → плоский JSON факта для UI."""
    pid = payload.get("_id", "")
    out = {
        "id": pid,
        "short_id": pid[:8] if pid else "",
        "text": payload.get("memory", ""),
        "tag": payload.get("tag") or "",
        "tags": _tags_of(payload),
        "agent": payload.get("agent") or "",
        "created_at": payload.get("created_at") or "",
        "updated_at": payload.get("updated_at") or "",
        "superseded": bool(payload.get("superseded")),
        "superseded_by": payload.get("superseded_by") or "",
        "source": payload.get("source") or "",
        "score": payload.get("_score"),
    }
    if coords is not None:
        out["coords"] = {"x": coords[0], "y": coords[1]}
    return out


class FactService:
    """Факты: список/поиск, CRUD, bulk-операции, meta, граф."""

    def __init__(self, store: QdrantStore) -> None:
        self.store = store
        self._pca_ts = 0.0
        self._pca_map: Dict[str, Tuple[float, float]] = {}

    # ── чтение ────────────────────────────────────────────────────────────
    def list_facts(
        self,
        q: str = "",
        tag: str = "",
        author: str = "",
        status: str = "active",
        sort: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        s = self.store
        scanned = False
        if (q or "").strip():
            include_old = status in ("all", "old")
            hits = s.search(
                q.strip(), limit=max(limit + offset, 60),
                include_superseded=include_old,
                status=status, tag=tag, author=author,
            )
            items = [dict(h) for h in hits]
        else:
            items = []
            offset_token = None
            next_offset = None
            for _ in range(MAX_SCAN_PAGES):
                page, next_offset = s.scroll_facts(
                    limit=256, offset=offset_token, include_superseded=True,
                    status=status, tag=tag, author=author,
                )
                items.extend(page)
                if next_offset is None or not page:
                    break
                offset_token = next_offset
            scanned = next_offset is not None

        if q.strip() and sort in ("", "score"):
            pass  # порядок релевантности уже от search
        elif sort == "name":
            items.sort(key=lambda i: (i.get("memory") or "").lower())
        elif sort == "tag":
            items.sort(key=lambda i: ",".join(_tags_of(i)).lower() or "zzz")
        elif sort == "author":
            items.sort(key=lambda i: (i.get("agent") or "zzz").lower())
        elif sort == "date_asc":
            items.sort(key=lambda i: i.get("created_at") or "")
        elif not q.strip():
            items.sort(key=lambda i: i.get("created_at") or "", reverse=True)

        total = s.count_facts(status=status if status != "all" else "",
                              tag=tag, author=author)
        truncated = scanned
        page_items = items[offset:offset + limit]
        # DEV-M-02: list НЕ запускает пересчёт PCA (регрессия из v0.6.0:
        # холодный list стоил полный проход векторов) — берём только готовый
        # кэш, который считает graph-контур
        now = time.monotonic()
        proj = self._pca_map if (self._pca_map and now - self._pca_ts < 60) else {}
        return {
            "items": [_fact_view(i, proj.get(i.get("_id"))) for i in page_items],
            "total": total,
            "truncated": truncated,
            "notice": ("показана первая часть — коллекция больше лимита скана"
                       if truncated else ""),
        }

    def get_fact(self, fact_id: str) -> dict:
        payload = self.store.get(fact_id)
        if payload is None:
            raise NotFound("факт не найден")
        return _fact_view(payload)

    # ── запись ────────────────────────────────────────────────────────────
    def create_fact(self, text: str, tags=None, tag: str = "manual",
                    author: str = "") -> dict:
        """Новый факт: текст, валидный автор и теги (прежний контракт /api/facts)."""
        author = valid_author(author)  # пустой/невалидный — Invalid(AUTHOR_RULES)
        if not author:
            raise Invalid(AUTHOR_RULES)
        text = validate_text(text)
        norm = _normalize_tags(tags if tags is not None else ([tag] if tag else []))
        if not norm:
            norm = [(tag or "manual").strip() or "manual"]
        payload: dict = {"source": "web", "agent": author}
        pid = self.store.upsert(text, _payload_with_tags(payload, norm))
        return {"id": pid}

    def update_fact(self, fact_id: str, text: str = "", tags=None, tag: str = "",
                    author: str = "") -> dict:
        s = self.store
        old = s.get(fact_id)
        if old is None:
            raise NotFound("факт не найден")
        text = validate_text(text)
        norm = _normalize_tags(tags if tags is not None else ([tag] if tag else []))
        if not norm:
            norm = [(tag or "manual").strip() or "manual"]
        payload: dict = {"source": "web"}
        if author:
            payload["agent"] = valid_author(author)  # невалидный — Invalid
        elif old.get("agent"):
            payload["agent"] = old["agent"]
        # мердж: правка не должна терять lifecycle-статус записи
        for k in ("superseded", "supersedes", "superseded_by", "user_id"):
            if k in old:
                payload[k] = old[k]
        s.upsert(text, _payload_with_tags(payload, norm), point_id=fact_id)
        return {"id": fact_id}

    def supersede_fact(self, fact_id: str, text: str = "", tag: str = "",
                       author: str = "") -> dict:
        s = self.store
        if s.get(fact_id) is None:
            raise NotFound("факт не найден")
        payload: dict = {"source": "web"}
        if author:
            payload["agent"] = valid_author(author)
        if tag:
            payload["tag"] = tag.strip()
        new_text = (text or "").strip() or None
        new_id = s.supersede(fact_id, new_text=new_text,
                             payload=payload if payload else None)
        return {"old": fact_id, "new": new_id}

    def delete_fact(self, fact_id: str) -> dict:
        if self.store.get(fact_id) is None:
            raise NotFound("факт не найден")
        self.store.delete(fact_id)
        return {"deleted": fact_id}

    # ── bulk ──────────────────────────────────────────────────────────────
    def bulk_delete(self, ids: List[str]) -> dict:
        ids = [str(x) for x in (ids or [])]
        if not ids:
            raise Invalid("ids: пусто")
        for i in ids:
            if self.store.get(i) is not None:
                self.store.delete(i)
        return {"deleted": len(ids)}

    def bulk_tag(self, ids: List[str], tag: str = "", mode: str = "replace") -> dict:
        s = self.store
        ids = [str(x) for x in (ids or [])]
        tag = (tag or "").strip()
        if not ids:
            raise Invalid("ids: пусто")
        if mode != "remove" and (not tag or len(tag) > 64):
            raise Invalid("tag: 1–64 символа")
        if mode not in ("replace", "add", "remove"):
            raise Invalid("mode: replace|add|remove")
        n = 0
        for i in ids:
            old = s.get(i)
            if old is None:
                continue
            cur = _tags_of(old)
            if mode == "replace":
                new_tags = [tag]
            elif mode == "add":
                new_tags = cur + [tag] if tag not in cur else cur
            else:
                new_tags = [x for x in cur if x != tag]
            s.upsert(old.get("memory", ""), _payload_with_tags(
                {k: v for k, v in old.items()
                 if not k.startswith("_") and k != "memory" and k != "score"},
                new_tags), point_id=i)
            n += 1
        return {"updated": n}

    def bulk_author(self, ids: List[str], author: str) -> dict:
        s = self.store
        ids = [str(x) for x in (ids or [])]
        author = valid_author(author or "")
        if not ids:
            raise Invalid("ids: пусто")
        if not author:
            raise Invalid(AUTHOR_RULES)
        now = datetime.now(timezone.utc).isoformat()
        n = 0
        for i in ids:
            if s.get(i) is not None:
                s._get_client().set_payload(
                    collection_name=s.collection,
                    payload={"agent": author, "updated_at": now},
                    points=[i],
                )
                n += 1
        return {"updated": n}

    # ── агрегаты ──────────────────────────────────────────────────────────
    def meta_summary(self) -> dict:
        s = self.store
        items, next_offset = [], None
        for _ in range(MAX_SCAN_PAGES):
            page, next_offset = s.scroll_facts(limit=256, offset=next_offset,
                                               include_superseded=True)
            items.extend(page)
            if next_offset is None or not page:
                break
        truncated = next_offset is not None
        counts = {"all": len(items), "active": 0, "old": 0, "untagged": 0}
        tags: dict = {}
        authors: dict = {}
        for i in items:
            if i.get("superseded"):
                counts["old"] += 1
            else:
                counts["active"] += 1
            item_tags = _tags_of(i)
            if not item_tags:
                counts["untagged"] += 1
            for tg in item_tags:
                tags[tg] = tags.get(tg, 0) + 1
            if i.get("agent"):
                authors[i["agent"]] = authors.get(i["agent"], 0) + 1
        return {"counts": counts, "tags": tags, "authors": authors,
                "truncated": truncated}

    def graph_nodes(self) -> dict:
        s = self.store
        items = []
        offset_token = None
        next_offset = None
        for _ in range(MAX_SCAN_PAGES):
            page, next_offset = s.scroll_facts(limit=256, offset=offset_token,
                                               include_superseded=True)
            items.extend(page)
            if next_offset is None or not page:
                break
            offset_token = next_offset
        truncated = next_offset is not None
        proj = self._projection_cached()
        nodes = []
        tag_counts: dict = {}
        for i in items:
            tags = _tags_of(i)
            for tg in tags:
                tag_counts[tg] = tag_counts.get(tg, 0) + 1
            pid = i.get("_id") or i.get("id")
            x, y = proj.get(pid, (0.0, 0.0))
            nodes.append({
                "id": pid,
                "tags": tags,
                "agent": i.get("agent") or "",
                "created_at": (i.get("created_at") or "")[:10],
                "superseded": bool(i.get("superseded")),
                "preview": (i.get("memory") or "")[:180],
                "sx": x, "sy": y,
            })
        return {"nodes": nodes, "tags": tag_counts, "truncated": truncated,
                "notice": ("показана часть фактов — коллекция больше лимита скана"
                           if truncated else "")}

    # ── PCA-проекция для графа ────────────────────────────────────────────
    def _projection_cached(self) -> Dict[str, Tuple[float, float]]:
        now = time.monotonic()
        if self._pca_map and now - self._pca_ts < 60:
            return self._pca_map
        self._pca_map = self._pca_projection()
        self._pca_ts = now
        return self._pca_map

    def _pca_projection(self) -> Dict[str, Tuple[float, float]]:
        """Проекция всех векторов на 2D (PCA, power iteration)."""
        client = self.store._get_client()
        ids, vecs = [], []
        offset = None
        while True:
            pts, offset = client.scroll(
                collection_name=self.store.collection, limit=256, offset=offset,
                with_payload=False, with_vectors=True,
            )
            for p in pts:
                if p.vector:
                    ids.append(p.id)
                    vecs.append(p.vector)
            if offset is None or not pts:
                break
        if len(vecs) < 3:
            return {pid: (0.0, 0.0) for pid in ids}
        try:
            import numpy as _np
        except ImportError:
            _np = None
        n = len(vecs)
        dim = len(vecs[0])
        if _np is not None:
            mat = _np.asarray(vecs, dtype=float)
            mat -= mat.mean(axis=0)
            centered = mat.tolist()
        else:
            mean = [sum(v[i] for v in vecs) / n for i in range(dim)]
            centered = [[v[i] - mean[i] for i in range(dim)] for v in vecs]
        random.seed(42)
        comps = []
        W = None  # numpy-матрица работы (задаётся при наличии numpy)
        work = [row[:] for row in centered]
        for _ in range(2):
            u = [random.uniform(-1, 1) for _ in range(dim)]
            if _np is not None:
                W = _np.asarray(work, dtype=float)
                for _it in range(30):
                    proj = W @ u
                    nxt = W.T @ proj
                    norm = float(_np.linalg.norm(nxt)) or 1.0
                    u = (nxt / norm).tolist()
            else:
                for _it in range(30):
                    proj = [sum(row[i] * u[i] for i in range(dim)) for row in work]
                    nxt = [sum(proj[r] * work[r][i] for r in range(n)) for i in range(dim)]
                    norm = math.sqrt(sum(x * x for x in nxt)) or 1.0
                    u = [x / norm for x in u]
            comps.append(u)
            if _np is not None:
                W -= _np.outer(W @ _np.asarray(u), _np.asarray(u))
            else:
                for row in work:
                    pr = sum(row[i] * u[i] for i in range(dim))
                    for i in range(dim):
                        row[i] -= pr * u[i]
        proj_map: Dict[str, Tuple[float, float]] = {}
        if _np is not None:
            C = _np.asarray(centered, dtype=float)
            xy = _np.column_stack([C @ _np.asarray(comps[0]), C @ _np.asarray(comps[1])])
            scale = float(_np.abs(xy).max()) or 1.0
            raw = [(float(x), float(y)) for x, y in xy]
        else:
            raw = []
            scale = 0.0
            for row in centered:
                x = sum(row[i] * comps[0][i] for i in range(dim))
                y = sum(row[i] * comps[1][i] for i in range(dim))
                raw.append((x, y))
                scale = max(scale, abs(x), abs(y))
            scale = scale or 1.0
        for pid, (x, y) in zip(ids, raw):
            proj_map[pid] = (round(x / scale * 620, 1), round(y / scale * 620, 1))
        return proj_map
