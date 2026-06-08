"""
Скрипт для скачивания данных об играх Steam.

Результат: JSON-файл с метаданными сбора и информацией о каждой игре
(отзывы, цена, теги), вышедшей в заданном диапазоне дат.

Использование:
    uv run python fetch_data.py [--min-date 2026-01-01] [--max-date 2026-04-01] [--cc us] [-o cache/app_data.json]
"""

import argparse
import json
import time
from datetime import datetime, date
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from tqdm.auto import tqdm

# ── Константы ──────────────────────────────────────────────────────────

DEFAULT_OUTPUT = Path("cache") / "app_data.json"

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

# ── Кеш ────────────────────────────────────────────────────────────────

def load_json_cache(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_json_cache(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

# ── HTTP ───────────────────────────────────────────────────────────────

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


def _rate_limit(min_interval: float = 0.35):
    now = time.monotonic()
    last = getattr(_rate_limit, "_last", 0.0)
    wait = min_interval - (now - last)
    if wait > 0:
        time.sleep(wait)
    _rate_limit._last = time.monotonic()

# ── Фаза 1: поиск игр по дате ─────────────────────────────────────────

def parse_search_html(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    results = []
    for link in soup.find_all("a"):
        appid_str = link.get("data-ds-appid", "")
        if not appid_str or not appid_str.isdigit():
            continue
        name_el = link.find("span", class_="title")
        date_el = link.find("div", class_="search_released")
        results.append({
            "appid": int(appid_str),
            "name": name_el.get_text(strip=True) if name_el else "",
            "release_date_raw": date_el.get_text(strip=True) if date_el else "",
        })
    return results


def parse_release_date(raw: str) -> datetime | None:
    for fmt in ("%d %b, %Y", "%b %d, %Y", "%b %Y", "%d %B, %Y", "%B %d, %Y", "%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return None


def discover_all_games(min_date: str, max_date: str,
                       cc: str = "us", page_size: int = 100) -> list[dict]:
    """Поиск игр по дате релиза в диапазоне [min_date, max_date].

    Выдача отсортирована по дате DESC (страница 0 — самые новые).
    Внутри страницы: первый элемент — самый новый, последний — самый старый.

    Два бинарных поиска находят точный диапазон страниц:
      1) top_page  — первая страница, где oldest <= max_date
      2) bot_page  — последняя страница, где newest >= min_date
    Затем собираем игры с [top_page … bot_page], фильтруя по дате.
    Результат — ASC (reverse в конце, O(n)).
    """
    dt_min = datetime.strptime(min_date, "%Y-%m-%d")
    dt_max = datetime.strptime(max_date, "%Y-%m-%d")

    url = "https://store.steampowered.com/search/results/"
    params = {
        "query": "", "count": page_size, "sort_by": "Released_DESC",
        "category1": 998, "cc": cc, "infinite": 1, "force_infinite": 1,
    }

    total = fetch_with_retry(url, {**params, "start": 0}).json().get("total_count", 0)
    num_pages = (total + page_size - 1) // page_size
    print(f"Всего игр в Steam: {total} ({num_pages} страниц)")
    if total == 0:
        return []

    # ── Кеш страниц ──────────────────────────────────────────────────
    _cache: dict[int, list[dict]] = {}

    def get_page(p: int) -> list[dict]:
        if p not in _cache:
            time.sleep(1)
            r = fetch_with_retry(url, {**params, "start": p * page_size}).json()
            _cache[p] = parse_search_html(r.get("results_html", ""))
        return _cache[p]

    def newest_on_page(p: int) -> datetime | None:
        """Первый элемент с парсящейся датой (самый новый, т.к. DESC)."""
        for it in get_page(p):
            dt = parse_release_date(it["release_date_raw"])
            if dt is not None:
                return dt
        return None

    def oldest_on_page(p: int) -> datetime | None:
        """Последний элемент с парсящейся датой (самый старый, т.к. DESC)."""
        for it in reversed(get_page(p)):
            dt = parse_release_date(it["release_date_raw"])
            if dt is not None:
                return dt
        return None

    # ── Бинарный поиск 1: первая страница, где oldest <= max_date ────
    lo, hi = 0, num_pages - 1
    while lo < hi:
        mid = (lo + hi) // 2
        od = oldest_on_page(mid)
        if od is None or od > dt_max:
            lo = mid + 1
        else:
            hi = mid
    top_page = lo
    print(f"Бинарный поиск 1: {len(_cache)} запросов → top_page={top_page}")

    od = oldest_on_page(top_page) if top_page < num_pages else None
    if od is None or od > dt_max:
        print("Нет игр в указанном диапазоне.")
        return []

    # ── Линейный сбор от top_page вниз, пока newest >= min_date ────────
    games: list[dict] = []
    pbar = tqdm(desc="Сбор игр", unit=" стр.")
    for p in range(top_page, num_pages):
        nd = newest_on_page(p)
        if nd is not None and nd < dt_min:
            break
        for it in get_page(p):
            dt = parse_release_date(it["release_date_raw"])
            if dt is not None and dt_min <= dt <= dt_max:
                it["release_date"] = dt.strftime("%Y-%m-%d")
                games.append(it)
        pbar.update(1)
        pbar.set_postfix(found=len(games))
    pbar.close()

    # ── Дедупликация + reverse (DESC → ASC бесплатно) ────────────────
    seen = set()
    unique = []
    for g in games:
        if g["appid"] not in seen:
            seen.add(g["appid"])
            unique.append(g)
    unique.reverse()

    print(f"Найдено уникальных игр в {min_date} — {max_date}: {len(unique)}")
    return unique

# ── Фаза 2: обогащение ─────────────────────────────────────────────────

def _fetch_reviews(appid: int) -> dict | None:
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


def _fetch_price(appid: int, cc: str) -> dict:
    _rate_limit()
    try:
        r = fetch_with_retry(
            "https://store.steampowered.com/api/appdetails",
            {"appids": appid, "cc": cc, "filters": "price_overview"},
        )
        ad = r.json().get(str(appid), {})
        if not ad.get("success") or "price_overview" not in ad.get("data", {}):
            return {"is_free": True, "initial_price_usd": 0.0}
        po = ad["data"]["price_overview"]
        return {"is_free": False, "initial_price_usd": po.get("initial", 0) / 100.0}
    except Exception:
        return {"is_free": True, "initial_price_usd": 0.0}


def _fetch_tags(appid: int) -> list[str]:
    """Парсит пользовательские теги со страницы магазина Steam."""
    _rate_limit()
    try:
        r = fetch_with_retry(f"https://store.steampowered.com/app/{appid}", {"l": "english"})
        soup = BeautifulSoup(r.text, "lxml")
        tags = []
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "/tags/en/" in href:
                tags.append(a.get_text(strip=True))
        return tags
    except Exception:
        return []


def enrich_app(appid: int, cc: str, apps: dict,
               name: str = "", release_date: str = "") -> dict | None:
    """Полная информация об игре: отзывы + цена + теги. Кешируется."""
    key = str(appid)
    if key in apps:
        return apps[key]

    reviews = _fetch_reviews(appid)
    if reviews is None:
        return None

    price = _fetch_price(appid, cc)
    tags = _fetch_tags(appid)

    result = {
        "name": name, "release_date": release_date,
        **reviews, **price, "tags": tags,
    }
    apps[key] = result
    return result

# ── Main ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Загрузка данных об играх Steam")
    parser.add_argument("--min-date", default="2026-01-01")
    parser.add_argument("--max-date", default="2026-04-01")
    parser.add_argument("--cc", default="us", help="Код региона для цен")
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT),
                        help="Путь к выходному JSON-файлу")
    args = parser.parse_args()

    output_path = Path(args.output)

    existing = load_json_cache(output_path)
    apps = existing.get("apps", {})

    games = discover_all_games(args.min_date, args.max_date, cc=args.cc)

    to_fetch = [g for g in games if str(g["appid"]) not in apps]
    print(f"В кеше: {len(games) - len(to_fetch)}, нужно загрузить: {len(to_fetch)}")

    for g in tqdm(to_fetch, desc="Обогащение"):
        enrich_app(
            g["appid"], cc=args.cc, apps=apps,
            name=g.get("name", ""), release_date=g.get("release_date", ""),
        )

    output = {
        "fetch_date": date.today().isoformat(),
        "min_date": args.min_date,
        "max_date": args.max_date,
        "apps": apps,
    }
    save_json_cache(output_path, output)
    print(f"Сохранено: {output_path}")
    print(f"Всего игр в файле: {len(apps)}")


if __name__ == "__main__":
    main()
