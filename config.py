"""Зчитування налаштувань з .env (приклад — у .env.example)."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def _parse_ids(raw: str, env_name: str) -> list[int]:
    ids = []
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if part.isdigit():
            ids.append(int(part))
        else:
            print(f"⚠️ {env_name}: пропускаю нечислове значення {part!r}")
    return ids


# Опційно: дозволити бота лише цим користувачам Telegram (ID через кому).
# Порожньо = бот доступний усім, хто його знайде.
ALLOWED_USER_IDS = _parse_ids(os.getenv("ALLOWED_USER_IDS", ""), "ALLOWED_USER_IDS")

# Telegram-ID адміністраторів (через кому): тільки вони керують списком
# сабредітів (/add, /remove). Порожньо = керування вимкнено, бот лише шукає.
ADMIN_USER_IDS = _parse_ids(os.getenv("ADMIN_USER_IDS", ""), "ADMIN_USER_IDS")

DB_PATH = BASE_DIR / "bot.db"
