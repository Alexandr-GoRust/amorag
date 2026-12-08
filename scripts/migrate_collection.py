#!/usr/bin/env python3
"""Миграция коллекции Qdrant: переименование через копирование.

Копирует все точки (векторы + payload) из source в target collection as-is,
без re-embedding. Не удаляет source — удаление вручную после проверки.

Использование (--source обязателен; --target по умолчанию — amorag):
    # Предпросмотр (без записи)
    python scripts/migrate_collection.py --source old_name --dry-run

    # Тестовый прогон на N точках
    python scripts/migrate_collection.py --source old_name --limit 20

    # Полная миграция
    python scripts/migrate_collection.py --source old_name

    # С другими именами коллекций
    python scripts/migrate_collection.py --source old_name --target new_name
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from qdrant_client import QdrantClient
from qdrant_client.http import models


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Копирование коллекции Qdrant as-is")
    p.add_argument("--url", default=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"))
    p.add_argument("--source", required=True, help="Коллекция-источник")
    p.add_argument("--target", default="amorag")
    p.add_argument("--batch", type=int, default=100, help="Размер батча upsert")
    p.add_argument("--limit", type=int, default=0, help="Тестовый прогон на N точках (0 = все)")
    p.add_argument("--dry-run", action="store_true", help="Только посчитать, не писать")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    client = QdrantClient(url=args.url)

    # 1. Проверка source
    cols = {c.name for c in client.get_collections().collections}
    if args.source not in cols:
        print(f"ERROR: source collection {args.source!r} не найдена", file=sys.stderr)
        return 1
    target_exists = args.target in cols
    if target_exists:
        # пустая коллекция (например, создана приложением при первом старте) — не препятствие
        if client.count(args.target, exact=True).count:
            print(f"ERROR: target collection {args.target!r} уже существует и не пуста — "
                  "чтобы не смешивать данные, сначала удали её", file=sys.stderr)
            return 1
        print(f"target: {args.target!r} уже существует и пуста — точки будут добавлены в неё")

    # 2. Описание source (векторная размерность)
    src_info = client.get_collection(args.source)
    dim = src_info.config.params.vectors.size
    distance = src_info.config.params.vectors.distance
    src_count = client.count(args.source, exact=True).count
    print(f"source: {args.source!r} ({src_count} points, dim={dim}, distance={distance})")
    print(f"target: {args.target!r}")

    if args.dry_run:
        print("dry-run: ничего не записано")
        return 0

    # 3. Создание target с той же конфигурацией (если её ещё нет)
    if not target_exists:
        client.create_collection(
            collection_name=args.target,
            vectors_config=models.VectorParams(size=dim, distance=distance),
        )

    # 4. Scroll source, batch upsert в target
    limit = args.limit if args.limit > 0 else src_count
    offset = None
    copied = 0
    t0 = time.time()
    while copied < limit:
        points, offset = client.scroll(
            collection_name=args.source,
            limit=min(args.batch, limit - copied),
            offset=offset,
            with_payload=True,
            with_vectors=True,
        )
        if not points:
            break
        batch = [
            models.PointStruct(id=p.id, vector=p.vector, payload=dict(p.payload or {}))
            for p in points
        ]
        client.upsert(collection_name=args.target, points=batch)
        copied += len(batch)
        elapsed = time.time() - t0
        rate = copied / elapsed if elapsed > 0 else 0
        print(f"  {copied}/{limit} копировано ({rate:.0f} pts/сек, прошло {elapsed:.1f}с)")
        if offset is None:
            break  # последняя страница

    # 5. Верификация
    tgt_count = client.count(args.target, exact=True).count
    elapsed = time.time() - t0
    print()
    print(f"итог: source={src_count}, target={tgt_count}, прошло {elapsed:.1f}с")
    if tgt_count == min(src_count, limit):
        print("VERIFICATION: количество совпадает ✓")
        return 0
    print("VERIFICATION FAILED: количество не совпадает — target НЕ удалять, сообщить", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
