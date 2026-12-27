"""Клієнт Reddit — без реєстрації застосунку, без ключів і без логіна.

Reddit блокує «нерозпізнані» HTTP-клієнти помилкою 403 (навіть із
браузерним User-Agent — перевіряється TLS-відбиток). Тому запити
ідуть через curl_cffi з імпонацією Chrome: той самий TLS-відбиток
і заголовки, що у справжнього браузера.

Сесія спершу «прогрівається» на old.reddit.com — тоді Reddit видає
cookies анонімного відвідувача (loid, session_tracker, token_v2...),
без яких www.reddit.com відмовляє у доступі. Сесія живе між пошуками;
якщо протухає (403 або HTML-банер замість JSON) — автоматично
оновлюється і запит повторюється.
"""

import asyncio
import logging
import random

from curl_cffi.requests import AsyncSession

log = logging.getLogger(__name__)

WARMUP_URL = "https://old.reddit.com/"
BASE = "https://www.reddit.com"

# Скільки сабредітів пакуємо в один запит (r/sub1+sub2+.../search).
SUBS_PER_REQUEST = 20
RETRIES = 3

_session: AsyncSession | None = None
_session_lock = asyncio.Lock()


class RedditError(RuntimeError):
    """Помилка звернення до Reddit із зрозумілим текстом для користувача."""


async def _new_session() -> AsyncSession:
    """Створює сесію-«браузер» і прогріває її на old.reddit.com."""
    session = AsyncSession(impersonate="chrome", timeout=20)
    resp = await session.get(WARMUP_URL)
    if resp.status_code != 200:
        await session.close()
        raise RedditError(
            f"Reddit недоступний (HTTP {resp.status_code} при підключенні)."
        )
    log.debug(
        "Сесію Reddit прогріто, cookies: %s",
        ", ".join(session.cookies.keys()),
    )
    return session


async def _get_session() -> AsyncSession:
    """Поточна сесія; створюється при першому зверненні."""
    global _session
    if _session is None:
        async with _session_lock:
            if _session is None:
                _session = await _new_session()
    return _session


async def _refresh_session() -> AsyncSession:
    """Скидає сесію і створює нову (після 403 / HTML-банера)."""
    global _session
    async with _session_lock:
        if _session is not None:
            try:
                await _session.close()
            except Exception:
                pass
            _session = None
        _session = await _new_session()
    return _session


async def close_session() -> None:
    """Коректно закриває HTTP-сесію при зупинці бота."""
    global _session
    async with _session_lock:
        if _session is not None:
            try:
                await _session.close()
            except Exception:
                pass
            _session = None


def _retry_after(resp) -> float:
    try:
        return float(resp.headers.get("retry-after") or 5)
    except (TypeError, ValueError):
        return 5.0


def _fail_message(code: int) -> str:
    if code in (402, 403):
        return (
            "Reddit відмовив у доступі (403). Зачекайте хвилину і спробуйте ще раз."
        )
    if code == 200:
        return "Reddit повернув банер замість даних. Спробуйте ще раз за хвилину."
    return f"Reddit повернув HTTP {code}."


async def _get_json(path: str, params: dict) -> dict:
    """GET {BASE}{path} (path уже з .json) з повторами й оновленням сесії."""
    session = await _get_session()
    for attempt in range(1, RETRIES + 1):
        last = attempt == RETRIES
        try:
            resp = await session.get(
                f"{BASE}{path}",
                params=params,
                headers={"Accept": "application/json"},
            )
        except Exception as e:
            if last:
                raise RedditError(
                    "Не вдалося зв'язатися з Reddit (мережева помилка)."
                ) from e
            await asyncio.sleep(1.5)
            session = await _refresh_session()
            continue

        code = resp.status_code
        body = resp.text.lstrip()
        if code == 200 and body[:1] in "{[":
            try:
                return resp.json()
            except ValueError:
                pass  # пошкоджений JSON — вважаємо тимчасовою помилкою

        if code == 429:
            wait = min(_retry_after(resp), 30)
            log.info("Reddit 429: чекаю %.0f с", wait)
            if last:
                raise RedditError(
                    "Reddit обмежив частоту запитів. Спробуйте через хвилину."
                )
            await asyncio.sleep(wait)
            continue

        # 403/402, HTML-банер або серверна помилка — оновлюємо сесію і повторюємо
        if last:
            raise RedditError(_fail_message(code))
        log.info(
            "Reddit відповів %s%s — оновлюю сесію (спроба %d/%d)",
            code, " (не JSON)" if code == 200 else "", attempt, RETRIES,
        )
        await asyncio.sleep(1.5 + random.random())
        session = await _refresh_session()

    raise RedditError("Reddit недоступний.")


def _normalize(d: dict) -> dict:
    permalink = d.get("permalink", "")
    return {
        "id": d.get("id"),
        "title": d.get("title", ""),
        "subreddit": d.get("subreddit", ""),
        "author": d.get("author", "") or "[видалено]",
        "permalink": ("https://www.reddit.com" + permalink) if permalink else "",
        "url": d.get("url", "") or "",
        "is_self": bool(d.get("is_self", True)),
        "score": d.get("score", 0) or 0,
        "num_comments": d.get("num_comments", 0) or 0,
        "created_utc": float(d.get("created_utc", 0) or 0),
        "selftext": d.get("selftext", "") or "",
        "over_18": bool(d.get("over_18", False)),
        "flair": d.get("link_flair_text", "") or "",
    }


async def search(
    query: str,
    subreddits: list[str] | None = None,
    sort: str = "new",
    timeframe: str = "year",
    limit: int = 75,
) -> list[dict]:
    """Шукає пости за запитом.

    Якщо subreddits порожній — шукає по всьому Reddit.
    Кілька сабредітів об'єднуються в один запит (r/a+b/search).
    """
    subreddits = list(subreddits or [])
    posts: dict[str, dict] = {}
    order: list[str] = []
    multi_chunk = False

    chunks = [
        subreddits[i : i + SUBS_PER_REQUEST]
        for i in range(0, len(subreddits), SUBS_PER_REQUEST)
    ] or [[]]
    multi_chunk = len(chunks) > 1

    for n, chunk in enumerate(chunks):
        if chunk:
            path = "/r/" + "+".join(chunk) + "/search.json"
            params = {
                "q": query,
                "restrict_sr": "on",
                "sort": sort,
                "t": timeframe,
                "limit": limit,
            }
        else:
            path = "/search.json"
            params = {"q": query, "sort": sort, "t": timeframe, "limit": limit}
        if n:
            await asyncio.sleep(1.5)  # пауза між сусідніми запитами

        data = await _get_json(path, params)
        for child in data.get("data", {}).get("children", []):
            d = child.get("data", {})
            pid = d.get("id")
            if not pid or pid in posts:
                continue
            posts[pid] = _normalize(d)
            order.append(pid)

    result = [posts[pid] for pid in order]
    if multi_chunk:
        # Об'єднуємо декілька запитів з урахуванням обраного сортування.
        if sort == "top":
            result.sort(key=lambda p: p["score"], reverse=True)
        elif sort == "comments":
            result.sort(key=lambda p: p["num_comments"], reverse=True)
        else:
            result.sort(key=lambda p: p["created_utc"], reverse=True)
    return result
