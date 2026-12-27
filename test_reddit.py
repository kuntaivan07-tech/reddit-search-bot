"""Перевірка Reddit-клієнта без Telegram: python test_reddit.py"""

import asyncio

import reddit_api


async def main():
    print("Шукаю 'python' у r/python (топ за місяць)…\n")
    try:
        posts = await reddit_api.search("python", ["python"], sort="top", timeframe="month", limit=10)
        for p in posts[:5]:
            print(f"[{p['score']:>5} ⬆ / {p['num_comments']:>3} 💬] r/{p['subreddit']}: {p['title']}")
            print(f"    пост:  {p['permalink']}")
            if not p["is_self"] and p["url"]:
                print(f"    контент: {p['url']}")
        print(f"\nВсього знайдено: {len(posts)}")
    finally:
        await reddit_api.close_session()


if __name__ == "__main__":
    asyncio.run(main())
