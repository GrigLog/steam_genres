"""Shared HTTP helpers for Steam API access."""

import json
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ── HTTP session ─────────────────────────────────────────────────────────

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
})

AGE_GATE_COOKIES = {
    "birthtime": "315576000",
    "lastagecheckage": "1-January-1980",
    "wants_mature_content": "1",
    "mature_content": "1",
}


def _prime_age_gate_cookies() -> None:
    for name, value in AGE_GATE_COOKIES.items():
        SESSION.cookies.set(name, value, domain="store.steampowered.com", path="/")


def fetch_with_retry(url: str, params: dict | None = None,
                     max_retries: int = 5) -> requests.Response:
    _prime_age_gate_cookies()
    for attempt in range(max_retries):
        resp = SESSION.get(url, params=params, timeout=30)
        if resp.status_code == 429:
            wait = max(2 ** attempt * 5, 30)
            print(f"  429 — ждём {wait}с (попытка {attempt + 1}/{max_retries})")
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp
    resp.raise_for_status()
    return resp


def _rate_limit(min_interval: float = 1.5):
    now = time.monotonic()
    last = getattr(_rate_limit, "_last", 0.0)
    wait = min_interval - (now - last)
    if wait > 0:
        time.sleep(wait)
    _rate_limit._last = time.monotonic()

# ── JSON I/O ─────────────────────────────────────────────────────────────

def load_json(path: Path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

# ── Appdetails fields (used by fetch_app_data and stage 3 merge) ─────────

APPDETAIL_KEYS: tuple[str, ...] = (
    "coming_soon",
    "release_date",
    "genres",
    "is_free",
    "initial_price_usd",
    "snapshot_price_usd",
    "snapshot_discount",
)

def needs_appdetails(record: dict) -> list[str]:
    """True if any appdetails field is missing (None)."""
    missing_required = [k for k in ("coming_soon", "release_date", "genres", "is_free") if record.get(k) is None]
    missing_price = [k for k in ("initial_price_usd", "snapshot_price_usd", "snapshot_discount") if record.get(k) is None]
    missing = missing_required
    if not record.get("is_free") and not record.get("coming_soon"):
        missing += missing_price
    return missing


def needs_reviews(record: dict) -> bool:
    return record.get("total_reviews") is None or record.get("positive_reviews") is None

def needs_tags(record: dict) -> bool:
    return record.get("tags") is None


def merge_appdetails(record: dict, fresh: dict | None) -> None:
    """Fill only keys that are still None in record from fresh (from fetch_app_data)."""
    if fresh is None:
        return
    for k in APPDETAIL_KEYS:
        if record.get(k) is None:
            record[k] = fresh.get(k)

# ── App data available on the store page (release_date, genres, price) ─

def fetch_appdetails(appid: int, cc: str = "us") -> dict | None:
    """Single appdetails call → release_date, genres, is_free, prices.

    On success returns a dict with all APPDETAIL_KEYS; values may be None if absent in API.
    On total failure (no success payload) returns None.
    """
    _rate_limit()
    try:
        r = fetch_with_retry(
            "https://store.steampowered.com/api/appdetails",
            {"appids": appid, "cc": cc},
        )
        ad = r.json().get(str(appid), {})
        if not ad.get("success"):
            return None
        data = ad.get("data", {})

        rd = data.get("release_date")
        if rd is None:
            coming_soon = None
            release_date = None
        else:
            coming_soon = bool(rd.get("coming_soon", False))
            release_date = rd.get("date")

        genres_raw = data.get("genres")
        if not genres_raw:
            genres = None
        else:
            genres = [g["description"] for g in genres_raw if "description" in g]
            if not genres:
                genres = None

        is_free = data.get("is_free") if "is_free" in data else None

        price_raw = data.get("price_overview") or {}
        if not price_raw:
            initial_price = None
            final_price = None
            discount_percent = None
        else:
            initial_price = price_raw.get("initial")
            final_price = price_raw.get("final")
            discount_percent = price_raw.get("discount_percent")
            if initial_price is not None:
                initial_price /= 100
            if final_price is not None:
                final_price /= 100

        return {
            "coming_soon": coming_soon,
            "release_date": release_date,
            "genres": genres,
            "is_free": is_free,
            "initial_price_usd": initial_price,
            "snapshot_price_usd": final_price,
            "snapshot_discount": discount_percent,
        }
    except Exception:
        return None

# ── Reviews ──────────────────────────────────────────────────────────────

def fetch_reviews(appid: int) -> dict | None:
    _rate_limit()
    try:
        r = fetch_with_retry(
            f"https://store.steampowered.com/appreviews/{appid}",
            {"json": 1, "language": "all", "purchase_type": "all", "num_per_page": 0},
        )
        d = r.json()
        if d.get("success") != 1:
            return None
        qs = d["query_summary"]
        return {
            "positive_reviews": qs["total_positive"],
            "total_reviews": qs["total_reviews"],
        }
    except Exception:
        return None

# ── Tags (HTML scraping) ─────────────────────────────────────────────────

def fetch_tags(appid: int) -> list[str] | None:
    _rate_limit()
    try:
        r = fetch_with_retry(f"https://store.steampowered.com/app/{appid}",
                             {"l": "english"})
        soup = BeautifulSoup(r.text, "lxml")
        tags = []
        for a in soup.find_all("a", href=True):
            if "/tags/en/" in a["href"]:
                tags.append(a.get_text(strip=True))
        return tags if tags else None
    except Exception:
        return None
