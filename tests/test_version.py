"""Тесты целостности версии пакета.

Тег может быть поставлен, а `version` в pyproject.toml осталась прежней — тогда
`pip show` и MCP-handshake показывают старую версию. Эти тесты падают, если версия
в pyproject, в пакете и в MCP-handshake разошлись или отстали от последнего тега.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import amorag

REPO = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    assert m, "не найдено version в pyproject.toml"
    return m.group(1)


def test_pyproject_version_matches_package():
    assert _pyproject_version() == amorag.__version__, (
        f"версия в pyproject.toml ({_pyproject_version()}) != версия в пакете "
        f"({amorag.__version__}) — пакет установится со старой версией"
    )


def test_version_not_stale_against_git_tags():
    """Версия пакета не должна отставать от последнего тега в репо."""
    try:
        tags = subprocess.run(
            ["git", "tag", "--list", "v*", "--sort=-v:refname"],
            cwd=REPO, capture_output=True, text=True, timeout=10,
        ).stdout.split()
    except Exception:
        pytest.skip("git недоступен")
    if not tags:
        pytest.skip("нет тегов")
    latest = tags[0].lstrip("v")
    pkg = amorag.__version__
    # версия пакета не должна быть СТАРШЕ последнего тега
    def key(v):
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)
    assert key(pkg) >= key(latest), (
        f"версия пакета {pkg} отстаёт от последнего тега v{latest} — "
        "обнови version в pyproject.toml, иначе установка пакета будет старше релиза"
    )


def test_mcp_handshake_reports_version():
    """MCP-handshake обязан отдавать версию пакета."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "amorag.mcp_server"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, env={**__import__("os").environ, "PYTHONPATH": ""},
    )
    try:
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "test", "version": "1.0"}},
        }) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        info = json.loads(line)["result"]["serverInfo"]
        assert info.get("version"), "serverInfo.version пуст — версия не проброшена в MCPServer"
        assert info["version"] == amorag.__version__
    finally:
        proc.terminate()
