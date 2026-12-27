# Reddit Search Bot (Telegram)

[![CI](https://github.com/kuntaivan07-tech/reddit-search-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/kuntaivan07-tech/reddit-search-bot/actions/workflows/ci.yml)

> **English overview:** Lightweight asynchronous Python (`aiogram 3`, `curl_cffi`, SQLite WAL) Telegram bot for searching Reddit across custom subreddit lists without requiring Reddit API credentials. Features interactive inline pagination, sorting/timeframe filters, search history, chat auto-cleanup (keeps only the latest query + response), Linux `systemd` deployment instructions, and offline unit tests (`python test_logic.py`).
>
> *Повна документація українською нижче.*

---

# 🔍 Reddit Search Bot (Telegram)

Telegram-бот, який шукає пости в Reddit за вашими запитами у ваших сабредітах
і присилає детальні посилання: на пост Reddit і на контент з поста.

## Можливості

- **/add hardwareswap mechmarket** — додати сабредіти для пошуку (тільки адмін)
- **/find rtx 4070** — шукати (або просто надішліть текст без команди)
- **кнопки під результатами**: ⬅️➡️ сторінки, 🆕/🔝/🔥 сортування,
  період (1 год … весь час), 🔄 Оновити, 🕘 Історія
- **⬅️ Назад** — на кожному екрані бота: повертає до останніх результатів
- **🕘 Історія** — минулі запити кнопками, один клік повторює пошук
- у кожному результаті: заголовок-посилання на пост, r/сабредіт, автор, час,
  ⬆️ рейтинг, 💬 коментарі і пряме посилання на контент
- кілька сабредітів об'єднуються в один запит (r/a+b/search)
- якщо сабредіти не додано — пошук по всьому Reddit
- **у чаті завжди 2 повідомлення**: ваш запит і відповідь бота. Кожне нове
  повідомлення видаляє попередню пару «запит + відповідь», а результат
  пошуку приходить в ОДНЕ повідомлення (статус «Шукаю…» перетворюється
  на нього редагуванням). Виняток: Telegram не дозволя видаляти
  повідомлення старші 48 год

## Швидкий старт

### 1. Створіть Telegram-бота (1 хвилина)

1. В Telegram відкрийте **@BotFather**
2. Надішліть `/newbot`, виберіть назву та юзернейм бота
3. Скопіюйте токен (виглядає як `123456789:AAH8sk...`)

### 2. Налаштуйте і запустіть

```powershell
cd reddit-search-bot
copy .env.example .env
notepad .env                  # впишіть токен від @BotFather

python -m venv .venv                                  # якщо .venv ще немає
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe bot.py
```

Бот працює, поки запущена команда. **Ctrl+C** — зупинити.

**Reddit API не потрібний**: ні реєстрації застосунку, ні ключів, ні логіна
в акаунт. Запити до Reddit ідуть через бібліотеку `curl_cffi`, яка
маскує їх під звичайний браузер Chrome (той самий TLS-відбиток і
заголовки) — Reddit пропускає їх без обмежень для приватних ботів.

### Параметри `.env`

| Параметр | Обов'язково | Опис |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | так | токен від @BotFather |
| `ADMIN_USER_IDS` | для керування | Telegram-ID адмінів через кому; тільки вони можуть `/add`, `/remove` (свій ID: @userinfobot) |
| `ALLOWED_USER_IDS` | ні | Telegram-ID через кому; тільки вони зможуть взагалі користуватись ботом. Порожньо = бот публічний |

### Хто що може

- **Усі користувачі**: шукати (`/find` або просто текст), `/subs`, `/history`, `/help`
- **Адміністратори** (`ADMIN_USER_IDS`): ще й `/add` / `/remove` — спільний список
  сабредітів, у якому шукають усі. Якщо список порожній — пошук по всьому Reddit.

## Команди бота

| Команда | Хто може | Опис |
|---|---|---|
| `/add <сабредіти>` | адмін | додати сабредіти у спільний список (через кому або пробіл) |
| `/remove <сабредіт>` | адмін | видалити сабредіт |
| `/subs` | усі | список сабредітів для пошуку |
| `/find <запит>` | усі | шукати (те саме — просто надіслати текст) |
| `/history` | усі | останні запити кнопками — клік повторює пошук |
| `/help` | усі | довідка |

### Прапорці пошуку

- `--sort new|top|hot|relevance|comments` — сортування (за замовчуванням `new`)
- `--t hour|day|week|month|year|all` — період (за замовчуванням `year`)

Приклад: `/find rtx 4070 --sort top --t month`

Те саме можна міняти кнопками під результатами — прапорці для тих, хто
зручніше друкує, кнопки — для всіх інших.

## Запуск на сервері (Linux)

```bash
# перенесіть папку проєкту на сервер (напр. в /opt/reddit-search-bot), потім:
cd /opt/reddit-search-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env
```

systemd-юніт `/etc/systemd/system/reddit-bot.service`:

```ini
[Unit]
Description=Reddit Search Telegram Bot
After=network-online.target

[Service]
User=YOUR_USER
WorkingDirectory=/opt/reddit-search-bot
ExecStart=/opt/reddit-search-bot/.venv/bin/python bot.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now reddit-bot
journalctl -u reddit-bot -f    # перегляд логів
```

## Перевірка Reddit без Telegram

```powershell
.venv\Scripts\python.exe test_reddit.py
```

## Обмеження

- Пошук іде через публічні JSON-ендпоінти Reddit «як браузер» — без офіційних
  квот API. Для особистого бота цього з головою; при дуже частих запитах
  Reddit може тимчасово відповідати 429 (бот чекає і повторює сам).
- Кожен пошук — 1 запит до Reddit (плюс 1,5 с пауза, якщо сабредітів > 20),
  тому навіть ~10 пошуків на хвилину проходять без проблем.

## Структура проєкту

- `bot.py` — Telegram-бот (aiogram 3): команди, форматування результатів
- `reddit_api.py` — клієнт Reddit (curl_cffi, маскування під Chrome):
  сесія з cookies, автооновлення при 403, повтори при 429
- `db.py` — SQLite: спільний список сабредітів, історія пошуків, останній
  результат (для кнопок «Назад»/сторінок/фільтрів) і пара «запит + відповідь»
  для автоочищення чату (файл `bot.db`)
- `config.py` — читання `.env`
- `test_reddit.py` — тест клієнта Reddit без Telegram
