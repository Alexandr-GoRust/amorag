"""Нагрузочный тест веб-API AMORAG (№9 release-gate).

Генерирует большую коллекцию синтетических фактов (векторы — кластеры с шумом,
создаются напрямую через qdrant client, без Ollama: embed не участник API-
нагрузки), поднимает живой amorag-web и измеряет время/статусы ручек:
list (все сортировки и фильтры), meta, graph (PCA 768D→2D), поиск.

Запуск:
    python scripts/load_test.py --n 5000            # генерация + замеры
    python scripts/load_test.py --n 5000 --cleanup  # удалить тестовую коллекцию

Коллекция: amorag_load_test (не трогает продовую amorag).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import time
import urllib.parse
import urllib.request

COLLECTION = "amorag_load_test"

TAGS = ["rule", "gotcha", "release", "preference", "rca", "env", "decision", "idea"]
AGENTS = ["hermes", "zcode", "minimax-code", "tester"]

# 8 кластеров в 768-мерном пространстве: центры на сетке, шум гауссов.
N_CLUSTERS = 8
DIM = 768


def _make_collection(n: int) -> None:
    from qdrant_client import QdrantClient, models

    url = os.environ.get("AMORAG_QDRANT_URL", "http://127.0.0.1:6333")
    client = QdrantClient(url=url, timeout=120)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE),
    )
    client.create_payload_index(collection_name=COLLECTION, field_name="agent",
                                field_schema=models.KeywordIndexParams(
                                    type=models.KeywordIndexType.KEYWORD, is_tenant=False))
    client.create_payload_index(collection_name=COLLECTION, field_name="tags",
                                field_schema=models.KeywordIndexParams(
                                    type=models.KeywordIndexType.KEYWORD, is_tenant=False))
    client.create_payload_index(collection_name=COLLECTION, field_name="superseded",
                                field_schema=models.BoolIndexParams(type=models.BoolIndexType.BOOL))
    client.create_payload_index(collection_name=COLLECTION, field_name="created_at",
                                field_schema=models.DatetimeIndexParams(
                                    type=models.DatetimeIndexType.DATETIME))

    rng = random.Random(42)
    centers = [[rng.uniform(-1, 1) for _ in range(DIM)] for _ in range(N_CLUSTERS)]
    t0 = time.monotonic()
    batch: list[models.PointStruct] = []
    for i in range(n):
        ci = i % N_CLUSTERS
        center = centers[ci]
        vec = [center[d] + rng.gauss(0, 0.25) for d in range(DIM)]
        tags = [TAGS[ci]] if rng.random() < 0.8 else []
        payload = {
            "memory": f"нагрузочный факт {i} про релиз компонент {TAGS[ci % len(TAGS)]}",
            "agent": rng.choice(AGENTS),
            "source": "load-test",
            "created_at": f"2026-11-{(i % 5) + 1:02d}T12:00:00Z",
            "superseded": rng.random() < 0.05,
        }
        if tags:
            # пустые tags[]/tag="" сохраняются как значения и ломают untagged-
            # фильтр (IsEmpty видит непустое поле) — ключи не добавляем вовсе
            payload["tags"] = tags
            payload["tag"] = tags[0]
        import uuid as _uuid
        batch.append(models.PointStruct(
            id=str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"load-test-{i}")),
            vector=vec, payload=payload))
        if len(batch) >= 500:
            client.upsert(collection_name=COLLECTION, points=batch, wait=True)
            batch = []
    if batch:
        client.upsert(collection_name=COLLECTION, points=batch, wait=True)
    print(f"генерация {n} фактов: {time.monotonic() - t0:.1f} с")


def _cleanup() -> None:
    from qdrant_client import QdrantClient

    url = os.environ.get("AMORAG_QDRANT_URL", "http://127.0.0.1:6333")
    client = QdrantClient(url=url, timeout=60)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    print(f"коллекция {COLLECTION} удалена")


def _measure(base: str, path: str, repeat: int = 3) -> dict:
    """Замер ручки: код, время (min/median/max), размер ответа, счётчики."""
    times, statuses, sizes = [], [], 0
    extra = {}
    for _ in range(repeat):
        t0 = time.monotonic()
        with urllib.request.urlopen(f"{base}{path}", timeout=300) as resp:
            body = resp.read()
            statuses.append(resp.status)
        times.append(time.monotonic() - t0)
        sizes = len(body)
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                if "total" in data:
                    extra["total"] = data["total"]
                if "truncated" in data:
                    extra["truncated"] = data["truncated"]
                if "nodes" in data:
                    extra["nodes"] = len(data["nodes"])
        except Exception:
            pass
    return {
        "path": path,
        "status": statuses[0],
        "min_s": round(min(times), 2),
        "med_s": round(statistics.median(times), 2),
        "max_s": round(max(times), 2),
        "resp_kb": round(sizes / 1024, 1),
        **extra,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5000)
    ap.add_argument("--port", type=int, default=0, help="порт web (0 — свободный)")
    ap.add_argument("--cleanup", action="store_true")
    args = ap.parse_args()

    if args.cleanup:
        _cleanup()
        return

    _make_collection(args.n)

    os.environ["AMORAG_COLLECTION"] = COLLECTION
    os.environ.pop("AMORAG_WEB_TOKEN", None)
    os.environ["AMORAG_WEB_WRITABLE"] = ""
    from amorag.web import create_app
    import socket
    import threading

    port = args.port
    if not port:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
    import uvicorn

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            urllib.request.urlopen(f"{base}/api/meta", timeout=2)
            break
        except Exception:
            time.sleep(0.5)
    else:
        raise SystemExit("web не поднялся")

    probes = [
        ("list активные, дефолтная сортировка", "/api/facts?status=active&limit=200"),
        ("list по дате asc", "/api/facts?status=active&sort=date_asc&limit=200"),
        ("list по имени", "/api/facts?status=active&sort=name&limit=200"),
        ("list фильтр тега", "/api/facts?status=all&tag=gotcha&limit=200"),
        ("list фильтр автора", "/api/facts?status=all&author=zcode&limit=200"),
        ("list untagged", "/api/facts?status=untagged&limit=200"),
        ("list последняя страница", "/api/facts?status=active&limit=100&offset=4000"),
        # кириллица в query — percent-encoding (urllib требует ascii)
        ("поиск по смыслу", "/api/facts?q=" + urllib.parse.quote("релиз") + "&limit=50"),
        ("поиск с фильтром автора", "/api/facts?q=" + urllib.parse.quote("релиз")
         + "&author=zcode&limit=50"),
        ("meta", "/api/meta"),
        ("graph (PCA)", "/api/graph"),
    ]
    rows = [_measure(base, path) for _, path in probes]
    print(f"\n== Нагрузочный тест: {args.n} фактов, коллекция {COLLECTION} ==")
    print(f"{'ручка':<34} {'код':>4} {'мин':>7} {'мед':>7} {'макс':>7} {'КБ':>8}  прочее")
    for (_, label), r in zip(probes, rows):
        extra = " ".join(f"{k}={v}" for k, v in r.items()
                         if k not in ("path", "status", "min_s", "med_s", "max_s", "resp_kb"))
        print(f"{label:<34} {r['status']:>4} {r['min_s']:>6.2f}s {r['med_s']:>6.2f}s "
              f"{r['max_s']:>6.2f}s {r['resp_kb']:>7.1f}  {extra}")

    slow = [r for r in rows if r["med_s"] > 5]
    if slow:
        print(f"\nВНИМАНИЕ: медленные ручки (>5с): {[r['path'] for r in slow]}")
    else:
        print("\nВсе ручки быстрее 5 с (median).")

    _cleanup()


if __name__ == "__main__":
    main()
