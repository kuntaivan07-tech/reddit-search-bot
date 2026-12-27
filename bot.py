"""Telegram-бот: пошук по Reddit за запитом у ваших сабредітах.

Запуск:  python bot.py  (спершу налаштуйте .env — див. .env.example)
"""

import asyncio
import html
import logging
import math
import re
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import config
import db
import reddit_api

PAGE_SIZE = 8          # постів на одній сторінці результатів
MAX_POSTS_SAVED = 75   # скільки результатів зберігаємо для гортання кнопками
MESSAGE_LIMIT = 3900   # безпечний ліміт символів на ОДНЕ повідомлення Telegram
HISTORY_BUTTONS = 8    # скільки минулих запитів показувати кнопками
MAX_SUBS = 30          # максимум сабредітів у спільному списку
EXAMPLE_QUERY = "rtx 4070"  # запит для кнопки «Приклад»

SORT_LABELS = {
    "new": "новіші",
    "top": "найпопулярніші",
    "hot": "гарячі",
    "relevance": "за релевантністю",
    "comments": "найобговорюваніші",
}
TIME_LABELS = {
    "hour": "за годину",
    "day": "за добу",
    "week": "за тиждень",
    "month": "за місяць",
    "year": "за рік",
    "all": "за весь час",
}
# Кнопки під результатами: (значення, підпис)
SORT_BUTTONS = (
    ("new", "🆕 Нові"),
    ("top", "🔝 Топ"),
    ("hot", "🔥 Гарячі"),
)
TIME_BUTTONS = (
    ("hour", "1 год"), ("day", "1 день"), ("week", "1 тижд"),
    ("month", "1 місяць"), ("year", "1 рік"), ("all", "весь час"),
)

HELP_TEXT = (
    "❓ <b>Довідка — Reddit Search Bot</b>\n\n"
    "🔎 <b>Як шукати</b>\n"
    "Просто напишіть, що знайти — <code>rtx 4070</code>,\n"
    "або командою <code>/find rtx 4070</code>.\n\n"
    "🔘 <b>Кнопки під результатами</b>\n"
    "• ⬅️ ➡️ — гортати сторінки з результатами\n"
    "• 🆕 Нові / 🔝 Топ / 🔥 Гарячі — змінити сортування\n"
    "• 1 год / 1 день / … / весь час — за який період шукати\n"
    "• 🔄 Оновити — повторити той самий запит\n"
    "• 🕘 Історія — повернутися до минулих запитів\n"
    "• ⬅️ Назад — з будь-якого екрана назад до результатів\n\n"
    "⚡️ <b>Прапорці — те саме, що кнопки</b>\n"
    "<code>--sort new|top|hot|relevance|comments</code>\n"
    "<code>--t hour|day|week|month|year|all</code>\n"
    "Приклад: <code>/find rtx 4070 --sort top --t month</code>\n\n"
    "📚 <b>Сабредіти</b>\n"
    "Порожній список = пошук по всьому Reddit.\n"
    "Додає і видаляє тільки адмін:\n"
    "<code>/add hardwareswap</code> • <code>/remove hardwareswap</code> • /subs\n\n"
    "💡 У чаті завжди лишаються два повідомлення:\n"
    "ваш запит і відповідь бота — старі видаляються."
)


def _admin_denial(message: Message) -> str | None:
    """None — якщо відправник адмін; інакше текст відмови."""
    if not config.ADMIN_USER_IDS:
        return "ℹ️ Керування списком сабредітів вимкнено (ADMIN_USER_IDS не задано в .env)."
    if message.from_user is None or message.from_user.id not in config.ADMIN_USER_IDS:
        return "🚫 Керувати списком сабредітів може тільки адміністратор бота."
    return None


dp = Dispatcher()
log = logging.getLogger(__name__)
_chat_locks: dict[int, asyncio.Lock] = {}


def _chat_lock(chat_id: int) -> asyncio.Lock:
    lock = _chat_locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _chat_locks[chat_id] = lock
    return lock

if config.ALLOWED_USER_IDS:
    dp.message.filter(F.from_user.id.in_(config.ALLOWED_USER_IDS))
    dp.callback_query.filter(F.from_user.id.in_(config.ALLOWED_USER_IDS))


# ---------- допоміжне ----------


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Українська форма числа: 1 пост, 2 пости, 5 постів."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _age(ts: float) -> str:
    delta = max(time.time() - ts, 0)
    if delta < 3600:
        return f"{int(delta // 60)} хв тому"
    if delta < 86400:
        return f"{int(delta // 3600)} год тому"
    return f"{int(delta // 86400)} дн тому"


def parse_query(raw: str) -> tuple[str, str, str]:
    """Виділяє з тексту прапорці --sort / --t. Повертає (запит, sort, time)."""
    sort, timeframe = "new", "year"
    tokens = raw.split()
    words: list[str] = []
    i = 0
    while i < len(tokens):
        flag = tokens[i].lower()
        if flag in ("--sort", "-s") and i + 1 < len(tokens):
            val = tokens[i + 1].lower()
            if val in ("new", "top", "hot", "relevance", "comments"):
                sort = val
            i += 2
            continue
        if flag in ("--t", "--time") and i + 1 < len(tokens):
            val = tokens[i + 1].lower()
            if val in ("hour", "day", "week", "month", "year", "all"):
                timeframe = val
            i += 2
            continue
        words.append(tokens[i])
        i += 1
    return " ".join(words), sort, timeframe


def _fmt_post(idx: int, p: dict) -> str:
    """Компактний запис поста: 2 рядки — заголовок-посилання і мета-рядок."""
    title = re.sub(r"\s+", " ", p["title"]).strip()
    if len(title) > 100:
        title = title[:100].rstrip() + "…"
    sub = f"r/{html.escape(p['subreddit'])}"
    if p["flair"]:
        flair = p["flair"]
        if len(flair) > 25:
            flair = flair[:25].rstrip() + "…"
        sub += f" [{html.escape(flair)}]"
    meta = (
        f"{sub} • u/{html.escape(p['author'])} • {_age(p['created_utc'])}"
        f" • ⬆️ {p['score']} • 💬 {p['num_comments']}"
    )
    if not p["is_self"] and p["url"] and len(p["url"]) <= 250:
        safe_url = html.escape(p["url"], quote=True)
        meta += f" • <a href=\"{safe_url}\">🔗 контент</a>"
    safe_permalink = html.escape(p["permalink"], quote=True)
    return (
        f"{idx}. <a href=\"{safe_permalink}\">{html.escape(title)}</a>\n{meta}"
    )


# ---------- кнопки ----------


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _tail() -> list[InlineKeyboardButton]:
    """Універсальний рядок кнопок: назад до результатів + довідка."""
    return [_btn("⬅️ Назад", "bk"), _btn("❓ Довідка", "hp")]


def _plain_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[_tail()])


def _results_kb(state: dict) -> InlineKeyboardMarkup:
    """Панель керування під результатами пошуку."""
    page, total = state["page"], state["total"]
    pages = max(1, math.ceil(total / PAGE_SIZE))
    rows: list[list[InlineKeyboardButton]] = []

    if pages > 1:
        left = _btn("⬅️", f"pg:{page - 1}") if page > 1 else _btn("·", "np")
        right = _btn("➡️", f"pg:{page + 1}") if page < pages else _btn("·", "np")
        rows.append([left, _btn(f"{page}/{pages}", "np"), right])

    rows.append([
        _btn(f"✅ {label}" if value == state["sort"] else label, f"sr:{value}")
        for value, label in SORT_BUTTONS
    ])
    time_row = [
        _btn(f"✅ {label}" if value == state["timeframe"] else label, f"tm:{value}")
        for value, label in TIME_BUTTONS
    ]
    rows.append(time_row[:3])
    rows.append(time_row[3:])
    rows.append([
        _btn("🔄 Оновити", "rf"),
        _btn("🕘 Історія", "hi"),
        _btn("❓ Довідка", "hp"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _error_kb() -> InlineKeyboardMarkup:
    rows = [[_btn("🔁 Спробувати ще раз", "rt")], _tail()]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _empty_kb() -> InlineKeyboardMarkup:
    rows = [
        [_btn("♾️ Шукати за весь час", "ew")],
        [_btn("✍️ Новий запит", "nw")],
        _tail(),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------- тексти й «екрани» ----------


def _results_text(state: dict) -> str:
    """Результати пошуку: заголовок-статус + пости поточної сторінки."""
    total, page, posts = state["total"], state["page"], state["posts"]
    header = (
        f"🔍 <b>«{html.escape(state['query'])}»</b>\n"
        f"<i>{html.escape(state['scope'])} • 🗂 {SORT_LABELS.get(state['sort'], state['sort'])}"
        f" • ⏱ {TIME_LABELS.get(state['timeframe'], state['timeframe'])}"
        f" • {total} {_plural(total, 'пост', 'пости', 'постів')}</i>\n\n"
    )
    start = (page - 1) * PAGE_SIZE
    blocks: list[str] = []
    used = len(header)
    for i, p in enumerate(posts[start:start + PAGE_SIZE], start=start + 1):
        block = _fmt_post(i, p)
        if blocks and used + len(block) + 2 > MESSAGE_LIMIT:
            break
        blocks.append(block)
        used += len(block) + 2
    text = header + "\n".join(blocks)
    pages = max(1, math.ceil(total / PAGE_SIZE))
    if pages > 1:
        text += f"\n\n📄 Сторінка {page} з {pages}"
    return text


def _error_text(detail: str) -> str:
    return (
        "⚠️ <b>Не вдалося виконати пошук</b>\n\n"
        f"{html.escape(detail)}\n\n"
        "Через хвилину-дві натисніть «🔁 Спробувати ще раз»."
    )


def _empty_text(query: str) -> str:
    return (
        f"😕 За запитом <b>«{html.escape(query)}»</b> нічого не знайшлося.\n\n"
        "Що можна зробити:\n"
        "• ✍️ написати інші ключові слова\n"
        "• ♾️ розширити період пошуку — кнопка нижче"
    )


def _start_view() -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "👋 <b>Привіт! Я Reddit Search Bot</b>\n\n"
        "Шукаю пости на Reddit. Просто напишіть у чат, що знайти:\n"
        f"✍️ приклад: <code>{EXAMPLE_QUERY}</code>\n\n"
        "Фільтри, сортування й сторінки — кнопками під результатами 👇"
    )
    rows = [
        [_btn("🔎 Спробувати приклад", "ex")],
        [_btn("🕘 Історія", "hi"), _btn("❓ Довідка", "hp")],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _no_query_view() -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "✍️ Напишіть, що знайти.\n\n"
        f"Приклад: <code>{EXAMPLE_QUERY}</code> — або натисніть кнопку нижче."
    )
    rows = [[_btn("🔎 Спробувати приклад", "ex")], _tail()]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _help_view() -> tuple[str, InlineKeyboardMarkup]:
    rows = [
        [_btn("🕘 Історія", "hi"), _btn("📚 Сабредіти", "sb")],
        _tail(),
    ]
    return HELP_TEXT, InlineKeyboardMarkup(inline_keyboard=rows)


def _subs_view() -> tuple[str, InlineKeyboardMarkup]:
    subs = db.get_subs()
    if not subs:
        text = (
            "📚 <b>Сабредіти не додано</b>\n\n"
            "Тому шукаю по всьому Reddit 🌐\n\n"
            "Адмін може додати: <code>/add hardwareswap</code>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=[_tail()])
    listing = "\n".join(f"• r/{html.escape(s)}" for s in subs)
    text = (
        f"📚 <b>Сабредіти для пошуку ({len(subs)}):</b>\n\n"
        f"{listing}\n\n"
        "🔎 Пошук іде лише по цих спільнотах.\n"
        "Змінити список може адмін: /add, /remove"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=[_tail()])


def _history_view(chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    entries = db.get_history(chat_id, HISTORY_BUTTONS)
    if not entries:
        text = (
            "🕘 <b>Історія порожня</b>\n\n"
            "Просто напишіть у чат, що знайти —\n"
            f"наприклад, <code>{EXAMPLE_QUERY}</code>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=[_tail()])
    rows = []
    for e in entries:
        q = e["query"]
        label = f"🔁 {q[:28]}…" if len(q) > 28 else f"🔁 {q}"
        rows.append([_btn(label, f"hq:{e['id']}")])
    rows.append(_tail())
    text = (
        "🕘 <b>Останні запити</b>\n\n"
        "Натисніть на запит — повторю пошук 👇"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


# ---------- команда /start, /help ----------


@dp.message(CommandStart())
async def cmd_start(message: Message):
    text, kb = _start_view()
    await _reply(message, text, reply_markup=kb)


@dp.message(Command("help"))
async def cmd_help(message: Message):
    text, kb = _help_view()
    await _reply(message, text, reply_markup=kb)


# ---------- керування сабредітами ----------


@dp.message(Command("add"))
async def cmd_add(message: Message, command: CommandObject):
    denial = _admin_denial(message)
    if denial:
        await _reply(message, denial)
        return
    if not command.args:
        await _reply(
            message,
            "✍️ Напишіть назви сабредітів після команди:\n"
            "<code>/add hardwareswap mechmarket</code>",
            reply_markup=_plain_kb(),
        )
        return
    raw_names = re.split(r"[,\s]+", command.args.strip())
    names: list[str] = []
    invalid: list[str] = []
    for name in raw_names:
        if not name:
            continue
        name = name.removeprefix("r/").removeprefix("/").lower()
        if re.fullmatch(r"[a-z0-9_]{2,22}", name):
            names.append(name)
        else:
            invalid.append(name)

    existing = set(db.get_subs())
    added: list[str] = []
    skipped: list[str] = []
    for n in names:
        if n in existing:
            skipped.append(f"r/{n} — вже є")
        elif len(existing) >= MAX_SUBS:
            skipped.append(f"r/{n} — ліміт {MAX_SUBS} сабредітів")
        else:
            db.add_sub(n)
            existing.add(n)
            added.append(f"r/{n}")

    parts = []
    if added:
        parts.append("✅ Додано: " + ", ".join(added))
    if skipped:
        parts.append("ℹ️ Пропущено: " + ", ".join(skipped))
    if invalid:
        parts.append("⚠️ Не схоже на сабредіт: " + ", ".join(html.escape(x) for x in invalid))
    if not parts:
        parts.append("Нічого не додано.")
    await _reply(message, "\n".join(parts), reply_markup=_plain_kb())


@dp.message(Command("remove"))
async def cmd_remove(message: Message, command: CommandObject):
    denial = _admin_denial(message)
    if denial:
        await _reply(message, denial)
        return
    if not command.args:
        await _reply(
            message,
            "✍️ Напишіть: <code>/remove hardwareswap</code>",
            reply_markup=_plain_kb(),
        )
        return
    name = command.args.strip().removeprefix("r/").removeprefix("/").lower()
    if db.remove_sub(name):
        await _reply(message, f"✅ Видалено r/{html.escape(name)}", reply_markup=_plain_kb())
    else:
        await _reply(
            message,
            f"r/{html.escape(name)} немає у списку. Перегляньте /subs",
            reply_markup=_plain_kb(),
        )


@dp.message(Command("subs"))
async def cmd_subs(message: Message):
    text, kb = _subs_view()
    await _reply(message, text, reply_markup=kb)


@dp.message(Command("history"))
async def cmd_history(message: Message):
    text, kb = _history_view(message.chat.id)
    await _reply(message, text, reply_markup=kb)


# ---------- пошук ----------


@dp.message(Command("find", "search"))
async def cmd_find(message: Message, command: CommandObject):
    await run_search(message, command.args or "")


@dp.message(F.text, ~F.text.startswith("/"))
async def on_text(message: Message):
    # Звичайне повідомлення без команди вважаємо пошуковим запитом.
    await run_search(message, message.text or "")


async def _delete_safe(bot, chat_id: int, message_id: int | None) -> None:
    """Best-effort видалення: старі або вже видалені повідомлення пропускаємо."""
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception:
        # Telegram не дає видаляти повідомлення старші 48 год або вже видалені — ок.
        log.debug("Не вдалося видалити повідомлення %s у чаті %s", message_id, chat_id)


async def _cleanup_exchange(message: Message) -> None:
    """Видаляє попередню пару «повідомлення користувача + відповідь бота»."""
    user_id, bot_id = db.get_exchange(message.chat.id)
    if user_id is None and bot_id is None:
        return
    await _delete_safe(message.bot, message.chat.id, user_id)
    await _delete_safe(message.bot, message.chat.id, bot_id)
    db.set_exchange(message.chat.id, None, None)


async def _reply(message: Message, text: str, **kwargs) -> Message:
    """Єдина відповідь бота на повідомлення.

    Попередня пара повідомлень видаляється, нова запам'ятовується —
    у чаті завжди лишаються рівно два повідомлення: ваш запит і відповідь.
    """
    await _cleanup_exchange(message)
    sent = await message.answer(text, **kwargs)
    db.set_exchange(message.chat.id, message.message_id, sent.message_id)
    return sent


async def _edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None) -> bool:
    """Best-effort редагування повідомлення бота (усі кнопки працюють так).

    False — якщо повідомлення не вдалося змінити (наприклад, його вже видалили).
    """
    try:
        await message.edit_text(text, reply_markup=reply_markup)
        return True
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            log.debug("Не вдалося відредагувати повідомлення: %s", e)
        return "message is not modified" in str(e)


async def run_search(message: Message, raw: str):
    """Пошук за текстовим повідомленням користувача."""
    query, sort, timeframe = parse_query(raw.strip())
    if not query:
        text, kb = _no_query_view()
        await _reply(message, text, reply_markup=kb)
        return

    await _cleanup_exchange(message)
    db.save_attempt(message.chat.id, query, sort, timeframe)
    db.log_search(message.chat.id, query)
    status = await message.answer(
        f"🔍 Шукаю <b>«{html.escape(query)}»</b>…\n\n"
        f"🗂 {SORT_LABELS.get(sort, sort)} • ⏱ {TIME_LABELS.get(timeframe, timeframe)}"
    )
    # статус одразу стає «відповіддю бота» — після пошуку він перетворюється
    # на результат редагуванням, повідомлення не додаються
    db.set_exchange(message.chat.id, message.message_id, status.message_id)
    await _execute_search(message.chat.id, status, query, sort, timeframe)


async def _execute_search(
    chat_id: int, target: Message, query: str, sort: str, timeframe: str
) -> None:
    """Виконує пошук і показує результат редагуванням повідомлення target."""
    async with _chat_lock(chat_id):
        subs = db.get_subs()
        if subs:
            scope = f"📚 {len(subs)} {_plural(len(subs), 'сабредіт', 'сабредіти', 'сабредітів')}"
        else:
            scope = "🌐 весь Reddit"

        try:
            posts = await reddit_api.search(query, subs, sort=sort, timeframe=timeframe)
        except reddit_api.RedditError as e:
            await _edit(target, _error_text(str(e)), _error_kb())
            return
        except Exception:
            log.exception("Несподівана помилка під час пошуку «%s»", query)
            await _edit(
                target,
                _error_text("Несподівана помилка. Можливо, тимчасова."),
                _error_kb(),
            )
            return

        posts = posts[:MAX_POSTS_SAVED]
        if not posts:
            await _edit(target, _empty_text(query), _empty_kb())
            return

        db.save_state(chat_id, query, sort, timeframe, 1, scope, posts, len(posts))
        state = db.get_state(chat_id)
        if state is None:
            await _edit(target, _error_text("Не вдалося завантажити результати."), _error_kb())
            return
        await _edit(target, _results_text(state), _results_kb(state))


async def _run_search_on(
    chat_id: int, target: Message, query: str, sort: str, timeframe: str
) -> None:
    """Перезапускає пошук з кнопки — тим самим повідомленням бота, без нових."""
    db.save_attempt(chat_id, query, sort, timeframe)
    db.log_search(chat_id, query)
    await _edit(
        target,
        f"🔍 Шукаю <b>«{html.escape(query)}»</b>…\n\n"
        f"🗂 {SORT_LABELS.get(sort, sort)} • ⏱ {TIME_LABELS.get(timeframe, timeframe)}",
        None,  # кнопки прибираємо, поки йде пошук
    )
    await _execute_search(chat_id, target, query, sort, timeframe)


# ---------- обробники кнопок ----------


async def _stale(callback: CallbackQuery) -> bool:
    """True, якщо повідомлення з кнопкою вже неактуальне — повідомляє користувача."""
    msg = callback.message
    if not isinstance(msg, Message):
        await callback.answer(
            "ℹ️ Повідомлення застаріло — надішліть новий запит.", show_alert=True
        )
        return True
    _, bot_id = db.get_exchange(msg.chat.id)
    if bot_id is not None and msg.message_id != bot_id:
        await callback.answer(
            "ℹ️ Це повідомлення вже видалене — надішліть новий запит ✍️",
            show_alert=True,
        )
        return True
    return False


def _last_params(chat_id: int) -> tuple[str | None, str, str]:
    """Параметри останнього пошуку: (запит, сортування, період)."""
    state = db.get_state(chat_id)
    if state:
        return state["query"], state["sort"], state["timeframe"]
    attempt = db.get_attempt(chat_id)
    if attempt:
        return attempt["query"], attempt["sort"], attempt["timeframe"]
    return None, "new", "year"


@dp.callback_query(F.data == "np")
async def cb_noop(callback: CallbackQuery):
    """Індикатор сторінки — просто знімає «годинник» із кнопки."""
    await callback.answer()


@dp.callback_query(F.data == "nw")
async def cb_new_query(callback: CallbackQuery):
    await callback.answer("✍️ Просто напишіть запит у чат")


@dp.callback_query(F.data == "bk")
async def cb_back(callback: CallbackQuery):
    """⬅️ Назад — повернути останні результати пошуку."""
    if await _stale(callback):
        return
    state = db.get_state(callback.message.chat.id)
    if not state:
        await callback.answer(
            "Ще немає результатів, куди вертатися 🙂", show_alert=True
        )
        return
    if await _edit(callback.message, _results_text(state), _results_kb(state)):
        await callback.answer()
    else:
        await callback.answer(
            "Не вдалося показати результати — надішліть запит ще раз.",
            show_alert=True,
        )


@dp.callback_query(F.data == "hp")
async def cb_help(callback: CallbackQuery):
    if await _stale(callback):
        return
    if await _edit(callback.message, *_help_view()):
        await callback.answer()
    else:
        await callback.answer("Надішліть /help у чат.", show_alert=True)


@dp.callback_query(F.data == "sb")
async def cb_subs(callback: CallbackQuery):
    if await _stale(callback):
        return
    if await _edit(callback.message, *_subs_view()):
        await callback.answer()
    else:
        await callback.answer("Надішліть /subs у чат.", show_alert=True)


@dp.callback_query(F.data == "hi")
async def cb_history(callback: CallbackQuery):
    if await _stale(callback):
        return
    text, kb = _history_view(callback.message.chat.id)
    if await _edit(callback.message, text, kb):
        await callback.answer()
    else:
        await callback.answer("Надішліть /history у чат.", show_alert=True)


@dp.callback_query(F.data == "ex")
async def cb_example(callback: CallbackQuery):
    """🔎 Приклад — запустити демонстраційний пошук."""
    if await _stale(callback):
        return
    await callback.answer(f"🔎 Показую на прикладі: {EXAMPLE_QUERY}")
    await _run_search_on(
        callback.message.chat.id, callback.message, EXAMPLE_QUERY, "new", "year"
    )


@dp.callback_query(F.data.startswith("pg:"))
async def cb_page(callback: CallbackQuery):
    """⬅️/➡️ — гортання сторінок результатів (зі збереженого стану, без запиту)."""
    if await _stale(callback):
        return
    chat_id = callback.message.chat.id
    state = db.get_state(chat_id)
    if not state:
        await callback.answer(
            "Немає збереженого пошуку — надішліть новий запит ✍️", show_alert=True
        )
        return
    try:
        page = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer()
        return
    page = min(max(1, page), max(1, math.ceil(state["total"] / PAGE_SIZE)))
    state["page"] = page
    db.update_page(chat_id, page)
    if await _edit(callback.message, _results_text(state), _results_kb(state)):
        await callback.answer()
    else:
        await callback.answer("Не вдалося гортати — надішліть запит ще раз.", show_alert=True)


@dp.callback_query(F.data.startswith("sr:"))
async def cb_sort(callback: CallbackQuery):
    """🆕/🔝/🔥 — змінити сортування і шукати знову."""
    if await _stale(callback):
        return
    sort = callback.data.split(":", 1)[1]
    if sort not in SORT_LABELS:
        await callback.answer()
        return
    chat_id = callback.message.chat.id
    query, _, timeframe = _last_params(chat_id)
    if not query:
        await callback.answer("Спершу виконайте пошук ✍️", show_alert=True)
        return
    await callback.answer(f"🔄 Шукаю знову: {SORT_LABELS[sort]}")
    await _run_search_on(chat_id, callback.message, query, sort, timeframe)


@dp.callback_query(F.data.startswith("tm:"))
async def cb_time(callback: CallbackQuery):
    """Період пошуку — змінити і шукати знову."""
    if await _stale(callback):
        return
    timeframe = callback.data.split(":", 1)[1]
    if timeframe not in TIME_LABELS:
        await callback.answer()
        return
    chat_id = callback.message.chat.id
    query, sort, _ = _last_params(chat_id)
    if not query:
        await callback.answer("Спершу виконайте пошук ✍️", show_alert=True)
        return
    await callback.answer(f"🔄 Шукаю знову: {TIME_LABELS[timeframe]}")
    await _run_search_on(chat_id, callback.message, query, sort, timeframe)


@dp.callback_query(F.data == "rf")
async def cb_refresh(callback: CallbackQuery):
    """🔄 Оновити — повторити останній запит."""
    if await _stale(callback):
        return
    chat_id = callback.message.chat.id
    query, sort, timeframe = _last_params(chat_id)
    if not query:
        await callback.answer("Спершу виконайте пошук ✍️", show_alert=True)
        return
    await callback.answer("🔄 Оновлюю результати…")
    await _run_search_on(chat_id, callback.message, query, sort, timeframe)


@dp.callback_query(F.data == "rt")
async def cb_retry(callback: CallbackQuery):
    """🔁 Спробувати ще раз — повторити останній (неудалий) запит."""
    if await _stale(callback):
        return
    chat_id = callback.message.chat.id
    attempt = db.get_attempt(chat_id)
    if not attempt:
        await callback.answer(
            "Не пам'ятаю останній запит — надішліть новий ✍️", show_alert=True
        )
        return
    await callback.answer("🔁 Пробую ще раз…")
    await _run_search_on(
        chat_id,
        callback.message,
        attempt["query"],
        attempt["sort"],
        attempt["timeframe"],
    )


@dp.callback_query(F.data == "ew")
async def cb_ever(callback: CallbackQuery):
    """♾️ Шукати за весь час — той самий запит без обмеження періоду."""
    if await _stale(callback):
        return
    chat_id = callback.message.chat.id
    query, sort, _ = _last_params(chat_id)
    if not query:
        await callback.answer("Спершу виконайте пошук ✍️", show_alert=True)
        return
    await callback.answer("♾️ Шукаю за весь час…")
    await _run_search_on(chat_id, callback.message, query, sort, "all")


@dp.callback_query(F.data.startswith("hq:"))
async def cb_history_run(callback: CallbackQuery):
    """🔁 із історії — повторити минулий запит."""
    if await _stale(callback):
        return
    chat_id = callback.message.chat.id
    try:
        row_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer()
        return
    query = db.get_search_query(chat_id, row_id)
    if not query:
        await callback.answer(
            "Цей запис історії вже не знайти 🤷 Надішліть новий запит.",
            show_alert=True,
        )
        return
    _, sort, timeframe = _last_params(chat_id)
    await callback.answer(f"🔁 Повторюю: {query[:40]}")
    await _run_search_on(chat_id, callback.message, query, sort, timeframe)


@dp.message(F.text.startswith("/"))
async def unknown_command(message: Message):
    await _reply(
        message,
        "🤔 Невідома команда.\n\n"
        "Усе, що я вмію — у /help",
        reply_markup=_plain_kb(),
    )


# ---------- запуск ----------


async def main() -> None:
    db.init_db()
    bot = Bot(
        config.TELEGRAM_BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview_is_disabled=True,
        ),
    )
    await bot.delete_webhook(drop_pending_updates=True)
    if config.ADMIN_USER_IDS:
        logging.info("Бот запущено. Адміни: %s", config.ADMIN_USER_IDS)
    else:
        logging.warning(
            "ADMIN_USER_IDS порожній — команди /add, /remove вимкнені "
            "(впишіть свій Telegram-ID у .env, див. README)."
        )
    try:
        await dp.start_polling(bot)
    finally:
        await reddit_api.close_session()
        db.close_db()
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit(
            "❌ TELEGRAM_BOT_TOKEN не задано. Скопіюйте .env.example → .env "
            "і впишіть токен від @BotFather (див. README.md)."
        )
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот зупинено.")
