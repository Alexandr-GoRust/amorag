<p align="center">
  <img src="docs/media/logo.png" alt="AMORAG · Lord of the Lore" width="200">
</p>
<h1 align="center">AMORAG</h1>

<p align="center">
  <a href="https://github.com/Alexandr-GoRust/amorag/actions/workflows/ci.yml"><img src="https://github.com/Alexandr-GoRust/amorag/actions/workflows/ci.yml/badge.svg" alt="Непрерывная интеграция"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-D2AC67.svg" alt="Лицензия: MIT"></a>
  <a href="./pyproject.toml"><img src="https://img.shields.io/badge/python-3.10%2B-D2AC67.svg" alt="Python 3.10 и новее"></a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/web-map.png">
  <img alt="Карта архива AMORAG: записи — звёзды, роды знаний — созвездия на кольцах; справа открыт свиток записи" src="docs/media/web-map-paper.png">
</picture>

**AMORAG · Lord of the Lore** — агентская память, архив преданий.

Общая память для ИИ-агентов: локальное векторное хранилище с поиском по смыслу, сервер MCP, веб-интерфейс и бот Telegram. Qdrant + Ollama, без облака и без тяжёлых моделей.

## Что это

Агенты забывают всё между сессиями. AMORAG хранит **факты** — атомарные куски знания с датами, числами и именами — и находит нужные по смыслу примерно за 100 мс. Одну коллекцию могут вести несколько агентов: у каждой записи видно, кто её добавил.

| Слой | Что используется |
|---|---|
| Хранилище | Qdrant (Docker, локально), коллекция `amorag` |
| Векторы | `nomic-embed-text` через Ollama (274 МБ, 768 измерений) |
| Доступ | CLI, MCP-сервер, HTTP API, веб-интерфейс, бот Telegram |
| Язык | Python ≥ 3.10; образы закреплены по digest (`linux/arm64`, другие архитектуры не заявляются) |
| LLM | не нужна |

## Как выглядит

Первый экран — карта в теме «ночь». Ниже — остальные режимы, светлая тема
«пергамент», мобильный вид и бот Telegram. Всё снято на вымышленном демо-архиве
`demo/amorag-demo.jsonl` — 52 записи о несуществующем проекте.

**АРХИВ** — журнал записей с поиском и фильтрами по роду, летописцу и состоянию.
**ДРЕВО** — те же записи, сгруппированные по роду.

| <img src="docs/media/web-archive.png" alt="АРХИВ: журнал записей; справа открыт свиток записи"> | <img src="docs/media/web-tree.png" alt="ДРЕВО: записи, сгруппированные по роду"> |
|---|---|

**Граф фактов** (`/graph`) — роды записей пузырями по числу записей; виды «Факты» и
«Смысловая» показывают сами записи, сближенные по смысловому сходству.

<img src="docs/media/web-graph.png" alt="Граф фактов: восемь родов записей пузырями, размер — число записей" width="960">

| Тема «пергамент» | Мобильный вид |
|---|---|
| <img src="docs/media/web-map-paper.png" alt="Карта архива в светлой теме «пергамент» с открытым свитком"> | <img src="docs/media/web-mobile.png" alt="Мобильный вид: свиток записи на весь экран" width="300"> |

**Бот Telegram** — меню со счётчиками, список записей, поиск текстом сообщения и экран записи.
Правка, замена и удаление — кнопками под записью.

| <img src="docs/media/telegram-main.png" alt="Бот Telegram: меню со счётчиками и список записей с кнопками действий"> | <img src="docs/media/telegram-search.png" alt="Бот Telegram: поиск по тексту сообщения с оценками релевантности и экран записи"> |
|---|---|

**Демо-архив.** Чтобы посмотреть интерфейс на заполненном хранилище (Qdrant и Ollama
запущены, пакет установлен):

```bash
amorag import demo/amorag-demo.jsonl --collection amorag-demo
AMORAG_COLLECTION=amorag-demo AMORAG_WEB_WRITABLE=1 amorag-web    # http://127.0.0.1:6480
```

Изображения этого раздела переснимает `scripts/shoot-demo.mjs` — на тех же демонстрационных записях.

## Быстрый старт

```bash
git clone https://github.com/Alexandr-GoRust/amorag.git
cd amorag
cp .env.example .env                 # задать AMORAG_WEB_TOKEN: openssl rand -hex 32
docker compose up -d                 # qdrant + ollama + web
docker exec amorag-ollama ollama pull nomic-embed-text
```

Веб-интерфейс откроется на `http://127.0.0.1:6480` и при первом входе попросит токен. Порт меняется через `AMORAG_WEB_PORT` в `.env`. Пока модель встраивания не скачана, интерфейс открывается, но добавление записей и поиск по смыслу возвращают ошибку — после `ollama pull` они заработают без перезапуска.

## Документация

| Файл | О чём |
|---|---|
| [README.md](./README.md) | Обзор, установка, терминология |
| [docs/INSTALL_MCP.md](./docs/INSTALL_MCP.md) | Подключение MCP-сервера к агентам |
| [docs/API.md](./docs/API.md) | Полная спецификация: CLI, инструменты MCP, Python, HTTP |
| [docs/openapi.yaml](./docs/openapi.yaml) | OpenAPI 3.1: единый контракт для всех способов доступа |
| [integrations/README.md](./integrations/README.md) | Гайд для агентов, плагин авто-recall, конфиги клиентов, развёртывание |
| [integrations/agents/AMORAG-MEMORY-GUIDE.md](./integrations/agents/AMORAG-MEMORY-GUIDE.md) | Инструкция для агентов: подключение, инструменты, ритуал, диагностика |
| [SECURITY.md](./SECURITY.md) | Политика безопасности и модель угроз (включая prompt injection через память) |
| [CONTRIBUTING.md](./CONTRIBUTING.md) | Как собрать, тестировать и присылать изменения |
| [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) | Кодекс поведения участников |
| [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) | Лицензии сторонних компонентов |
| [docs/security/secret-scan-report.md](./docs/security/secret-scan-report.md) | Проверка истории на секреты (gitleaks) |
| [CHANGELOG.md](./CHANGELOG.md) | История изменений по версиям |

## Терминология

| Термин | Значение |
|---|---|
| **Факт** | атомарный кусок знания: текст, его вектор и сведения о записи (теги, автор, дата) |
| **Род** | тег факта — тема, к которой он относится |
| **Летописец** | автор записи: агент или человек, который её добавил |
| **Подсознание** | так хранилище называют в разговоре: «добавь в подсознание», «что подсознание знает про X» |

В AMORAG попадает конкретика — факты с датами и числами. Общие правила поведения агента остаются в его собственных инструкциях.

## Архитектура

Факт хранится в Qdrant как текст плюс его векторное представление.

### Запись — как факт попадает в базу ↓

```
   заметки, документы, диалог с агентом
        │
        ▼   агент извлекает атомарные факты
     факты
        │
        ▼   add_fact() — вызывает агент
                          или ты (CLI `amorag add` / MCP-tool)
   Ollama: текст → вектор (768 чисел)
        │
        ▼
   Qdrant, коллекция "amorag" · 100500+ facts — сохранено
```

### Поиск — как агент находит нужное ↓

```
   вопрос («что подсознание знает про X?»)
        │
        ▼   search_facts() — MCP-tool или CLI `amorag search`
   Ollama: вопрос → вектор
        │
        ▼
   Qdrant: ближайшие по смыслу векторы (cosine)
        │
        ▼
   топ-K фактов со score → агенту · ~100 мс
```

## Установка

Пакет публикуется на GitHub (на PyPI не выкладывается):

```bash
git clone https://github.com/Alexandr-GoRust/amorag.git && cd amorag
pip install -e .            # CLI
pip install -e ".[mcp]"     # + MCP-сервер
pip install -e ".[web]"     # + веб-интерфейс
pip install -e ".[tg]"      # + бот Telegram
pip install -e ".[dev]"     # + инструменты разработки
```

Без клонирования: `pip install "amorag[mcp] @ git+https://github.com/Alexandr-GoRust/amorag.git"`.

После установки в PATH появляются:

| Команда | Назначение |
|---|---|
| `amorag` | CLI: add / search / count / supersede / delete / export / import |
| `amorag-mcp` | MCP-сервер (stdio), для интеграции в агенты |
| `amorag-web` | веб-интерфейс |
| `amorag-tg` | бот Telegram |

## Интеграции с агентами

Всё, что нужно за пределами пакета, лежит в репозитории в `integrations/`:
инструкции для агентов, плагин авто-подмешивания и готовые шаблоны конфигов под
конкретных клиентов. Список клиентов и порядок развёртывания — `integrations/README.md`.

Развёртывание:

```bash
python3 scripts/install_integrations.py --dry-run   # план
python3 scripts/install_integrations.py             # применить
python3 scripts/install_integrations.py --check     # проверить
```

Сценарий ставит инструкции для агентов и плагины и правит конфиги тех клиентов, где это
автоматизировано (их видно в плане `--dry-run`); остальные конфиги вставляются вручную
по шаблонам.

**Авто-recall**: плагин `amorag-memory` подкладывает релевантные факты из подсознания
в каждый ход — агент не обязан ничего искать сам. Отключить подмешивание на сессию
(чувствительные задачи, отладка): `AMORAG_RECALL_DISABLED=1` в окружении агента —
факты не подкладываются. Подключение плагина — `integrations/README.md`.

## Docker (поднять инфраструктуру)

```bash
cd /path/to/amorag
docker compose up -d
docker exec amorag-ollama ollama pull nomic-embed-text
```

Контейнеры: `amorag-qdrant` + `amorag-ollama` (со включённым ботом и веб-интерфейсом —
ещё `amorag-tg` и `amorag-web`). Данные лежат в каталогах `qdrant_data/` и `ollama_data/`
рядом с `docker-compose.yml` и переживают пересоздание контейнеров.

## Использование

### CLI

```bash
amorag add "новый факт" --tag rule --tag backend --agent my-agent   # тегов несколько
amorag add -                              # stdin
echo "факт" | amorag add -
amorag add "исправленный факт" --id <id>   # обновить вместо дубля
amorag search "поиск по смыслу" --limit 5
amorag count
amorag supersede <id> --text "актуальная версия"   # заменить устаревший факт
amorag delete <id>                                # удалить мусор
amorag export backup.jsonl                        # резервная копия (печатает sha256)
amorag import backup.jsonl --sha256 <digest>      # восстановление
```

### MCP-сервер (для любого MCP-агента)

Запуск сервера:

```bash
amorag-mcp
```

Регистрация в клиенте — полный путь к серверу и имя агента:

```json
{
  "mcpServers": {
    "amorag": {
      "command": "/path/to/amorag-mcp",
      "env": { "AMORAG_AGENT": "my-agent" }
    }
  }
}
```

Формат конфига у клиентов различается; готовые шаблоны — в `integrations/`.

После регистрации в агенте появляются **5 инструментов**:

- `add_fact(text, tag, tags, agent, fact_id)` — сохранить факт; `tags` — список тегов
  (приоритет), `tag` — одиночный для совместимости; `fact_id` — обновить вместо дубля
- `search_facts(query, limit)` — семантический поиск; выдача `score [tag] (agent, дата) текст`
- `count_facts()` — количество
- `delete_fact(fact_id)` — полное удаление (только тестовый мусор)
- `supersede_fact(old_id, new_text, tag, tags, agent)` — пометить факт устаревшим / заменить

**Несколько тегов.** У факта может быть несколько тегов: канонично хранится `tags[]`,
а поле `tag` дублирует первый элемент — старые клиенты (CLI/MCP с одиночным
`tag`) продолжают работать без изменений.

**Несколько агентов в одной коллекции.** Если факты пишут разные агенты, задайте каждому
свой `AMORAG_AGENT` в env — в выдаче будет видно, чей факт. Устаревший факт заменяется
через `supersede_fact` (старый исчезает из поиска), а не новой записью-опровержением:
иначе отменённый факт остаётся в выдаче рядом с опровержением и засоряет её.

### Веб-интерфейс

Адрес — `http://127.0.0.1:6480`. Три режима, переключаются кнопками в боковой панели:

- **КАРТА** — орбитальная карта: записи одного рода образуют созвездие на своём кольце,
  свежие — ближе к ядру. Наведение показывает текст, клик открывает запись.
- **АРХИВ** — журнал записей: поиск, фильтры по роду, летописцу и состоянию,
  сортировка, постраничная выдача.
- **ДРЕВО** — записи, сгруппированные по роду.

Всё, что доступно через API, доступно и здесь: добавление, правка, замена устаревшей
записи, удаление с подтверждением, массовые операции над выделенным (Shift+клик, `Ctrl+A`).
Клавиатура: `↑/↓` — выбор записи, `Enter` — правка, `Ctrl+S` — сохранить, `Esc` — отмена,
`Delete` — удалить. Темы «ночь» и «пергамент», RU/EN, масштаб 90–250%, мобильная вёрстка.
Прежний интерфейс доступен по `/classic`, отдельная страница графа — `/graph`.

**Запуск.** В Docker — весь стек одной командой (см. «Быстрый старт»). Локально, рядом
с уже поднятыми контейнерами Qdrant и Ollama:

```bash
AMORAG_WEB_WRITABLE=1 amorag-web                       # http://127.0.0.1:6480, запись без токена
AMORAG_WEB_TOKEN=$(openssl rand -hex 32) amorag-web    # с токеном — полный доступ
```

Слабые токены (короче 16 символов, словарные слова) отклоняются на старте. В контейнере
интерфейс слушает `0.0.0.0` только при заданном `AMORAG_WEB_TOKEN`; порт публикуется
лишь на `127.0.0.1` — для удалённого доступа нужен reverse proxy с TLS.

**Переменные окружения:** `AMORAG_WEB_HOST` (по умолчанию `127.0.0.1`),
`AMORAG_WEB_PORT` (`6480`), `AMORAG_WEB_TOKEN`, `AMORAG_WEB_WRITABLE`. Без токена и
`AMORAG_WEB_WRITABLE` интерфейс доступен только с этой машины и работает в режиме
«только чтение»; с токеном каждый запрос требует заголовок `X-Web-Token`. Адреса
хранилищ читаются из `QDRANT_URL` (по умолчанию `http://127.0.0.1:6333`) и `OLLAMA_URL`
(`http://127.0.0.1:11434`). Сводная таблица переменных — в `docs/API.md`.

**Защита.** Каждый ответ несёт `Content-Security-Policy` (внешние скрипты, стили и
сетевые запросы браузер блокирует; встроенные скрипты и стили самих страниц разрешены
`'unsafe-inline'` — это дополнительный слой, а не замена экранированию),
`X-Content-Type-Options: nosniff` и запрет встраивания чужими сайтами — в том числе ответ
500 на сбой. Весь сохранённый текст отображается как данные.
Встроенные `/docs`, `/redoc`, `/openapi.json` выключены — описание ручек в `docs/API.md`.

### Telegram-бот

```bash
cp .env.example .env   # заполнить AMORAG_TG_BOT_TOKEN и AMORAG_TG_ALLOWED_IDS
docker compose --profile tg up -d
```

Тот же доступ к подсознанию из Telegram: `/start` открывает меню (факты, теги,
авторы, статистика; идея и факт добавляются кнопками), любое сообщение — поиск по
смыслу, `/cancel` — отменить начатое. Экраны — богатые сообщения (шапка, таблицы,
кнопки под каждой записью) и перерисовываются на месте; правка, замена и удаление —
кнопками под записью (только chat_id из allowlist `AMORAG_TG_ALLOWED_IDS`; запись — при
`AMORAG_TG_WRITABLE=1`). Автор записей, созданных из бота, — `AMORAG_TG_AGENT`
(по умолчанию `telegram`). Локально без Docker: `pip install -e ".[tg]"`,
`AMORAG_TG_BOT_TOKEN=… amorag-tg`.

### Программно (Python)

```python
from amorag import QdrantStore

store = QdrantStore()
store.upsert("любой факт", payload={"tag": "manual"})
for hit in store.search("запрос", limit=3):
    print(hit["_score"], hit["memory"][:100])
```

## С чего начать

1. **Поднять стек** — «Быстрый старт» выше.
2. **Подключить агента** — MCP-сервер из «Использование» или `docs/INSTALL_MCP.md`.
3. **Добавить факты** — агентом через `add_fact`, из командной строки, через
   веб-интерфейс или бота. Готовый файл выгрузки — командой `amorag import`.
4. **Искать** — `search_facts`, `amorag search` или строкой поиска в интерфейсе.

## Структура репозитория

```
amorag/
├── pyproject.toml                # установка, команды, метаданные пакета
├── requirements-constraints.txt  # зафиксированные зависимости (см. CONTRIBUTING)
├── docker-compose.yml            # Qdrant + Ollama + web (+ tg)
├── Dockerfile
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md               # регламент разработки
├── SECURITY.md                   # модель угроз
├── THIRD_PARTY_NOTICES.md        # лицензии сторонних компонентов
├── MANIFEST.in                   # состав sdist
├── .github/workflows/            # непрерывная интеграция
├── docs/
│   ├── INSTALL_MCP.md            # подключение MCP к агентам
│   ├── API.md                    # полная спецификация
│   ├── openapi.yaml              # OpenAPI 3.1 контракт
│   ├── media/                    # изображения этого файла (снимает scripts/shoot-demo.mjs)
│   └── security/                 # проверка истории на секреты
├── demo/                         # вымышленный демо-архив и заготовки кадров для README
├── scripts/
│   ├── migrate_collection.py     # перенос коллекции как есть (без пере-векторизации)
│   ├── install_integrations.py   # развёртывание интеграций по клиентам
│   ├── load_test.py              # нагрузочный тест веб-API
│   ├── rebuild_stack.sh          # пересборка стека на новую версию
│   ├── shoot-demo.mjs            # скриншоты README на демо-архиве
│   ├── check-doc-hygiene.sh      # документация без личных путей и посторонних имён
│   └── githooks/                 # pre-commit/pre-push для сопровождающих
├── integrations/                 # всё, что нужно за пределами пакета
│   ├── agents/                   # гайд для агентов, ритуал-скилл
│   └── <клиент>/                 # шаблон конфига и плагины под конкретного клиента
├── src/amorag/
│   ├── cli.py                    # amorag
│   ├── mcp_server.py             # amorag-mcp
│   ├── service.py                # бизнес-логика фактов (без транспорта)
│   ├── store.py                  # Qdrant: запись, поиск, фильтры
│   ├── embedder.py               # Ollama
│   ├── netutil.py                # локальные адреса — без системного прокси
│   ├── web/                      # веб-интерфейс (app.py + static/)
│   └── tg/                       # Telegram-бот
└── tests/                        # pytest + браузерные проверки (tests/browser/)
```

## Команды (шпаргалка)

| Что | Команда |
|---|---|
| Старт инфры | `docker compose up -d` |
| Стоп инфры | `docker compose down` |
| Healthcheck | `curl http://127.0.0.1:6333/healthz` |
| Установить пакет | `pip install -e ".[mcp]"` |
| Добавить факт | `amorag add "текст" --tag X` |
| Поиск | `amorag search "запрос" --limit 5` |
| Количество | `amorag count` |
| Резервная копия | `amorag export backup.jsonl` (печатает sha256) |
| Восстановление | `amorag import backup.jsonl --sha256 <digest>` |
| Демо-архив | `amorag import demo/amorag-demo.jsonl --collection amorag-demo` |
| Запустить MCP | `amorag-mcp` |
| Тесты | `pytest tests/` |
| Нагрузочный тест | `python scripts/load_test.py --n 5000` |

## Известные ограничения

1. **Размерность векторов — 768** (`nomic-embed-text`). Смена модели встраивания
   требует полной пере-векторизации: export, новая коллекция, import.
2. **Нет многопользовательности** — коллекция общая, одна зона доверия (см. `SECURITY.md`).
3. **Нет автоматического извлечения фактов из документов** — это делает агент или человек.

## Лицензия

[MIT](./LICENSE) — Copyright (c) 2026 Alexandr Belshin. Кодекс поведения участников —
[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md).
