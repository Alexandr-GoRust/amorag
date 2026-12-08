#!/usr/bin/env python3
"""Миграция payload: legacy поле `data` → `memory` (обратно-совместимо).

Точки, созданные старой миграцией (2026-10-14, subagent_extraction), имеют
текст в поле `data`, а текущий код AMORAG (CLI/MCP) читает `memory` — для таких
точек search возвращает пустой текст.

Скрипт ДОБАВЛЯЕТ поле `memory` = `data` точкам, где `memory` отсутствует.
Поле `data` НЕ удаляется (обратно-совместимость со старым кодом).

Использование:
    python scripts/migrate_payload_memory.py --dry-run
    python scripts/migrate_payload_memory.py --limit 20      # тестовый прогон
    python scripts/migrate_payload_memory.py                  # полный прогон
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from qdrant_client import QdrantClient


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Добавить поле memory = data точкам без memory")
    p.add_argument("--url", default=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"))
    p.add_argument("--collection", default=os.environ.get("QDRANT_COLLECTION", "amorag"))
    p.add_argument("--batch", type=int, default=100)
    p.add_argument("--limit", type=int, default=0, help="Тестовый прогон на N точках (0 = все)")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    client = QdrantClient(url=args.url)

    cols = {c.name for c in client.get_collections().collections}
    if args.collection not in cols:
        print(f"ERROR: collection {args.collection!r} не найдена", file=sys.stderr)
        return 1

    # 1. Scroll все точки, собрать ID тех где нет memory но есть data
    to_fix: list[tuple[str, str]] = []  # (point_id, data_text)
    offset = None
    scanned = 0
    while True:
        points, offset = client.scroll(
            collection_name=args.collection,
            limit=args.batch,
            offset=offset,
            with_payload=True,
        )
        if not points:
            break
        for p in points:
            scanned += 1
            payload = p.payload or {}
            if "memory" not in payload and isinstance(payload.get("data"), str):
                to_fix.append((p.id, payload["data"]))
        if offset is None:
            break  # последняя страница
    print(f"просканировано: {scanned} точек, требует миграции: {len(to_fix)}")

    if args.limit > 0:
        to_fix = to_fix[: args.limit]
        print(f"тестовый прогон: ограничено до {len(to_fix)}")

    if args.dry_run:
        for pid, text in to_fix[:5]:
            print(f"  пример: {pid} → memory={text[:60]!r}")
        print("dry-run: ничего не записано")
        return 0

    if not to_fix:
        print("мигрировать нечего — все точки уже с полем memory ✓")
        return 0

    # 2. Патч payload по-точечно (set_payload — векторы не трогаются)
    t0 = time.time()
    done = 0
    for pid, text in to_fix:
        client.set_payload(
            collection_name=args.collection,
            payload={"memory": text},
            points=[pid],
        )
        done += 1
        if done % args.batch == 0 or done == len(to_fix):
            elapsed = time.time() - t0
            rate = done / elapsed if elapsed > 0 else 0
            print(f"  {done}/{len(to_fix)} обновлено ({rate:.0f} pts/сек, прошло {elapsed:.1f}с)")

    # 3. Верификация: пересканировать
    remaining = 0
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=args.collection,
            limit=args.batch,
            offset=offset,
            with_payload=True,
        )
        if not points:
            break
        for p in points:
            payload = p.payload or {}
            if "memory" not in payload and isinstance(payload.get("data"), str):
                remaining += 1
        if offset is None:
            break  # последняя страница
    elapsed = time.time() - t0
    print()
    print(f"итог: обновлено {len(to_fix)}, осталось без memory: {remaining}, прошло {elapsed:.1f}с")
    if remaining == 0:
        print("VERIFICATION: все точки имеют поле memory ✓")
        return 0
    print("VERIFICATION FAILED: остались точки без memory", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
