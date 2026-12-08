"""Fixture-тесты сценария развёртывания интеграций.

Все пути перенаправляются в tmp_path — реальные домашние папки не затрагиваются.
Проверяются: симлинки с backup прежнего файла, merge env MCP-конфигов без
перезаписи пользовательских переменных, атомарная запись, backup user.md,
невалидный JSON → пропуск, устаревшая секция → предупреждение.
"""
import json
import importlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))


@pytest.fixture()
def inst(monkeypatch, tmp_path):
    """Модуль install_integrations с путями в tmp_path."""
    import install_integrations as inst
    importlib.reload(inst)

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(inst, "SYMLINKS", [
        (home / ".agents" / "guide.md", REPO / "integrations" / "agents" / "AMORAG-MEMORY-GUIDE.md"),
        (home / ".agents" / "skills" / "ritual" / "SKILL.md",
         REPO / "integrations" / "agents" / "amorag-ritual-SKILL.md"),
    ])
    monkeypatch.setattr(inst, "PLUGIN_SRC", REPO / "integrations" / "hermes" / "plugin" / "amorag-memory")
    monkeypatch.setattr(inst, "PLUGIN_DST", home / ".hermes" / "plugins" / "amorag-memory")
    monkeypatch.setattr(inst, "TASK_GATE_SRC", REPO / "integrations" / "hermes" / "plugin" / "task-gate")
    monkeypatch.setattr(inst, "TASK_GATE_DST", home / ".hermes" / "plugins" / "task-gate")
    monkeypatch.setattr(inst, "USER_MD", home / ".minimax" / "memory" / "user.md")
    monkeypatch.setattr(inst, "USER_MD_SNIPPET",
                        REPO / "integrations" / "agents" / "amorag-ritual-user.md")
    monkeypatch.setattr(inst, "MCP_CONFIGS", [
        (home / ".zcode" / "cli" / "config.json", "zcode", ["mcp.servers", "mcpServers"]),
        (home / ".minimax" / "mcp.json", "minimax-code", ["mcpServers", "mcp.servers"]),
    ])
    yield inst, home


def test_apply_symlinks_creates_and_backs_up_regular_file(inst):
    inst_mod, home = inst
    target = home / ".agents" / "guide.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("старое содержимое", encoding="utf-8")  # прежний файл, не симлинк

    inst_mod.apply_symlinks()

    assert target.is_symlink()
    backup = target.with_suffix(".md.bak")
    assert backup.exists() and backup.read_text() == "старое содержимое", \
        "прежний файл должен сохраняться как .bak (M-04)"


def test_plan_and_check_include_task_gate(inst, capsys):
    """DEV-M-03: task-gate в плане и в --check (missing → проблемы, copied → OK)."""
    inst_mod, home = inst
    # missing: план упоминает task-gate, check падает
    lines = inst_mod.plan()
    assert any("task-gate" in ln for ln in lines)
    rc = inst_mod.check()
    assert rc == 1
    # полный расклад (симлинки, плагины, user.md, MCP) + task-gate → зелёный
    # (инсталлятор не создаёт отсутствующие MCP-конфиги — только правит
    # существующие; эмулируем настроенных клиентов пустым JSON)
    for cfg, _, _ in inst_mod.MCP_CONFIGS:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("{}", encoding="utf-8")
    inst_mod.apply_symlinks()
    inst_mod.apply_plugin()
    inst_mod.apply_task_gate()
    inst_mod.apply_user_md()
    inst_mod.apply_mcp_configs()
    rc = inst_mod.check()
    if rc != 0:  # диагностика при провале
        out = capsys.readouterr().out
        print(out)
    assert rc == 0


def test_check_reports_stale_task_gate(inst):
    inst_mod, home = inst
    inst_mod.apply_task_gate()
    # устаревшая копия
    (home / ".hermes" / "plugins" / "task-gate" / "__init__.py").write_text("старое")
    assert inst_mod.check() == 1


def test_apply_task_gate_copies_plugin(inst):
    inst_mod, home = inst
    inst_mod.apply_task_gate()
    dst = home / ".hermes" / "plugins" / "task-gate"
    assert (dst / "plugin.yaml").exists()
    assert (dst / "__init__.py").exists()


def test_apply_user_md_adds_and_updates_section_without_duplicates(inst):
    inst_mod, home = inst
    inst_mod.USER_MD.parent.mkdir(parents=True, exist_ok=True)
    inst_mod.USER_MD.write_text("мои заметки до\n", encoding="utf-8")

    inst_mod.apply_user_md()
    inst_mod.apply_user_md()  # повторный запуск — без дублей секции

    text = inst_mod.USER_MD.read_text(encoding="utf-8")
    assert "мои заметки до" in text, "чужой контент затёрт"
    assert text.count(inst_mod.USER_MD_START) == 1, "секция продублирована"
    backup = inst_mod.USER_MD.with_suffix(".md.bak")
    assert backup.exists(), "backup user.md отсутствует (M-04)"
    assert not list(inst_mod.USER_MD.parent.glob("*.tmp")), "tmp-файл не убран"


def test_apply_mcp_configs_merges_env_and_uses_existing_section(inst):
    inst_mod, home = inst
    # zcode-конфиг с СУЩЕСТВУЮЩИМ сервером и пользовательской переменной в env;
    # секция mcp.servers существует → писать именно в неё, не в mcpServers
    zcfg = home / ".zcode" / "cli" / "config.json"
    zcfg.parent.mkdir(parents=True, exist_ok=True)
    zcfg.write_text(json.dumps({
        "theme": "dark",
        "mcp": {"servers": {"amorag": {
            "command": "старый-путь",
            "env": {"MY_CUSTOM_VAR": "сохранить-меня"},
        }}},
    }), encoding="utf-8")
    # minimax-конфиг пустой → секция mcpServers создаётся
    mcfg = home / ".minimax" / "mcp.json"
    mcfg.parent.mkdir(parents=True, exist_ok=True)
    mcfg.write_text("{}", encoding="utf-8")

    inst_mod.apply_mcp_configs()

    zdata = json.loads(zcfg.read_text(encoding="utf-8"))
    entry = zdata["mcp"]["servers"]["amorag"]
    assert entry["command"] == inst_mod.MCP_COMMAND
    assert entry["env"]["MY_CUSTOM_VAR"] == "сохранить-меня", "merge env затёрт (M-04)"
    assert entry["env"]["AMORAG_AGENT"] == "zcode"
    assert "mcpServers" not in zdata, "создана вторая секция вместо использования существующей"
    assert zdata["theme"] == "dark", "чужие поля конфига затёрты"
    assert not list(zcfg.parent.glob("*.tmp")), "tmp-файл не убран"
    assert (home / ".zcode" / "cli" / "config.json.bak").exists(), "backup отсутствует (M-04)"

    mdata = json.loads(mcfg.read_text(encoding="utf-8"))
    assert mdata["mcpServers"]["amorag"]["env"]["AMORAG_AGENT"] == "minimax-code"


def test_apply_mcp_configs_skips_invalid_json(inst):
    inst_mod, home = inst
    bad = home / ".zcode" / "cli" / "config.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{не json", encoding="utf-8")

    inst_mod.apply_mcp_configs()  # не должно падать

    assert bad.read_text(encoding="utf-8") == "{не json", "невалидный конфиг перезаписан"


def test_apply_mcp_configs_reports_stale_ritual_section(inst):
    inst_mod, home = inst
    inst_mod.USER_MD.parent.mkdir(parents=True, exist_ok=True)
    inst_mod.USER_MD.write_text(
        f"{inst_mod.USER_MD_START}\nустаревшая секция\n{inst_mod.USER_MD_END}\n",
        encoding="utf-8")
    warns = inst_mod.apply_mcp_configs()
    assert any("устарела" in w for w in warns), "устаревшая секция не отрепортована"


def test_apply_does_not_touch_hermes_config(inst):
    """Заявленный объём сценария: конфиг Hermes сценарий не редактирует — он вставляется вручную."""
    inst_mod, home = inst
    cfg = home / ".hermes" / "config.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("model:\n  default: x\n", encoding="utf-8")
    for step in (inst_mod.apply_symlinks, inst_mod.apply_plugin, inst_mod.apply_task_gate, inst_mod.apply_user_md):
        step()
    inst_mod.apply_mcp_configs()
    assert cfg.read_text(encoding="utf-8") == "model:\n  default: x\n"
