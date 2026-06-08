"""Step 1: Fetch the complete list of Steam games via IStoreService/GetAppList.

Output: data/app_list_YYYY-MM-DD.json — JSON array of {"appid": int, "name": str}

Usage (from repo root, PYTHONPATH=src):
    uv run python src/fetch/fetch_app_list.py --api-key YOUR_KEY
"""

import argparse
from datetime import date
from pathlib import Path

from tqdm.auto import tqdm

from fetch.steam_api import fetch_with_retry, save_json

DATA_DIR = Path("data")
API_URL = "https://api.steampowered.com/IStoreService/GetAppList/v1/"
PAGE_SIZE = 50_000


def fetch_all_apps(api_key: str) -> list[dict]:
    apps: list[dict] = []
    last_appid = 0

    pbar = tqdm(desc="Загрузка списка игр", unit=" игр")
    while True:
        params = {
            "key": api_key,
            "include_games": "true",
            "max_results": PAGE_SIZE,
        }
        if last_appid > 0:
            params["last_appid"] = last_appid

        resp = fetch_with_retry(API_URL, params)
        data = resp.json().get("response", {})
        batch = data.get("apps", [])
        if not batch:
            break

        for app in batch:
            apps.append({"appid": app["appid"], "name": app.get("name", "")})

        pbar.update(len(batch))
        last_appid = batch[-1]["appid"]

        if not data.get("have_more_results", False):
            break

    pbar.close()
    return apps


def main():
    parser = argparse.ArgumentParser(description="Step 1: Fetch full Steam app list")
    parser.add_argument("--api-key", required=True, help="Steam Web API key")
    parser.add_argument("-o", "--output", default=None,
                        help="Output path (default: data/app_list_YYYY-MM-DD.json)")
    args = parser.parse_args()

    output_path = Path(args.output) if args.output else DATA_DIR / f"app_list_{date.today().isoformat()}.json"

    apps = fetch_all_apps(args.api_key)
    print(f"Получено игр: {len(apps)}")

    save_json(output_path, apps)
    print(f"Сохранено: {output_path}")


if __name__ == "__main__":
    main()
