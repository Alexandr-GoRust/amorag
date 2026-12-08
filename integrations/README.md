# Интеграции AMORAG

Всё, что нужно за пределами самого пакета: инструкции для агентов, плагин
авто-recall, конфиги MCP-клиентов и скрипт развёртывания.

```
integrations/
├── agents/
│   ├── AMORAG-MEMORY-GUIDE.md      гайд для агентов (полная версия)
│   ├── amorag-ritual-SKILL.md      ритуал-скилл (короткая версия)
│   └── amorag-ritual-user.md        секция ритуала для user.md агента
├── hermes/
│   ├── config.example.yaml      секции для ~/.hermes/config.yaml
│   └── plugin/
│       ├── amorag-memory/          плагин авто-recall (kind=memory)
│       │                        env `AMORAG_RECALL_DISABLED=1` — отключить подмешивание на сессию
│       └── task-gate/           процедура ветвления по триггер-словам владельца
├── claude/
│   ├── claude_desktop_config.example.json   Claude Desktop
│   └── mcp.example.json                     Claude Code
├── codex/config.example.toml    MCP-конфиг Codex
├── kimi/
│   ├── amorag-mcp.sh            обёртка запуска (снимает прокси-переменные)
│   └── config.example.json      MCP-конфиг Kimi
├── zcode/config.example.json    MCP-конфиг ZCode
├── minimax/config.example.json  MCP-конфиг MiniMax Code
└── ../scripts/install_integrations.py   развёртывание автоматизируемой части по клиентам
```

## Конфиги MCP-клиентов

| Клиент | Шаблон | Куда записать | Как ставить |
|---|---|---|---|
| Hermes | `hermes/config.example.yaml` | секции в `~/.hermes/config.yaml` | конфиг MCP — вручную; разворачивает `${HOME}`; плагины — скриптом |
| zcode | `zcode/config.example.json` | `~/.zcode/cli/config.json` | скриптом |
| MiniMax Code | `minimax/config.example.json` | `~/.minimax/mcp.json` | скриптом |
| Claude Desktop | `claude/claude_desktop_config.example.json` | `~/Library/Application Support/Claude/claude_desktop_config.json` | вручную |
| Claude Code | `claude/mcp.example.json` | `.mcp.json` проекта, `~/.claude.json` или команда `claude mcp add` | вручную |
| Codex | `codex/config.example.toml` | секция в `~/.codex/config.toml` | вручную |
| Kimi | `kimi/config.example.json` + `kimi/amorag-mcp.sh` | `mcp.json` среды kimi-code | вручную; нужна обёртка |

«Вручную» — шаблон не подставляется скриптом: перенесите его содержимое в файл
клиента, заменив `<HOME>` на домашний каталог.

Сценарий развёртывания **не правит** `~/.hermes/config.yaml`: этот файл содержит чужие
настройки, секции из шаблона Hermes (конфиг MCP, включение плагина) вставляются в него вручную.

## Особенности клиентов

**Hermes.** Разворачивает `${HOME}` в `config.yaml`, поэтому в шаблоне можно
оставить плейсхолдер. После правки `~/.hermes/config.yaml` нужен полный перезапуск
gateway **с флагом `-k`** — из обычного терминала, не из сессии самого агента:

```bash
launchctl kickstart -k "gui/$(id -u)/ai.hermes.gateway"
sleep 8
tail -50 ~/.hermes/logs/agent.log | grep -E 'amorag|registered'
```

Новая сессия (`Cmd+N`) сама по себе инструменты не добавляет. Клиент показывает
инструменты с префиксом `mcp__amorag__` и может добавить к ним служебные
`list_resources` / `read_resource` / `list_prompts` / `get_prompt` — это
возможности протокола MCP, сервер же предоставляет ровно 5 инструментов. Если
новый инструмент не виден, а старые работают, — жив старый MCP-процесс:
`pkill -f amorag-mcp`, затем перезапуск с `-k`. Если плагин авто-recall не
активировался — не задан `memory.provider` или gateway не перезапущен.

**Claude Code.** Кроме файла — команда:
`claude mcp add --transport stdio --env AMORAG_AGENT=claude amorag -- <HOME>/.local/share/amorag/venv/bin/amorag-mcp`

**Codex.** Кроме файла — команда:
`codex mcp add amorag --env AMORAG_AGENT=codex -- <HOME>/.local/share/amorag/venv/bin/amorag-mcp`.
В шаблоне увеличены таймауты: по умолчанию у Codex 10 секунд на старт сервера
и 60 на вызов инструмента.

**Kimi.** Передаёт серверу `no_proxy` со значением вида `[::1],…` — httpx падает
при разборе такого значения (`InvalidURL: Invalid port: ':1]'`), и сервер не
стартует. Поэтому `command` ведёт на обёртку `kimi/amorag-mcp.sh`: она снимает
прокси-переменные и запускает сервер.

## Переменные окружения плагина авто-recall

Плагин читает их один раз при загрузке — после изменения нужен перезапуск gateway.

| Переменная | По умолчанию | Описание |
|---|---|---|
| `AMORAG_QDRANT_URL` | `http://127.0.0.1:6333` | Адрес Qdrant (проверка `/healthz` при старте) |
| `AMORAG_OLLAMA_URL` | `http://127.0.0.1:11434` | Адрес Ollama (эмбеддинги, проверка `/api/tags` при старте) |
| `AMORAG_EMBED_MODEL` | `nomic-embed-text` | Модель эмбеддингов — та же, что у пакета |
| `AMORAG_COLLECTION` | `amorag` | Коллекция для поиска |
| `AMORAG_MEANINGFUL_TAGS` | список тегов | Осмысленные теги выдачи (задаёт полный список) |
| `AMORAG_JUNK_TAGS` | — | Мусорные теги — в выдачу не попадают |
| `AMORAG_RECALL_DISABLED` | — | `1` — отключить подмешивание на сессию |

Адреса на этом же компьютере (`127.0.0.0/8`, `localhost`, `::1`) плагин открывает
напрямую, минуя прокси из переменных окружения и системных настроек; внешние
адреса — как обычно.

## Развёртывание

```bash
python3 scripts/install_integrations.py --dry-run   # план
python3 scripts/install_integrations.py             # применить
python3 scripts/install_integrations.py --check     # проверить
```

Что делает скрипт:

| Что | Как | Почему так |
|---|---|---|
| Гайд и ритуал-скилл → в домашние папки агентов | **симлинк** на файлы репозитория | правка в репозитории сразу видна агентам, дублей нет |
| Секция ритуала → в `user.md` агента | **правка между маркерами** `AMORAG-RITUAL:START/END` | файл агента содержит и чужое содержимое — перезаписывается только своя секция |
| Плагин Hermes → `~/.hermes/plugins/amorag-memory/` | **копия** | модуль кэшируется в `sys.modules` по digest пути — симлинк только путает |
| Плагин task-gate → `~/.hermes/plugins/task-gate/` | **копия** | та же причина |
| MCP-конфиги zcode и MiniMax Code | **правка JSON** с сохранением остальных полей | в них лежит чужое содержимое |

Чего скрипт не делает: не редактирует `~/.hermes/config.yaml` (конфиг MCP и включение
плагина — вручную) и не трогает клиентов, отмеченных «вручную» в таблице выше.

Клиенты не разворачивают `${HOME}` — там нужен абсолютный путь. Hermes разворачивает,
поэтому в его `config.yaml` можно оставить `${HOME}`.

После правки `~/.hermes/config.yaml` нужен полный перезапуск gateway с флагом `-k`
(команда и признаки — в «Особенности клиентов»).

## Проверка после развёртывания

```bash
python3 scripts/install_integrations.py --check
"${HOME}/.local/share/amorag/venv/bin/amorag" count
```

В логах Hermes должно появиться `Memory provider 'amorag-memory' activated`.
