"""MRKT Contest API parser with local 24h price history."""

import os
import re
import json
import time
import logging
from typing import Optional

import aiohttp

log = logging.getLogger("mrkt-parser")

MRKT_API_URL = "https://contest.tgmrkt.io/contest/v1/gifts-collections"
NANO_TON = 1_000_000_000

HISTORY_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "mrkt_price_history.json"
)
HISTORY_MAX_AGE = 26 * 3600
CHANGE_WINDOW = 24 * 3600
MIN_AGE_FOR_CHANGE = 3600


def normalize_slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _load_history() -> dict:
    try:
        with open(HISTORY_FILE) as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_history(history: dict) -> None:
    try:
        with open(HISTORY_FILE, "w") as f:
            json.dump(history, f)
    except OSError as e:
        log.warning(f"Failed to save price history: {e}")


def _prune_history(history: dict, now: float) -> None:
    cutoff = now - HISTORY_MAX_AGE
    for slug in list(history.keys()):
        fresh = [p for p in history[slug] if p.get("ts", 0) >= cutoff]
        if fresh:
            history[slug] = fresh
        else:
            del history[slug]


def _compute_change(entries: list, current: float, now: float) -> float:
    target = now - CHANGE_WINDOW
    best = None
    best_diff = None
    for p in entries:
        ts = p.get("ts", 0)
        if ts > now - MIN_AGE_FOR_CHANGE:
            continue
        diff = abs(ts - target)
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best = p
    if not best:
        return 0.0
    old = best.get("price", 0)
    if not old:
        return 0.0
    return ((current - old) / old) * 100.0


async def fetch_mrkt_prices(api_key: Optional[str] = None) -> list:
    """Fetch gift collections from MRKT Contest API and compute 24h change from local history."""
    key = api_key or os.environ.get("MRKT_CONTEST_KEY", "")
    if not key:
        log.error("MRKT_CONTEST_KEY is not set")
        return []

    headers = {"X-CONTEST-KEY": key}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                MRKT_API_URL,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status != 200:
                    body = await r.text()
                    log.warning(f"MRKT API HTTP {r.status}: {body[:200]}")
                    return []
                data = await r.json()
    except Exception as e:
        log.warning(f"MRKT API error: {e}")
        return []

    if not isinstance(data, list):
        log.warning(f"MRKT API returned unexpected payload type: {type(data).__name__}")
        return []

    now = time.time()
    history = _load_history()

    results = []
    for item in data:
        floor_raw = item.get("floorPrice")
        if floor_raw in (None, "", 0, "0"):
            continue
        try:
            floor_nano = int(floor_raw)
        except (ValueError, TypeError):
            continue
        if floor_nano <= 0:
            continue

        title = item.get("title") or ""
        name = item.get("name") or title
        slug = normalize_slug(name) or normalize_slug(title)
        if not slug:
            continue
        if slug.isdigit():
            # Skip collections whose name is only a numeric gift ID
            continue

        floor_ton = floor_nano / NANO_TON

        entries = history.setdefault(slug, [])
        change = _compute_change(entries, floor_ton, now)
        entries.append({"ts": now, "price": floor_ton})

        results.append({
            "slug": slug,
            "title": title,
            "name": item.get("name") or "",
            "floor_price": floor_ton,
            "change_24h": change,
            "supply": 0,
            "_source": "mrkt",
        })

    _prune_history(history, now)
    _save_history(history)

    results.sort(key=lambda r: -r["floor_price"])
    return results
