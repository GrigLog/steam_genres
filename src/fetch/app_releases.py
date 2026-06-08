"""Step 2: Build app_releases from app_names via appdetails.

Input:  data/app_list_YYYY-MM-DD.json (Step 1) — JSON array app_names
Output: data/app_releases_YYYY-MM-DD.json — JSON array app_releases

Each element: appid, name, coming_soon, release_date, genres, is_free,
initial_price_usd, snapshot_price_usd, snapshot_discount (missing data → null).

Resumable: skips appids already present in the output file.
Entries whose appid is not in the source app_list are removed from the output file (sync).
Checkpoint: full save every 100 newly processed apps.
"""

import argparse
from datetime import date
from pathlib import Path

from tqdm.auto import tqdm

from fetch.steam_api import APPDETAIL_KEYS, load_json, save_json, fetch_appdetails

DATA_DIR = Path("data")
DUMP_EVERY = 100


def _empty_details() -> dict:
    return {k: None for k in APPDETAIL_KEYS}


def main():
    parser = argparse.ArgumentParser(description="Step 2: Build app_releases from app_names")
    parser.add_argument("--list", required=True, help="Path to app_list JSON (app_names) from Step 1")
    parser.add_argument("--cc", default="us", help="Country code for prices")
    parser.add_argument("-o", "--output", default=None,
                        help="Output path (default: data/app_releases_YYYY-MM-DD.json)")
    args = parser.parse_args()

    app_list = load_json(Path(args.list))
    if app_list is None:
        print(f"Файл не найден: {args.list}")
        return

    list_appids = {app["appid"] for app in app_list}

    output_path = (
        Path(args.output) if args.output
        else DATA_DIR / f"app_releases_{date.today().isoformat()}.json"
    )

    result: list = load_json(output_path) or []
    if not isinstance(result, list):
        print("Существующий выходной файл должен быть JSON-массивом app_releases.")
        return

    before = len(result)
    result = [
        rec for rec in result
        if isinstance(rec, dict) and rec.get("appid") in list_appids
    ]
    removed = before - len(result)
    if removed:
        print(f"Удалено записей, отсутствующих в app_list: {removed}")
        save_json(output_path, result)

    seen = {rec["appid"] for rec in result if isinstance(rec, dict) and "appid" in rec}
    already = len(seen)
    print(f"Всего приложений: {len(app_list)}, уже в app_releases: {already}")

    to_process = [app for app in app_list if app["appid"] not in seen]
    print(f"Осталось обработать: {len(to_process)}")

    processed = 0
    for app in tqdm(to_process, desc="app_releases"):
        appid = app["appid"]
        details = fetch_appdetails(appid, cc=args.cc)

        if details is not None:
            row = {
                "appid": appid,
                "name": app.get("name", ""),
                **details,
            }
        else:
            row = {
                "appid": appid,
                "name": app.get("name", ""),
                **_empty_details(),
            }

        result.append(row)
        processed += 1
        if processed % DUMP_EVERY == 0:
            save_json(output_path, result)

    save_json(output_path, result)
    print(f"Сохранено: {output_path}")
    print(f"Всего записей: {len(result)}")


if __name__ == "__main__":
    main()
