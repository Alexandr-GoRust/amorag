"""AMORAG task-gate — процедурный контекст при начале/продолжении задачи.

Зачем
-----
Владелец начинает задачи словом «делай»/«начни»/«продолжай» без указания
ветки. Дважды это привело к коммитам не в ту ветку (2026-11-03). Этот
провайдер при распознавании триггер-слов инъектирует в ход агента
обязательный процедурный блок ветвления — механически, каждый раз,
независимо от «настроения» модели.

Механика
--------
MemoryProvider.prefetch(query) вызывается Hermes'ом на каждый ход с текстом
user-сообщения. Триггер-слова → возвращаем процедурный блок как
«релевантный контекст» (попадает к user-сообщению, prompt caching не
ломается). Никакой сети, никаких зависимостей — только stdlib.
"""

from __future__ import annotations

import logging
from typing import Any

from agent.memory_provider import MemoryProvider, RecallStatus

logger = logging.getLogger(__name__)

# Триггер-слова начала/продолжения задачи (русский; регистр не важен).
TRIGGER_WORDS = ("делай", "сделай", "начни", "начинай", "продолжай", "давай",
                 "поехали", "исправь", "почини", "реализуй", "допили")

RELEASE_MERGED_BLOCK = (
    "🔁 MR ВЛИТ (task-gate): если влитый MR — релизный (release/vX.Y.Z → main), "
    "выполни hook «после релиза»: `bash scripts/rebuild_stack.sh <версия-без-v>` "
    "на dev, синхронизированном с main, и сверь версию контейнера с тегом "
    "(скрипт делает это сам и падает при расхождении). Если MR обычный "
    "(feature/fix/docs) — просто обнови локальную ветку и продолжай."
)


PROCEDURE_BLOCK = (
    "⚠️ ЗАДАЧА НАЧИНАЕТСЯ/ПРОДОЛЖАЕТСЯ — ОБЯЗАТЕЛЬНАЯ ПРОЦЕДУРА (task-gate):\n"
    "1. git branch --show-current — названная ветка. Новая задача → создать "
    "feature/<iid>/<slug> от dev. Работа в dev/main напрямую ЗАПРЕЩЕНА.\n"
    "2. Коммит — только в feature-ветку; перед коммитом проверить ветку "
    "(git branch --show-current). Rebase с незакоммиченными правками запрещён: "
    "сначала stash/commit.\n"
    "3. Push/MR — только после полного прогона тестов (ИБТ) и с указанием "
    "направления source → target.\n"
    "4. Изменение контракта → синхронно обновить доки (README, API.md, гайд).\n"
    "5. Если задача — вопрос, а не изменение кода: ответить фактом, ничего "
    "не менять."
)


def is_release_merged(query: str) -> bool:
    """True, если сообщение сообщает о влитии MR («42 влит», «release влит»).

    Держит в контексте hook «после релиза»: пересборка стека на новую версию.
    """
    q = (query or "").strip().lower()
    if not q or len(q) > 200:
        return False
    return q.endswith("влит") or q.endswith("влита") or " влит" in q


def is_task_trigger(query: str) -> bool:
    """True, если сообщение владельца начинает/продолжает задачу."""
    q = (query or "").strip().lower()
    if not q or len(q) > 400:
        return False
    return any(w in q for w in TRIGGER_WORDS)


class TaskGateProvider(MemoryProvider):
    """Провайдер без сети: триггер-слова владельца → процедурный контекст."""

    def __init__(self) -> None:
        self._ready = False

    # -- обязательный интерфейс провайдера ---------------------------------
    @property
    def name(self) -> str:
        return "task-gate"

    def is_available(self) -> bool:
        return True  # без сети и зависимостей — всегда доступен

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        self._ready = True
        logger.info("task-gate provider ready")

    def get_tool_schemas(self) -> list[dict]:
        return []  # инструменты не добавляем: есть MCP-набор amorag

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if not self._ready:
            return ""
        if is_release_merged(query):
            return RELEASE_MERGED_BLOCK
        if is_task_trigger(query):
            return PROCEDURE_BLOCK
        return ""

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        """Фоновая подготовка после хода — task-gate синхронный, делать нечего."""

    def recall_status(self) -> RecallStatus:
        return RecallStatus(provider_label="task-gate", count=0)

    def system_prompt_block(self) -> str:
        return ""  # не загромождать system prompt; работает через prefetch

    def shutdown(self) -> None:  # noqa: D102 — интерфейсный метод
        pass


def register(ctx) -> None:
    """Точка входа memory-плагина."""
    ctx.register_memory_provider(TaskGateProvider())
