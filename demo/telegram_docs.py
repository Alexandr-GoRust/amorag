"""Документы бота Telegram на демо-архиве — для скриншотов README.

Печатает JSON: экраны меню, списка записей, поиска и записи. Тексты собираются
настоящими функциями бота (amorag.tg.bot) из demo/amorag-demo.jsonl, поэтому
кадры показывают ровно то, что бот отправляет. Хранилище и модель не нужны.

Запуск: python3 demo/telegram_docs.py
"""

import json
import sys
from pathlib import Path

from amorag.tg import bot

DEMO = Path(__file__).resolve().parent / "amorag-demo.jsonl"
WRITABLE = True          # экраны с кнопками правки, замены и удаления
QUERY = "почему сайт был недоступен"
# результаты поиска: начало текста записи → показываемая релевантность (порядок как в выдаче)
SEARCH_HITS = {
    "3 декабря сайт игры": 0.86,
    "С 25 по 26 октября": 0.77,
    "Ночь с 27 на 28 сентября": 0.71,
}
DETAIL_STARTS = "3 декабря сайт игры"


def load():
    """Записи выгрузки в представлении бота; _order — позиция в файле (для устойчивой сортировки)."""
    facts = []
    with open(DEMO, encoding="utf-8") as fh:
        next(fh)  # заголовок выгрузки
        for order, line in enumerate(fh):
            if not line.strip():
                continue
            row = json.loads(line)
            view = bot.fact_view({**row["payload"], "_id": row["id"], "memory": row["memory"]})
            view["_order"] = order
            facts.append(view)
    return facts


def labels(kb):
    """Ряды клавиатуры под сообщением → подписи кнопок."""
    return [[b.text for b in row] for row in kb] if kb else []


def main() -> int:
    facts = load()
    active = sorted((f for f in facts if not f["old"]),
                    key=lambda f: (f["created"], f["_order"]), reverse=True)
    counts = {
        "all": len(facts),
        "active": len(active),
        "old": len(facts) - len(active),
        "untagged": sum(1 for f in facts if not f["tags"]),
    }
    hits = [{**f, "score": score}
            for starts, score in SEARCH_HITS.items()
            for f in (next(x for x in facts if x["text"].startswith(starts)),)]
    detail = next(x for x in facts if x["text"].startswith(DETAIL_STARTS))

    screens = [
        {"id": "menu", "out": "", "kb": [], "doc": bot.doc_menu(counts, WRITABLE)},
        {"id": "facts", "out": "",
         "kb": labels(bot.keyboard_for({"menu": "facts"})),
         "doc": bot.doc_facts(active, {"page": 0, "filters": {"status": "active"}}, WRITABLE)},
        {"id": "search", "out": QUERY,
         "kb": labels(bot.keyboard_for({"menu": "search"})),
         "doc": bot.doc_search(hits, WRITABLE, "")},
        {"id": "detail", "out": "",
         "kb": labels(bot.keyboard_for({"menu": "detail"})),
         "doc": bot.doc_detail(detail, {}, WRITABLE, "")},
    ]
    json.dump(screens, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
