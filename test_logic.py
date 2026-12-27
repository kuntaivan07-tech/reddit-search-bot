"""Offline unit tests for Reddit Search Bot (no network or Telegram token needed)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456789:TESTTOKEN_FOR_UNIT_CHECKS_ONLY")

import bot
import db
import reddit_api


def test_parse_query() -> None:
    assert bot.parse_query("rtx 4070") == ("rtx 4070", "new", "year")
    assert bot.parse_query("rtx 4070 --sort TOP --t MONTH") == ("rtx 4070", "top", "month")
    assert bot.parse_query("-s hot --time week thinkpad") == ("thinkpad", "hot", "week")
    assert bot.parse_query("gpu --sort invalid --t bad") == ("gpu", "new", "year")
    print("OK  parse_query")


def test_plural_and_formatting() -> None:
    assert bot._plural(1, "пост", "пости", "постів") == "пост"
    assert bot._plural(2, "пост", "пости", "постів") == "пости"
    assert bot._plural(5, "пост", "пости", "постів") == "постів"
    assert bot._plural(11, "пост", "пости", "постів") == "постів"
    assert bot._plural(21, "пост", "пости", "постів") == "пост"

    post = {
        "title": 'RTX 4070 <Super> "deal" & more',
        "subreddit": "hardwareswap",
        "flair": "SELLING",
        "author": "user_1",
        "created_utc": 1700000000.0,
        "score": 42,
        "num_comments": 7,
        "is_self": False,
        "permalink": "https://www.reddit.com/r/hardwareswap/comments/abc/test/?a=1&b=2",
        "url": 'https://example.com/img.jpg?x=1&y="2"',
    }
    rendered = bot._fmt_post(1, post)
    assert "&lt;Super&gt;" in rendered
    assert "&amp;b=2" in rendered
    assert "&quot;2&quot;" in rendered
    print("OK  _plural & _fmt_post HTML escaping")


def test_normalize() -> None:
    raw = {
        "id": "abc123",
        "title": "Test post",
        "subreddit": "python",
        "author": "",
        "permalink": "/r/python/comments/abc123/test/",
        "url": "https://example.com",
        "is_self": False,
        "score": None,
        "num_comments": 3,
        "created_utc": 1700000000,
    }
    norm = reddit_api._normalize(raw)
    assert norm["author"] == "[видалено]"
    assert norm["score"] == 0
    assert norm["permalink"] == "https://www.reddit.com/r/python/comments/abc123/test/"
    print("OK  reddit_api._normalize")


def test_database_roundtrip() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        orig_path = db.DB_PATH
        try:
            db.close_db()
            db.DB_PATH = Path(tmp) / "test.db"
            db.init_db()

            assert db.add_sub("HardwareSwap") is True
            assert db.add_sub("hardwareswap") is False
            assert db.get_subs() == ["hardwareswap"]
            assert db.remove_sub("hardwareswap") is True
            assert db.get_subs() == []

            db.log_search(100, "rtx 4070")
            hist = db.get_history(100)
            assert len(hist) == 1 and hist[0]["query"] == "rtx 4070"
            assert db.get_search_query(100, hist[0]["id"]) == "rtx 4070"

            db.set_exchange(100, 10, 11)
            assert db.get_exchange(100) == (10, 11)

            db.save_attempt(100, "rtx 4070", "top", "month")
            assert db.get_attempt(100) == {"query": "rtx 4070", "sort": "top", "timeframe": "month"}

            db.save_state(100, "rtx 4070", "top", "month", 1, "весь Reddit", [{"id": "1"}], 1)
            state = db.get_state(100)
            assert state is not None and state["total"] == 1 and state["posts"] == [{"id": "1"}]
            db.update_page(100, 2)
            assert db.get_state(100)["page"] == 2
            print("OK  db CRUD, history, exchange, state")
        finally:
            db.close_db()
            db.DB_PATH = orig_path


if __name__ == "__main__":
    test_parse_query()
    test_plural_and_formatting()
    test_normalize()
    test_database_roundtrip()
    print("\n=== ALL TESTS PASSED ===")
