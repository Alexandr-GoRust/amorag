# API-спецификация AMORAG

Полный справочник по всем интерфейсам пакета: CLI, MCP-сервер (stdio), Python API и HTTP-эндпоинты инфраструктуры. Для интеграции в другие агенты главный раздел — **MCP tools**.

## Обзор

| Слой | Назначение | Кто использует |
|---|---|---|
| MCP (`amorag-mcp`) | stdio-сервер с tools `add_fact` / `search_facts` / `count_facts` / `delete_fact` / `supersede_fact` | любые MCP-агенты |
| CLI (`amorag`) | те же операции из шелла | человек, скрипты |
| Python API (`amorag`) | прямой доступ к `QdrantStore` / `OllamaEmbedder` | Python-скрипты, тесты |
| Qdrant (порт 6333) | хранилище векторов, collection `amorag` | через AMORAG напрямую не нужен |
| Ollama (порт 11434) | генерация embedding через `nomic-embed-text` | через AMORAG напрямую не нужен |

Поток данных: `текст → Ollama embed → Qdrant upsert/search`.

> Машиночитаемая версия этого справочника: [openapi.yaml](./openapi.yaml) — OpenAPI 3.1, валидирована через `openapi-spec-validator`. Контракты (параметры, возврат, ошибки) описаны в OpenAPI-семантике; поле `x-transports` в каждом operation показывает, через какой интерфейс (MCP / CLI / Python) реально доступна операция.

## Переменные окружения

| Переменная | По умолчанию | Описание |
|---|---|---|
| `QDRANT_URL` | `http://127.0.0.1:6333` | Адрес Qdrant — читается в CLI, MCP-сервере, web-сервере и самом `QdrantStore` (в контейнере: `http://qdrant:6333`) |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Адрес Ollama — читается в `OllamaEmbedder` (в контейнере: `http://ollama:11434`) |
| `AMORAG_COLLECTION` | `amorag` | Имя коллекции — каноническая переменная (резолв в `QdrantStore`: аргумент → `AMORAG_COLLECTION` → `QDRANT_COLLECTION` → `amorag`) |
| `AMORAG_AGENT` | `unknown` | Кто записывает факт (имя агента: `my-agent` / `other-agent` / …) — подставляется в `agent`, если параметр не передан явно. Ставится в env MCP-сервера у каждого клиента |
| `AMORAG_WEB_HOST` / `AMORAG_WEB_PORT` / `AMORAG_WEB_TOKEN` / `AMORAG_WEB_WRITABLE` | `127.0.0.1` / `6480` / — / — | Режимы web-сервера, см. раздел «Веб-интерфейс (HTTP)». Не-localhost (`0.0.0.0`) разрешён только с заданным `AMORAG_WEB_TOKEN` |
| `AMORAG_TG_BOT_TOKEN` / `AMORAG_TG_ALLOWED_IDS` / `AMORAG_TG_WRITABLE` | — / — / — | Бот Telegram: токен бота, chat_id с доступом (через запятую), разрешение записи (`1`). Без токена бот не запускается, с пустым списком — отклоняет всех |
| `AMORAG_TG_AGENT` / `AMORAG_WEB_PUBLIC_URL` | `telegram` / — | Автор записей, созданных из бота; ссылка на веб-интерфейс (кнопка «открыть» в ответах бота) |
| `AMORAG_MEANINGFUL_TAGS` / `AMORAG_JUNK_TAGS` | список тегов / — | Плагин авто-recall: осмысленные и мусорные теги фильтра выдачи |
| `AMORAG_RECALL_DISABLED` | — | Плагин авто-recall: `1` отключает подмешивание фактов на сессию |

Адреса на этом же компьютере (`127.0.0.0/8`, `localhost`, `::1`) обслуживаются без
прокси: системный прокси и переменные `http_proxy` / `https_proxy` не применяются
к локальным Qdrant и Ollama ни в пакете, ни в плагине. Для внешних адресов прокси
работают как обычно.

> `OllamaEmbedder` читает `OLLAMA_URL` из env (см. таблицу env выше); модель и
> размерность — параметры конструктора. Переопределение из кода:
> `QdrantStore(embedder=OllamaEmbedder(model=..., base_url=...))`.

## 1. MCP-сервер (для других агентов)

Запуск: `amorag-mcp` (stdio transport). Регистрация в клиенте — см. [INSTALL_MCP.md](./INSTALL_MCP.md). **5 tools.**

### `add_fact(text: str, tag: str = "", tags: list = None, agent: str = "", fact_id: str = "") -> str`

`tags` — список тегов (приоритет); одиночный `tag` — для совместимости. Канонично
факт хранит `tags[]`, а `tag` дублирует первый элемент (см. «Мульти-теги» ниже).

Сохраняет один факт. Время ~2 сек (embedding на CPU).

| Параметр | Тип | По умолчанию | Описание |
|---|---|---|---|
| `text` | `str` | — | Текст факта (обязателен, непустой) |
| `tag` | `str` | `"manual"` | Метка для фильтрации/группировки: `rca`, `release`, `env`, `agent-config`, `preference`, … |
| `tags` | `list` | `[]` | Список тегов (приоритет над `tag`) — каноническая форма |
| `agent` | `str` | `""` → env `AMORAG_AGENT` → `unknown` | Кто записал (имя агента: `my-agent` / `other-agent`) |
| `fact_id` | `str` | `""` | id существующего факта — **обновить** его вместо создания дубля (исходный `created_at` сохраняется) |

Возвращает строку `OK id=<uuid>`. `id` — идентификатор точки в Qdrant.

Пример вызова из агента:
```json
{"tool": "add_fact", "arguments": {"text": "2026-11-30: смена модели встраивания требует полной пере-векторизации коллекции", "tag": "rca", "agent": "my-agent"}}
```

### `search_facts(query: str, limit: int = 5) -> str`

Семантический поиск по фактам. Время ~100 мс. **Superseded-факты скрыты** (см. `supersede_fact`).

| Параметр | Тип | По умолчанию | Описание |
|---|---|---|---|
| `query` | `str` | — | Поисковый запрос (естественный язык, русский/английский) |
| `limit` | `int` | `5` | Сколько результатов вернуть (top-K) |

Возвращает многострочный текст, каждая строка:
```
  {score} [{tag}] ({agent}, {дата}) {текст[:300]}
```
Пример: `  0.746 [env] (my-agent, 2026-11-30) смена модели встраивания требует полной пере-векторизации коллекции`.
Пустой результат — строка `(no results)`. У записей без поля `agent` вместо автора и даты показывается `—`.

`score` — косинусная близость (0..1, чем выше тем релевантнее). Практический порог: **> 0.65** — релевантно, **< 0.5** — шум.

### `count_facts() -> str`

Возвращает строку вида `337 facts` — общее количество точек в коллекции (включая superseded; растёт со временем).

### `delete_fact(fact_id: str) -> str`

Полное удаление факта по id. **Только для тестового мусора** — знания не удаляются, а помечаются устаревшими через `supersede_fact` (история сохраняется). Возвращает `DELETED id=<uuid>`.

### `supersede_fact(old_id: str, new_text: str = "", tag: str = "", tags: list = None, agent: str = "") -> str`

`tags` — список тегов факта-замены (приоритет), `tag` — одиночный. Без `new_text`
замена не создаётся и теги не нужны.

Выводит устаревший факт из выдачи поиска: старому ставит `superseded=true` (+ `superseded_by=<new_id>` при замене).

| Параметр | Тип | По умолчанию | Описание |
|---|---|---|---|
| `old_id` | `str` | — | id устаревшего факта |
| `new_text` | `str` | `""` | Текст факта-замены: если задан — создаётся новый факт (`supersedes=old_id`) и связывается со старым; если пуст — старый просто помечается устаревшим |
| `tag` | `str` | `"manual"` | Тег факта-замены |
| `tags` | `list` | `[]` | Список тегов факта-замены (приоритет над `tag`) |
| `agent` | `str` | `""` → env `AMORAG_AGENT` | Кто заменил факт |

Возвращает `SUPERSEDED old=<id> new=<id>` (или без ` new=...` при пометке без замены).

Зачем: append-only «УТОЧНЕНИЕ — запись отменена» не работает — отменённый факт ранжируется выше опровержения и засоряет выдачу. `supersede_fact` заменяет факт, а не ложится рядом.

### Формат возврата — заметка для интеграторов

Все tools возвращают **строку**, а не JSON-объект. Это сознательно: agent читает как текст. Если нужен машиночитаемый формат — используйте Python API.

## 2. CLI

Установка: `pip install -e .[mcp]`. Справка: `amorag --help`.

### `add`

```bash
amorag add "текст факта" [--tag TAG] [--agent AGENT] [--id FACT_ID]
amorag add -                          # читать текст из stdin
echo "факт" | amorag add -
```

| Флаг | По умолчанию | Описание |
|---|---|---|
| `--tag` | `manual` | Тег metadata |
| `--agent` | env `AMORAG_AGENT` → `unknown` | Кто записал (имя агента: `my-agent` / `other-agent`) |
| `--id` | — | id существующего факта — обновить вместо дубля |

Вывод: `OK id=<uuid> tags=<tag1,tag2>` (через запятую). Exit code: `0` успех, `1` пустой факт или текст длиннее 4000 символов.

### `export`

```bash
amorag export backup.jsonl
```

H-09: выгружает ВСЕ факты (включая устаревшие) в JSONL. Первая строка — заголовок `{"_format": "amorag-backup", "version": 1, "count": <N>, "exported_at": <ISO>}`; далее по строке на факт: `{"id", "memory", "payload"}`. Файл пишется атомарно (tmp → rename), в конце печатается строка `sha256: <digest>` — сохраните её для проверки при восстановлении.

### `import`

```bash
amorag import backup.jsonl [--collection имя] [--sha256 <digest>]
```

Restore: id и lifecycle-поля сохраняются, векторы пере-создаются. Файл проверяется целиком
**до первой записи**: заголовок `_format` опознан (неизвестный формат — отказ), версия не новее
поддерживаемой, каждая строка разбирается, число фактов совпадает с заявленным в заголовке
(усечённый файл — отказ). При любой ошибке — exit 1, и в коллекцию не пишется ничего. Запись,
которую не удалось восстановить, — тоже exit 1. `--sha256` сверяет целостность файла до начала
восстановления (несовпадение — отказ без изменений в базе). DR-тесты: `tests/test_disaster_recovery.py`.

### `search`

```bash
amorag search "запрос" [--limit N]
```

| Флаг | По умолчанию | Описание |
|---|---|---|
| `--limit` | `5` | Top-K (зажимается в 1..200) |

Вывод: `  {score} [{tag}] ({agent}, {дата}) {текст[:200]}  (id={uuid})`, или `(no results)`. Superseded скрыты.

### `count`

```bash
amorag count
```

Вывод: `337 facts in collection 'amorag'` (число растёт со временем).

### `delete`

```bash
amorag delete <fact_id>
```

Полное удаление по id (для тестового мусора). Вывод: `DELETED id=<uuid>`.

### `supersede`

```bash
amorag supersede <fact_id> [--text "замена"] [--tag TAG] [--agent AGENT]
```

Помечает факт устаревшим (скрыт из поиска); с `--text` — создаёт замену и связывает их. Вывод: `SUPERSEDED old=<id> new=<id>`.

## 3. Python API

```python
from amorag import QdrantStore
from amorag.embedder import OllamaEmbedder

# search (№7): опциональные фильтры считаются Qdrant'ом
# store.search(query, limit=5, include_superseded=False,
#               status="", tag="", author="")
```

### `QdrantStore`

```python
QdrantStore(
    url: str = "http://127.0.0.1:6333",
    collection: str = "amorag",
    embedder: OllamaEmbedder | None = None,
)
```

Методы:

| Метод | Сигнатура | Возвращает | Описание |
|---|---|---|---|
| `upsert` | `(text: str, payload: dict, point_id: str = None) -> str` | `point_id` (uuid) | Embed + upsert. Автоматически ставит `created_at` (при апдейте по `point_id` сохраняет исходный) и `updated_at` |
| `search` | `(query: str, limit: int = 5, include_superseded: bool = False, status: str = "", tag: str = "", author: str = "") -> list[dict]` | Список payload'ов + `_id` + `_score` | Семантический поиск, cosine. По умолчанию superseded скрыты; фильтры `status`/`tag`/`author` считаются Qdrant'ом (№7) |
| `count_facts` | `(status: str = "", tag: str = "", author: str = "") -> int` | Число фактов по фильтру | Точный count с тем же фильтром, что и list |
| `count` | `() -> int` | Число точек | Точный подсчёт (`exact=True`), включая superseded |
| `delete` | `(point_id: str) -> None` | — | Полное удаление точки (для мусора) |
| `supersede` | `(old_id: str, new_text: str = None, payload: dict = None) -> str \| None` | id замены или `None` | Помечает факт `superseded=True` (+`superseded_by`); с `new_text` — создаёт замену с `supersedes=old_id` |
| `ensure_collection` | `(expected_dim: int = 0) -> None` | — | Создаёт коллекцию если нет; при `expected_dim` сверяет размерность существующей (M-07) |

Пример:
```python
store = QdrantStore()
pid = store.upsert("новый факт", payload={"source": "script", "agent": "my-agent", "tag": "manual"})
hits = store.search("что-то похожее", limit=3)
for h in hits:
    print(h["_score"], h.get("agent"), h["memory"][:100])
# факт устарел — заменить, а не дублировать:
store.supersede(pid, new_text="обновлённый факт", payload={"source": "script", "agent": "my-agent"})
```

### `OllamaEmbedder`

```python
OllamaEmbedder(
    model: str = "nomic-embed-text",
    base_url: str = "http://127.0.0.1:11434",
    dim: int = 768,
)
```

| Метод | Сигнатура | Описание |
|---|---|---|
| `embed` | `(text: str) -> list[float]` | Вектор длиной `dim`. Кидает `ValueError` если Ollama вернул пустой список |
| `embed_batch` | `(texts: list[str]) -> list[list[float]]` | Батч. Кидает `ValueError` если количество не совпало |

## 4. HTTP-эндпоинты инфраструктуры

### Ollama (порт 11434)

```bash
# Список моделей
curl -sS http://127.0.0.1:11434/api/tags

# Генерация embedding
curl -sS http://127.0.0.1:11434/api/embeddings \
  -d '{"model":"nomic-embed-text","prompt":"тест"}'
# → {"embedding": [768 floats], ...}
```

### Qdrant (порты 6333 HTTP / 6334 gRPC)

```bash
# Health
curl -sS http://127.0.0.1:6333/healthz          # → healthz check passed

# Список коллекций
curl -sS http://127.0.0.1:6333/collections

# Количество точек
curl -sS -X POST http://127.0.0.1:6333/collections/amorag/points/count \
  -H 'Content-Type: application/json' -d '{"exact":true}'
```

## 5. Контракты данных

Payload точки в Qdrant:

| Поле | Тип | Описание |
|---|---|---|
| `memory` | `str` | Текст факта (добавляется автоматически) |
| `source` | `str` | `"cli"` / `"mcp"` / `"pytest"` — способ записи |
| `agent` | `str` | Кто записал: имя агента (env `AMORAG_AGENT`); у записей без поля `agent` отсутствует → показывается `—` |
| `tag` | `str` | Метка (`manual`, `rca`, `release`, …) |
| `created_at` | `str` | ISO 8601 UTC, автоматически; сохраняется при апдейте по id |
| `updated_at` | `str` | ISO 8601 UTC, автоматически при каждой записи |
| `superseded` | `bool` | `true` — факт устарел, скрыт из поиска |
| `superseded_by` | `str` | id факта-замены (если замена задана) |
| `supersedes` | `str` | id факта, который этот заменяет |

Response `_score` — косинусная близость `1 - cosine_distance`, диапазон `[0..1]`.

## 6. Ошибки и диагностика

| Симптом | Причина | Что делать |
|---|---|---|
| `Connection refused: 6333` | Qdrant не поднят | `cd /path/to/amorag && docker compose up -d` |
| `Connection refused: 11434` | Ollama не поднят | то же |
| `Model nomic-embed-text not found` | Модель не скачана | `docker exec amorag-ollama ollama pull nomic-embed-text` |
| `ValueError: Ollama embed() returned no embeddings` | Пустой ввод или модель отдала пустой ответ | Проверить `text` на непустоту |
| `error: empty fact` | CLI получил пустой факт | Передать непустой текст |
| `ModuleNotFoundError: mcp` | MCP SDK не установлен | `pip install -e .[mcp]` |
| Вектор неправильной размерности | `dim` не 768 | Проверить модель в `OllamaEmbedder` |

## 7. Интеграция в другие агенты

`amorag-mcp` — stdio-сервер без аргументов. В конфиге клиента нужны полный путь к
нему и переменная `AMORAG_AGENT` (имя агента для поля `agent`). Универсальный пример:

```json
{"mcpServers": {"amorag": {
  "command": "/absolute/path/to/amorag-mcp",
  "env": {"PYTHONPATH": "", "AMORAG_AGENT": "my-agent"}}}}
```

Формат конфига у клиентов различается. Готовые шаблоны под конкретных клиентов,
инструкции для агентов и плагины — в `integrations/` (развёртывание:
`python3 scripts/install_integrations.py`). Пошаговое подключение —
[INSTALL_MCP.md](./INSTALL_MCP.md).

### Авто-подмешивание (плагин авто-recall)

Плагин авто-recall (в `integrations/`) подмешивает
релевантные факты из подсознания в каждый ход. Контракт:

| Метод | Назначение |
|---|---|
| `prefetch(query, session_id="")` | вернуть релевантные факты к запросу; вызывается перед каждым ходом |
| `queue_prefetch(query, session_id="")` | фоновая подготовка выдачи к следующему ходу |
| `recall_status()` | индикатор «сколько фактов подмешано» |
| `get_tool_schemas()` | пустой список: `add_fact`/`search_facts` уже есть через MCP |
| `system_prompt_block()` | пусто: факты идут в сообщение пользователя, не в system prompt |

Фильтры выдачи: score не ниже порога, непустой `agent` либо осмысленный тег,
скрытие устаревших фактов, отсев смысловых дублей. Встроенная память агента при этом
не вытесняется — плагин добавляется рядом с ней. Переменные плагина — `integrations/README.md`.

## Мульти-теги

У факта может быть несколько тегов. Канонично в Qdrant хранится `tags[]` (список),
поле `tag` дублирует первый элемент — обратная совместимость со старыми клиентами.

| Интерфейс | Как задать несколько тегов |
|---|---|
| CLI | `--tag a --tag b` (флаг можно повторять; запятые тоже работают) |
| MCP | `add_fact(tags=["a","b"])` или `add_fact(tag="a")` |
| Web API | поле `tags` в JSON-теле |
| Python | `store.upsert(text, {"tags": ["a","b"], ...})` |

Нормализация — в `QdrantStore.upsert()`: `tags[]` приоритетнее, `tag` всегда
синхронизируется с первым элементом списка.

## Веб-интерфейс (HTTP)

Сервер `amorag-web` (FastAPI, по умолчанию `http://127.0.0.1:6480`).
Запуск: `pip install -e ".[web]"` (из исходников репозитория), затем `amorag-web`.

**Режимы доступа** (взаимоисключаемые):

| Режим | Env | Поведение |
|---|---|---|
| read-only | (ничего) | все мутации возвращают 403 |
| локальная запись | `AMORAG_WEB_WRITABLE=1` | полный доступ без токена, только localhost |
| токен | `AMORAG_WEB_TOKEN=секрет` | полный доступ, каждый запрос требует заголовок `X-Web-Token` |

Прочее: `AMORAG_WEB_HOST` (по умолчанию `127.0.0.1`), `AMORAG_WEB_PORT` (`6480`).

### Эндпоинты

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/meta` | счётчики (все/активные/устаревшие/без тега), теги, авторы, версия, коллекция |
| GET | `/api/facts/count` | число всех записей, включая погашшие: `{count, collection}` |
| GET | `/api/facts` | список/поиск: `q` (семантически), `status` (active/old/untagged/all), `tag`, `author`, `sort` (date_desc/date_asc/tag/author/score), `limit`, `offset`. Фильтры считаются Qdrant'ом (payload-индексы `agent`/`tags`/`superseded`/`created_at`) — при поиске фильтр в самом запросе, «съедания» фильтрами нет. Ответ: `{items: [факт], total, truncated, notice}` — `total` точное число по фильтру (Qdrant count), `truncated` — скан оборвался лимитом страниц. Факт: `id`, `short_id`, `tags[]`, `agent`, `created_at`, `superseded`, `coords {x,y}` (PCA-проекция), `score` (при поиске) |
| POST | `/api/facts` | создать факт: `{text, tags[], author}` |
| GET | `/api/facts/{id}` | один факт; идентификатор, который не может быть точкой (не UUID), — тоже 404 |
| PUT | `/api/facts/{id}` | редактировать: `{text, tags[], author}` — мержится в payload без потери agent/superseded |
| POST | `/api/facts/{id}/supersede` | заменить факт новым: `{text, tag, author}` — старый помечается `superseded`, создаётся запись-замена. Повтор с теми же данными нового факта не создаёт (идемпотентно); с пустым `text` старый только гаснет, замены нет |
| DELETE | `/api/facts/{id}` | удалить навсегда |
| POST | `/api/facts/bulk-tag` | массово теги: `{ids[], mode: replace/add/remove, tag}` |
| POST | `/api/facts/bulk-author` | массово автор |
| POST | `/api/facts/bulk-delete` | массово удалить |
| GET | `/api/graph` | все факты для canvas-графа: `{nodes: [{id, tags[], agent, created_at, superseded, preview, sx, sy}], tags: {тег: количество}, truncated}` — `sx/sy` готовая PCA-проекция (кэш 60с). Клиентская раскладка кластеров — пространственная сетка (`graph-layout.js`), без попарного перебора |
| GET | `/`, `/classic`, `/graph` | страницы интерфейса: список с панелью деталей, классический вид, граф |

Ограничения ввода: текст ≤ 4000 символов, автор — `\w .'-` 2–40 симв., тег ≤ 64
символа, максимум 8 тегов на факт. Страницы отдаются с `Cache-Control: no-store`.

Защитные заголовки есть на каждом ответе — страницах, API, статике и ошибках,
включая ответ 500 на внутренний сбой: `Content-Security-Policy` разрешает
только ресурсы этого же сервера (внешний скрипт, стиль, изображение или
сетевой запрос браузер блокирует), `X-Content-Type-Options: nosniff`,
`X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`. Политика
разрешает встроенные скрипты и стили страниц (`'unsafe-inline'`), поэтому это
дополнительный слой защиты, а не замена экранированию данных. Встроенные
страницы документации FastAPI (`/docs`, `/redoc`, `/openapi.json`) выключены:
они открывались без токена. Описание ручек — в этом файле, схема —
`docs/openapi.yaml` в репозитории.
