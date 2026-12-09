#!/usr/bin/env python3
"""Развернуть интеграции AMORAG по клиентам из этого репозитория.

Стратегия:

* Читаемые агентом файлы (гайд, скилл) — **симлинки** на файлы репозитория:
  правка в репозитории сразу видна агентам, дублей нет.
* Исполняемый код плагина Hermes — **копия**: он импортирует внутренний модуль
  `agent.memory_provider` и кэшируется в `sys.modules` по digest пути,
  поэтому симлинк там только путает.
* Конфиги MCP-клиентов — **правка существующего JSON/YAML** с сохранением
  остальных полей (в них лежит чужое содержимое).

Использование:
    python3 scripts/install_integrations.py --dry-run    # только показать план
    python3 scripts/install_integrations.py              # применить
    python3 scripts/install_integrations.py --check      # проверить, что всё на месте
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INTEGRATIONS = REPO / "integrations"

# Клиенты (zcode, minimax) НЕ разворачивают ${HOME} — путь должен быть абсолютным.
# Hermes разворачивает ${HOME} сам, поэтому в его config.yaml можно оставить плейсхолдер.
MCP_COMMAND = str(Path.home() / ".local" / "share" / "amorag" / "venv" / "bin" / "amorag-mcp")

# (путь назначения, источник в репозитории, режим)
SYMLINKS = [
    (
        Path.home() / ".agents" / "AMORAG-MEMORY-GUIDE.md",
        INTEGRATIONS / "agents" / "AMORAG-MEMORY-GUIDE.md",
    ),
    (
        Path.home() / ".agents" / "skills" / "amorag-ritual" / "SKILL.md",
        INTEGRATIONS / "agents" / "amorag-ritual-SKILL.md",
    ),
    (
        Path.home() / ".minimax" / "skills" / "amorag-ritual" / "SKILL.md",
        INTEGRATIONS / "agents" / "amorag-ritual-SKILL.md",
    ),
]

# Плагин Hermes: копия, потому что модуль кэшируется в sys.modules по digest пути.
PLUGIN_SRC = INTEGRATIONS / "hermes" / "plugin" / "amorag-memory"
PLUGIN_DST = Path.home() / ".hermes" / "plugins" / "amorag-memory"

# task-gate: memory-плагин, инъектирующий процедуру ветвления при триггер-словах
# владельца («делай», «начни», «продолжай»...). Тоже копия (sys.modules digest).
TASK_GATE_SRC = INTEGRATIONS / "hermes" / "plugin" / "task-gate"
TASK_GATE_DST = Path.home() / ".hermes" / "plugins" / "task-gate"

# Управляемая секция в user.md агента: скрипт перезаписывает её между маркерами.
USER_MD = Path.home() / ".minimax" / "memory" / "user.md"
USER_MD_SNIPPET = INTEGRATIONS / "agents" / "amorag-ritual-user.md"
USER_MD_START = "<!-- AMORAG-RITUAL:START -->"
USER_MD_END = "<!-- AMORAG-RITUAL:END -->"

# Клиенты: (путь конфига, значение AMORAG_AGENT, возможные пути к секции серверов)
# У клиентов разная структура: zcode — mcp.servers, minimax — mcpServers.
# Скрипт пишет в ту секцию, которая уже есть в конфиге.
MCP_CONFIGS = [
    (Path.home() / ".zcode" / "cli" / "config.json", "zcode", ["mcp.servers", "mcpServers"]),
    (Path.home() / ".minimax" / "mcp.json", "minimax-code", ["mcpServers", "mcp.servers"]),
]


def _plan_link(dst: Path, src: Path) -> str:
    if dst.is_symlink():
        try:
            if dst.resolve() == src.resolve():
                return f"symlink ok      {dst} -> {src}"
        except OSError:
            pass
        return f"symlink заменять {dst} (сейчас -> {os.readlink(dst)})"
    if dst.exists():
        return f"файл заменять   {dst} -> symlink"
    return f"создать symlink {dst} -> {src}"


def _plan_copy(dst: Path, src: Path) -> str:
    if not dst.exists():
        return f"скопировать     {src} -> {dst}"
    same = all(
        (dst / f).exists() and (dst / f).read_bytes() == (src / f).read_bytes()
        for f in [p.name for p in src.iterdir() if p.is_file()]
    )
    return ("копия актуальна  " if same else f"обновить копию   {dst}") + f" (из {src})"


def _dig(data: dict, dotted: str):
    """Достать вложенный словарь по пути "a.b.c"; None если нет."""
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur if isinstance(cur, dict) else None


def _ensure(data: dict, dotted: str) -> dict:
    """Создать вложенный словарь по пути "a.b.c" (промежуточные — dict)."""
    cur = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    last = cur.get(parts[-1])
    if not isinstance(last, dict):
        last = {}
        cur[parts[-1]] = last
    return last


def _atomic_write_with_backup(target: Path, text: str) -> None:
    """M-04: backup прежнего файла + атомарная запись (tmp → rename)."""
    import shutil
    if target.exists():
        shutil.copy2(target, target.with_suffix(target.suffix + ".bak"))
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)


def plan() -> list[str]:
    lines = []
    for dst, src in SYMLINKS:
        lines.append(_plan_link(dst, src))
    lines.append(_plan_copy(PLUGIN_DST, PLUGIN_SRC))
    lines.append(_plan_copy(TASK_GATE_DST, TASK_GATE_SRC))
    lines.append(f"обновить секцию  {USER_MD} (между маркерами {USER_MD_START})")
    for cfg, agent, _ in MCP_CONFIGS:
        lines.append(f"обновить MCP    {cfg} (amorag, AMORAG_AGENT={agent})")
    return lines


def apply_symlinks() -> None:
    for dst, src in SYMLINKS:
        if not src.exists():
            print(f"  ПРОПУСК: нет источника {src}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink() or dst.exists():
            # M-04: прежний файл (не симлинк) сохраняем как .bak перед заменой
            if dst.exists() and not dst.is_symlink():
                import shutil
                shutil.copy2(dst, dst.with_suffix(dst.suffix + ".bak"))
            dst.unlink()
        dst.symlink_to(src)
        print(f"  symlink {dst} -> {src}")


def apply_plugin() -> None:
    PLUGIN_DST.mkdir(parents=True, exist_ok=True)
    for item in PLUGIN_SRC.iterdir():
        if not item.is_file():
            continue
        shutil.copy2(item, PLUGIN_DST / item.name)
        print(f"  copy {item.name} -> {PLUGIN_DST / item.name}")
    cache = PLUGIN_DST / "__pycache__"
    if cache.exists():
        shutil.rmtree(cache)
        print("  удалён __pycache__ (иначе Hermes возьмёт старый модуль)")


def apply_task_gate() -> None:
    """Копия task-gate плагина в ~/.hermes/plugins/task-gate."""
    TASK_GATE_DST.mkdir(parents=True, exist_ok=True)
    for item in TASK_GATE_SRC.iterdir():
        if not item.is_file():
            continue
        shutil.copy2(item, TASK_GATE_DST / item.name)
        print(f"  copy {item.name} -> {TASK_GATE_DST / item.name}")
    cache = TASK_GATE_DST / "__pycache__"
    if cache.exists():
        shutil.rmtree(cache)


def apply_user_md() -> None:
    """Перезаписать секцию ритуала в user.md агента между маркерами."""
    if not USER_MD.exists():
        print(f"  ПРОПУСК: нет {USER_MD}")
        return
    if not USER_MD_SNIPPET.exists():
        print(f"  ПРОПУСК: нет {USER_MD_SNIPPET}")
        return
    snippet = USER_MD_SNIPPET.read_text(encoding="utf-8").rstrip()
    text = USER_MD.read_text(encoding="utf-8")
    block = f"{USER_MD_START}\n{snippet}\n{USER_MD_END}"
    start, end = USER_MD_START, USER_MD_END
    if start in text and end in text:
        head, _, rest = text.partition(start)
        _, _, tail = rest.partition(end)
        text = f"{head}{block}{tail}"
        _atomic_write_with_backup(USER_MD, text)
        print(f"  секция обновлена в {USER_MD}")
    else:
        sep = "" if text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        _atomic_write_with_backup(USER_MD, text + sep + block + "\n")
        print(f"  секция добавлена в {USER_MD}")


def apply_mcp_configs() -> list[str]:
    """Обновляет MCP-конфиги клиентов. Возвращает список предупреждений (M-04)."""
    problems: list[str] = []
    if USER_MD.exists() and USER_MD_SNIPPET.exists():
        want = USER_MD_SNIPPET.read_text(encoding="utf-8").rstrip()
        got = USER_MD.read_text(encoding="utf-8")
        if want not in got:
            problems.append(f"секция ритуала устарела в {USER_MD}")
    for cfg, agent, paths in MCP_CONFIGS:
        if not cfg.exists():
            print(f"  ПРОПУСК: нет конфига {cfg}")
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"  ПРОПУСК: {cfg} не валидный JSON ({exc})")
            continue
        # Пишем в ту секцию, которая уже есть (zcode: mcp.servers, minimax: mcpServers).
        section_path = next((p for p in paths if _dig(data, p) is not None), paths[0])
        servers = _ensure(data, section_path)
        entry = servers.setdefault("amorag", {})
        entry["command"] = MCP_COMMAND
        entry.setdefault("args", [])
        # M-04: env МЕРЖИТСЯ, а не заменяется — пользовательские переменные сохраняются
        env = entry.get("env") or {}
        env.update({"PYTHONPATH": "", "AMORAG_AGENT": agent})
        entry["env"] = env
        # M-04: backup прежнего конфига + атомарная запись (tmp → rename)
        backup = cfg.with_suffix(cfg.suffix + ".bak")
        if cfg.exists():
            shutil.copy2(cfg, backup)
        tmp = cfg.with_suffix(cfg.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cfg)
        print(f"  обновлён {cfg} (секция {section_path}, AMORAG_AGENT={agent}; backup: {backup.name})")
    return problems


def check() -> int:
    problems = []
    for dst, src in SYMLINKS:
        if not dst.is_symlink():
            problems.append(f"не симлинк: {dst}")
        elif dst.resolve() != src.resolve():
            problems.append(f"симлинк указывает не туда: {dst} -> {os.readlink(dst)}")
        elif not src.exists():
            problems.append(f"цель симлинка отсутствует: {src}")
    for item in PLUGIN_SRC.iterdir():
        if not item.is_file():
            continue
        dst_item = PLUGIN_DST / item.name
        if not dst_item.exists():
            problems.append(f"нет файла плагина: {dst_item}")
        elif dst_item.read_bytes() != item.read_bytes():
            problems.append(f"копия плагина устарела: {dst_item}")
    for item in TASK_GATE_SRC.iterdir():
        if not item.is_file():
            continue
        dst_item = TASK_GATE_DST / item.name
        if not dst_item.exists():
            problems.append(f"нет файла task-gate: {dst_item}")
        elif dst_item.read_bytes() != item.read_bytes():
            problems.append(f"копия task-gate устарела: {dst_item}")
    if USER_MD.exists() and USER_MD_SNIPPET.exists():
        want = USER_MD_SNIPPET.read_text(encoding="utf-8").rstrip()
        got = USER_MD.read_text(encoding="utf-8")
        if want not in got:
            problems.append(f"секция ритуала устарела в {USER_MD}")
    for cfg, agent, paths in MCP_CONFIGS:
        if not cfg.exists():
            problems.append(f"нет MCP-конфига: {cfg}")
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            problems.append(f"невалидный JSON: {cfg}")
            continue
        entry = {}
        for path in paths:
            section = _dig(data, path)
            if section and "amorag" in section:
                entry = section["amorag"]
                break
        if not entry:
            problems.append(f"в {cfg} нет секции amorag")
        elif entry.get("env", {}).get("AMORAG_AGENT") != agent:
            problems.append(f"AMORAG_AGENT неверный в {cfg} (ожидается {agent})")
    if problems:
        print("ПРОБЛЕМЫ:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("Всё на месте: симлинки актуальны, плагин скопирован, MCP-конфиги с AMORAG_AGENT.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="показать план, ничего не менять")
    ap.add_argument("--check", action="store_true", help="проверить состояние, ничего не менять")
    args = ap.parse_args()

    if args.check:
        return check()

    print("План:")
    for line in plan():
        print(f"  {line}")
    if args.dry_run:
        print("\n(--dry-run: ничего не изменено)")
        return 0

    print("\nПрименяю:")
    apply_symlinks()
    apply_plugin()
    apply_task_gate()
    apply_user_md()
    warns = apply_mcp_configs()

    print("\nКонфиг MCP для Hermes (секции из integrations/hermes/config.example.yaml) вставляется ")
    print("в ~/.hermes/config.yaml вручную; после него нужен полный перезапуск gateway с флагом -k.")
    if warns:
        print("\nПредупреждения:")
        for w in warns:
            print(f"  ! {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
