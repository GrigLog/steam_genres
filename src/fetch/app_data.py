"""Step 3: Enrich app_releases into app_data for a release-date range.

Reads app_releases (read-only) to determine the cohort. Loads the output file,
drops rows whose appid is not in that cohort, merges in any fields present in
app_releases, then calls the network only for data still missing (appdetails for
genres/prices/etc., reviews, tags). Checkpoints every 100 writes go to the output
file only; app_releases is never modified.
"""

import argparse
import copy
from datetime import datetime
from pathlib import Path

from tqdm.auto import tqdm

from fetch.steam_api import (
    APPDETAIL_KEYS,
    load_json,
    save_json,
    fetch_appdetails,
    fetch_reviews,
    fetch_tags,
    needs_appdetails,
    merge_appdetails, needs_reviews, needs_tags,
)

DATA_DIR = Path("data")
DUMP_EVERY = 10

# Steam store strings (e.g. "Nov 1, 2000") and normalized ISO dates ("2025-11-01").
DATE_FORMATS = [
    "%Y-%m-%d",
    "%d %b, %Y",
    "%b %d, %Y",
    "%b %Y",
    "%d %B, %Y",
    "%B %d, %Y",
    "%Y",
]


def parse_release_date(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if len(s) >= 10 and s[4] == "-" and s[7] == "-" and s[:4].isdigit():
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def in_range(info: dict, dt_min: datetime, dt_max: datetime) -> bool:
    """Игры с coming_soon (ещё не вышли) не попадают в выборку по дате релиза."""
    if info.get("coming_soon"):
        return False
    dt = parse_release_date(info.get("release_date"))
    return dt is not None and dt_min <= dt <= dt_max


def fill_from_releases(dst: dict, rel: dict) -> None:
    """Подставить из app_releases только то, чего в dst ещё нет (None / нет ключа)."""
    for k in ("name", *APPDETAIL_KEYS):
        v = rel.get(k)
        if v is None:
            continue
        cur = dst.get(k)
        if cur is None or (k == "name" and cur == ""):
            dst[k] = copy.deepcopy(v) if isinstance(v, list) else v


def main():
    parser = argparse.ArgumentParser(description="Step 3: Enrich app_releases → app_data")
    parser.add_argument("--releases", required=True, help="Path to app_releases JSON from Step 2")
    parser.add_argument("--min-date", required=True, help="Min release date (YYYY-MM-DD)")
    parser.add_argument("--max-date", required=True, help="Max release date (YYYY-MM-DD)")
    parser.add_argument("--cc", default="us", help="Country code for appdetails refetch")
    parser.add_argument("-o", "--output", default=None,
                        help="Output path (default: data/app_data_MINDATE_MAXDATE.json)")
    args = parser.parse_args()

    dt_min = datetime.strptime(args.min_date, "%Y-%m-%d")
    dt_max = datetime.strptime(args.max_date, "%Y-%m-%d")

    input_path = Path(args.releases)
    data = load_json(input_path)
    if data is None:
        print(f"Файл не найден: {args.releases}")
        return
    if not isinstance(data, list):
        print("Ожидается JSON-массив app_releases.")
        return

    output_path = (
        Path(args.output) if args.output
        else DATA_DIR / f"app_data_{args.min_date}_{args.max_date}.json"
    )

    releases_in_range = [
        copy.deepcopy(rec)
        for rec in data
        if isinstance(rec, dict) and in_range(rec, dt_min, dt_max)
    ]
    target_ids = {rec["appid"] for rec in releases_in_range}
    print(f"В диапазоне {args.min_date} — {args.max_date} (app_releases): {len(releases_in_range)} приложений")

    existing_raw = load_json(output_path)
    if isinstance(existing_raw, list):
        existing_list = existing_raw
    else:
        existing_list = []

    pruned = [
        copy.deepcopy(r)
        for r in existing_list
        if isinstance(r, dict) and r.get("appid") in target_ids
    ]
    removed = len(existing_list) - len(pruned)
    if removed:
        print(f"Удалено из выходного файла записей вне когорты: {removed}")

    by_id: dict[int, dict] = {}
    for r in pruned:
        aid = r.get("appid")
        if aid is not None:
            by_id[int(aid)] = r

    working: list[dict] = []
    for rel in releases_in_range:
        aid = int(rel["appid"])
        if aid in by_id:
            merged = copy.deepcopy(by_id[aid])
        else:
            merged = {}
        fill_from_releases(merged, rel)
        merged["appid"] = aid
        if merged.get("name") in (None, ""):
            merged["name"] = rel.get("name", "")
        working.append(merged)

    need_details = sum(1 for rec in working if needs_appdetails(rec))
    need_reviews = sum(1 for rec in working if needs_reviews(rec))
    need_tags = sum(1 for rec in working if needs_tags(rec))
    print(
        f"После слияния с app_releases — нужен appdetails: {need_details}, "
        f"отзывы: {need_reviews}, теги: {need_tags}"
    )

    save_json(output_path, working)

    # todo: log the exact fields that are not filled in
    processed = 0
    for rec in tqdm(working, desc="Обогащение"):
        failed = []
        appid = int(rec["appid"])

        if needs_appdetails(rec):
            merge_appdetails(rec, fetch_appdetails(appid, cc=args.cc))
        name = rec.get("name") or ""
        if missing := needs_appdetails(rec):
            failed += missing

        formatted_date = parse_release_date(rec["release_date"])
        if formatted_date is not None:
            rec["release_date"] = formatted_date.date().isoformat()
        else:
            failed.append("release_date")

        if needs_reviews(rec):
            reviews = fetch_reviews(appid)
            if reviews is not None:
                rec["positive_reviews"] = reviews["positive_reviews"]
                rec["total_reviews"] = reviews["total_reviews"]
        if needs_reviews(rec):
            failed.append("reviews")

        if needs_tags(rec):
            rec["tags"] = fetch_tags(appid)
        if needs_tags(rec):
            failed.append("tags")

        if failed:
            print(f"Failed to fetch {failed} for {appid} (name={name})")
        else:
            processed += 1
            if processed % DUMP_EVERY == 0:
                save_json(output_path, working)

    save_json(output_path, working)
    print(f"Сохранено: {output_path} ({len(working)} игр)")


if __name__ == "__main__":
    main()
