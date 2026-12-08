# AMORAG — векторная память («подсознание»): инструкция для агентов

> AMORAG (пакет `amorag`) — локальный семантический слой памяти
> поверх Qdrant + Ollama. Без облака, без LLM-инференса, embedding ~2 с, поиск ~100 мс.
>
> **Этот файл — каноническая версия гайда, он лежит в репозитории.**
> В домашние папки агентов разворачивается симлинком:
> ```bash
> python3 scripts/install_integrations.py
> ```
> Полная спека: `docs/API.md`, `docs/openapi.yaml`. Шаблоны конфигов и плагин
> авто-recall: `integrations/`.
>
> Несколько агентов (например, Hermes · MiniMax Code · zcode · Kimi · Claude · Codex)
> пишут в одну коллекцию `amorag` — это единый источник дополнительных знаний. Факты, записанные любым из них, видны всем.

## Что это и когда использовать

- **Подсознание** — хранилище конкретных фактов: RCA, прецеденты, окружение, проектные детали, решения с датами и числами.
- **НЕ дублировать** абстрактные правила, которые нужны каждый ход (они живут в system-injected памяти агента, например `MEMORY.md`/`USER.md`).
- Пиши в подсознание: после RCA, после итога дня (skill `dream`), при новых прецедентах «как правильно», при окруженческих открытиях (где лежит что-то, какая команда работает).
- Читай подсознание перед тем как тратить время на поиск: `search_facts` отвечает за ~100 мс там, где агент иначе перебирает файлы.

## Подключение

**Изолированный venv.** Пакет НЕ живёт в venv Hermes — он стоит в своём:
`~/.local/share/amorag/venv` (uv-managed CPython 3.11, ~96 МБ, зависимостей ровно
`qdrant-client` + `ollama` + `mcp`). Причина: `hermes update` пересоздаёт свой venv и раньше
сносил AMORAG вместе с ним. Base-интерпретатор тоже вне Hermes — `~/.local/share/uv/python/`.

Установка (editable — новый код подхватывается с диска, переустановка не нужна):
```bash
AMORAG_HOME="$HOME/.local/share/amorag"
uv venv --python 3.11 "$AMORAG_HOME/venv"
uv pip install --python "$AMORAG_HOME/venv/bin/python3" -e /path/to/amorag[mcp]
```

**Развёртывание интеграций по клиентам** (гайд, ритуал-скилл, плагин авто-recall,
MCP-конфиги zcode и MiniMax Code) — одной командой из репозитория:
```bash
python3 scripts/install_integrations.py --dry-run   # план
python3 scripts/install_integrations.py             # применить
python3 scripts/install_integrations.py --check     # проверить
```
Шаблоны конфигов — в `integrations/` (`hermes/config.example.yaml`,
`zcode/config.example.json`, `minimax/config.example.json`).

**Hermes** (`~/.hermes/config.yaml`) — абсолютный путь в `command` обязателен:
```yaml
mcp_servers:
  amorag:
    command: "${HOME}/.local/share/amorag/venv/bin/amorag-mcp"
    env:
      PYTHONPATH: ""
      AMORAG_AGENT: "hermes"        # ← кто пишет: hermes / minimax-code / zcode
    transport: stdio
    enabled: true
platform_toolsets:
  gui: [amorag]
```

**Авто-recall в Hermes** — плагин `integrations/hermes/plugin/amorag-memory/` (kind=memory).
Ставится скриптом `scripts/install_integrations.py` в `~/.hermes/plugins/amorag-memory/`
(копией: модуль кэшируется в `sys.modules` по digest пути, симлинк там только путает).
Включается в `~/.hermes/config.yaml`:
```yaml
memory:
  provider: "amorag-memory"
```
Плагин подкладывает релевантные факты в каждый ход — ритуал «сначала `search_facts`»
для Hermes выполняется автоматически. Остальным агентам ритуал выполняется вручную.
`AMORAG_AGENT` — **обязателен** при нескольких агентах: без него факты подписываются `unknown`
и в выдаче не видно, чей это факт. После правки — `launchctl kickstart -k "gui/$(id -u)/ai.hermes.gateway"`
(с флагом `-k`; Cmd+N и kickstart без `-k` НЕ обновляют toolset сессии).

**Claude Desktop / Claude Code / Codex / Kimi / Cursor / zcode / MiniMax Code** — тот же
`command` (`${HOME}/.local/share/amorag/venv/bin/amorag-mcp`) в их mcp-конфигах (шаблоны —
`integrations/<клиент>/`) + env `AMORAG_AGENT` со своим именем.

Инфраструктура: `cd <repo> && docker compose up -d` (контейнеры `amorag` :6333,
`amorag-ollama` :11434; данные — bind mount `./qdrant_data`, `./ollama_data`, переживают down).

## Tools (MCP stdio, сервер предоставляет ровно 5)

| Tool | Параметры | Возврат | Время |
|---|---|---|---|
| `add_fact` | `text: str` (обязателен), `tag: str = ""` (одиночный), `tags: list` (несколько тегов, приоритет), `agent: str = ""` (→ env `AMORAG_AGENT`), `fact_id: str = ""` | `OK id=<uuid> tags=a,b` | ~2 с |
| `search_facts` | `query: str`, `limit: int = 5` | многострочно: `score [tag] (agent, дата) текст` | ~100 мс |
| `count_facts` | — | `N facts` | мгновенно |
| `delete_fact` | `fact_id: str` | `DELETED id=<uuid>` | мгновенно |
| `supersede_fact` | `old_id: str`, `new_text: str = ""`, `tag: str = ""` (одиночный), `tags: list` (несколько, приоритет), `agent: str = ""` | `SUPERSEDED old=<id> new=<id>` | ~2 с |

Gateway может показывать до 9 имён (`list_resources`, `read_resource`, `list_prompts`,
`get_prompt` — служебные заглушки фреймворка); реальных tools — 5 (проверено `tools/list`).

## Обязательный ритуал задачи

Подсознание — общий слой знаний всех агентов. Чтобы он был полезным, его нужно
и читать, и пополнять. Ритуал одинаковый для всех агентов.

**1. Начал задачу — сначала `search_facts`, потом разведка.**
Запрос — 2–4 ключевых слова задачи, не целое предложение.

```
search_facts("таймаут write-операций AMORAG", limit=5)
```

Один вызов (~0.1 с) экономит минуты: в подсознании лежат прецеденты, имена
путей, точные команды и уже найденные грабли.

**2. Нашёл в выдаче устаревший или опровергнутый факт — `supersede_fact`,
а не `add_fact` рядом.** Опровержение, положенное рядом, ранжируется ВЫШЕ
самого опровергаемого факта и засоряет выдачу.

**3. Закрыл задачу с новым долговечным фактом — `add_fact`.**

```
add_fact("2026-10-23: <что выяснили> — <почему это важно>", tag="gotcha")
```

Пиши, если факт: переживёт эту задачу, конкретен (дата/имя/число), и его не
знает ни один из агентов. Не пиши: то, что уже в твоей постоянной памяти
(`MEMORY.md`/`USER.md`), и общие правила стиля работы.

**Идеи и события владельца.** Пришедшая владельцу идея, его запись о событии или
тема «обсудить потом» — тоже подсознание, не личная память агента:
`add_fact("Идея: <суть>", tags=["idea"])`, события — `tags=["event"]`.
Такие записи видят все агенты и владелец (в веб-интерфейсе фильтр по тегу).
Не перекладывать в личные файлы и не пересказывать своими словами — текст идеи
фиксируется как прозвучал, уточнения — новой записью или supersede.

**4. Не дублируй.** Перед `add_fact` — поиск: если похожий факт есть, обнови
его через `add_fact` с тем же `fact_id` или замени через `supersede_fact`.

**Автоматика в Hermes:** там факты подмешиваются сами — плагин `amorag-memory`
подкладывает релевантные факты к каждому запросу, а в логах видно индикатор
`🧠 AMORAG — recalled N memories`. Остальным агентам ритуал выполняется вручную —
поэтому он и записан здесь.

Автоматика **не отменяет** ритуал: подмешивание ограничено релевантностью
(порог score и фильтр по тегу), а факт может быть полезен и не попасть в выдачу.
Поэтому `search_facts` с точным запросом надёжнее, чем «получилось от автоподмешивания».

## Правила использования

1. **Формат факта**: конкретика с датой/числами/именами. Плохо: «для MCP нужен перезапуск».
   Хорошо: «2026-11-30: смена модели встраивания требует полной пере-векторизации коллекции: export, новая коллекция, import».
2. **score**: `>0.65` релевантно, `<0.5` шум. `[-]` в выдаче — у факта просто нет тега
   (часть старых мигрированных фактов); текст у всех фактов виден.
3. **tag-конвенции**: `manual` (дефолт), `rca`, `release`, `env`, `hermes-config`, `preference`, `gotcha`.
4. **Пустой результат**: `(no results)` — не факт отсутствия, попробуй переформулировать запрос.
5. **CLI-эквиваленты**: `amorag add "текст" --tag X --agent Y`, `amorag search "запрос"`,
   `amorag count` (последний показывает имя коллекции: `'amorag'`), `amorag delete <id>`,
   `amorag supersede <id> --text "замена"`.

## Жизненный цикл факта — не плоди дубли

**Правило: устаревший факт заменяется, а не «опровергается рядом».**

Append-only («УТОЧНЕНИЕ — запись … отменена») не работает: отменённый факт ранжируется
**выше** опровержения (живой кейс harness2: отменённый 0.647, опровержение 0.631) и
засоряет выдачу. Правильный путь:

```jsonc
// 1) нашёл устаревший факт в выдаче — заменил его
{"tool": "supersede_fact", "arguments": {
  "old_id": "<id старого>",
  "new_text": "<исправленный факт>",
  "tag": "rca"
}}
// → "SUPERSEDED old=<id> new=<id>"
// старый скрыт из поиска (superseded=true), новый связан (supersedes=old_id)
```

- **Поправил факт** (тот же смысл, новая формулировка) → `add_fact` с тем же `fact_id`:
  обновит текст, `created_at` сохранится, `updated_at` обновится. Дубли не будет.
- **Факт стал неверным** → `supersede_fact` с `new_text` (замена) или без (просто скрыть).
- **Факт — мусор** (тест, опечатка) → `delete_fact`.
- `delete_fact` **не** для знаний: удалённое не вернуть, история теряется. Знания — только через `supersede_fact`.

## Диагностика

| Симптом | Проверка / фикс |
|---|---|
| `Connection refused: 6333/11434` | `docker compose up -d` в репо |
| `Model nomic-embed-text not found` | `docker exec amorag-ollama ollama pull nomic-embed-text` |
| Tools не появились у агента | 1) kickstart с `-k`; 2) `ps -eo pid,lstart,command | grep amorag-mcp` — осиротевший процесс старше kickstart'а? Убить его (`kill <pid>`), gateway пересоздаст сам |
| Процесс запущен из `hermes-agent/venv` | Старая установка. Правильный путь — `~/.local/share/amorag/venv/bin/amorag-mcp` (изолированный venv). Переключить `command` в mcp-конфиге и перезапустить клиент |
| Новый tool не видно, старые видны | Процесс MCP-сервера старый (старый код) — `pkill -f amorag-mcp`, затем kickstart. Серверы перезапускаются при первом обращении |
| В выдаче `agent=unknown` | Не задан `AMORAG_AGENT` в mcp-конфиге клиента → добавить и перезапустить клиент |
| `amorag count` показывает другую коллекцию | `QDRANT_COLLECTION` env или дефолт в коде; актуальный дефолт — `amorag` |
| Гайд или скилл не тот | `python3 scripts/install_integrations.py --check` — покажет расхождения; чинится запуском сценария без флагов |
| Плагин авто-recall не активирован | Проверь `memory.provider: amorag-memory` в `~/.hermes/config.yaml`; после правки — полный перезапуск gateway с флагом `-k` |
| `numpy._core._multiarray_umath` при запуске CLI | В окружении задан `PYTHONPATH` на python3.14 — запускай `env -u PYTHONPATH <бинарник>` |

## Миграции (идемпотентные, для ops)

- `scripts/migrate_collection.py` — переименование коллекции as-is (векторы копируются,
  без re-embedding). `--dry-run`, `--limit N`. Не удаляет source.
- `scripts/migrate_payload_memory.py` — `memory` из legacy `data`. **Оба скрипта** выходят
  из scroll-цикла по `offset is None` (без guard'а — бесконечный цикл на последней странице).

## Актуальное состояние

Здесь — **инварианты**, а не версии: версия релиза меняется, а контракт — нет.
Ничего не сверяй с номером версии, просто используй tools.

- **Контракт**: 5 MCP-tools — `add_fact`, `search_facts`, `count_facts`, `delete_fact`,
  `supersede_fact`. Если у тебя доступно другое число или другие имена — сообщи владельцу,
  не пытайся чинить сам.
- **Коллекция**: единственная `amorag`. Число фактов растёт — не сверяйся с ним.
- **Изолированный venv**: `~/.local/share/amorag/venv` — AMORAG не зависит от Hermes
- Формат payload: `memory` (текст) + `source` (способ записи) + `agent` (кто записал) +
  `tags[]` (список; `tag` = первый элемент, совместимость) + `created_at`/`updated_at` (автоматически) +
  `superseded`/`superseded_by`/`supersedes` (жизненный цикл). Поля `user_id` в контракте нет
  (коллекция общая, single-trust-domain)
- Зависимости: `qdrant-client>=1.10`, `ollama>=0.3`, extras `mcp>=1.0` (dev: `pytest`, `build`, `openapi-spec-validator`)
- Лицензия MIT (Alexandr Belshin). Проект опубликован на GitHub: https://github.com/Alexandr-GoRust/amorag

**Версию не проверяй.** Раньше здесь стоял номер релиза — и агенты отказывались писать в
подсознание, когда он не совпадал с их копией гайда. Правило простое: пиши факт, если
tools доступны и коллекция отвечает. Номер версии — не условие работы.
