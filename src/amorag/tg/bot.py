"""Telegram-бот подсознания: меню, списки, карточка записи и поиск — богатые сообщения.

Экран рисуется одним богатым сообщением (таблицы и кнопки прямо в тексте) и
перерисовывается редактированием того же сообщения — состояние (фильтры, страница,
подтверждение, ожидание ввода) хранится per-chat. Назад и меню — клавиатура под
сообщением. Текстовое сообщение без активного действия = семантический поиск.
Право на запись — AMORAG_TG_WRITABLE, доступ — AMORAG_TG_ALLOWED_IDS.
"""
import asyncio
import logging
import os
import re
from dataclasses import dataclass

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichMessage,
    InputRichMessageMedia,
    Message,
)

log = logging.getLogger("amorag.tg")

PAGE_SIZE = 5
SEARCH_LIMIT = 5
TAGS_PER_PAGE = 16
PREVIEW_CUT = 90
LONG_QUOTE = 700  # длиннее — цитата сворачивается
DOC_LIMIT = 30_000  # запас до лимита богатого сообщения (32 768 символов)
NO_AUTHOR = "—"  # ключ записей без автора (имя кнопки в списке авторов)
NO_AUTHOR_LABEL = "Без автора"  # подпись кнопки и заголовок списка
CALLBACK_MAX = 64  # байт — лимит Bot API на данные кнопки; длиннее — сервер отвергает всё сообщение
HEADER_IMAGE = os.path.join(os.path.dirname(__file__), "assets", "header.png")

DEFAULT_MEANINGFUL_TAGS = (
    "env", "gotcha", "preference", "release", "decision",
    "rca", "rule", "precedent", "idea", "event",
)
DEFAULT_JUNK_TAGS = ("test", "test-parallel", "mcp-test", "mcp-shared-memory", "amorag-shared")


def _tags_from_env(var: str, default) -> frozenset:
    """Список тегов из env (через запятую). Env задаёт полный список: пусто — дефолт."""
    raw = os.environ.get(var, "").strip()
    if not raw:
        return frozenset(default)
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


MEANINGFUL_TAGS = _tags_from_env("AMORAG_MEANINGFUL_TAGS", DEFAULT_MEANINGFUL_TAGS)
JUNK_TAGS = _tags_from_env("AMORAG_JUNK_TAGS", DEFAULT_JUNK_TAGS)


@dataclass
class TgConfig:
    token: str
    allowed_ids: frozenset
    writable: bool
    web_public_url: str
    agent: str


def load_config() -> TgConfig:
    token = os.environ.get("AMORAG_TG_BOT_TOKEN", "").strip()
    ids_raw = os.environ.get("AMORAG_TG_ALLOWED_IDS", "").strip()
    allowed = frozenset(s.strip() for s in ids_raw.replace(" ", "").split(",") if s.strip())
    return TgConfig(
        token=token,
        allowed_ids=allowed,
        writable=os.environ.get("AMORAG_TG_WRITABLE", "").strip() == "1",
        web_public_url=os.environ.get("AMORAG_WEB_PUBLIC_URL", "").rstrip("/"),
        agent=os.environ.get("AMORAG_TG_AGENT") or "telegram",
    )


def is_allowed(user_id: int, cfg: TgConfig) -> bool:
    """Доступ: только user_id из allowlist; пустой allowlist — никого не пускать."""
    return str(user_id) in cfg.allowed_ids


def esc(s) -> str:
    """Экранирование для HTML-текста и богатого сообщения — одно на оба режима."""
    return resc(s)


def tags_of(item: dict) -> list[str]:
    return item.get("tags") or ([item["tag"]] if item.get("tag") else [])


def _split_tags(text: str, default: str) -> tuple[str, list[str]]:
    """#слова в тексте → теги (без решётки, lower); без тегов — default."""
    tags = [w[1:].lower() for w in text.split() if w.startswith("#") and len(w) > 1]
    return text, tags or [default]


class BotState:
    """Состояние диалогов по (chat_id, user_id) — M-09: в групповом чате pending
    одного пользователя не должен перехватывать сообщение другого."""

    def __init__(self):
        self.chats: dict[str, dict] = {}

    @staticmethod
    def key(chat_id, user_id=None) -> str:
        base = str(chat_id)
        return f"{base}:{user_id}" if user_id is not None else base

    def get(self, chat_id, user_id=None) -> dict:
        return self.chats.setdefault(self.key(chat_id, user_id), {
            "filters": {"status": "active", "tag": "", "author": "", "query": "", "title": ""},
            "page": 0,
            "pending": None,  # {"kind": "idea"|"fact"|"edit"|"super", "id": ...}
        })

    def reset_pending(self, chat_id, user_id=None) -> None:
        self.get(chat_id, user_id)["pending"] = None


# ── разметка богатого сообщения ──────────────────────────────────────────────────

_ESC = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})


def resc(s) -> str:
    """Экранирование для богатого сообщения (то же, что генератор макета)."""
    return str(s or "").translate(_ESC)


def one(s) -> str:
    return " ".join(str(s or "").split())


def para(s) -> str:
    """Текст с переносами строк: сервер богатых сообщений схлопывает сырые \\n, но принимает <br>."""
    return resc(re.sub(r"\r\n?", "\n", str(s or ""))).replace("\n", "<br>")


def preview(text: str, limit: int = PREVIEW_CUT) -> str:
    """Начало записи одной строкой. Отрез по границе слова — многоточие вплотную к слову;
    отрез внутри длинного слова — с пробелом, чтобы многоточие не сливалось с последней буквой."""
    t = one(text)
    if len(t) <= limit:
        return resc(t)
    head = t[:limit]
    space = head.rfind(" ")
    return resc(head[:space] + "…") if space > limit * 0.6 else resc(head + " …")


def btn(text: str, act: str, style: str = "link") -> str:
    """Кнопка прямо в тексте: нажатие уходит боту как callback, экран перерисовывается.
    Не помещающиеся в лимит данные кнопки Telegram не примет — тогда остаётся простой текст."""
    if len(act.encode("utf-8")) > CALLBACK_MAX:
        return resc(text)
    return f'<tg-button type="callback_data" style="{style}" data="{resc(act)}">{text}</tg-button>'


def link_btn(text: str, url: str) -> str:
    return f'<tg-button type="url" url="{resc(url)}">{text}</tg-button>'


def row(*buttons: str, align: str = "left") -> str:
    return f'<tg-button-row align="{align}">' + " ".join(buttons) + "</tg-button-row>"


def kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def markup(rows) -> InlineKeyboardMarkup | None:
    """Клавиатура под сообщением или None, когда экран обходится кнопками в тексте
    (меню, подтверждение удаления). kb(None) невозможен — разметка требует список."""
    return kb(rows) if rows else None


def B(text: str, act: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=act)


def rich(text: str, header: bool = False) -> InputRichMessage:
    """Богатое сообщение: документ `text` и (только в меню) шапка AMORAG."""
    media = None
    if header:
        with open(HEADER_IMAGE, "rb") as f:
            png = BufferedInputFile(f.read(), "header.png")
        media = [InputRichMessageMedia(id="header", media=InputMediaPhoto(media=png))]
    return InputRichMessage(html=text, skip_entity_detection=True, media=media)


def fact_view(item: dict) -> dict:
    """Запись хранилища → плоское представление, с которым работают экраны."""
    fid = str(item.get("_id") or item.get("id") or "")
    created = str(item.get("created_at") or "")
    return {
        "id": fid,
        "text": str(item.get("memory") or item.get("text") or ""),
        "tags": [str(t) for t in tags_of(item)],
        "agent": str(item.get("agent") or ""),
        "date": created[:10],
        "created": created,
        "old": bool(item.get("superseded")),
        "score": item.get("_score"),
    }


def _page_bounds(total: int, page, per: int) -> tuple[int, int]:
    pages = max(1, (total + per - 1) // per)
    return max(0, min(int(page or 0), pages - 1)), pages


def tag_links(tags: list[str]) -> str:
    return " ".join(btn("#" + resc(t), f"tagview:{t}:0") for t in tags)


def author_link(agent: str) -> str:
    return btn(resc(agent), f"authorview:{agent}:0") if agent else "—"


def meta_inline(f: dict, extra: str = "") -> str:
    return (f"<i>{tag_links(f['tags']) or 'без тега'}<br>{author_link(f['agent'])} · "
            f"{resc(f['date']) or '—'}{' · устаревший' if f['old'] else ''}{extra}</i>")


def actions(fid: str) -> list[str]:
    return [btn("✏️ Править", f"edit:{fid}"), btn("🔁 Заменить", f"super:{fid}"),
            btn("🗑 Удалить", f"del:{fid}", "danger")]


def web_button(fid: str, base: str) -> str:
    """Ссылка на запись в веб-интерфейсе — появляется только когда адрес веб-интерфейса задан."""
    return link_btn("🔗 Открыть в web", f"{base}/#{fid}")


def confirm_row(fid: str) -> str:
    return (f"<p>Удалить запись <code>{resc(fid[:8])}</code>?</p>"
            + row(btn("🗑 Да, удалить", f"delok:{fid}", "danger"), btn("Отмена", "cancel:0")))


def pager_buttons(page: int, pages: int, act, hide_single: bool = False) -> str:
    if hide_single and pages <= 1:
        return ""
    bs = []
    if page > 0:
        bs.append(btn("←", act(page - 1)))
    bs.append(btn(f"{page + 1}/{pages}", "noop:0"))
    if page < pages - 1:
        bs.append(btn("→", act(page + 1)))
    return row(*bs, align="center")


def list_rows(items: list[dict], first_no: int, writable: bool, mark: str = "",
               extra=None) -> str:
    rows = []
    for i, f in enumerate(items, start=first_no):
        head = "<b>▶ </b>" if mark and f["id"] == mark else ""
        tail = extra(f) if extra else ""
        rows.append(
            f'<tr><td align="center" valign="top">{btn(str(i), "full:" + f["id"], "primary")}</td>'
            f'<td valign="top">{head}{preview(f["text"])}<br>{meta_inline(f, tail)}</td></tr>')
        if writable:  # кнопки строкой под записью — отдельный столбец не нужен
            rows.append(f'<tr><td colspan="2">{" ".join(actions(f["id"]))}</td></tr>')
    return "".join(rows)


STATUS_LABELS = {"all": "Все", "active": "Активные", "old": "Устаревшие", "untagged": "Без тега"}


def doc_menu(counts: dict, writable: bool) -> str:
    return ('<img src="tg://photo?id=header" alt="AMORAG · Lord of the Lore"/>'
            f'<table compact><tr><th>Активных</th><th>Устаревших</th><th>Без тега</th></tr>'
            f'<tr><td align="center">{int(counts.get("active", 0))}</td>'
            f'<td align="center">{int(counts.get("old", 0))}</td>'
            f'<td align="center">{int(counts.get("untagged", 0))}</td></tr></table>'
            + row(btn("🔍 Факты", "view:facts:0", "primary"), btn("🏷 Теги", "view:tags:0", "primary"))
            + row(btn("👤 Авторы", "view:authors:0", "primary"), btn("📊 Статистика", "view:stats:0", "primary"))
            + (row(btn("💡 Идея", "ask:idea", "success"), btn("📌 Факт", "ask:fact", "success")) if writable else "")
            + "<footer>Любое сообщение — поиск по смыслу.</footer>")


def doc_facts(facts: list[dict], st: dict, writable: bool) -> str:
    page, pages = _page_bounds(len(facts), st.get("page"), PAGE_SIZE)
    st["page"] = page  # страница за пределами списка — показывается последняя; состояние равно экрану
    chunk = facts[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    status = st["filters"].get("status", "active")
    title = st["filters"].get("title") or STATUS_LABELS.get(status, "Факты")
    parts = [f"<h4>{resc(title)} · {len(facts)}</h4>"]
    confirm = st.get("confirm")
    cf = next((f for f in facts if f["id"] == confirm), None) if confirm else None
    if cf:  # подтверждение удаления — сразу под заголовком: видно без прокрутки списка
        parts.append(confirm_row(cf["id"]))
    if chunk:
        rows = list_rows(chunk, page * PAGE_SIZE + 1, writable, mark=cf["id"] if cf else "")
        parts.append(f'<table bordered striped compact><tr><th>№</th><th>Запись</th></tr>{rows}</table>')
    else:
        parts.append("<p>В этом разделе записей нет.</p>")
    parts.append(row(*(btn(label, "flt:" + key, "primary" if key == status else "link")
                       for key, label in STATUS_LABELS.items())))
    parts.append(pager_buttons(page, pages, lambda n: f"page:{n}"))
    return "".join(parts)


def doc_tags(entries: list[tuple[str, int]], page) -> str:
    page, pages = _page_bounds(len(entries), page, TAGS_PER_PAGE)
    chunk = entries[page * TAGS_PER_PAGE:(page + 1) * TAGS_PER_PAGE]
    out = f"<h4>🏷 Теги ({len(entries)})</h4>"
    if not chunk:
        return out + "<p>Тегов пока нет.</p>"
    rows = "".join(
        f'<tr><td align="center">{i}</td><td>{btn("#" + resc(t), f"tagview:{t}:0")}</td>'
        f'<td align="center">{n}</td></tr>'
        for i, (t, n) in enumerate(chunk, start=page * TAGS_PER_PAGE + 1))
    return (out + f'<table bordered striped compact><tr><th>№</th><th>Тег</th><th>Записей</th></tr>{rows}</table>'
            + pager_buttons(page, pages, lambda n: f"view:tags:{n}"))


def doc_authors(entries: list[tuple[str, int]], page) -> str:
    """Авторы одним списком (в утверждённом макете — без постраничной навигации);
    пейджер появляется, только когда авторов больше страницы."""
    page, pages = _page_bounds(len(entries), page, TAGS_PER_PAGE)
    chunk = entries[page * TAGS_PER_PAGE:(page + 1) * TAGS_PER_PAGE]
    out = f"<h4>👤 Авторы ({len(entries)})</h4>"
    if not chunk:
        return out + "<p>Авторов пока нет.</p>"
    rows = "".join(
        f'<tr><td align="center">{i}</td><td>'
        f'{btn(NO_AUTHOR_LABEL if a == NO_AUTHOR else resc(a), f"authorview:{a}:0")}</td>'
        f'<td align="center">{n}</td></tr>'
        for i, (a, n) in enumerate(chunk, start=page * TAGS_PER_PAGE + 1))
    return (out + f'<table bordered striped compact><tr><th>№</th><th>Автор</th><th>Записей</th></tr>{rows}</table>'
            + pager_buttons(page, pages, lambda n: f"view:authors:{n}", hide_single=True))


def doc_stats(counts: dict) -> str:
    return ("<h4>📊 Подсознание</h4>"
            '<table compact><tr><td>Всего</td><td align="center">' + str(int(counts.get("all", 0))) + "</td></tr>"
            '<tr><td>Активных</td><td align="center">' + str(int(counts.get("active", 0))) + "</td></tr>"
            '<tr><td>Устаревших</td><td align="center">' + str(int(counts.get("old", 0))) + "</td></tr>"
            '<tr><td>Без тега</td><td align="center">' + str(int(counts.get("untagged", 0))) + "</td></tr></table>")


def doc_detail(f: dict, st: dict, writable: bool, web_public_url: str) -> str:
    text = str(f.get("text") or "")
    tags = tag_links(f["tags"]) or "без тега"
    agent = author_link(f["agent"])
    state = "устаревший" if f["old"] else "действующий"
    # Длинная цитата свёрнута, пока её не раскрыли: Telegram сворачивает expandable-цитату
    # сам и разворачивает по нажатию; кнопка «полностью» закрепляет раскрытие в состоянии.
    fold = len(text) > LONG_QUOTE and not st.get("expanded")
    parts = [
        f'<h4>Запись <code>{resc(f["id"][:8])}</code></h4>',
        f'<table compact><tr><td>Теги</td><td>{tags}</td></tr>'
        f'<tr><td>Автор</td><td>{agent}</td></tr>'
        f'<tr><td>Дата</td><td>{resc(f["date"]) or "—"}</td></tr>'
        f'<tr><td>Состояние</td><td>{state}</td></tr></table>',
    ]
    tail = ""
    if st.get("confirm") == f["id"]:
        tail = confirm_row(f["id"])
    else:
        # При записи «только чтение» остаются ссылки на теги и автора; ссылка на веб-интерфейс — при заданном адресе
        if writable:
            tail += row(*actions(f["id"]))
        if web_public_url:
            tail += row(web_button(f["id"], web_public_url))
    quote = para(text)
    if len(quote) + len("".join(parts)) + len(tail) > DOC_LIMIT:
        # Богатое сообщение ограничено по длине: цитату сокращаем до места, которое осталось.
        # Режем исходный текст, а не разметку (иначе разрежем экранирование), и меряем готовую
        # разметку: экранирование и переносы строк её удлиняют.
        room = DOC_LIMIT - len("".join(parts)) - len(tail) - len('<blockquote expandable></blockquote>') - 1
        head = clipped(text, room)
        cut = head.rfind("\n")
        quote = para(head[:cut] if cut > 0 else head) + "…"
        fold = True
    parts.append(f'<blockquote{" expandable" if fold else ""}>{quote}</blockquote>')
    parts.append(tail)
    return "".join(parts)


def clipped(text: str, room: int) -> str:
    """Самый длинный префикс `text`, который после экранирования и переносов строк занимает не больше `room` символов."""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(para(text[:mid])) <= room:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo]


def doc_search(hits: list[dict], writable: bool, web_public_url: str, confirm: str = "") -> str:
    if not hits:
        return f"<p>{NOTHING_FOUND}</p>"
    def extra(f: dict) -> str:
        out = f" · <b>{float(f.get('score') or 0):.2f}</b>" if f.get("score") is not None else ""
        if web_public_url:
            out += " · " + web_button(f["id"], web_public_url)
        return out
    cf = next((h for h in hits if h["id"] == confirm), None) if confirm else None
    parts = [f"<h4>Найдено: {len(hits)}</h4>"]
    if cf:  # подтверждение удаления — сразу под заголовком, как в списке фактов
        parts.append(confirm_row(cf["id"]))
    parts.append(f'<table bordered striped compact><tr><th>№</th><th>Запись</th></tr>'
                 f'{list_rows(hits, 1, writable, mark=cf["id"] if cf else "", extra=extra)}</table>')
    return "".join(parts)


# ── переходы состояния ───────────────────────────────────────────────────────────

def apply_action(st: dict, act: str) -> str:
    """Перевести состояние по нажатой кнопке. Возвращает исход для обработчика:

    "redraw"  — перерисовать экран;  "confirm" — то же, с уведомлением о подтверждении;
    "prompt"  — пригласить к вводу;  "delete" — удалить запись и заменить экран отчётом;
    "noop"    — ничего не делать.

    Ожидание ввода (pending) закрывают только «Меню», «Отмена» и удаление записи —
    остальные кнопки экрана его не трогают: приглашение остаётся в силе.
    """
    cmd, _, arg = act.partition(":")
    if cmd == "delok":
        return "delete"
    if cmd in ("noop", "web"):
        return "noop"
    if st.get("menu") != "detail":
        st["expanded"] = False
    if cmd == "menu":
        st.update(menu="menu", confirm=None, pending=None)
        return "redraw"
    if cmd == "view":
        st.update(menu="stats" if arg.startswith("stats") else arg.partition(":")[0],
                  page=_to_int(arg.partition(":")[2]), confirm=None, expanded=False)
        return "redraw"
    if cmd == "flt":
        st["filters"].update(status=arg if arg in STATUS_LABELS else "active")  # тег/автор сохраняются
        st.update(menu="facts", page=0, confirm=None, expanded=False)
        return "redraw"
    if cmd == "page":
        st["page"] = _to_int(arg)
        return "redraw"
    if cmd in ("tagview", "authorview"):
        key = arg.rpartition(":")[0]
        if cmd == "tagview":
            st["filters"] = {"tag": key, "author": "", "status": "all", "query": "", "title": "#" + key}
        else:
            st["filters"] = {"author": key, "tag": "", "status": "all", "query": "",
                             "title": NO_AUTHOR_LABEL if key == NO_AUTHOR else "@" + key}
        st.update(menu="facts", page=0, confirm=None, expanded=False)
        return "redraw"
    if cmd == "full":
        if st.get("menu") == "detail" and st.get("pid") == arg:
            st["expanded"] = True
        else:
            st["back"] = "search" if st.get("menu") == "search" else "facts"
            st.update(menu="detail", pid=arg, confirm=None, expanded=False)
        return "redraw"
    if cmd == "back":
        back = st.get("back") or "facts"
        st["menu"] = "facts" if back == "search" and not st.get("hits") else back
        return "redraw"
    if cmd == "del":
        st["confirm"] = arg
        return "confirm"
    if cmd == "cancel":
        st.update(confirm=None, pending=None)
        return "redraw"
    if cmd in ("edit", "super"):
        st["pending"] = {"kind": cmd, "id": arg}
        return "prompt"
    if cmd == "ask":
        st["pending"] = {"kind": arg, "id": ""}
        return "prompt"
    return "noop"


def _to_int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


PROMPTS = {
    "idea": "💡 Пришли текст идеи. #слова в тексте станут тегами.",
    "fact": "📌 Пришли текст факта. #слова в тексте станут тегами.",
    "edit": "✏️ Правка <code>{id}</code>: пришли новый текст (теги и автор сохранятся).",
    "super": "🔁 Замена <code>{id}</code>: пришли новый текст — создастся замена, старый факт скроется из выдачи.",
}
WRITE_ACTS = {"edit": "Правка выключена (AMORAG_TG_WRITABLE)", "super": "Замена выключена (AMORAG_TG_WRITABLE)",
              "del": "Удаление выключено (AMORAG_TG_WRITABLE)", "delok": "Удаление выключено (AMORAG_TG_WRITABLE)",
              "ask": "Запись выключена (AMORAG_TG_WRITABLE)"}


def prompt_kb() -> list[list[InlineKeyboardButton]]:
    """Клавиатура под приглашением прислать текст."""
    return [[B("✖️ Отмена", "cancel:0")]]


NOTHING_FOUND = "Ничего не найдено."


def deleted_text(fid: str) -> str:
    """Отчёт об удалении — отдельным экраном вместо документа записи."""
    return f"✅ Удалено <code>{esc(fid[:8])}</code>"


def keyboard_for(st: dict) -> list[list[InlineKeyboardButton]] | None:
    """Клавиатура под сообщением: навигация текущего экрана; экран без неё — None."""
    if st.get("confirm"):
        return None  # подтверждение удаления — кнопками в тексте
    menu = st.get("menu")
    if menu == "detail":
        return [[B("⬅️ Назад", "back:0"), B("Меню", "menu:0")]]
    if menu in ("facts", "tags", "authors", "stats", "deleted"):
        return [[B("⬅️ Меню", "menu:0")]]
    if menu == "search":
        return [[B("🏷 Теги", "view:tags:0"), B("📊 Статистика", "view:stats:0")],
                [B("⬅️ Меню", "menu:0")]]
    return None  # меню: все кнопки в тексте


def build_views(store, cfg: TgConfig):
    """Фабрика экранов. Каждый экран возвращает (разметка, клавиатура, нужна ли шапка)."""
    keys = ("menu", "facts", "tags", "authors", "stats", "detail", "search")

    def _all() -> list[dict]:
        items, offset = [], None
        while True:
            page_items, offset = store.scroll_facts(limit=256, offset=offset, include_superseded=True)
            items.extend(page_items)
            if offset is None or not page_items:
                break
        facts = [fact_view(i) for i in items]
        # как в веб-интерфейсе и в макете: свежие первыми, записи одного дня — в порядке хранилища
        facts.sort(key=lambda f: f["created"], reverse=True)
        return facts

    def _counts(facts: list[dict]) -> dict:
        """Активные/устаревшие/без тега — считаются по записям (store.count() даёт только общее число)."""
        active = [f for f in facts if not f["old"]]
        return {"all": len(facts), "active": len(active), "old": len(facts) - len(active),
                "untagged": len([f for f in active if not f["tags"]])}

    def collect(facts: list[dict], filters: dict) -> list[dict]:
        status = filters.get("status", "active")
        if status == "active":
            facts = [f for f in facts if not f["old"]]
        elif status == "old":
            facts = [f for f in facts if f["old"]]
        elif status == "untagged":
            facts = [f for f in facts if not f["tags"]]
        if filters.get("tag"):
            want = filters["tag"].lower()
            facts = [f for f in facts if want in [t.lower() for t in f["tags"]]]
        author = filters.get("author")
        if author == NO_AUTHOR:
            facts = [f for f in facts if not f["agent"]]  # раньше эта кнопка вела на пустой список
        elif author:
            want = author.lower()
            facts = [f for f in facts if f["agent"].lower() == want]
        return facts

    def view_menu(st: dict):
        return doc_menu(_counts(_all()), cfg.writable), None, True

    def view_facts(st: dict):
        facts = collect(_all(), st["filters"])
        if st.get("confirm") and not any(f["id"] == st["confirm"] for f in facts):
            st["confirm"] = None  # запись исчезла — подтверждение больше не показываем
        return doc_facts(facts, st, cfg.writable), markup(keyboard_for(st)), False

    def view_tags(st: dict):
        counts: dict[str, int] = {}
        for f in _all():
            for t in f["tags"]:
                counts[t] = counts.get(t, 0) + 1
        entries = sorted(counts.items(), key=lambda pair: -pair[1])  # равные — в порядке первых упоминаний
        st["page"] = _page_bounds(len(entries), st.get("page"), TAGS_PER_PAGE)[0]  # состояние равно экрану
        return doc_tags(entries, st["page"]), markup(keyboard_for(st)), False

    def view_authors(st: dict):
        counts: dict[str, int] = {}
        for f in _all():
            counts[f["agent"] or NO_AUTHOR] = counts.get(f["agent"] or NO_AUTHOR, 0) + 1
        entries = sorted(counts.items(), key=lambda pair: -pair[1])  # равные — в порядке первых упоминаний
        st["page"] = _page_bounds(len(entries), st.get("page"), TAGS_PER_PAGE)[0]  # состояние равно экрану
        return doc_authors(entries, st["page"]), markup(keyboard_for(st)), False

    def view_stats(st: dict):
        return doc_stats(_counts(_all())), markup(keyboard_for(st)), False

    def view_detail(st: dict):
        item = store.get(st.get("pid")) if st.get("pid") else None
        if not item:
            return ("<p>Запись не найдена. Возможно, удалена.</p>",
                    kb([[B("⬅️ Меню", "menu:0")]]), False)
        return (doc_detail(fact_view(item), st, cfg.writable, cfg.web_public_url),
                markup(keyboard_for(st)), False)

    def view_search(st: dict):
        hits = st.get("hits") or []
        if st.get("confirm") and not any(h["id"] == st["confirm"] for h in hits):
            st["confirm"] = None  # записи нет в выдаче — подтверждение больше не показываем
        return (doc_search(hits, cfg.writable, cfg.web_public_url, st.get("confirm") or ""),
                markup(keyboard_for(st)), False)

    views = {"menu": view_menu, "facts": view_facts, "tags": view_tags, "authors": view_authors,
             "stats": view_stats, "detail": view_detail, "search": view_search}
    assert tuple(views) == keys
    return views


def build_router(store, cfg: TgConfig) -> Router:
    """Роутер с доступом к хранилищу. `store` — QdrantStore или фейк в тестах."""
    r = Router()
    state = BotState()
    views = build_views(store, cfg)

    def allowed_user(c: CallbackQuery) -> bool:
        return c.from_user is not None and is_allowed(c.from_user.id, cfg)

    def allowed(m: Message) -> bool:
        return m.from_user is not None and is_allowed(m.from_user.id, cfg)

    def render(st: dict) -> tuple[str, list | None, bool]:
        """Синхронный рендер экрана по состоянию (обращение к store) — вызывается в to_thread."""
        text, kb_, header = views[st.get("menu") or "facts"](st)
        return text, kb_, header

    async def show(m: Message, st: dict) -> Message:
        """Отправить экран новым сообщением и запомнить его как текущий."""
        text, kb_, header = await asyncio.to_thread(render, st)
        sent = await m.bot.send_rich_message(  # у Message.answer нет rich_message — только у Bot
            chat_id=m.chat.id, message_thread_id=m.message_thread_id,
            rich_message=rich(text, header), reply_markup=kb_)
        st["screen"] = sent.message_id
        return sent

    async def redraw(m: Message, st: dict) -> Message:
        """Перерисовать экран редактированием сообщения `m`; оно становится текущим."""
        text, kb_, header = await asyncio.to_thread(render, st)
        try:
            m = await m.edit_text(rich_message=rich(text, header), reply_markup=kb_)
        except Exception as e:  # noqa: BLE001 — экран не перерисовался, но состояние уже изменено
            if "message is not modified" in str(e):
                log.debug("redraw: контент экрана не изменился")
            else:
                log.warning("redraw: Telegram не принял экран «%s»: %s", st.get("menu"), e)
        st["screen"] = m.message_id
        return m

    @r.callback_query()
    async def on_button(c: CallbackQuery) -> None:
        if not allowed_user(c):
            await c.answer("Нет доступа", show_alert=True)
            return
        act = c.data or ""
        cmd = act.partition(":")[0]
        if cmd in WRITE_ACTS and not cfg.writable:
            await c.answer(WRITE_ACTS[cmd], show_alert=True)
            return
        st = state.get(c.message.chat.id, c.from_user.id)
        fid = act.partition(":")[2]
        if cmd in ("edit", "super") and not await asyncio.to_thread(store.get, fid):
            await c.answer("Факт не найден", show_alert=True)
            return
        outcome = apply_action(st, act)
        if outcome == "noop":
            await c.answer()
            return
        if st.get("prompt") and (outcome == "prompt" or not st.get("pending")):
            # ожидание ввода закрыто (меню, отмена) — приглашение больше не нужно;
            # новое приглашение заменяет прежнее
            await drop_prompt(c.bot, c.message.chat.id, st)
        if outcome == "prompt":
            prompt = PROMPTS.get(st["pending"]["kind"], "Пришли данные.").format(id=esc(fid[:8]))
            sent = await c.message.answer(prompt, parse_mode="HTML", reply_markup=kb(prompt_kb()))
            st["prompt"] = sent.message_id
            await c.answer()
            return
        if outcome == "delete":
            try:
                await asyncio.to_thread(store.delete, fid)
            except Exception as e:  # noqa: BLE001
                await c.answer(f"Не удалось удалить: {e}", show_alert=True)
                return
            st.update(menu="deleted", pending=None, confirm=None)
            await drop_prompt(c.bot, c.message.chat.id, st)
            try:
                await c.message.edit_text(deleted_text(fid), parse_mode="HTML",
                                          reply_markup=markup(keyboard_for(st)))
                st["screen"] = c.message.message_id
            except Exception as e:  # noqa: BLE001 — запись уже удалена, отчёт не критичен
                log.warning("отчёт об удалении не показан: %s", e)
            await c.answer("Удалено")
            return
        if cmd == "cancel" and c.message.message_id != st.get("screen"):
            # «Отмена» в приглашении: документ на экране не менялся — приглашение уже убрано выше
            pass
        else:
            await redraw(c.message, st)
        await c.answer("Подтверди удаление" if outcome == "confirm" else None)

    async def drop_prompt(bot, chat_id, st: dict) -> None:
        pid = st.pop("prompt", None)
        if pid:
            try:
                await bot.delete_message(chat_id, pid)
            except Exception as e:
                log.debug("приглашение %s не удалено: %s", pid, e)

    @r.message(CommandStart())
    async def cmd_start(m: Message) -> None:
        if not allowed(m):
            return
        st = state.get(m.chat.id, m.from_user.id)
        st.update(menu="menu", pending=None, confirm=None)
        await drop_prompt(m.bot, m.chat.id, st)
        await show(m, st)

    @r.message(Command("cancel"))
    async def cmd_cancel(m: Message) -> None:
        if not allowed(m):
            return
        st = state.get(m.chat.id, m.from_user.id)
        had_prompt = bool(st.get("pending") or st.get("prompt"))
        state.reset_pending(m.chat.id, m.from_user.id)
        if had_prompt:
            await drop_prompt(m.bot, m.chat.id, st)
        await m.answer("Действие отменено." if had_prompt else "Отменено.")

    # ── текстовые сообщения: ожидаемое действие (правка, замена, новая запись) или поиск ──
    @r.message(F.text)
    async def on_text(m: Message) -> None:
        if not allowed(m):
            return
        st = state.get(m.chat.id, m.from_user.id)
        text = (m.text or "").strip()
        pending = st.get("pending")
        if not pending:
            hits = [fact_view(h) for h in await asyncio.to_thread(store.search, text, SEARCH_LIMIT)]
            st.update(menu="search", hits=hits, pending=None, confirm=None, back="facts")
            if not hits:  # пустой поиск — обычным текстом, без документа и клавиатуры
                await m.answer(NOTHING_FOUND)
                return
            await show(m, st)
            return
        kind = pending["kind"]

        def _write() -> str:
            if kind in ("idea", "fact"):
                text2, tags = _split_tags(text, kind)
                pid = store.upsert(text2, {"source": "tg", "agent": cfg.agent, "tags": tags})
                return f"✅ Сохранено: <code>{esc(pid[:8])}</code> · #{', #'.join(esc(t) for t in tags)}"
            fid = pending["id"]
            old = store.get(fid) or {}
            if not old:
                return ""
            tags = tags_of(old) or ["fact"]
            if kind == "edit":
                # мердж как в web: правка не теряет автора и lifecycle-поля записи
                payload = {"source": "tg"}
                if old.get("agent"):
                    payload["agent"] = old["agent"]
                for k in ("superseded", "supersedes", "superseded_by", "user_id"):
                    if k in old:
                        payload[k] = old[k]
                store.upsert(text, store.normalize_tags_payload({**payload, "tags": tags}), point_id=fid)
                return f"✅ Обновлён: <code>{esc(fid[:8])}</code>"
            new_id = store.supersede(fid, text, {"source": "tg", "agent": cfg.agent, "tags": tags})
            return f"🔁 Заменён: старый скрыт, новый <code>{esc((new_id or fid)[:8])}</code>"

        msg = await asyncio.to_thread(_write)
        await drop_prompt(m.bot, m.chat.id, st)
        state.reset_pending(m.chat.id, m.from_user.id)
        await m.answer("Факт не найден (уже удалён?)." if msg == "" else msg, parse_mode="HTML")
        # экран перерисовывается, если правка/замена касались открытой записи
        if msg and st.get("screen") and st.get("menu") == "detail" and st.get("pid") == pending["id"]:
            st["pending"] = None
            await refresh_screen(m.bot, m.chat.id, st)

    async def refresh_screen(bot, chat_id, st: dict) -> None:
        text, kb_, header = await asyncio.to_thread(render, st)
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=st["screen"],
                                        rich_message=rich(text, header), reply_markup=kb_)
        except Exception as e:  # noqa: BLE001 — запись уже сохранена, экран не критичен
            if "message is not modified" not in str(e):
                log.warning("refresh_screen: Telegram не принял экран: %s", e)

    return r


def main() -> None:
    from aiogram import Bot, Dispatcher

    from amorag.store import QdrantStore

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = load_config()
    if not cfg.token:
        raise SystemExit("Не задан AMORAG_TG_BOT_TOKEN — бот не запущен.")
    if not cfg.allowed_ids:
        raise SystemExit(
            "Не задан AMORAG_TG_ALLOWED_IDS — бот был бы открыт всем. "
            "Перечисли chat_id через запятую."
        )

    store = QdrantStore()
    # M-07: startup-проверка совместимости размерности embedding с коллекцией
    probe = store.embedder.embed("startup dimension probe")
    store.ensure_collection(expected_dim=len(probe))
    total = store.count()
    log.info(
        "amorag-tg запущен: коллекция=%s фактов=%d "
        "доступ=%s запись=%s polling (порта нет, исходящие к api.telegram.org)",
        store.collection,
        total,
        ",".join(sorted(cfg.allowed_ids)),
        "вкл" if cfg.writable else "выкл",
    )

    dp = Dispatcher()
    dp.include_router(build_router(store, cfg))

    async def run() -> None:
        bot = Bot(token=cfg.token)
        me = await bot.get_me()
        log.info("Telegram-бот @%s (id=%s) на связи, long polling", me.username, me.id)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"])

    asyncio.run(run())


if __name__ == "__main__":
    main()
