#!/usr/bin/env python3
"""MRKT Sticker Pack — Auto-updating Telegram sticker packs.

Maintains 3 main packs (50 stickers each) with real-time floor prices
from the MRKT Contest API, plus a 4th pack for unupgraded gift versions.
"""

import io
import os
import re
import sys
import json
import time
import asyncio
import logging
from datetime import datetime

import aiohttp
from PIL import Image
from aiogram import Bot
from aiogram.types import InputSticker, BufferedInputFile

from sticker_image import generate_sticker
from mrkt_parser import fetch_mrkt_prices

# ─── Load .env ────────────────────────────────────────────────────
def load_dotenv():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip())

load_dotenv()

# ─── Config ───────────────────────────────────────────────────────
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_USER_ID", "0"))
UPDATE_INTERVAL = 300  # seconds between full cycles
API_SLEEP = 1.5  # seconds between Telegram sticker API calls
MAX_STICKERS = 50
NUM_MAIN_PACKS = 3
PRICE_PRECISION = 4  # decimal places for price comparison
CHANGE_PRECISION = 1  # decimal places for 24h change comparison

UNUPGRADED_SLUGS = [
    "trojanhorse", "mask", "coffin", "gravestone",
    "durovsboots", "durovscoat", "ufcbox",
    "khabibspapakha", "durovsfigurine", "airplane",
]
UNUPGRADED_SET = {s.lower() for s in UNUPGRADED_SLUGS}

BINANCE_API = "https://api.binance.com/api/v3/ticker/price?symbol=TONUSDT"

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sticker_state.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("mrkt-pack")

if not BOT_TOKEN:
    sys.exit("❌ TELEGRAM_BOT_TOKEN не задан! Добавьте в .env")
if not OWNER_ID:
    sys.exit("❌ OWNER_USER_ID не задан! Узнайте свой ID у @userinfobot")

# ─── Flood control ───────────────────────────────────────────────

_flood_until = 0.0


class FloodControlError(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


def _check_flood():
    remaining = _flood_until - time.time()
    if remaining > 0:
        raise FloodControlError(int(remaining))


def _on_flood(e):
    global _flood_until
    m = re.search(r"[Rr]etry (?:in|after) (\d+)", str(e))
    if m:
        secs = int(m.group(1))
        _flood_until = time.time() + secs + 60
        log.error(f"FLOOD CONTROL: retry after {secs}s — all sticker ops paused")
        raise FloodControlError(secs) from e


def _is_flood(e):
    s = str(e).lower()
    return "flood control" in s or "too many requests" in s


# ─── Price change detection ──────────────────────────────────────

def _price_changed(state, set_name, slug, floor_price, change_24h):
    rendered = state.get("_rendered", {}).get(set_name, {}).get(slug)
    if not rendered:
        return True
    if round(floor_price, PRICE_PRECISION) != round(rendered.get("p", 0), PRICE_PRECISION):
        return True
    if round(change_24h, CHANGE_PRECISION) != round(rendered.get("c", 0), CHANGE_PRECISION):
        return True
    return False


def _mark_rendered(state, set_name, slug, floor_price, change_24h):
    rendered = state.setdefault("_rendered", {}).setdefault(set_name, {})
    rendered[slug] = {"p": floor_price, "c": change_24h}


EMOJI_MAP = {
    "plushpepe": "🐸", "durovscap": "🧢", "eternalrose": "🌹",
    "recordplayer": "🎵", "swisswatch": "⌚", "poolfloat": "🦆",
    "moodpack": "🎒", "santahat": "🎅", "heartlocket": "💝",
    "gingerman": "🍪", "signetring": "💍", "diamondring": "💎",
    "tophat": "🎩", "jesterhat": "🃏", "magicpotion": "🧪",
    "madpumpkin": "🎃", "eternalcandle": "🕯️", "lovepotion": "💕",
    "toybear": "🧸", "minioscar": "🏆", "sakuraflower": "🌸",
    "snoopDogg": "🐶", "ufcstrike": "🥊", "easteregg": "🥚",
}

# CDN для картинок подарков (changes.tg)
CHANGES_TG_API = "https://api.changes.tg"

# Кэш загруженных картинок подарков: slug -> PIL.Image
gift_images_cache = {}


def get_emoji(slug):
    return EMOJI_MAP.get(slug.lower(), "🎁")


# ─── Gift image loading (via api.changes.tg) ────────────────

GIFT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gift_cache")
GIFT_OVERRIDES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gift_overrides")

# Маппинг slug (из giftstat API) -> MTProto gift ID (для api.changes.tg)
# URL картинки: api.changes.tg/original/{id}.png
# Источник: api.changes.tg/gift/{id} + маппинг display name -> slug
SLUG_TO_GIFT_ID = {
    "plushpepe": "5936013938331222567",
    "durovscap": "5915521180483191380",
    "eternalrose": "5882125812596999035",
    "recordplayer": "5856973938650776169",
    "swisswatch": "5936043693864651359",
    "poolfloat": "5832644211639321671",
    "moodpack": "5886756255493523118",
    "santahat": "5983471780763796287",
    "heartlocket": "5868455043362980631",
    "gingerman": "5983484377902875708",
    "signetring": "5936085638515261992",
    "preciouspeach": "5933671725160989227",
    "magicpotion": "5846226946928673709",
    "kissedfrog": "5845776576658015084",
    "hexpot": "5825801628657124140",
    "evileye": "5825480571261813595",
    "sharptounge": "5841689550203650524",
    "trappedheart": "5841391256135008713",
    "skullflower": "5839038009193792264",
    "scaredcat": "5837059369300132790",
    "spyagaric": "5821261908354794038",
    "homemadecake": "5783075783622787539",
    "genielamp": "5933531623327795414",
    "jesterhat": "5933590374185435592",
    "witchhat": "5821384757304362229",
    "hangingstar": "5915733223018594841",
    "lovecandle": "5915550639663874519",
    "voodoodoll": "5836780359634649414",
    "madpumpkin": "5841632504448025405",
    "hypnolollipop": "5825895989088617224",
    "bunnymuffin": "5935936766358847989",
    "astralshard": "5933629604416717361",
    "flyingbroom": "5837063436634161765",
    "crystalball": "5841336413697606412",
    "eternalcandle": "5821205665758053411",
    "lootbag": "5868659926187901653",
    "lovepotion": "5868348541058942091",
    "toybear": "5868220813026526561",
    "diamondring": "5868503709637411929",
    "sakuraflower": "5933937398953018107",
    "tophat": "5897593557492957738",
    "minioscar": "5879737836550226478",
    "lolpop": "5170594532177215681",
    "iongem": "5843762284240831056",
    "starnotepad": "5936017773737018241",
    "deskcalendar": "5782988952268964995",
    "bdaycandle": "5782984811920491178",
    "jellyBunny": "5915502858152706668",
    "spicedwine": "5913442287462908725",
    "perfumebottle": "5913517067138499193",
    "berrybox": "5882252952218894938",
    "vintagecigar": "5857140566201991735",
    "cookieheart": "6001538689543439169",
    "jinglebells": "6001473264306619020",
    "snowmittens": "5980789805615678057",
    "sleighbell": "5981026247860290310",
    "winterwreath": "5983259145522906006",
    "snowglobe": "5981132629905245483",
    "electricskull": "5846192273657692751",
    "tamagadget": "6023752243218481939",
    "candycane": "6003373314888696650",
    "nekohelmet": "5933793770951673155",
    "lunarsnake": "6028426950047957932",
    "partysparkler": "6003643167683903930",
    "xmasstocking": "6003767644426076664",
    "bigyear": "6028283532500009446",
    "holidaydrink": "6003735372041814769",
    "gemsignet": "5859442703032386168",
    "lightsword": "5897581235231785485",
    "restlessjar": "5870784783948186838",
    "nailbracelet": "5870720080265871962",
    "heroichelmet": "5895328365971244193",
    "bowtie": "5895544372761461960",
    "lushbouquet": "5871002671934079382",
    "whipcupcake": "5933543975653737112",
    "joyfullbundle": "5870862540036113469",
    "cupidcharm": "5868561433997870501",
    "valentinebox": "5868595669182186720",
    "snoopDogg": "6014591077976114307",
    "swagbag": "6012607142387778152",
    "snoopcigar": "6012435906336654262",
    "lowrider": "6014675319464657779",
    "westsisesign": "6014697240977737490",
    "stellarrocket": "6042113507581755979",
    "jollychimp": "6005880141270483700",
    "moonpendant": "5998981470310368313",
    "ionicdryer": "5167939598143193218",
    "inputkey": "5870972044522291836",
    "mightyarm": "5895518353849582541",
    "artisanbrick": "6005797617768858105",
    "cloverpin": "5960747083030856414",
    "skystilettos": "5870947077877400011",
    "freshsocks": "5895603153683874485",
    "happybrownie": "6006064678835323371",
    "icecream": "5900177027566142759",
    "springbasket": "5773725897517433693",
    "instantramen": "6005564615793050414",
    "faithamulet": "6003456431095808759",
    "moussecake": "5935877878062253519",
    "blingbinky": "5902339509239940491",
    "moneypot": "5963238670868677492",
    "prettyposy": "5933737850477478635",
    "bonedring": "5870661333703197240",
    "petsnake": "6023917088358269866",
    "snakebox": "6023679164349940429",
    "jackinthebox": "6005659564635063386",
    "easteregg": "5773668482394620318",
    "khabibspapakha": "5839094187366024301",
    "ufcstrike": "5882260270843168924",
    "victorymedal": "5830340739074097859",
    "rarebird": "5999116401002939514",
    "timelessbook": "5886387158889005864",
    "chillflame": "5999277561060787166",
    "vicecream": "5898012527257715797",
    # Алиасы — giftstat использует другие slug'и для этих подарков
    "bondedring": "5870661333703197240",     # bonedring -> bondedring
    "gingercookie": "5983484377902875708",   # gingerman -> gingercookie
    "jellybunny": "5915502858152706668",     # jellyBunny -> jellybunny
    "joyfulbundle": "5870862540036113469",   # joyfullbundle -> joyfulbundle
    "sharptongue": "5841689550203650524",    # sharptounge -> sharptongue
    "snoopdogg": "6014591077976114307",      # snoopDogg -> snoopdogg
    "westsidesign": "6014697240977737490",   # westsisesign -> westsidesign
}


async def load_gift_images(bot: Bot):
    """Скачивает PNG-картинки подарков из api.changes.tg и кэширует на диск."""
    global gift_images_cache

    os.makedirs(GIFT_CACHE_DIR, exist_ok=True)

    # Загружаем override-картинки (приоритет над API)
    if os.path.isdir(GIFT_OVERRIDES_DIR):
        for fname in os.listdir(GIFT_OVERRIDES_DIR):
            if fname.lower().endswith((".png", ".webp", ".jpg", ".jpeg")):
                slug = os.path.splitext(fname)[0].lower()
                path = os.path.join(GIFT_OVERRIDES_DIR, fname)
                try:
                    gift_images_cache[slug] = Image.open(path).copy()
                    log.info(f"  Override loaded: {slug}")
                except Exception:
                    pass

    # Загружаем уже скачанные с диска
    loaded = 0
    for slug, gid in SLUG_TO_GIFT_ID.items():
        if slug in gift_images_cache:
            continue  # skip if override already loaded
        path = os.path.join(GIFT_CACHE_DIR, f"{slug}.png")
        if os.path.exists(path):
            try:
                gift_images_cache[slug] = Image.open(path).copy()
                loaded += 1
            except Exception:
                pass

    if loaded > 0:
        log.info(f"Loaded {loaded} gift images from cache")

    # Скачиваем недостающие
    missing = {s: gid for s, gid in SLUG_TO_GIFT_ID.items() if s not in gift_images_cache}
    if not missing:
        return

    log.info(f"Downloading {len(missing)} gift images from api.changes.tg...")
    async with aiohttp.ClientSession() as session:
        for slug, gift_id in missing.items():
            url = f"{CHANGES_TG_API}/original/{gift_id}.png"
            path = os.path.join(GIFT_CACHE_DIR, f"{slug}.png")
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        data = await r.read()
                        with open(path, "wb") as f:
                            f.write(data)
                        gift_images_cache[slug] = Image.open(io.BytesIO(data)).copy()
                        log.info(f"  ✓ {slug} (gift #{gift_id}, {len(data)} bytes)")
                    else:
                        log.warning(f"  ✗ {slug}: HTTP {r.status}")
            except Exception as e:
                log.warning(f"  ✗ {slug}: {e}")
            await asyncio.sleep(0.2)

    # Итоговый отчёт / Summary report
    total = len(SLUG_TO_GIFT_ID)
    found = len(gift_images_cache)
    failed = total - found
    log.info(f"Gift images ready: {found}/{total}")
    if failed > 0:
        missing_slugs = [s for s in SLUG_TO_GIFT_ID if s not in gift_images_cache]
        log.warning(
            f"⚠ {failed} gift images not found! "
            f"Stickers will render without thumbnails. "
            f"Fix: add images to gift_overrides/ folder."
        )
        log.warning(f"  Missing: {', '.join(missing_slugs[:20])}"
                    + (f" ... and {len(missing_slugs)-20} more" if len(missing_slugs) > 20 else ""))


async def try_fetch_gift_image(slug, collections):
    """Пытается найти gift_id в данных коллекции и скачать картинку."""
    if slug in gift_images_cache:
        return gift_images_cache[slug]

    # Ищем gift_id в данных коллекции
    for col in collections:
        if col.get("slug", "").lower() == slug:
            gift_id = col.get("gift_id") or col.get("id") or col.get("giftId")
            if gift_id:
                SLUG_TO_GIFT_ID[slug] = gift_id
                path = os.path.join(GIFT_CACHE_DIR, f"{slug}.png")
                url = f"{CHANGES_TG_API}/original/{gift_id}.png"
                try:
                    async with aiohttp.ClientSession() as session:
                        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                            if r.status == 200:
                                data = await r.read()
                                with open(path, "wb") as f:
                                    f.write(data)
                                gift_images_cache[slug] = Image.open(io.BytesIO(data)).copy()
                                log.info(f"  Fetched gift image for {slug} (id={gift_id})")
                                return gift_images_cache[slug]
                except Exception:
                    pass
    return None


def match_gift_image(slug):
    """Возвращает PIL.Image подарка для данного slug или None."""
    return gift_images_cache.get(slug.lower())


# ─── State ────────────────────────────────────────────────────────

def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"stickers": {}, "set_name": ""}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# ─── Data fetching ───────────────────────────────────────────────

async def fetch_ton_rate():
    async with aiohttp.ClientSession() as s:
        try:
            async with s.get(BINANCE_API, timeout=aiohttp.ClientTimeout(total=10)) as r:
                d = await r.json()
                return float(d.get("price", 7.2))
        except Exception as e:
            log.warning(f"TON rate error: {e}")
            return 7.2


async def fetch_collections():
    """Fetch MRKT prices and split into main + unupgraded lists.

    Returns (main_list, unupgraded_list):
    - For slugs in UNUPGRADED_SET with 2+ price tiers: cheapest → unupgraded, most expensive → main.
    - For slugs in UNUPGRADED_SET with only one tier: goes to unupgraded only.
    - Other slugs: most expensive entry → main.
    """
    prices = await fetch_mrkt_prices()
    if not prices:
        return [], []

    by_slug = {}
    for p in prices:
        by_slug.setdefault(p["slug"], []).append(p)

    main_list = []
    unupgraded_list = []

    for slug, entries in by_slug.items():
        entries.sort(key=lambda e: e["floor_price"])
        cheapest = entries[0]
        most_expensive = entries[-1]

        if slug in UNUPGRADED_SET:
            has_two_tiers = (
                len(entries) >= 2
                and cheapest["floor_price"] != most_expensive["floor_price"]
            )
            if has_two_tiers:
                unupgraded_list.append(cheapest)
                main_list.append(most_expensive)
            else:
                unupgraded_list.append(cheapest)
        else:
            main_list.append(most_expensive)

    main_list.sort(key=lambda c: -c["floor_price"])
    unupgraded_list.sort(key=lambda c: -c["floor_price"])
    return main_list, unupgraded_list


# ─── Sticker pack management ─────────────────────────────────────


async def sync_sticker_pack(bot: Bot, set_name, collections, ton_usd, state, pack_num=1):
    """Создаёт или обновляет один стикерпак (до 50 стикеров)."""
    pack_state = state.setdefault(set_name, {})

    # Проверяем существование пака
    existing = None
    try:
        existing = await bot.get_sticker_set(name=set_name)
        log.info(f"  Pack {set_name}: {len(existing.stickers)} stickers")
    except Exception:
        pass

    if not existing:
        # ═══ Создаём новый пак ═══
        if not collections:
            return

        col = collections[0]
        slug = col.get("slug", "unknown")
        gift_img = match_gift_image(slug)
        webp = generate_sticker(col, ton_usd, fmt="WEBP", gift_img=gift_img)

        try:
            sticker = InputSticker(
                sticker=BufferedInputFile(webp, filename=f"{slug}.webp"),
                emoji_list=[get_emoji(slug)],
                format="static",
            )
            await bot.create_new_sticker_set(
                user_id=OWNER_ID,
                name=set_name,
                title=f"{state.get('_pack_title', '@mrkt - best place to trade gifts with 0%')} #{pack_num}",
                stickers=[sticker],
            )
            log.info(f"  ✓ Pack created: https://t.me/addstickers/{set_name}")

            sset = await bot.get_sticker_set(name=set_name)
            pack_state[slug.lower()] = sset.stickers[0].file_id

            for col in collections[1:MAX_STICKERS]:
                await asyncio.sleep(API_SLEEP)
                await _add_sticker(bot, set_name, col, ton_usd, pack_state)

        except Exception as e:
            log.error(f"  Failed to create pack: {e}")

    else:
        # ═══ Обновляем существующий пак ═══
        existing_file_ids = {s.file_id for s in existing.stickers}

        updated = 0
        skipped = 0
        for col in collections[:MAX_STICKERS]:
            _check_flood()

            slug = col.get("slug", "")
            if not slug:
                continue
            slug_lower = slug.lower()
            floor_price = col.get("floor_price", 0)
            change_24h = col.get("change_24h", 0)

            old_fid = pack_state.get(slug_lower)

            if old_fid and old_fid in existing_file_ids:
                if not _price_changed(state, set_name, slug_lower, floor_price, change_24h):
                    skipped += 1
                    continue

                gift_img = match_gift_image(slug)
                webp = generate_sticker(col, ton_usd, fmt="WEBP", gift_img=gift_img)
                try:
                    new_sticker = InputSticker(
                        sticker=BufferedInputFile(webp, filename=f"{slug}.webp"),
                        emoji_list=[get_emoji(slug)],
                        format="static",
                    )
                    await bot.replace_sticker_in_set(
                        user_id=OWNER_ID,
                        name=set_name,
                        old_sticker=old_fid,
                        sticker=new_sticker,
                    )
                    updated += 1
                    _mark_rendered(state, set_name, slug_lower, floor_price, change_24h)

                    sset = await bot.get_sticker_set(name=set_name)
                    _refresh_file_ids(pack_state, sset)

                except Exception as e:
                    if _is_flood(e):
                        _on_flood(e)
                    log.warning(f"    Replace failed for {slug}: {e}")
                    try:
                        await asyncio.sleep(API_SLEEP)
                        await bot.delete_sticker_from_set(sticker=old_fid)
                        del pack_state[slug_lower]
                        await asyncio.sleep(API_SLEEP)
                        await _add_sticker(bot, set_name, col, ton_usd, pack_state, webp=webp)
                        _mark_rendered(state, set_name, slug_lower, floor_price, change_24h)
                        updated += 1
                    except FloodControlError:
                        raise
                    except Exception as e2:
                        if _is_flood(e2):
                            _on_flood(e2)
                        log.error(f"    Fallback also failed for {slug}: {e2}")
            else:
                await _add_sticker(bot, set_name, col, ton_usd, pack_state)
                _mark_rendered(state, set_name, slug_lower, floor_price, change_24h)
                updated += 1

            await asyncio.sleep(API_SLEEP)

        log.info(f"  Updated {updated}, skipped {skipped} unchanged stickers")

    state[set_name] = pack_state
    save_state(state)


def _refresh_file_ids(pack_state, sset):
    """Обновляет маппинг slug -> file_id из актуального стикерсета."""
    slugs = list(pack_state.keys())
    for i, sticker in enumerate(sset.stickers):
        if i < len(slugs):
            pack_state[slugs[i]] = sticker.file_id


async def _add_sticker(bot: Bot, set_name, col, ton_usd, pack_state, webp=None):
    """Добавляет один стикер в пак."""
    _check_flood()
    slug = col.get("slug", "")
    if webp is None:
        gift_img = match_gift_image(slug)
        webp = generate_sticker(col, ton_usd, fmt="WEBP", gift_img=gift_img)
    try:
        sticker = InputSticker(
            sticker=BufferedInputFile(webp, filename=f"{slug}.webp"),
            emoji_list=[get_emoji(slug)],
            format="static",
        )
        await bot.add_sticker_to_set(
            user_id=OWNER_ID,
            name=set_name,
            sticker=sticker,
        )
        sset = await bot.get_sticker_set(name=set_name)
        pack_state[slug.lower()] = sset.stickers[-1].file_id
        log.info(f"    + {slug} = {col.get('floor_price', 0):.2f} TON")
    except Exception as e:
        if _is_flood(e):
            _on_flood(e)
        log.warning(f"    ✗ Failed to add {slug}: {e}")


async def sync_unupgraded_pack(bot: Bot, set_name, collections, ton_usd, state):
    """Sync the 4th pack with unupgraded gift versions and remove stale stickers."""
    pack_state = state.setdefault(set_name, {})
    pack_title = f"{state.get('_pack_title', 'MRKT')} — Unupgraded"

    try:
        existing = await bot.get_sticker_set(name=set_name)
    except Exception:
        existing = None

    if not existing:
        if not collections:
            return
        first = collections[0]
        slug = first.get("slug", "unknown")
        gift_img = match_gift_image(slug)
        webp = generate_sticker(first, ton_usd, fmt="WEBP", gift_img=gift_img)
        try:
            sticker = InputSticker(
                sticker=BufferedInputFile(webp, filename=f"{slug}.webp"),
                emoji_list=[get_emoji(slug)],
                format="static",
            )
            await bot.create_new_sticker_set(
                user_id=OWNER_ID,
                name=set_name,
                title=pack_title,
                stickers=[sticker],
            )
            log.info(f"  ✓ Unupgraded pack created: https://t.me/addstickers/{set_name}")
            sset = await bot.get_sticker_set(name=set_name)
            pack_state[slug.lower()] = sset.stickers[0].file_id
            for col in collections[1:MAX_STICKERS]:
                await asyncio.sleep(API_SLEEP)
                await _add_sticker(bot, set_name, col, ton_usd, pack_state)
        except Exception as e:
            log.error(f"  Failed to create unupgraded pack: {e}")
            state[set_name] = pack_state
            save_state(state)
            return
    else:
        existing_file_ids = {s.file_id for s in existing.stickers}
        updated = 0
        skipped = 0
        for col in collections[:MAX_STICKERS]:
            _check_flood()

            slug = col.get("slug", "")
            if not slug:
                continue
            slug_lower = slug.lower()
            floor_price = col.get("floor_price", 0)
            change_24h = col.get("change_24h", 0)
            old_fid = pack_state.get(slug_lower)

            if old_fid and old_fid in existing_file_ids:
                if not _price_changed(state, set_name, slug_lower, floor_price, change_24h):
                    skipped += 1
                    continue

                gift_img = match_gift_image(slug)
                webp = generate_sticker(col, ton_usd, fmt="WEBP", gift_img=gift_img)
                try:
                    new_sticker = InputSticker(
                        sticker=BufferedInputFile(webp, filename=f"{slug}.webp"),
                        emoji_list=[get_emoji(slug)],
                        format="static",
                    )
                    await bot.replace_sticker_in_set(
                        user_id=OWNER_ID,
                        name=set_name,
                        old_sticker=old_fid,
                        sticker=new_sticker,
                    )
                    _mark_rendered(state, set_name, slug_lower, floor_price, change_24h)
                    updated += 1
                    sset = await bot.get_sticker_set(name=set_name)
                    _refresh_file_ids(pack_state, sset)
                except Exception as e:
                    if _is_flood(e):
                        _on_flood(e)
                    log.warning(f"    Replace failed for {slug}: {e}")
            else:
                await _add_sticker(bot, set_name, col, ton_usd, pack_state)
                _mark_rendered(state, set_name, slug_lower, floor_price, change_24h)
                updated += 1
            await asyncio.sleep(API_SLEEP)

        log.info(f"  Unupgraded: updated {updated}, skipped {skipped} unchanged")

    # Stale cleanup: remove stickers that are no longer in the current list
    current_slugs = {c.get("slug", "").lower() for c in collections[:MAX_STICKERS]}
    stale = [s for s in list(pack_state.keys()) if s not in current_slugs]
    for s in stale:
        pack_state.pop(s, None)

    if stale:
        try:
            sset = await bot.get_sticker_set(name=set_name)
            keep_ids = set(pack_state.values())
            for sticker in sset.stickers:
                if sticker.file_id not in keep_ids:
                    try:
                        await bot.delete_sticker_from_set(sticker=sticker.file_id)
                        await asyncio.sleep(API_SLEEP)
                    except Exception as e:
                        if _is_flood(e):
                            _on_flood(e)
                        log.warning(f"    Stale delete failed: {e}")
            log.info(f"  Cleaned {len(stale)} stale sticker(s) from unupgraded pack")
        except Exception as e:
            log.warning(f"    Stale cleanup fetch failed: {e}")

    state[set_name] = pack_state
    save_state(state)


# ─── Main loop ───────────────────────────────────────────────────

def prompt_pack_settings(username):
    """Ask user for pack names/title, or read from env vars in non-interactive mode."""
    suffix = f"_by_{username}"
    default_name = "giftprices"
    default_title = "@mrkt - best place to trade gifts with 0%"

    env_name = os.environ.get("PACK_NAME", "").strip()
    env_title = os.environ.get("PACK_TITLE", "").strip()
    non_interactive = os.environ.get("NON_INTERACTIVE", "").strip()

    def build_names(name):
        names = []
        for i in range(NUM_MAIN_PACKS):
            if i == 0:
                names.append(f"{name}{suffix}")
            else:
                names.append(f"{name}_{i+1}{suffix}")
        return names

    if env_name or non_interactive:
        user_name = env_name or default_name
        user_title = env_title or default_title
        pack_names = build_names(user_name)
        unupgraded_pack_name = f"unupgradedmrkt{suffix}"
        log.info(f"Non-interactive mode: packs={pack_names}, unupgraded={unupgraded_pack_name}")
        return pack_names, user_title, unupgraded_pack_name

    print("\n╔══════════════════════════════════════════════════╗")
    print("║       MRKT Sticker Pack — Setup                  ║")
    print("╚══════════════════════════════════════════════════╝")

    while True:
        print(f"\n  Pack name / Имя пака в ссылке t.me/addstickers/...")
        print(f"  (Telegram adds {suffix} automatically)")
        print(f"  For 3 packs: <name>{suffix}, <name>_2{suffix}, <name>_3{suffix}")
        print(f"  Default: {default_name}")
        user_name = input(f"\n  Enter name / Введите имя [{default_name}]: ").strip()
        if not user_name:
            user_name = default_name

        print(f"\n  Pack title / Название пака в Telegram")
        print(f"  Default: {default_title}")
        user_title = input(f"\n  Enter title / Введите название [{default_title}]: ").strip()
        if not user_title:
            user_title = default_title

        pack_names = build_names(user_name)
        unupgraded_pack_name = f"unupgradedmrkt{suffix}"

        print(f"\n  ┌─────────────────────────────────────────────┐")
        print(f"  │  Title: {user_title}")
        for i, pn in enumerate(pack_names):
            print(f"  │  Pack {i+1}: t.me/addstickers/{pn}")
        print(f"  │  Unupgraded: t.me/addstickers/{unupgraded_pack_name}")
        print(f"  └─────────────────────────────────────────────┘")

        confirm = input("\n  Confirm? / Подтвердить? [Y/n]: ").strip().lower()
        if confirm in ("", "y", "yes", "д", "да"):
            break
        print("  Retrying... / Повтор...\n")

    return pack_names, user_title, unupgraded_pack_name


async def main():
    bot = Bot(token=BOT_TOKEN)
    me = await bot.get_me()
    log.info(f"Bot: @{me.username}")

    pack_names, pack_title, unupgraded_pack_name = prompt_pack_settings(me.username)

    await load_gift_images(bot)

    state = load_state()
    state["_pack_title"] = pack_title

    print(f"""
╔══════════════════════════════════════════════════╗
║       MRKT Sticker Pack — Live Updater           ║
╠══════════════════════════════════════════════════╣
║  Bot: @{me.username:<42}║
║  Main packs: {NUM_MAIN_PACKS} x {MAX_STICKERS} stickers                       ║
║  Owner: {OWNER_ID:<41}║
║  Title: {pack_title:<41}║
║  Format: WebP 512x512 (static, auto-refresh)    ║
║  Interval: {UPDATE_INTERVAL}s (only changed prices)             ║
╠══════════════════════════════════════════════════╣""")
    for i, pn in enumerate(pack_names):
        print(f"║  #{i+1}: t.me/addstickers/{pn}")
    print(f"║  Unupgraded: t.me/addstickers/{unupgraded_pack_name}")
    print(f"╚══════════════════════════════════════════════════╝\n")

    cycle = 0
    while True:
        cycle += 1
        log.info(f"{'═' * 40}")
        log.info(f"Cycle #{cycle} — {datetime.now().strftime('%H:%M:%S')}")

        try:
            ton_usd = await fetch_ton_rate()
            main_collections, unupgraded_collections = await fetch_collections()

            if not main_collections and not unupgraded_collections:
                log.warning("No collections, skipping")
            else:
                log.info(
                    f"Fetched {len(main_collections)} main + "
                    f"{len(unupgraded_collections)} unupgraded, TON=${ton_usd:.2f}"
                )

                for i, pack_name in enumerate(pack_names):
                    chunk = main_collections[i * MAX_STICKERS : (i + 1) * MAX_STICKERS]
                    if not chunk:
                        break
                    log.info(f"Pack #{i+1} ({pack_name}): {len(chunk)} collections")
                    await sync_sticker_pack(bot, pack_name, chunk, ton_usd, state, i + 1)

                if unupgraded_collections:
                    log.info(
                        f"Unupgraded pack ({unupgraded_pack_name}): "
                        f"{len(unupgraded_collections)} collections"
                    )
                    await sync_unupgraded_pack(
                        bot, unupgraded_pack_name, unupgraded_collections, ton_usd, state
                    )

                total_main = sum(len(state.get(pn, {})) for pn in pack_names)
                total_unup = len(state.get(unupgraded_pack_name, {}))
                log.info(
                    f"✓ Total: {total_main} main + {total_unup} unupgraded stickers"
                )

        except FloodControlError as e:
            wait = e.retry_after + 60
            log.warning(f"Flood control hit — waiting {wait}s before next cycle")
            save_state(state)
            await asyncio.sleep(wait)
            continue

        except Exception as e:
            log.error(f"Error: {e}", exc_info=True)

        log.info(f"Next update in {UPDATE_INTERVAL}s...")
        await asyncio.sleep(UPDATE_INTERVAL)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Остановлен.")
    finally:
        # Suppress unclosed session warnings
        import warnings
        warnings.filterwarnings("ignore", message="Unclosed")
