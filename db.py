"""SQLite-сховище: спільний список сабредітів, історія пошуку по чатах
і останній результат пошуку (для кнопок «Назад» / сторінок / фільтрів)."""

import json
import sqlite3
import threading

from config import DB_PATH

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
    return _conn


def close_db() -> None:
    """Коректно закриває SQLite-з'єднання при зупинці бота."""
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def init_db() -> None:
    with _lock, _get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS global_subreddits (
                subreddit  TEXT PRIMARY KEY,
                added_at   TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS searches (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id    INTEGER NOT NULL,
                query      TEXT    NOT NULL,
                created_at TEXT    NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS last_exchange (
                chat_id     INTEGER PRIMARY KEY,
                user_msg_id INTEGER,
                bot_msg_id  INTEGER
            );

            -- Останній УСПІШНИЙ результат пошуку у чаті: для кнопок
            -- «⬅️ Назад», сторінок і перемикання сортування/періоду.
            CREATE TABLE IF NOT EXISTS search_state (
                chat_id     INTEGER PRIMARY KEY,
                query       TEXT    NOT NULL,
                sort        TEXT    NOT NULL,
                timeframe   TEXT    NOT NULL,
                page        INTEGER NOT NULL DEFAULT 1,
                scope       TEXT    NOT NULL,
                total       INTEGER NOT NULL,
                posts_json  TEXT    NOT NULL,
                updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
            );

            -- Останній ЗАПИТ (навіть невдалий): для кнопки «🔁 Спробувати ще раз».
            CREATE TABLE IF NOT EXISTS last_attempt (
                chat_id    INTEGER PRIMARY KEY,
                query      TEXT NOT NULL,
                sort       TEXT NOT NULL,
                timeframe  TEXT NOT NULL
            );

            -- Схеми минулих версій (окреме відстеження пошуку/команд) — непотрібні
            DROP TABLE IF EXISTS last_search;
            DROP TABLE IF EXISTS chat_state;
            """
        )
        # Міграція зі старої схеми (сабредіти окремо на кожен чат):
        # переносимо все, що було, в один спільний список.
        has_old = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subreddits'"
        ).fetchone()
        if has_old:
            conn.execute(
                "INSERT OR IGNORE INTO global_subreddits (subreddit) "
                "SELECT DISTINCT subreddit FROM subreddits"
            )
            conn.execute("DROP TABLE subreddits")


def add_sub(subreddit: str) -> bool:
    """Додає сабредіт у спільний список (у нижньому регістрі). False — якщо він уже був."""
    with _lock, _get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO global_subreddits (subreddit) VALUES (?)",
            (subreddit.lower(),),
        )
        return cur.rowcount > 0


def remove_sub(subreddit: str) -> bool:
    """Видаляє сабредіт зі спільного списку. False — якщо його не було."""
    with _lock, _get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM global_subreddits WHERE subreddit = ?",
            (subreddit.lower(),),
        )
        return cur.rowcount > 0


def get_subs() -> list[str]:
    with _lock:
        rows = _get_conn().execute(
            "SELECT subreddit FROM global_subreddits ORDER BY subreddit"
        ).fetchall()
    return [r["subreddit"] for r in rows]


def log_search(chat_id: int, query: str) -> None:
    with _lock, _get_conn() as conn:
        conn.execute(
            "INSERT INTO searches (chat_id, query) VALUES (?, ?)",
            (chat_id, query),
        )


def get_history(chat_id: int, limit: int = 10) -> list[dict]:
    """Останні запити чату: [{'id':…, 'query':…, 'created_at':…}, …], новіші першими."""
    with _lock:
        rows = _get_conn().execute(
            "SELECT id, query, created_at FROM searches "
            "WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_search_query(chat_id: int, row_id: int) -> str | None:
    """Текст запиту за його ID з історії цього чату (None — якщо запису немає)."""
    with _lock:
        row = _get_conn().execute(
            "SELECT query FROM searches WHERE id = ? AND chat_id = ?",
            (row_id, chat_id),
        ).fetchone()
    return row["query"] if row else None


def get_exchange(chat_id: int) -> tuple[int | None, int | None]:
    """Остання пара повідомлень у чаті: (повідомлення користувача, відповідь бота)."""
    with _lock:
        row = _get_conn().execute(
            "SELECT user_msg_id, bot_msg_id FROM last_exchange WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
    if row is None:
        return None, None
    return row["user_msg_id"], row["bot_msg_id"]


def set_exchange(chat_id: int, user_msg_id: int | None, bot_msg_id: int | None) -> None:
    """Запам'ятовує останню пару «запит + відповідь» — наступне повідомлення її видалить.

    Завдяки цьому в чаті завжди лишаються лише два повідомлення:
    останнє повідомлення користувача і відповідь бота на нього.
    """
    with _lock, _get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO last_exchange (chat_id, user_msg_id, bot_msg_id) "
            "VALUES (?, ?, ?)",
            (chat_id, user_msg_id, bot_msg_id),
        )


# ---------- останній запит і результат (для кнопок) ----------


def save_attempt(chat_id: int, query: str, sort: str, timeframe: str) -> None:
    """Пам'ятає параметри останнього запиту — навіть якщо пошук не вдався."""
    with _lock, _get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO last_attempt (chat_id, query, sort, timeframe) "
            "VALUES (?, ?, ?, ?)",
            (chat_id, query, sort, timeframe),
        )


def get_attempt(chat_id: int) -> dict | None:
    with _lock:
        row = _get_conn().execute(
            "SELECT query, sort, timeframe FROM last_attempt WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
    return dict(row) if row else None


def save_state(
    chat_id: int,
    query: str,
    sort: str,
    timeframe: str,
    page: int,
    scope: str,
    posts: list[dict],
    total: int,
) -> None:
    """Зберігає останній успішний результат пошуку (пости — як JSON)."""
    with _lock, _get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO search_state "
            "(chat_id, query, sort, timeframe, page, scope, total, posts_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (chat_id, query, sort, timeframe, page, scope, total,
             json.dumps(posts, ensure_ascii=False)),
        )


def get_state(chat_id: int) -> dict | None:
    """Останній успіший пошук чату; пости вже розпарсені з JSON у список."""
    with _lock:
        row = _get_conn().execute(
            "SELECT query, sort, timeframe, page, scope, total, posts_json "
            "FROM search_state WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
    if row is None:
        return None
    state = dict(row)
    state["posts"] = json.loads(state.pop("posts_json"))
    return state


def update_page(chat_id: int, page: int) -> None:
    with _lock, _get_conn() as conn:
        conn.execute(
            "UPDATE search_state SET page = ? WHERE chat_id = ?",
            (page, chat_id),
        )
