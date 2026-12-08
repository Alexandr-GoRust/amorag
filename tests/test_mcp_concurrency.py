"""Регрессия: параллельные вызовы MCP-tools не должны падать на ленивом импорте.

Баг (найден ИБТ 2026-10-21, v0.3.1): `QdrantStore._get_client()` делал
`from qdrant_client import QdrantClient` лениво, внутри тела функции. MCP SDK
выполняет sync-tools в threadpool и обрабатывает запросы конкурентно, поэтому
два параллельных вызова (например `count_facts` и `add_fact`) стартовали импорт
одновременно. Второй поток видел частично инициализированный `qdrant_client.http`
и падал с:

    ImportError: cannot import name 'AsyncApiClient' from partially initialized
    module 'qdrant_client.http' (most likely due to a circular import)

Клиент видел `isError: true` — «Error executing tool count_facts» без деталей.

Тест запускает MCP-сервер отдельным процессом и шлёт несколько разных
tools/call подряд, без пауз — так воспроизводится гонка импорта.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time

import pytest

COLLECTION = "amorag_test_concurrency"


def _drain(stream, q):
    for line in iter(stream.readline, ""):
        q.put(line)
    q.put(None)


def _mcp_process():
    return subprocess.Popen(
        [sys.executable, "-m", "amorag.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={
            **os.environ,
            "PYTHONPATH": "",
            # Изолированная коллекция: прод-коллекцию amorag тест не трогает.
            "QDRANT_COLLECTION": COLLECTION,
        },
    )


def _send(proc, payload):
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()


def _collect(out_q, wanted_ids, timeout=45):
    """Читает ответы, пока не собраны все wanted_ids (или таймаут)."""
    out = {}
    deadline = time.time() + timeout
    while len(out) < len(wanted_ids) and time.time() < deadline:
        try:
            line = out_q.get(timeout=deadline - time.time())
        except queue.Empty:
            break
        if line is None:
            break
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") in wanted_ids:
            out[msg["id"]] = msg
    return out


@pytest.fixture()
def test_collection():
    """Изолированная коллекция: создаётся и удаляется тестом.

    Прод-коллекция `amorag` тест не затрагивает — иначе каждый прогон оставлял бы
    в ней мусорные факты.
    """
    import qdrant_client

    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    yield COLLECTION
    qdrant_client.QdrantClient(url="http://127.0.0.1:6333").delete_collection(COLLECTION)


def test_parallel_tool_calls_dont_fail_on_lazy_import(test_collection):
    proc = _mcp_process()
    out_q, err_q = queue.Queue(), queue.Queue()
    threading.Thread(target=_drain, args=(proc.stdout, out_q), daemon=True).start()
    threading.Thread(target=_drain, args=(proc.stderr, err_q), daemon=True).start()

    answers, stderr = {}, ""
    try:
        _send(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1"},
            },
        })
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        # Разные tools без пауз между запросами — чтобы вызовы перекрылись.
        _send(proc, {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                     "params": {"name": "count_facts", "arguments": {}}})
        _send(proc, {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                     "params": {"name": "add_fact",
                                "arguments": {"text": "тест параллельных вызовов",
                                              "tag": "test-parallel"}}})
        _send(proc, {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                     "params": {"name": "search_facts",
                                "arguments": {"query": "параллельные вызовы", "limit": 2}}})

        answers = _collect(out_q, {10, 11, 12})
    finally:
        proc.kill()
        proc.wait(timeout=10)
        # stderr читаем после kill — иначе read() висит до EOF
        try:
            stderr = proc.stderr.read() or ""
        except Exception:
            stderr = ""

    assert 10 in answers, f"нет ответа на count_facts; stderr:\n{stderr}"
    assert 11 in answers, f"нет ответа на add_fact; stderr:\n{stderr}"
    assert 12 in answers, f"нет ответа на search_facts; stderr:\n{stderr}"

    failed = {
        i: a["result"].get("content", [{}])[0].get("text", "")
        for i, a in answers.items()
        if a.get("result", {}).get("isError")
    }
    assert not failed, (
        f"параллельные вызовы упали: {failed}\n"
        f"stderr:\n{stderr}"
    )

    # Импорт qdrant_client не должен давать частично инициализированный модуль
    assert "partially initialized module" not in stderr, (
        f"гонка ленивого импорта qdrant_client:\n{stderr}"
    )


if __name__ == "__main__":
    print("OK: parallel tool calls (запуск через pytest)")
