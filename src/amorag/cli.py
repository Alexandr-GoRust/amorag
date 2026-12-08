"""CLI: amorag add | search | count | delete | supersede."""
import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .store import QdrantStore

# версия формата backup-файла (export/import); при несовместимости import отказывает
BACKUP_FORMAT_VERSION = 1
# имя формата в заголовке выгрузки
BACKUP_FORMAT = "amorag-backup"


def _build_store() -> QdrantStore:
    # URL/коллекцию резолвит сам QdrantStore (единая точка: AMORAG_COLLECTION → QDRANT_COLLECTION → amorag)
    return QdrantStore()


def _agent(args) -> str:
    return getattr(args, "agent", "") or os.environ.get("AMORAG_AGENT", "unknown")


def _fmt(h: dict) -> str:
    agent = h.get("agent", "—")
    created = str(h.get("created_at", ""))[:10] or "—"
    tags = h.get("tags") or ([h["tag"]] if h.get("tag") else [])
    shown = ",".join(tags) if tags else "-"
    return (
        f"  {h.get('_score', 0.0):.3f} [{shown}] ({agent}, {created}) "
        f"{h.get('memory', '')[:200]}  (id={h.get('_id', '?')})"
    )


def cmd_add(args: argparse.Namespace) -> int:
    if not args.fact:
        print("error: empty fact", file=sys.stderr)
        return 1
    store = _build_store()
    tags = [s.strip() for raw in (args.tag or []) for s in raw.split(",") if s.strip()] or ["manual"]
    pid = store.upsert(
        text=args.fact,
        payload={"source": "cli", "agent": _agent(args), "tags": tags},
        point_id=args.id or None,
    )
    print(f"OK id={pid} tags={','.join(tags)}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    store = _build_store()
    hits = store.search(args.query, limit=args.limit)
    if not hits:
        print("(no results)")
        return 0
    for h in hits:
        print(_fmt(h))
    return 0


def cmd_count(args: argparse.Namespace) -> int:
    store = _build_store()
    n = store.count()
    print(f"{n} facts in collection {store.collection!r}")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    store = _build_store()
    store.delete(args.fact_id)
    print(f"DELETED id={args.fact_id}")
    return 0


def cmd_supersede(args: argparse.Namespace) -> int:
    store = _build_store()
    payload = {"source": "cli", "agent": _agent(args)}
    if args.text:
        tags = [s.strip() for raw in (args.tag or []) for s in raw.split(",") if s.strip()] or ["manual"]
        payload["tags"] = tags
    new_id = store.supersede(
        args.fact_id,
        new_text=args.text or None,
        payload=payload,
    )
    print(f"SUPERSEDED old={args.fact_id}" + (f" new={new_id}" if new_id else ""))
    return 0


def cmd_export(args) -> int:
    """H-09: переносимый backup — все факты (включая устаревшие) в JSONL.

    Первая строка — заголовок (версия формата, число фактов); запись атомарная
    (tmp → rename); в конце печатается sha256 файла.
    """
    import hashlib
    import json

    store = _build_store()
    items: list[dict] = []
    offset = None
    while True:
        page, offset = store.scroll_facts(limit=256, offset=offset, include_superseded=True)
        items.extend(page)
        if offset is None or not page:
            break

    target = Path(args.file)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "_format": BACKUP_FORMAT,
            "version": BACKUP_FORMAT_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "count": len(items),
        }, ensure_ascii=False) + "\n")
        for item in items:
            fh.write(json.dumps({
                "id": item.get("_id"),
                "memory": item.get("memory") or "",
                "payload": {k: v for k, v in item.items()
                            if not k.startswith("_") and k != "memory"},
            }, ensure_ascii=False) + "\n")
    tmp.replace(target)

    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    print(f"exported {len(items)} facts → {args.file}")
    print(f"sha256: {digest}")
    return 0


def cmd_import(args) -> int:
    """H-09: restore из JSONL. Файл проверяется целиком ДО первой записи: заголовок
    выгрузки (BACKUP_FORMAT) опознан, версия формата не новее поддерживаемой, каждая
    строка разбирается, число фактов совпадает с заявленным в заголовке. При любой ошибке
    файл отклоняется (exit 1), и в коллекцию не пишется ничего. Запись, которую не удалось
    восстановить, — тоже ошибка (exit 1), а не «пропущенная». --sha256 сверяет целостность файла."""
    import hashlib
    import json

    if getattr(args, "sha256", ""):
        actual = hashlib.sha256(Path(args.file).read_bytes()).hexdigest()
        if actual != args.sha256:
            print(f"CHECKSUM MISMATCH: ожидалось {args.sha256}, фактически {actual}")
            return 1

    def reject(message: str) -> int:
        print(f"ОШИБКА: {message} — восстановление отменено, в коллекцию ничего не записано.")
        return 1

    # первый проход — проверка файла целиком, без записи
    rows: list[dict] = []
    header = None
    with open(args.file, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                return reject(f"строка {lineno} не разбирается как JSON ({e})")
            if not isinstance(row, dict):
                return reject(f"строка {lineno} — не объект JSON")
            if "_format" in row:
                if row["_format"] != BACKUP_FORMAT:
                    return reject(
                        f"неизвестный формат выгрузки в строке {lineno}: '_format' = {row['_format']!r}, "
                        f"ожидается {BACKUP_FORMAT!r} (файл создан другой версией или другим инструментом)")
                if header is not None:
                    return reject(f"второй заголовок выгрузки в строке {lineno}")
                header = row
                continue
            rows.append(row)

    if header is not None:
        if header.get("version", 0) > BACKUP_FORMAT_VERSION:
            return reject(f"формат backup v{header['version']} новее поддерживаемой "
                          f"v{BACKUP_FORMAT_VERSION} — обновите amorag")
        expected = header.get("count")
        if isinstance(expected, int) and expected != len(rows):
            return reject(f"в заголовке заявлено {expected} фактов, в файле {len(rows)} — "
                          "файл повреждён или усечён")

    # второй проход — запись
    store = _build_store() if not args.collection else QdrantStore(collection=args.collection)
    restored, skipped = 0, 0
    for row in rows:
        pid = row.get("id")
        payload = dict(row.get("payload") or {})
        try:
            store.upsert(row.get("memory") or "", payload, point_id=pid)
            restored += 1
        except ValueError as e:
            skipped += 1
            print(f"skip {pid}: {e}")
    print(f"imported {restored} facts, skipped {skipped}")
    if skipped:
        print("ОШИБКА: часть записей не восстановлена — восстановление неполное")
        return 1
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="amorag", description="AMORAG — общая память агентов: факты, поиск по смыслу, резервные копии")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_export = sub.add_parser(
        "export", help="выгрузить все факты в JSONL (backup; H-09)")
    p_export.add_argument("file", help="путь к JSONL-файлу")
    p_export.set_defaults(func=cmd_export)

    p_import = sub.add_parser(
        "import", help="загрузить факты из JSONL (restore; id сохраняются)")
    p_import.add_argument("file", help="путь к JSONL-файлу")
    p_import.add_argument("--collection", default="", help="целевая коллекция (по умолчанию — из env)")
    p_import.add_argument("--sha256", default="", help="ожидаемый sha256 файла (сверка целостности)")
    p_import.set_defaults(func=cmd_import)

    p_add = sub.add_parser("add", help="добавить факт")
    p_add.add_argument("fact", help="текст факта (или '-' для stdin)")
    p_add.add_argument("--tag", dest="tag", action="append", default=[],
        help="тег (можно несколько раз и/или через запятую: --tag a --tag b)")
    p_add.add_argument("--agent", default="", help="кто записал (имя агента); по умолчанию env AMORAG_AGENT")
    p_add.add_argument("--id", default="", help="id существующего факта — обновить вместо дубля")
    p_add.set_defaults(func=cmd_add)

    p_search = sub.add_parser("search", help="семантический поиск")
    p_search.add_argument("query", help="поисковый запрос")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.set_defaults(func=cmd_search)

    p_count = sub.add_parser("count", help="количество фактов")
    p_count.set_defaults(func=cmd_count)

    p_delete = sub.add_parser("delete", help="полностью удалить факт по id (для мусора)")
    p_delete.add_argument("fact_id")
    p_delete.set_defaults(func=cmd_delete)

    p_sup = sub.add_parser("supersede", help="пометить факт устаревшим (скрыт из поиска)")
    p_sup.add_argument("fact_id", help="id устаревшего факта")
    p_sup.add_argument("--text", default="", help="текст факта-замены (опционально)")
    p_sup.add_argument("--tag", dest="tag", action="append", default=[],
        help="тег факта-замены (можно несколько раз и/или через запятую)")
    p_sup.add_argument("--agent", default="", help="кто заменяет; дефолт env AMORAG_AGENT")
    p_sup.set_defaults(func=cmd_supersede)

    args = p.parse_args(argv)

    if args.cmd == "add" and args.fact == "-":
        args.fact = sys.stdin.read().strip()

    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
