# MRKT Stickers

Auto-updating Telegram sticker pack system for the **MRKT** gift marketplace.
Stickers display live floor prices (USD, TON, Stars), 24h price changes and gift thumbnails.
Packs refresh every 60 seconds.

Система автообновляемых Telegram-стикерпаков для маркетплейса подарков **MRKT**.
Стикеры отображают актуальные floor-цены (USD, TON, Stars), изменение за 24ч и картинку подарка.
Обновление каждые 60 секунд.

---

## Table of contents / Оглавление

- [Features / Возможности](#features--возможности)
- [How it works / Как это работает](#how-it-works--как-это-работает)
- [Project structure / Структура](#project-structure--структура)
- [Requirements / Требования](#requirements--требования)
- [Getting API keys / Получение ключей](#getting-api-keys--получение-ключей)
- [Installation / Установка](#installation--установка)
- [Configuration (.env) / Конфигурация](#configuration-env--конфигурация)
- [Running / Запуск](#running--запуск)
- [VPS / systemd deployment](#vps--systemd-deployment)
- [Sticker packs explained / Как устроены паки](#sticker-packs-explained--как-устроены-паки)
- [Customization / Настройка](#customization--настройка)
- [Files breakdown / Что делает каждый файл](#files-breakdown--что-делает-каждый-файл)
- [External APIs / Внешние API](#external-apis--внешние-api)
- [Troubleshooting / Решение проблем](#troubleshooting--решение-проблем)
- [FAQ](#faq)

---

## Features / Возможности

- **4 Telegram sticker packs** maintained automatically: 3 main packs × 50 stickers + 1 pack for unupgraded gift versions
- **Live floor prices** from MRKT Contest API (TON, USD, Stars equivalent)
- **24h price change** computed from local history (no external change API needed)
- **Gift thumbnails** cached on disk, with manual override support
- **Auto-refresh every 60 seconds** — replace-in-set is used so subscribers never lose the pack
- **Non-interactive mode** for systemd/VPS deployment
- **Stale sticker cleanup** in the unupgraded pack — if a gift is removed from the list, its sticker is deleted from Telegram

**RU:**
- 4 стикерпака: 3 основных × 50 стикеров + 1 пак неапгреднутых подарков
- Цены в реальном времени через MRKT Contest API (TON, USD, Stars)
- 24ч-изменение считается локально по истории цен
- Картинки подарков кешируются, поддержка ручной замены
- Обновление раз в 60 секунд через `replace_sticker_in_set` — подписчики не теряют пак
- Неинтерактивный режим для systemd/VPS
- Очистка устаревших стикеров из 4-го пака

---

## How it works / Как это работает

```
MRKT Contest API  ──→  floor prices (nanoTON)
Binance API       ──→  TON/USD rate
changes.tg        ──→  gift images (by MTProto gift ID)
                              │
                              ▼
              ┌────────────────────────────┐
              │  mrkt_parser.py            │  ← fetch prices, compute 24h change
              │                            │    from local price history
              └──────────────┬─────────────┘
                             │
                             ▼
              ┌────────────────────────────┐
              │  sticker_image.py          │  ← render 512×512 WebP card
              └──────────────┬─────────────┘
                             │
                             ▼
              ┌────────────────────────────┐
              │  sticker_pack.py           │  ← split into main + unupgraded,
              │                            │    create / replace stickers,
              │                            │    60s loop
              └──────────────┬─────────────┘
                             │
                             ▼
              ┌────────────────────────────┐
              │  Telegram Bot API          │  ← 3 main packs + 1 unupgraded pack
              └────────────────────────────┘
```

---

## Project structure / Структура

```
mrkt-sticker/
├── README.md
├── .gitignore
└── mrkt_sticker/
    ├── sticker_image.py          # 512×512 WebP sticker generator
    ├── sticker_pack.py           # 60s loop, pack sync, main entry point
    ├── mrkt_parser.py            # MRKT Contest API + 24h history
    ├── bot.py                    # Interactive bot (/sticker, /price, /list)
    ├── fix_images.py             # Utility for fixing cached images
    ├── requirements.txt          # aiogram, aiohttp, Pillow
    ├── .env.example              # Config template
    ├── .env                      # Your secrets (git-ignored)
    ├── gift_overrides/           # Manual image overrides (committed)
    ├── gift_cache/               # Auto-downloaded images (git-ignored)
    ├── sticker_state.json        # Pack → {slug: file_id} mapping (git-ignored)
    └── mrkt_price_history.json   # Rolling 26h price history (git-ignored)
```

---

## Requirements / Требования

- **Python 3.10+** (any modern Python 3 should work; 3.10+ recommended)
- **pip**
- Works on Linux, macOS, Windows
- **Stable internet** — the loop makes HTTP calls every 60 seconds

---

## Getting API keys / Получение ключей

You need **three** things before the bot can run:

### 1. Telegram Bot token / Токен бота

1. Open [@BotFather](https://t.me/BotFather) in Telegram
2. Send `/newbot`
3. Follow the prompts (name, then a unique username ending in `_bot`)
4. BotFather will send you a token like `1234567890:AAH...`
5. **Save this** — you'll put it in `.env` as `TELEGRAM_BOT_TOKEN`

> ⚠️ The bot will own all the sticker packs. Once a pack is created under this bot, it cannot be transferred to another bot.

### 2. Your Telegram user ID / Ваш ID

1. Open [@userinfobot](https://t.me/userinfobot) in Telegram
2. Send `/start`
3. It replies with your numeric ID (e.g. `5479959165`)
4. **Save this** — you'll put it in `.env` as `OWNER_USER_ID`

> The owner ID is used when Telegram requires a user context for pack operations.

### 3. MRKT Contest API key / Ключ MRKT Contest

- Request an API key from the MRKT team (UUID format, e.g. `437ea33c-1e72-4680-a498-ffc4b424d6e9`)
- **Save this** — you'll put it in `.env` as `MRKT_CONTEST_KEY`

> ⚠️ Use **only** `https://contest.tgmrkt.io` for this API. Hitting other hosts may trip bot detection and get your account blocked.

---

## Installation / Установка

### Clone / Клонирование

```bash
git clone https://github.com/MaVRodIch1/mrkt-sticker.git
cd mrkt-sticker
```

### Install dependencies / Установка зависимостей

```bash
cd mrkt_sticker
pip install -r requirements.txt
```

Or with a virtualenv (recommended) / Или в virtualenv (рекомендуется):

```bash
python -m venv .venv
source .venv/bin/activate          # Linux / macOS
# .venv\Scripts\activate           # Windows
pip install -r mrkt_sticker/requirements.txt
```

---

## Configuration (.env) / Конфигурация

Copy the template and fill in your values:

```bash
cd mrkt_sticker
cp .env.example .env
```

Edit `.env`:

```env
# Required / Обязательные
TELEGRAM_BOT_TOKEN=1234567890:AAH...          # From @BotFather
OWNER_USER_ID=5479959165                      # From @userinfobot
MRKT_CONTEST_KEY=437ea33c-1e72-...            # UUID from MRKT team

# Optional: non-interactive mode / Неинтерактивный режим (VPS/systemd)
NON_INTERACTIVE=1
PACK_NAME=giftprices
PACK_TITLE=@mrkt - best place to trade gifts with 0%
```

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ | — | Bot auth, from @BotFather |
| `OWNER_USER_ID` | ✅ | — | Numeric Telegram ID of the pack owner |
| `MRKT_CONTEST_KEY` | ✅ | — | MRKT Contest API key (UUID) |
| `NON_INTERACTIVE` | ⛔ | — | If set, skips interactive prompts |
| `PACK_NAME` | ⛔ | `giftprices` | Base URL slug for packs |
| `PACK_TITLE` | ⛔ | `@mrkt - best place to trade gifts with 0%` | Human-readable pack title |

> 🔒 **Never commit `.env`** — it's in `.gitignore` by default.

---

## Running / Запуск

### Auto-updating packs / Автообновляемые паки

```bash
cd mrkt_sticker
python sticker_pack.py
```

On first run (interactive mode) the script asks for:
- **Pack name** (URL slug, Telegram adds `_by_<botname>` automatically)
- **Pack title** (human-readable name shown in Telegram)

Then it creates:
- `<name>_by_<bot>`, `<name>_2_by_<bot>`, `<name>_3_by_<bot>` — main packs
- `unupgradedmrkt_by_<bot>` — unupgraded pack

And loops every 60 seconds, replacing sticker images in place.

### Interactive bot / Интерактивный бот

```bash
python bot.py
```

In Telegram:
| Command | What it does |
|---|---|
| `/start` | Welcome + command list |
| `/sticker <slug>` | Generate & send sticker image |
| `/price <slug>` | Text reply with price data |
| `/list` | All collections sorted by floor price |

You can run `bot.py` and `sticker_pack.py` at the same time — they don't conflict.

---

## VPS / systemd deployment

### 1. Put your code on the server

```bash
git clone https://github.com/MaVRodIch1/mrkt-sticker.git /opt/mrkt-sticker
cd /opt/mrkt-sticker/mrkt_sticker
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. Create `/opt/mrkt-sticker/mrkt_sticker/.env`

```env
TELEGRAM_BOT_TOKEN=...
OWNER_USER_ID=...
MRKT_CONTEST_KEY=...
NON_INTERACTIVE=1
PACK_NAME=giftprices
PACK_TITLE=@mrkt - best place to trade gifts with 0%
```

With `NON_INTERACTIVE=1`, the script skips all `input()` calls.

### 3. Create a systemd service

Create `/etc/systemd/system/mrkt-sticker.service`:

```ini
[Unit]
Description=MRKT Sticker Pack auto-updater
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/mrkt-sticker/mrkt_sticker
ExecStart=/opt/mrkt-sticker/mrkt_sticker/.venv/bin/python sticker_pack.py
Restart=always
RestartSec=10
User=www-data
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

### 4. Enable & start

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mrkt-sticker
sudo journalctl -u mrkt-sticker -f     # follow logs
```

To run the interactive bot as a second service, duplicate the unit file:

```bash
sudo cp /etc/systemd/system/mrkt-sticker.service /etc/systemd/system/mrkt-bot.service
sudo sed -i 's/sticker_pack.py/bot.py/' /etc/systemd/system/mrkt-bot.service
sudo sed -i 's/MRKT Sticker Pack auto-updater/MRKT Sticker Bot/' /etc/systemd/system/mrkt-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now mrkt-bot
```

---

## Sticker packs explained / Как устроены паки

### 3 main packs / 3 основных пака

Each main pack holds up to **50 stickers**. Collections are sorted by floor price (descending) and distributed:
- Pack 1 → 50 most expensive
- Pack 2 → next 50
- Pack 3 → next 50

Max coverage: **150 collections**.

### 4th pack — unupgraded / 4-й пак неапгреднутых

Some gifts have both a **regular** and an **upgraded** version. The upgraded version is usually much more expensive. Without splitting, the regular version would drown in the main packs.

The 4th pack collects only the **regular (cheaper)** versions. Configured in `sticker_pack.py`:

```python
UNUPGRADED_SLUGS = [
    "trojanhorse", "mask", "coffin", "gravestone",
    "durovsboots", "durovscoat", "ufcbox",
    "khabibspapakha", "durovsfigurine", "airplane",
]
```

Logic per slug in this list:
| Case | Regular version | Upgraded version |
|---|---|---|
| 2 price tiers returned by API | → 4th pack | → main packs |
| Only 1 tier | → 4th pack only (excluded from main) | — |

**Stale cleanup**: if you remove a slug from `UNUPGRADED_SLUGS`, its sticker is deleted from the 4th pack on the next cycle.

---

## Customization / Настройка

### Change the unupgraded list

Edit `mrkt_sticker/sticker_pack.py`:

```python
UNUPGRADED_SLUGS = [
    "trojanhorse", "mask", ...,
    "myslug",           # add your slug here (lowercase, no special chars)
]
```

### Change pack count or size

```python
# sticker_pack.py
NUM_MAIN_PACKS = 3      # number of main packs
MAX_STICKERS = 50       # Telegram hard cap is 120 for emoji-style, 50 for mask
UPDATE_INTERVAL = 60    # seconds
```

### Override a gift image

Drop a `<slug>.png` (or `.webp`/`.jpg`) into `mrkt_sticker/gift_overrides/`. It takes priority over whatever is in `gift_cache/`.

### Change card style

All drawing lives in `sticker_image.py`:
- `draw_top_pulse` — neon pulse line
- `draw_growth_effects` / `draw_drop_effects` — green/red animation
- `draw_heartbeat` — ECG line behind price
- `draw_mrkt_watermark` — diagonal watermark

Card dimensions: `W = H = 512`, corner radius: `CORNER = 48`.

---

## Files breakdown / Что делает каждый файл

### `mrkt_parser.py`

MRKT Contest API client + local 24h price history.

| Function | Purpose |
|---|---|
| `fetch_mrkt_prices(api_key=None)` | GET `contest.tgmrkt.io/contest/v1/gifts-collections`, returns list of dicts with `slug`, `floor_price` (TON), `change_24h` |
| `normalize_slug(value)` | `"Plush Pepe"` → `"plushpepe"` (regex `[^a-z0-9]`) |
| `_load_history` / `_save_history` | Reads/writes `mrkt_price_history.json` |
| `_prune_history(history, now)` | Drops entries older than 26h |
| `_compute_change(entries, current, now)` | Finds entry closest to `now - 24h` (must be ≥1h old), returns `((current - old) / old) * 100` |

**Output schema:**
```python
{
    "slug": "plushpepe",
    "title": "Plush Pepe",
    "name": "plush_pepe",
    "floor_price": 7550.0,    # TON
    "change_24h": 2.5,        # % (0.0 if no history)
    "supply": 0,              # not provided by MRKT API
    "_source": "mrkt",
}
```

### `sticker_pack.py`

Main entry point. Loop that drives everything.

| Function | Purpose |
|---|---|
| `fetch_collections()` | Calls `fetch_mrkt_prices`, splits into `(main, unupgraded)` |
| `fetch_ton_rate()` | TON/USD from Binance |
| `load_gift_images(bot)` | Loads overrides → disk cache → downloads missing |
| `sync_sticker_pack(bot, set_name, collections, ton_usd, state, pack_num)` | Creates or replaces stickers in a main pack |
| `sync_unupgraded_pack(bot, set_name, collections, ton_usd, state)` | Same as above + stale-sticker cleanup |
| `prompt_pack_settings(username)` | Interactive prompt OR reads env vars if `NON_INTERACTIVE=1` |
| `main()` | 60s loop |

### `sticker_image.py`

Pure image generator (no network, no Telegram). Produces 512×512 WebP bytes.

| Function | Purpose |
|---|---|
| `generate_sticker(col, ton_usd, fmt, gift_img)` | Main entry |
| `format_slug(slug)` | `DurovsCap` → `DUROV'S CAP` |
| `draw_top_pulse` | Neon pulse line (4-layer glow) |
| `draw_gold_glow` | Radial gold glow under gift image |
| `draw_mrkt_watermark` | Diagonal watermark |
| `draw_growth_effects` | Green glow + sparkles + up-arrows |
| `draw_drop_effects` | Red glow + falling particles |
| `draw_heartbeat` | ECG-style line behind price |

### `bot.py`

Interactive Telegram bot (not required for the auto-updater to work).

| Command | What it does |
|---|---|
| `/start` | Welcome message |
| `/sticker <slug>` | Generate and send sticker |
| `/price <slug>` | Text reply with price |
| `/list` | All collections sorted by floor |

### `fix_images.py`

One-off utility script for cleaning/repairing cached gift images.

---

## External APIs / Внешние API

| API | Endpoint | Auth | Purpose |
|---|---|---|---|
| MRKT Contest | `https://contest.tgmrkt.io/contest/v1/gifts-collections` | `X-CONTEST-KEY: <uuid>` | Floor prices (nanoTON) |
| Binance | `https://api.binance.com/api/v3/ticker/price?symbol=TONUSDT` | — | TON/USD rate |
| changes.tg | `https://api.changes.tg/original/<gift_id>.png` | — | Gift thumbnails |
| Telegram | Bot API | Bot token | Pack CRUD |

**Rate limits / Ограничения:**
- MRKT Contest: responses cached for 60s by the server, so the 60-second loop is fine
- Telegram Bot API: ~30 messages/sec global; sticker updates are self-throttled with `asyncio.sleep(0.35)` between operations

---

## Troubleshooting / Решение проблем

### `Bad Request: invalid sticker set name is specified`

You entered non-Latin characters (e.g. Cyrillic) as the pack name. Telegram only accepts `[a-z0-9_]` for pack slugs. **Switch to English keyboard layout** and re-run.

If you already have a corrupt `sticker_state.json`, delete it and re-run:

```bash
rm mrkt_sticker/sticker_state.json
python mrkt_sticker/sticker_pack.py
```

### `MRKT_CONTEST_KEY is not set`

Your `.env` is missing or not loaded. Make sure `mrkt_sticker/.env` exists (note the path — it lives inside `mrkt_sticker/`, not the repo root).

### `401 Unauthorized` from MRKT API

- Key is wrong, expired, or missing
- You're hitting the wrong host (must be `contest.tgmrkt.io`)

### Packs not updating

Check logs:

```bash
sudo journalctl -u mrkt-sticker -f
```

Common causes:
- Telegram rate limit (script retries automatically)
- Bot token revoked — generate a new one via @BotFather
- Network issue — the loop catches and retries on the next cycle

### `change_24h` is always 0

This is normal for the **first 24 hours** — the price history file (`mrkt_price_history.json`) has to accumulate data. After 24h+ of continuous running, changes start showing.

If it stays at 0 after 24h, check that `mrkt_price_history.json` is being written (same folder as `sticker_pack.py`, not inside the repo root).

### Sticker image has no gift thumbnail

The slug isn't in `SLUG_TO_GIFT_ID` or the image didn't download. Fixes:
1. Drop a file into `mrkt_sticker/gift_overrides/<slug>.png`
2. Add the MTProto gift ID to `SLUG_TO_GIFT_ID` in `sticker_pack.py`

---

## FAQ

**Can I run this on Windows?**
Yes. Use PowerShell or Git Bash. Systemd section doesn't apply — use Task Scheduler or NSSM instead.

**Do I need a server?**
No — a laptop works fine for testing. For 24/7 updates you want a small VPS (any $3–5/mo Linux droplet is enough).

**How much bandwidth does it use?**
~50 MB/day. Each 60-second cycle is a few KB of API calls + a few sticker image uploads.

**Can I rename the packs later?**
Telegram sticker pack names are **permanent** once created. You'd have to create new packs under different names.

**Can I transfer packs to another bot?**
No. Packs belong to the bot that created them.

**Why is my 24h change 0.0%?**
See the [troubleshooting section](#troubleshooting--решение-проблем) — history needs 24h+ of data.

**Why do I need 3 packs?**
Telegram caps static sticker packs at 120 stickers each. 3 packs × 50 = 150 gives us room to grow without hitting limits, and a round number makes the UX nicer.

---

## License

Private project. Do not redistribute without permission of the author.
