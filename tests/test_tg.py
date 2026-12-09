"""Тесты Telegram-бота — без сети и без Telegram.

Уровни: доступ и разметка (чистые функции), экраны (build_views), переходы
(apply_action), обработчики — настоящий Dispatcher и Bot aiogram с фейковой
сессией: вызовы Bot API записываются в журнал, в Telegram ничего не уходит.
"""
import asyncio
import copy
import importlib
import os
import re
from datetime import UTC, datetime

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, Chat, Message, Update, User

os.environ.setdefault("AMORAG_TG_BOT_TOKEN", "test-token")
os.environ.setdefault("AMORAG_TG_ALLOWED_IDS", "42")

tg = importlib.import_module("amorag.tg.bot")

UID = 42
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def make_cfg(writable=True, web="", allowed=frozenset({"42"})):
    return tg.TgConfig(token="t", allowed_ids=allowed, writable=writable,
                       web_public_url=web, agent="tg")


class FakeStore:
    """Хранилище с контрактом QdrantStore: те же сигнатуры, те же поля выдачи."""

    def __init__(self):
        self.items: dict = {}
        self.seq = 0
        self.fail_delete = False

    def normalize_tags_payload(self, payload):
        p = dict(payload)
        raw = p.get("tags")
        tags = [str(t).strip() for t in raw if str(t).strip()] if isinstance(raw, list) else []
        if not tags and isinstance(p.get("tag"), str) and p["tag"].strip():
            tags = [p["tag"].strip()]
        if tags:
            p["tags"], p["tag"] = tags, tags[0]
        elif "tags" in p:
            p["tags"] = []
        return p

    def upsert(self, text, payload, point_id=None):
        text = (text or "").strip()
        if not text:
            raise ValueError("text: текст факта не может быть пустым")
        old = self.items.get(point_id) if point_id else None
        if old is None:
            self.seq += 1
            point_id = f"id-{self.seq:04d}"
            created = f"2026-06-{self.seq:02d}T00:00:00+00:00"
        else:
            created = old["created_at"]
        # как в QdrantStore: новые поля заменяют прежние целиком — что бот не перенёс, то пропало
        item = self.normalize_tags_payload(dict(payload))
        self.items[point_id] = {**item, "memory": text, "_id": point_id, "created_at": created}
        return point_id

    def supersede(self, old_id, new_text=None, payload=None):
        old = self.items.get(old_id)
        if old is None:
            raise ValueError(f"supersede: факт {old_id} не найден")
        new_id = self.upsert(new_text, payload) if new_text is not None else None
        self.items[old_id] = {**old, "superseded": True, "superseded_by": new_id}
        if new_id:
            self.items[new_id] = {**self.items[new_id], "supersedes": old_id}
        return new_id

    def scroll_facts(self, limit=100, offset=None, include_superseded=False,
                     status="", tag="", author=""):
        keys = [k for k, v in self.items.items() if include_superseded or not v.get("superseded")]
        if offset is not None:
            keys = keys[keys.index(offset) + 1:]
        page = keys[:limit]
        nxt = page[-1] if len(keys) > limit else None
        return [dict(self.items[k]) for k in page], nxt

    def search(self, query, limit=5, include_superseded=False, status="", tag="", author=""):
        q = (query or "").lower()
        hits = [dict(v, _score=round(0.9 - i * 0.1, 3))
                for i, v in enumerate(self.items.values())
                if q in v["memory"].lower() and (include_superseded or not v.get("superseded"))]
        return hits[:limit]

    def get(self, point_id):
        item = self.items.get(point_id)
        return dict(item) if item else None

    def delete(self, point_id):
        if self.fail_delete:
            raise RuntimeError("qdrant недоступен")
        self.items.pop(point_id, None)

    def count(self):
        return len(self.items)

    def seed(self, text, tags=(), agent="", created="2026-01-01T00:00:00+00:00", **extra):
        """Запись, созданная вне бота (веб-интерфейс, CLI), — с заданной датой."""
        self.seq += 1
        pid = f"id-{self.seq:04d}"
        payload = self.normalize_tags_payload({"tags": list(tags), "agent": agent, **extra})
        self.items[pid] = {"memory": text, "_id": pid, "created_at": created, **payload}
        return pid


@pytest.fixture()
def store():
    return FakeStore()


@pytest.fixture()
def seeded():
    """Три записи: свежая с двумя тегами, устаревшая, запись без тега и автора."""
    st = FakeStore()
    st.seed("свежая <b>запись</b>\nвторая строка", tags=["x", "y"], agent="alice",
            created="2026-03-05T10:00:00+00:00")
    st.seed("старая запись", tags=["y"], agent="bob", created="2026-01-01T00:00:00+00:00",
            superseded=True)
    st.seed("запись без тега", agent="", created="2026-02-01T00:00:00+00:00")
    return st


# ── доступ и конфигурация ───────────────────────────────────────────────────────


def test_is_allowed():
    cfg = make_cfg()
    assert tg.is_allowed(42, cfg)
    assert not tg.is_allowed(43, cfg)


def test_is_allowed_empty_list_denies_everyone():
    assert not tg.is_allowed(42, make_cfg(allowed=frozenset()))


def test_split_tags_default():
    assert tg._split_tags("просто текст", "idea") == ("просто текст", ["idea"])


def test_split_tags_hash_tags():
    assert tg._split_tags("придумал фичу #Idea #AMORAG", "fact") == (
        "придумал фичу #Idea #AMORAG", ["idea", "amorag"])


def test_tags_of_both_forms():
    assert tg.tags_of({"tags": ["a"]}) == ["a"]
    assert tg.tags_of({"tag": "b"}) == ["b"]
    assert tg.tags_of({"tags": [], "tag": "b"}) == ["b"]
    assert tg.tags_of({}) == []


# ── разметка ────────────────────────────────────────────────────────────────────


def test_resc_escapes_all_five_characters():
    assert tg.resc('<a href="x">&\'') == "&lt;a href=&quot;x&quot;&gt;&amp;&#39;"
    assert tg.resc(None) == ""
    assert tg.esc("<b>") == "&lt;b&gt;"  # HTML-текст и богатое сообщение — одно экранирование


def test_preview_cuts_at_word_boundary():
    assert tg.preview("короткий текст", limit=20) == "короткий текст"
    assert tg.preview("слово " * 40, limit=20) == "слово слово слово…"
    assert tg.preview("a" * 100, limit=20) == "a" * 20 + " …"


def test_btn_is_a_button_inside_the_text():
    assert tg.btn("текст", "act:1") == '<tg-button type="callback_data" style="link" data="act:1">текст</tg-button>'
    assert 'style="primary"' in tg.btn("✏️", "edit:1", style="primary")


def test_btn_degrades_to_plain_text_when_callback_exceeds_limit():
    # лимит Bot API — 64 байта; кириллица занимает по два
    assert len(("ё" * 32).encode("utf-8")) == tg.CALLBACK_MAX
    assert 'data="' in tg.btn("текст", "ё" * 32)
    assert tg.btn("текст", "ё" * 33) == "текст"


def test_link_btn_escapes_url():
    out = tg.link_btn("Открыть", 'https://a.example/?x=1&y="2"')
    assert out == '<tg-button type="url" url="https://a.example/?x=1&amp;y=&quot;2&quot;">Открыть</tg-button>'


def test_row_joins_buttons():
    assert tg.row("<a>", "<b>") == '<tg-button-row align="left"><a> <b></tg-button-row>'


def test_markup_is_none_without_buttons():
    assert tg.markup([]) is None
    board = tg.markup([[tg.B("x", "menu:0")]])
    assert [(b.text, b.callback_data) for r in board.inline_keyboard for b in r] == [("x", "menu:0")]


def test_rich_carries_header_only_in_menu():
    plain = tg.rich("<p>текст</p>")
    assert plain.html == "<p>текст</p>" and plain.media is None
    assert plain.skip_entity_detection is True
    with_header = tg.rich("<p>текст</p>", header=True)
    media = with_header.media
    assert [m.id for m in media] == ["header"]
    png = media[0].media.media
    assert png.filename == "header.png" and png.data.startswith(b"\x89PNG")
    with open(tg.HEADER_IMAGE, "rb") as f:  # шапка входит в пакет
        assert f.read() == png.data


def test_fact_view_flattens_store_item():
    f = tg.fact_view({"_id": 7, "memory": "текст", "tags": ["a"], "agent": "u",
                      "created_at": "2026-01-02T03:04:05+00:00", "_score": 0.5})
    assert f == {"id": "7", "text": "текст", "tags": ["a"], "agent": "u", "date": "2026-01-02",
                 "created": "2026-01-02T03:04:05+00:00", "old": False, "score": 0.5}
    assert tg.fact_view({"id": "x", "text": "t", "tag": "b", "superseded": True})["old"] is True
    assert tg.fact_view({"id": "x"})["score"] is None


def test_page_bounds_never_point_past_last_page():
    assert tg._page_bounds(0, 5, 5) == (0, 1)
    assert tg._page_bounds(11, 3, 5) == (2, 3)
    assert tg._page_bounds(11, "1", 5) == (1, 3)
    assert tg._page_bounds(11, -2, 5) == (0, 3)


def test_tag_and_author_links_carry_filters():
    assert tg.tag_links(["a", "b"]).count("<tg-button") == 2
    assert 'data="tagview:a:0"' in tg.tag_links(["a", "b"])
    assert 'data="authorview:alice:0"' in tg.author_link("alice")
    assert tg.author_link("") == "—"


def test_bot_state_is_per_chat_and_user():
    st = tg.BotState()
    mine, other = st.get(1, 1), st.get(1, 2)
    assert mine is st.get(1, 1) and other is not mine
    assert mine["pending"] is None and mine["filters"]["status"] == "active"
    mine["pending"] = {"kind": "fact"}
    st.reset_pending(1, 1)
    assert mine["pending"] is None


def test_load_config(monkeypatch):
    monkeypatch.setenv("AMORAG_TG_BOT_TOKEN", " 123:abc ")
    monkeypatch.setenv("AMORAG_TG_ALLOWED_IDS", "42, 43 ,, 42")
    monkeypatch.setenv("AMORAG_TG_WRITABLE", "1")
    monkeypatch.setenv("AMORAG_WEB_PUBLIC_URL", "https://m.example.org/")
    monkeypatch.delenv("AMORAG_TG_AGENT", raising=False)
    cfg = tg.load_config()
    assert cfg == tg.TgConfig(token="123:abc", allowed_ids=frozenset({"42", "43"}), writable=True,
                              web_public_url="https://m.example.org", agent="telegram")
    monkeypatch.setenv("AMORAG_TG_WRITABLE", "true")
    assert tg.load_config().writable is False


def fact(id_="id-0001", text="текст записи", **kw):
    f = {"id": id_, "text": text, "tags": ["x"], "agent": "alice", "date": "2026-01-02",
         "created": "2026-01-02T03:04:05+00:00", "old": False, "score": None}
    f.update(kw)
    return f


# ── экраны: карточка записи и поиск ────────────────────────────────────────────


def test_detail_screen_shows_fields_and_actions():
    html = tg.doc_detail(fact(text="текст <записи>\nвторая строка"), {}, True, "")
    assert html.startswith("<h4>Запись <code>id-0001</code></h4>")
    assert "<tr><td>Теги</td><td>" in html and 'data="tagview:x:0">#x</tg-button></td></tr>' in html
    assert "<tr><td>Автор</td><td>" in html and 'data="authorview:alice:0">alice</tg-button></td></tr>' in html
    assert "<tr><td>Дата</td><td>2026-01-02</td></tr>" in html
    assert "<tr><td>Состояние</td><td>действующий</td></tr>" in html
    assert "<blockquote>текст &lt;записи&gt;<br>вторая строка</blockquote>" in html
    assert html.count("<blockquote>") == 1
    for act in ("edit", "super", "del"):
        assert f'data="{act}:id-0001"' in html


def test_detail_screen_marks_outdated_record():
    assert "<tr><td>Состояние</td><td>устаревший</td></tr>" in tg.doc_detail(fact(old=True), {}, True, "")


def test_detail_screen_read_only_keeps_links_and_adds_web_link():
    html = tg.doc_detail(fact(), {}, False, "https://m.example.org")
    assert 'data="tagview:x:0"' in html and 'data="authorview:alice:0"' in html
    assert 'data="edit:' not in html and 'data="super:' not in html and 'data="del:' not in html
    assert '<tg-button type="url" url="https://m.example.org/#id-0001">' in html


def test_detail_screen_confirmation_replaces_actions():
    html = tg.doc_detail(fact(), {"confirm": "id-0001"}, True, "")
    assert "Удалить запись <code>id-0001</code>?" in html and 'data="delok:id-0001"' in html
    assert 'data="cancel:0"' in html and 'data="edit:' not in html and 'data="del:' not in html


def test_detail_screen_folds_long_quote_until_expanded():
    long_text = "абзац текста\n" * 100  # 1300 знаков — больше LONG_QUOTE
    folded = tg.doc_detail(fact(text=long_text), {}, True, "")
    assert folded.count("<blockquote expandable>") == 1
    assert folded.count("абзац текста") == 100  # текст остался целиком, сворачивает его сам Telegram
    assert tg.doc_detail(fact(text=long_text), {"expanded": True}, True, "").count("<blockquote>") == 1
    assert "<blockquote>" in tg.doc_detail(fact(), {"expanded": True}, True, "")


def test_detail_screen_clips_quote_to_message_limit():
    html = tg.doc_detail(fact(text="<&\n" * 20000), {}, True, "")
    assert len(html) <= tg.DOC_LIMIT
    body = html.split("<blockquote expandable>", 1)[1].rsplit("…</blockquote>", 1)[0]
    assert re.fullmatch(r"(?:&lt;&amp;(?:<br>)?)*", body), "разметка разрезана внутри экранирования"
    assert len(body) > tg.DOC_LIMIT // 2  # сокращение, а не обнуление цитаты


def test_clipped_returns_longest_prefix_that_fits():
    assert tg.clipped("<&\n" * 50, 13) == "<&\n"  # "&lt;&amp;<br>" — ровно 13 знаков
    assert tg.clipped("<&\n" * 50, 12) == "<&"
    assert tg.clipped("<&\n" * 50, 7) == "<"
    assert tg.clipped("abc", 10) == "abc"
    assert tg.clipped("abc", 0) == ""
    text = "<&\nxyz<&"
    for room in range(len(tg.para(text))):
        head = tg.clipped(text, room)
        assert len(tg.para(head)) <= room < len(tg.para(head + text[len(head)]))


def test_search_screen_lists_hits_with_score():
    hits = [fact("id-0001", "текст <записи>", score=0.5), fact("id-0002", "вторая", score=None)]
    html = tg.doc_search(hits, True, "")
    assert html.startswith("<h4>Найдено: 2</h4>")
    assert " · <b>0.50</b>" in html and html.count("<b>0.") == 1
    assert "текст &lt;записи&gt;" in html
    assert 'data="edit:id-0001"' in html and 'data="edit:id-0002"' in html


def test_search_screen_empty_result():
    assert tg.doc_search([], True, "") == "<p>Ничего не найдено.</p>"


def test_search_screen_adds_web_link_per_hit():
    html = tg.doc_search([fact()], False, "https://m.example.org")
    assert '<tg-button type="url" url="https://m.example.org/#id-0001">' in html
    assert 'data="edit:' not in html


def test_search_screen_confirmation_sits_under_heading():
    html = tg.doc_search([fact("id-0001"), fact("id-0002", "вторая")], True, "", confirm="id-0002")
    assert "Удалить запись <code>id-0002</code>?" in html
    assert html.index("Удалить запись") < html.index("<table")
    assert html.count("<b>▶ </b>") == 1 and "<b>▶ </b>вторая" in html


# ── переходы состояния ─────────────────────────────────────────────────────────


def start():
    """Состояние, в котором бот встречает нового пользователя."""
    return tg.BotState().get(1, UID)


def test_menu_button_closes_wait_and_confirmation():
    st = start()
    st.update(menu="detail", confirm="id-0001", pending={"kind": "fact", "id": ""})
    assert tg.apply_action(st, "menu:0") == "redraw"
    assert st["menu"] == "menu" and st["confirm"] is None and st["pending"] is None


def test_view_opens_section_and_its_page():
    st = start()
    for act, menu, page in (("view:facts:0", "facts", 0), ("view:tags:1", "tags", 1),
                            ("view:authors:0", "authors", 0), ("view:stats:0", "stats", 0)):
        assert tg.apply_action(st, act) == "redraw"
        assert (st["menu"], st["page"]) == (menu, page)
    assert tg.apply_action(st, "view:tags:x") == "redraw" and st["page"] == 0


def test_status_filter_keeps_tag_and_author():
    st = start()
    st["filters"].update(tag="x", author="alice")
    assert tg.apply_action(st, "flt:old") == "redraw"
    assert st["filters"] == {"tag": "x", "author": "alice", "status": "old", "query": "", "title": ""}
    assert (st["menu"], st["page"]) == ("facts", 0)
    assert tg.apply_action(st, "flt:unknown") == "redraw" and st["filters"]["status"] == "active"


def test_tag_and_author_buttons_open_filtered_list():
    st = start()
    assert tg.apply_action(st, "tagview:y:0") == "redraw"
    assert st["filters"] == {"tag": "y", "author": "", "status": "all", "query": "", "title": "#y"}
    assert tg.apply_action(st, "authorview:alice:0") == "redraw"
    assert st["filters"] == {"tag": "", "author": "alice", "status": "all", "query": "", "title": "@alice"}
    assert tg.apply_action(st, "authorview:" + tg.NO_AUTHOR + ":0") == "redraw"
    assert st["filters"]["author"] == tg.NO_AUTHOR and st["filters"]["title"] == tg.NO_AUTHOR_LABEL
    assert (st["menu"], st["page"]) == ("facts", 0)


def test_full_opens_record_and_expands_on_second_press():
    st = start()
    assert tg.apply_action(st, "full:id-0001") == "redraw"
    assert (st["menu"], st["pid"], st["back"]) == ("detail", "id-0001", "facts")
    assert tg.apply_action(st, "full:id-0001") == "redraw" and st["expanded"] is True
    st.update(menu="search", hits=[fact()])
    assert tg.apply_action(st, "full:id-0002") == "redraw"
    assert (st["menu"], st["back"], st["expanded"]) == ("detail", "search", False)
    assert tg.apply_action(st, "full:id-0002") == "redraw" and st["expanded"] is True


def test_back_returns_to_list_or_results():
    st = start()
    st.update(menu="detail", back="search")
    assert tg.apply_action(st, "back:0") == "redraw" and st["menu"] == "facts"  # результатов поиска нет
    st.update(menu="detail", back="search", hits=[fact()])
    assert tg.apply_action(st, "back:0") == "redraw" and st["menu"] == "search"
    st.update(menu="detail", back="")
    assert tg.apply_action(st, "back:0") == "redraw" and st["menu"] == "facts"


def test_delete_asks_for_confirmation_and_cancel_resets():
    st = start()
    assert tg.apply_action(st, "del:id-0001") == "confirm" and st["confirm"] == "id-0001"
    assert tg.apply_action(st, "cancel:0") == "redraw"
    assert st["confirm"] is None and st["pending"] is None
    assert tg.apply_action(st, "delok:id-0001") == "delete"


def test_write_buttons_ask_for_text():
    st = start()
    assert tg.apply_action(st, "edit:id-0001") == "prompt" and st["pending"] == {"kind": "edit", "id": "id-0001"}
    assert tg.apply_action(st, "super:id-0001") == "prompt" and st["pending"] == {"kind": "super", "id": "id-0001"}
    assert tg.apply_action(st, "ask:idea") == "prompt" and st["pending"] == {"kind": "idea", "id": ""}


def test_other_buttons_do_not_close_wait_for_text():
    # приглашение остаётся в силе: пользователь может уйти в другой раздел и вернуться
    st = start()
    tg.apply_action(st, "ask:fact")
    for act in ("view:tags:0", "flt:old", "full:id-0001", "back:0", "page:2", "tagview:x:0"):
        assert tg.apply_action(st, act) == "redraw"
        assert st["pending"] == {"kind": "fact", "id": ""}, act


def test_unknown_button_changes_nothing():
    st = start()
    tg.apply_action(st, "nonsense:x")  # первое нажатие лишь заводит ключ свёрнутой цитаты
    before = copy.deepcopy(st)
    assert tg.apply_action(st, "web:0") == "noop" and st == before
    assert tg.apply_action(st, "nonsense:x") == "noop" and st == before


def test_leaving_record_collapses_quote():
    st = start()
    st.update(menu="detail", expanded=True)
    tg.apply_action(st, "view:facts:0")
    assert st["expanded"] is False


def test_keyboard_under_message():
    def datas(st):
        return [b.callback_data for r in (tg.keyboard_for(st) or []) for b in r]

    assert tg.keyboard_for({"menu": "menu"}) is None
    for menu in ("facts", "tags", "authors", "stats", "deleted"):
        assert datas({"menu": menu}) == ["menu:0"], menu
    assert datas({"menu": "detail"}) == ["back:0", "menu:0"]
    assert datas({"menu": "search"}) == ["view:tags:0", "view:stats:0", "menu:0"]
    assert tg.keyboard_for({"menu": "detail", "confirm": "id-0001"}) is None


def test_prompt_keyboard_and_reports():
    assert [(b.text, b.callback_data) for r in tg.prompt_kb() for b in r] == [("✖️ Отмена", "cancel:0")]
    assert tg.deleted_text("id-0001") == "✅ Удалено <code>id-0001</code>"
    assert tg.deleted_text("<x>&" + "y" * 20) == "✅ Удалено <code>&lt;x&gt;&amp;yyyy</code>"


def test_write_acts_cover_every_writing_button():
    assert tg.WRITE_ACTS == {"edit": "Правка выключена (AMORAG_TG_WRITABLE)", "super": "Замена выключена (AMORAG_TG_WRITABLE)",
                             "del": "Удаление выключено (AMORAG_TG_WRITABLE)", "delok": "Удаление выключено (AMORAG_TG_WRITABLE)",
                             "ask": "Запись выключена (AMORAG_TG_WRITABLE)"}


# ── экраны разделов: кнопка → состояние → документ ────────────────────────────


def screen(st, store, cfg=None):
    """Экран для состояния: документ, кнопки под ним и признак шапки."""
    html, board, header = tg.build_views(store, cfg or make_cfg())[st.get("menu") or "menu"](st)
    return html, [b.callback_data for row in (board.inline_keyboard if board else []) for b in row], header


def opened(act, store):
    """Состояние после нажатия кнопки `act` из меню и экран, который бот покажет."""
    st = tg.BotState().get(1, UID)
    assert tg.apply_action(st, act) == "redraw"
    return st, screen(st, store)


def test_menu_shows_counts_and_sections(seeded):
    html, kb_, header = screen(tg.BotState().get(1, UID), seeded)
    assert header is True and kb_ == []  # шапка — только в меню, кнопки — внутри документа
    assert "<th>Активных</th><th>Устаревших</th><th>Без тега</th>" in html
    assert '<td align="center">2</td><td align="center">1</td><td align="center">1</td>' in html
    for data, text in (("view:facts:0", "🔍 Факты"), ("view:tags:0", "🏷 Теги"), ("view:authors:0", "👤 Авторы"),
                       ("view:stats:0", "📊 Статистика"), ("ask:idea", "💡 Идея"), ("ask:fact", "📌 Факт")):
        assert f'data="{data}">{text}</tg-button>' in html, data
    assert html.count("<tg-button ") == 6 and "Любое сообщение — поиск по смыслу." in html


def test_menu_without_write_rights_omits_adding(seeded):
    html, kb_, header = screen(tg.BotState().get(1, UID), seeded, make_cfg(writable=False))
    assert header is True and kb_ == []
    assert html.count("<tg-button ") == 4 and "ask:" not in html


def test_facts_screen_lists_active_records_newest_first(seeded):
    st, (html, kb_, header) = opened("view:facts:0", seeded)
    assert header is False and kb_ == ["menu:0"]
    assert html.startswith("<h4>Активные · 2</h4>")
    assert re.findall(r'data="(full:[^"]+)"', html) == ["full:id-0001", "full:id-0003"]
    assert "свежая &lt;b&gt;запись&lt;/b&gt; вторая строка" in html  # перенос — пробелом, теги текста экранированы
    assert '<tg-button type="callback_data" style="link" data="tagview:x:0">#x</tg-button>' in html
    assert 'data="authorview:alice:0">alice</tg-button> · 2026-03-05</i>' in html  # автор — кнопка-фильтр
    assert "— · 2026-02-01</i>" in html  # записи без автора
    for act in ("edit:id-0001", "super:id-0001", "del:id-0001"):
        assert f'data="{act}">' in html, act
    assert 'style="primary" data="flt:active">Активные</tg-button>' in html
    assert 'style="link" data="flt:old">Устаревшие</tg-button>' in html
    assert 'style="link" data="flt:untagged">Без тега</tg-button>' in html
    assert 'data="noop:0">1/1</tg-button>' in html  # одна страница — номер всё равно показан


def test_facts_screen_filters_by_status_tag_and_author(seeded):
    st, (html, _, header) = opened("flt:old", seeded)
    assert header is False
    assert html.startswith("<h4>Устаревшие · 1</h4>") and "full:id-0002" in html and "устаревший" in html
    tg.apply_action(st, "flt:untagged")
    html = screen(st, seeded)[0]
    assert html.startswith("<h4>Без тега · 1</h4>") and "full:id-0003" in html
    tg.apply_action(st, "flt:all")
    html = screen(st, seeded)[0]
    assert html.startswith("<h4>Все · 3</h4>")
    assert re.findall(r'data="(full:[^"]+)"', html) == ["full:id-0001", "full:id-0003", "full:id-0002"]
    tg.apply_action(st, "tagview:y:0")
    html = screen(st, seeded)[0]
    assert html.startswith("<h4>#y · 2</h4>")  # тег показывает и устаревшие записи: статус сбрасывается на «Все»
    assert re.findall(r'data="(full:[^"]+)"', html) == ["full:id-0001", "full:id-0002"]
    tg.apply_action(st, "authorview:—:0")
    html = screen(st, seeded)[0]
    assert html.startswith("<h4>Без автора · 1</h4>") and "full:id-0003" in html  # раньше кнопка вела на пустой список


def test_facts_screen_offers_no_actions_without_write_rights(seeded):
    st, _ = opened("view:facts:0", seeded)
    html = screen(st, seeded, make_cfg(writable=False))[0]
    assert "full:id-0001" in html and "full:id-0003" in html
    for act in ("edit:", "super:", "del:"):
        assert act not in html, act


def test_tags_and_authors_screens_rank_by_record_count(seeded):
    st, (html, kb_, header) = opened("view:tags:0", seeded)
    assert header is False and kb_ == ["menu:0"]
    assert html.startswith("<h4>🏷 Теги (2)</h4>")
    assert re.findall(r'data="(tagview:[^"]+)">([^<]+)</tg-button></td><td align="center">(\d+)</td>', html) == [
        ("tagview:y:0", "#y", "2"), ("tagview:x:0", "#x", "1")]
    assert 'data="noop:0">1/1</tg-button>' in html
    st, (html, kb_, header) = opened("view:authors:0", seeded)
    assert header is False and kb_ == ["menu:0"]
    assert html.startswith("<h4>👤 Авторы (3)</h4>")
    assert re.findall(r'data="(authorview:[^"]+)">([^<]+)</tg-button></td><td align="center">(\d+)</td>', html) == [
        ("authorview:alice:0", "alice", "1"), ("authorview:—:0", "Без автора", "1"), ("authorview:bob:0", "bob", "1")]


def test_stats_screen_counts(seeded):
    st, (html, kb_, header) = opened("view:stats:0", seeded)
    assert header is False and kb_ == ["menu:0"]
    assert html.startswith("<h4>📊 Подсознание</h4>")
    assert re.findall(r"<td>([^<]+)</td>", html) == ["Всего", "Активных", "Устаревших", "Без тега"]
    assert re.findall(r'<td align="center">(\d+)</td>', html) == ["3", "2", "1", "1"]


def test_detail_screen_says_when_record_is_gone(seeded):
    st, (html, kb_, header) = opened("full:id-0001", seeded)
    assert header is False and kb_ == ["back:0", "menu:0"] and "Запись <code>id-0001</code>" in html
    seeded.delete("id-0001")
    assert screen(st, seeded) == ("<p>Запись не найдена. Возможно, удалена.</p>", ["menu:0"], False)


def test_confirmation_leaves_screen_when_record_leaves_list(seeded):
    st = tg.BotState().get(1, UID)
    tg.apply_action(st, "view:facts:0")
    assert tg.apply_action(st, "del:id-0001") == "confirm" and st["confirm"] == "id-0001"
    assert "Удалить запись <code>id-0001</code>?" in screen(st, seeded)[0]
    tg.apply_action(st, "flt:old")  # записи с этим подтверждением больше нет на экране
    html, _, _ = screen(st, seeded)
    assert "Удалить запись" not in html and st["confirm"] is None


# ── обработчики: настоящий Dispatcher и Bot, сессия без сети ──────────────────


class FakeSession:
    """Сессия Bot API без сети: отвечает на запросы и записывает каждый вызов."""

    def __init__(self):
        self.calls = []

    async def __call__(self, bot, method, timeout=None):
        name = method.__api_method__
        data = method.model_dump(mode="python")
        self.calls.append((name, data))
        if name in ("sendMessage", "sendRichMessage", "editMessageText"):
            return Message(message_id=500 + len(self.calls), date=NOW, chat=Chat(id=UID, type="private"))
        return True

    async def close(self):
        return None


def rig(store, cfg=None):
    """Бот, диспетчер и журнал обращений к Telegram — в Telegram ничего не уходит."""
    session = FakeSession()
    bot = Bot(token="123456:TEST-TOKEN", session=session)
    dp = Dispatcher()
    dp.include_router(tg.build_router(store, cfg or make_cfg()))

    def message(text=None, mid=1, uid=UID):
        return Message(message_id=mid, date=NOW, chat=Chat(id=UID, type="private"),
                       from_user=User(id=uid, is_bot=False, first_name="тест"), text=text)

    async def send(text=None, uid=UID):
        await dp.feed_update(bot, Update(update_id=len(session.calls) + 1, message=message(text, uid=uid)))

    async def press(data, mid=1, uid=UID):
        query = CallbackQuery(id=str(len(session.calls)), from_user=User(id=uid, is_bot=False, first_name="тест"),
                              chat_instance="тест", data=data, message=message(mid=mid))
        await dp.feed_update(bot, Update(update_id=len(session.calls) + 1, callback_query=query))

    return session, send, press, asyncio.run


def names(session):
    """Имена вызовов Telegram по порядку."""
    return [name for name, _ in session.calls]


def keys(data):
    """Кнопки под сообщением: данные каждой кнопки."""
    board = data.get("reply_markup")
    return [b["callback_data"] for row in board["inline_keyboard"] for b in row] if board else []


def alert(session):
    """Текст и признак окна у последнего ответа на нажатие."""
    assert names(session)[-1] == "answerCallbackQuery"
    data = session.calls[-1][1]
    return data.get("text"), bool(data.get("show_alert"))


def test_start_shows_menu_with_header(seeded):
    session, send, press, run = rig(seeded)
    run(send("/start"))
    assert names(session) == ["sendRichMessage"]
    data = session.calls[0][1]
    assert data["chat_id"] == UID and keys(data) == []
    assert [m["id"] for m in data["rich_message"]["media"]] == ["header"]
    assert "🔍 Факты" in data["rich_message"]["html"] and "Любое сообщение — поиск по смыслу." in data["rich_message"]["html"]


def test_section_button_redraws_same_message(seeded):
    session, send, press, run = rig(seeded)
    run(press("view:facts:0", mid=501))
    assert names(session) == ["editMessageText", "answerCallbackQuery"]
    data = session.calls[0][1]
    assert (data["chat_id"], data["message_id"]) == (UID, 501)
    assert "<h4>Активные · 2</h4>" in data["rich_message"]["html"] and keys(data) == ["menu:0"]
    assert not data["rich_message"]["media"]  # шапка — только в меню
    assert alert(session) == (None, False)  # ответ без текста: без «часиков» и без всплывающего окна


def test_stranger_gets_alert_and_no_screen(seeded):
    session, send, press, run = rig(seeded)
    run(press("view:facts:0", uid=99))
    run(send("/start", uid=99))
    run(send("свежая", uid=99))
    run(send("/cancel", uid=99))
    assert names(session) == ["answerCallbackQuery"]  # кнопка, команда, текст и отмена чужого — без единой отправки
    assert alert(session) == ("Нет доступа", True)


def test_write_buttons_refused_without_write_rights(seeded):
    session, send, press, run = rig(seeded, make_cfg(writable=False))
    for act in ("edit:id-0001", "super:id-0001", "del:id-0001", "delok:id-0001", "ask:fact"):
        session.calls.clear()
        run(press(act))
        assert names(session) == ["answerCallbackQuery"], act
        assert alert(session) == (tg.WRITE_ACTS[act.partition(":")[0]], True), act


def test_adding_record_asks_for_text_then_saves_it(store):
    session, send, press, run = rig(store)
    run(press("ask:fact"))
    assert names(session) == ["sendMessage", "answerCallbackQuery"]
    ask = session.calls[0][1]
    assert ask["text"] == "📌 Пришли текст факта. #слова в тексте станут тегами."
    assert keys(ask) == ["cancel:0"]
    run(send("новый факт #idea"))
    assert names(session)[2:] == ["deleteMessage", "sendMessage"]
    assert session.calls[2][1] == {"chat_id": UID, "message_id": 501}  # приглашение убрано
    assert session.calls[3][1]["text"] == "✅ Сохранено: <code>id-0001</code> · #idea"
    saved = store.items["id-0001"]
    assert (saved["memory"], saved["tags"], saved["agent"], saved["source"]) == ("новый факт #idea", ["idea"], "tg", "tg")


def test_cancel_button_closes_prompt_and_discards_next_text(store):
    session, send, press, run = rig(store)
    run(press("ask:idea"))
    run(press("cancel:0", mid=501))  # «Отмена» под приглашением: экран не перерисовывается
    assert names(session)[2:] == ["deleteMessage", "answerCallbackQuery"]
    assert session.calls[2][1]["message_id"] == 501
    run(send("текст, который не должен сохраниться"))
    assert store.items == {}  # приглашение закрыто — текст ушёл в поиск
    assert names(session)[4:] == ["sendMessage"] and session.calls[4][1]["text"] == "Ничего не найдено."


def test_cancel_command_closes_prompt_and_reports_it(store):
    session, send, press, run = rig(store)
    run(press("ask:idea"))
    run(send("/cancel"))
    assert names(session)[2:] == ["deleteMessage", "sendMessage"]
    assert session.calls[3][1]["text"] == "Действие отменено."
    run(send("/cancel"))
    assert names(session)[4:] == ["sendMessage"] and session.calls[4][1]["text"] == "Отменено."


def test_menu_button_removes_prompt_and_returns_to_menu(seeded):
    session, send, press, run = rig(seeded)
    run(send("/start"))  # меню — сообщение 501
    run(press("ask:fact", mid=501))  # приглашение — сообщение 502
    assert names(session)[1:] == ["sendMessage", "answerCallbackQuery"]
    run(press("menu:0", mid=501))  # ушли в меню, не прислав текст
    assert names(session)[3:] == ["deleteMessage", "editMessageText", "answerCallbackQuery"]
    assert session.calls[3][1]["message_id"] == 502  # приглашение убрано
    back = session.calls[4][1]
    assert (back["message_id"], [m["id"] for m in back["rich_message"]["media"]]) == (501, ["header"])
    run(send("текст после ухода в меню"))
    assert len(seeded.items) == 3 and names(session)[-1] == "sendMessage"  # текст ушёл в поиск
    assert session.calls[-1][1]["text"] == "Ничего не найдено."


def test_text_searches_and_shows_hits_in_new_message(seeded):
    session, send, press, run = rig(seeded)
    run(send("свежая"))
    assert names(session) == ["sendRichMessage"]
    data = session.calls[0][1]
    assert "<h4>Найдено: 1</h4>" in data["rich_message"]["html"]
    assert "свежая &lt;b&gt;запись&lt;/b&gt;" in data["rich_message"]["html"]
    assert keys(data) == ["view:tags:0", "view:stats:0", "menu:0"]
    run(send("нет такого текста"))
    assert names(session)[1:] == ["sendMessage"]  # пустой поиск — обычным текстом
    assert session.calls[1][1]["text"] == "Ничего не найдено." and keys(session.calls[1][1]) == []


def test_edit_prompt_rewrites_record_and_refreshes_open_one(seeded):
    session, send, press, run = rig(seeded)
    run(press("full:id-0001", mid=501))  # запись открыта
    run(press("edit:id-0001", mid=501))
    assert names(session)[2:] == ["sendMessage", "answerCallbackQuery"]
    assert keys(session.calls[2][1]) == ["cancel:0"]
    run(send("новый текст записи"))
    assert names(session)[4:] == ["deleteMessage", "sendMessage", "editMessageText"]
    assert session.calls[4][1]["message_id"] == 503  # приглашение убрано
    assert session.calls[5][1]["text"] == "✅ Обновлён: <code>id-0001</code>"
    assert session.calls[6][1]["message_id"] == 501 and "новый текст записи" in session.calls[6][1]["rich_message"]["html"]
    assert keys(session.calls[6][1]) == keys(session.calls[0][1])  # кнопки под записью — те же, что до правки
    saved = seeded.items["id-0001"]
    assert (saved["memory"], saved["agent"], saved["tags"], saved["created_at"]) == (
        "новый текст записи", "alice", ["x", "y"], "2026-03-05T10:00:00+00:00")  # автор, теги и дата сохранены


def test_edit_keeps_record_retired(seeded):
    """Правка устаревшей записи не возвращает её в действующие."""
    session, send, press, run = rig(seeded)
    run(press("edit:id-0002"))
    run(send("новый текст старой записи"))
    assert session.calls[-1][1]["text"] == "✅ Обновлён: <code>id-0002</code>"
    retired = seeded.items["id-0002"]
    assert (retired["superseded"], retired["agent"], retired["tags"]) == (True, "bob", ["y"])


def test_supersede_prompt_hides_old_record_and_reports_new_one(seeded):
    session, send, press, run = rig(seeded)
    run(press("super:id-0001"))
    run(send("замена записи"))
    assert seeded.items["id-0001"]["superseded"] is True
    assert seeded.items["id-0001"]["superseded_by"] == "id-0004"
    assert (seeded.items["id-0004"]["tags"], seeded.items["id-0004"]["supersedes"]) == (["x", "y"], "id-0001")
    assert session.calls[-1][1]["text"] == "🔁 Заменён: старый скрыт, новый <code>id-0004</code>"


def test_edit_prompt_for_missing_record_is_refused(seeded):
    session, send, press, run = rig(seeded)
    for act in ("edit:id-9999", "super:id-9999"):
        session.calls.clear()
        run(press(act))
        assert names(session) == ["answerCallbackQuery"] and alert(session) == ("Факт не найден", True), act


def test_delete_needs_confirmation_and_reports_in_place(seeded):
    session, send, press, run = rig(seeded)
    run(press("del:id-0001", mid=501))
    assert names(session) == ["editMessageText", "answerCallbackQuery"]
    assert "Удалить запись <code>id-0001</code>?" in session.calls[0][1]["rich_message"]["html"]
    assert alert(session) == ("Подтверди удаление", False) and "id-0001" in seeded.items
    run(press("delok:id-0001", mid=501))
    assert names(session)[2:] == ["editMessageText", "answerCallbackQuery"]
    report = session.calls[2][1]
    assert (report["text"], report["message_id"]) == ("✅ Удалено <code>id-0001</code>", 501)
    assert keys(report) == ["menu:0"] and alert(session) == ("Удалено", False)
    assert "id-0001" not in seeded.items


def test_cancel_on_confirmation_keeps_record(seeded):
    session, send, press, run = rig(seeded)
    run(press("del:id-0001", mid=501))
    run(press("cancel:0", mid=501))
    assert names(session)[2:] == ["editMessageText", "answerCallbackQuery"]
    assert "Удалить запись" not in session.calls[2][1]["rich_message"]["html"]
    assert "id-0001" in seeded.items


def test_failed_delete_keeps_record_and_says_why(seeded):
    seeded.fail_delete = True
    session, send, press, run = rig(seeded)
    run(press("delok:id-0001", mid=501))
    assert names(session) == ["answerCallbackQuery"]
    assert alert(session) == ("Не удалось удалить: qdrant недоступен", True) and "id-0001" in seeded.items


# ── конец файла ──
