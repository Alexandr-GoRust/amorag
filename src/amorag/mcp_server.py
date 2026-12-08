"""MCP-сервер (stdio) — tools add_fact, search_facts, count_facts, delete_fact, supersede_fact.

Совместимо с mcp 1.0+ и 2.x (использует MCPServer из mcp.server.mcpserver).
"""
import os
import threading
from typing import Optional

from .store import QdrantStore
from . import __version__

_store: QdrantStore | None = None
_store_lock = threading.Lock()


def get_store() -> QdrantStore:
    # Под Lock: tools выполняются в threadpool, и без него параллельные вызовы
    # создавали бы по одному QdrantStore на поток.
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                # коллекцию/URL резолвит сам QdrantStore (единая точка: AMORAG_COLLECTION → QDRANT_COLLECTION → amorag)
                _store = QdrantStore()
    return _store


def _agent(agent: Optional[str]) -> str:
    """Явный параметр > env AMORAG_AGENT (имя агента, например my-agent)."""
    return agent or os.environ.get("AMORAG_AGENT", "unknown")


def _fmt(h: dict) -> str:
    agent = h.get("agent", "—")
    created = str(h.get("created_at", ""))[:10] or "—"
    tags = h.get("tags") or ([h["tag"]] if h.get("tag") else [])
    shown = ",".join(tags) if tags else "-"
    return f"  {h.get('_score', 0.0):.3f} [{shown}] ({agent}, {created}) {h.get('memory', '')[:300]}"


def main() -> None:
    try:
        from mcp.server.mcpserver.server import MCPServer
    except ImportError as e:
        raise SystemExit(
            f"MCP SDK не установлен: {e}. Установи: pip install 'mcp>=1.0'"
        ) from e

    server: MCPServer = MCPServer("amorag", version=__version__)

    @server.tool()
    def add_fact(text: str, tag: str = "", tags: list = None, agent: str = "", fact_id: str = "") -> str:
        """Сохраняет факт в Qdrant (~2 сек). Возвращает id точки.

        tags — список тегов (приоритет); tag — одиночный тег (совместимость).
        fact_id (опционально) — обновить существующий факт вместо создания дубля
        (created_at исходного сохраняется). agent — кто записывает
        (имя агента); без параметра берётся из env AMORAG_AGENT.
        """
        tag_list = [str(s).strip() for s in (tags or []) if str(s).strip()]
        if not tag_list and tag.strip():
            tag_list = [s.strip() for s in tag.split(",") if s.strip()] or [tag.strip()]
        if not tag_list:
            tag_list = ["manual"]
        pid = get_store().upsert(
            text=text,
            payload={"source": "mcp", "agent": _agent(agent or None), "tags": tag_list},
            point_id=fact_id or None,
        )
        return f"OK id={pid} tags={','.join(tag_list)}"

    @server.tool()
    def search_facts(query: str, limit: int = 5) -> str:
        """Семантический поиск по фактам (~100мс). Superseded-факты скрыты.

        Формат строки: score [tag] (agent, дата) текст.
        """
        hits = get_store().search(query, limit=limit)
        if not hits:
            return "(no results)"
        return "\n".join(_fmt(h) for h in hits)

    @server.tool()
    def count_facts() -> str:
        """Количество фактов в коллекции (включая superseded)."""
        n = get_store().count()
        return f"{n} facts"

    @server.tool()
    def delete_fact(fact_id: str) -> str:
        """Полностью удаляет факт по id. Для тестового мусора; для устаревших
        знаний используй supersede_fact — он сохраняет историю."""
        get_store().delete(fact_id)
        return f"DELETED id={fact_id}"

    @server.tool()
    def supersede_fact(old_id: str, new_text: str = "", tag: str = "", tags: list = None, agent: str = "") -> str:
        """Выводит устаревший факт из выдачи поиска (superseded=True).

        С new_text — создаёт факт-замену (supersedes=old_id) и связывает старый
        с ней (superseded_by=new_id). Без new_text — просто помечает устаревшим.
        tags — список тегов замены (приоритет); tag — одиночный (совместимость).
        agent — кто заменил (по умолчанию env AMORAG_AGENT).
        """
        tag_list = [str(s).strip() for s in (tags or []) if str(s).strip()]
        if not tag_list and tag.strip():
            tag_list = [s.strip() for s in tag.split(",") if s.strip()] or [tag.strip()]
        payload = {"source": "mcp", "agent": _agent(agent or None)}
        if new_text:
            payload["tags"] = tag_list or ["manual"]
        new_id = get_store().supersede(
            old_id,
            new_text=new_text or None,
            payload=payload,
        )
        return f"SUPERSEDED old={old_id}" + (f" new={new_id}" if new_id else "")

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
