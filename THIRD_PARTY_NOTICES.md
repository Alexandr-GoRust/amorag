# Third-party notices

## Lucide icons

Файл `src/amorag/web/static/lucide.min.js` — сборка библиотеки
[Lucide](https://lucide.dev) v0.544.0, распространяемой по ISC License.
Полный текст лицензии ниже (канонический источник — файл `LICENSE`
репозитория Lucide); этот текст включается во все распространяемые
артефакты проекта (sdist и wheel).

> ISC License
>
> Copyright (c) Lucide Contributors
> Copyright (c) for original Feather Icons: Cole Bemis
>
> Permission to use, copy, modify, and/or distribute this software for any
> purpose with or without fee is hereby granted, provided that the above
> copyright notice and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
> WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
> MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY
> SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
> WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION
> OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN
> CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

Заголовок самого файла `lucide.min.js` содержит краткую пометку
(«This source code is licensed under the ISC license») и ссылку на LICENSE
в корне исходного репозитория Lucide — полный текст хранится здесь.

## Остальные зависимости

Прямые зависимости Python перечислены в `pyproject.toml` (раздел
`dependencies` / `[project.optional-dependencies]`); их лицензии — по тексту
соответствующих пакетов. Основные: `qdrant-client` (Apache-2.0),
`ollama` (MIT), `mcp` (MIT), `aiogram` (MIT), `fastapi` (MIT),
`uvicorn` (BSD-3-Clause), `pydantic` (MIT).
