"""Документация соответствует коду и конфигурации.

Ловит расхождения, которые не видят тесты поведения: неверные пути в описании интеграций,
завышенные обещания сценария развёртывания, отсутствие заявленного шага в непрерывной
интеграции, неработающие примеры, неполные таблицы инструментов MCP.
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))


def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_integration_readme_shows_real_config_paths():
    """Пути конфигов в integrations/README.md — те же, что правит сценарий развёртывания."""
    import install_integrations as inst

    text = _read("integrations/README.md")
    for path, _agent, _sections in inst.MCP_CONFIGS:
        shown = "~/" + path.relative_to(Path.home()).as_posix()
        assert f"`{shown}`" in text, f"в integrations/README.md нет пути {shown}"


def test_installer_scope_is_not_overstated():
    """Сценарий не правит конфиг Hermes — документация не обещает «одну команду» на всё."""
    for rel in ("README.md", "docs/INSTALL_MCP.md"):
        for line in _read(rel).splitlines():
            if "install_integrations" in line or "Развёртывание" in line or "разворачивается" in line.lower():
                assert "одной командой" not in line.lower(), (rel, line)
    assert re.search(r"\*\*не правит\*\*\s+`~/.hermes/config\.yaml`", _read("integrations/README.md"))
    src = _read("scripts/install_integrations.py")
    assert "вручную" in src.split("def main()", 1)[1], "сценарий не сообщает о ручном шаге"


def test_ci_has_declared_dependency_scan():
    """CONTRIBUTING обещает скан уязвимостей в CI — задача есть в workflow GitHub."""
    workflow = _read(".github/workflows/ci.yml")
    assert re.search(r"^  dependency-scan:$", workflow, re.M)
    assert "pip-audit" in workflow and "python -m pip_audit" in workflow
    assert "dependency-scan" in _read("CONTRIBUTING.md")


def test_migrate_collection_examples_are_runnable():
    """Каждый пример сценария переноса содержит обязательный --source."""
    doc = _read("scripts/migrate_collection.py").split('"""', 2)[1]
    examples = [line for line in doc.splitlines()
                if "migrate_collection.py" in line and line.strip().startswith("python")]
    assert len(examples) >= 4
    for line in examples:
        assert "--source" in line, line


def _tool_signatures():
    """Имена и параметры инструментов — из исходника сервера (единственный источник)."""
    out = {}
    for m in re.finditer(r"^    def (\w+)\((.*?)\) -> str:", _read("src/amorag/mcp_server.py"), re.M):
        out[m.group(1)] = [p.split(":")[0].strip() for p in m.group(2).split(",") if p.strip()]
    return out


def test_tool_reference_lists_every_tool_and_parameter():
    """Справочники MCP перечисляют все инструменты и их параметры, включая tags."""
    tools = _tool_signatures()
    assert sorted(tools) == ["add_fact", "count_facts", "delete_fact", "search_facts", "supersede_fact"]
    assert "tags" in tools["add_fact"] and "tags" in tools["supersede_fact"]
    api = _read("docs/API.md")
    install = _read("docs/INSTALL_MCP.md")
    overview = [line for line in api.splitlines() if line.startswith("| MCP (`amorag-mcp`)")][0]
    for name, params in tools.items():
        assert f"`{name}`" in overview, f"в обзоре API.md нет {name}"
        assert f"### `{name}(" in api, f"в API.md нет раздела {name}"
        section = re.split(r"\n#{2,3} ", api.split(f"### `{name}(", 1)[1], 1)[0]
        rows = [line for line in install.splitlines() if line.startswith(f"| `{name}` |")]
        assert len(rows) == 1, f"в INSTALL_MCP.md нет строки таблицы для {name}"
        for param in params:
            documented = re.search(rf"\| `{param}` \|", section) or re.search(rf"### `{name}\(.*\b{param}\b", api)
            assert documented, f"в API.md у {name} нет параметра {param}"
            assert re.search(rf"\b{param}\b", rows[0]), f"в INSTALL_MCP.md у {name} нет параметра {param}"
