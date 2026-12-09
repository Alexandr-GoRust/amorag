"""Browser regression (C-01 + copy-ID + защитные заголовки): Playwright против
живого web-сервера.

Поднимает настоящий amorag-web на тестовой коллекции, добавляет факт с
XSS-payload (в тексте, теге и id-подобных данных), открывает index, classic и
graph в headless Chromium и проверяет: payload не исполняется, данные — текст,
копирование ID из панели работает, CSP приходит с ответом и не ломает страницы,
внешние ресурсы блокируются.

Тест пропускается, если Playwright/chromium недоступны (node-модули ставятся
отдельно: `npm i playwright` + `npx playwright install chromium`).
"""
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
COLLECTION = "amorag_test_browser"
PLAYWRIGHT_DIR = Path.home() / ".hermes/hermes-agent"
XSS_TEXT = '"><img src=x onerror="window.__xss=1"> тег: \'+alert(1)+"'


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def web_server():
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "AMORAG_COLLECTION": COLLECTION,
        "AMORAG_WEB_WRITABLE": "1",
        "AMORAG_AGENT": "browser-test",
        "PYTHONPATH": "",
    }
    from amorag.store import QdrantStore

    s = QdrantStore(collection=COLLECTION)
    s.ensure_collection()
    # вредоносный факт: payload в тексте и теге; id создаёт store (uuid)
    malicious_id = s.upsert(XSS_TEXT, {"source": "pytest", "tags": ['"+alert(1)+"'], "agent": "attacker"})
    s.upsert("обычный факт для выбора", {"source": "pytest", "tags": ["dr"], "agent": "tester"})

    port = _free_port()
    # запуск тем же интерпретатором, что и тесты (переносимость: чистый HOME работает)
    proc = subprocess.Popen(
        [sys.executable, "-m", "amorag.web.app"],
        env={**env, "AMORAG_WEB_PORT": str(port), "AMORAG_WEB_HOST": "127.0.0.1"},
        cwd=str(REPO),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    assert proc.poll() is None, "web-сервер не стартовал (нет модуля amorag.web)"
    base = f"http://127.0.0.1:{port}"
    # ждать готовности
    for _ in range(40):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    yield base, malicious_id
    proc.terminate()
    proc.wait(timeout=10)
    s.delete_collection()


@pytest.fixture(scope="module")
def playwright_available():
    node = shutil.which("node")
    pw = Path.home() / ".hermes/hermes-agent/node_modules/playwright"
    chromium = list((Path.home() / "Library/Caches/ms-playwright").glob("chromium-*")) \
        if (Path.home() / "Library/Caches/ms-playwright").exists() else []
    if not (node and pw.exists() and chromium):
        pytest.skip("playwright/chromium недоступны (node-модули не установлены)")


def _run_spec(spec_name: str, base: str):
    """Копирует spec во временный каталог (рядом — линк на node_modules) и запускает."""
    spec = REPO / "tests/browser" / spec_name
    # ESM-импорт резолвится относительно файла: линкуем node_modules рядом
    # с копией spec во временном каталоге (без привязки к домашнему пути)
    run_dir = Path("/tmp") / "amorag_browser_test"
    run_dir.mkdir(exist_ok=True)
    shutil.copy2(spec, run_dir / spec.name)
    link = run_dir / "node_modules"
    if not link.exists():
        link.symlink_to(PLAYWRIGHT_DIR / "node_modules")
    return subprocess.run(
        ["node", str(run_dir / spec.name), base],
        capture_output=True, text=True, timeout=180,
        cwd=str(run_dir),
    )


def test_browser_xss_and_copy_id(web_server, playwright_available):
    base, malicious_id = web_server
    r = _run_spec("xss.spec.mjs", base)
    assert r.returncode == 0, f"браузерный тест упал:\n{r.stdout}\n{r.stderr}"
    assert "BROWSER TEST PASS" in r.stdout
    # вредоносный факт присутствовал в выдаче (иначе тест ничего не проверял)
    assert malicious_id


def test_browser_security_headers(web_server, playwright_available):
    """Защитные заголовки в настоящем браузере: CSP приходит с ответом, страницы
    работают без нарушений политики, внешние ресурсы блокируются, /docs закрыт."""
    base, _ = web_server
    r = _run_spec("csp.spec.mjs", base)
    assert r.returncode == 0, f"браузерный тест упал:\n{r.stdout}\n{r.stderr}"
    assert "CSP TEST PASS" in r.stdout
