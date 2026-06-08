import argparse
import json
from pathlib import Path

import pandas as pd
from pandas import isna
from tqdm import tqdm


def kaggle_to_appdata(kaggle_csv_path, out_appdata_path):
    # Исправляем пропущенную запятую в заголовке. Мда.
    header = open(kaggle_csv_path).readline().replace("DiscountDLC count", "Discount,DLC count")
    g = pd.read_csv(kaggle_csv_path, names=header.split(','), skiprows=1, low_memory=False, index_col=False)
    print("Исходный набор данных:")
    print(g.head())
    res = {}
    for line in tqdm(g.iterrows()):
        # print(line)
        new_appid = None
        new_info = {"coming_soon": False}
        index, row = line
        items = list(row.items())
        for k,v in items:
            if isna(v):
                v = None
            match k:
                case 'AppID':
                    new_appid = v
                case 'Name':
                    if not v:
                        continue
                    new_info["name"] = v
                case "Release date":
                    if not v:
                        continue
                    new_info["release_date"] = pd.to_datetime(v).date().isoformat()
                case "Price":
                    if not v:
                        continue
                    new_info["initial_price_usd"] = v
                case "Positive":
                    if not v:
                        continue
                    new_info["positive_reviews"] = v
                    new_info["total_reviews"] = v + row["Negative"]
                case "Genres":
                    if not v:
                        continue
                    new_info["genres"] = v.split(",")
                case "Tags":
                    if not v:
                        continue
                    new_info["tags"] = v.split(",")
        if new_appid:
            res[new_appid] = new_info
    json.dump(res, open(out_appdata_path, "w", encoding="utf8"))


def main():
    parser = argparse.ArgumentParser(description="Transform the Kaggle dataset into my json format (for further work)")
    parser.add_argument("--input", required=True, help="Path to games.csv")
    parser.add_argument("-o", "--output", default="data/kaggle_transformed.json",
                        help="Output path (default: data/kaggle_transformed.json)")
    args = parser.parse_args()

    kaggle_csv_path = Path(args.input)
    output_path = Path(args.output)
    kaggle_to_appdata(kaggle_csv_path, output_path)

if __name__ == '__main__':
    main()