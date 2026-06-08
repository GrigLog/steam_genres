"""Export Steam genre analysis tables for Power BI Desktop.

The exporter reads app_data JSON files produced by this project and writes a
small CSV package with stable English schemas. It intentionally avoids Power BI
Service APIs and additional dependencies.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable


GAMES_COLUMNS = [
    "appid",
    "name",
    "release_date",
    "release_year",
    "coming_soon",
    "is_free",
    "initial_price_usd",
    "snapshot_price_usd",
    "snapshot_discount",
    "positive_reviews",
    "total_reviews",
    "review_score",
    "tag_count",
    "genre_count",
    "included_in_analysis",
    "exclude_reason",
    "analysis_price_usd",
    "est_downloads",
    "est_revenue_usd",
    "utility_downloads",
    "utility_revenue",
]

TAGS_COLUMNS = ["tag_id", "tag_name"]
GAME_TAGS_COLUMNS = ["appid", "tag_id", "tag_name", "tag_position"]
TAG_MEMBERS_COLUMNS = ["tag_key", "tag_size", "tag_id", "tag_name", "member_position"]

TAG_STATS_COLUMNS = [
    "tag_key",
    "tag_size",
    "game_count",
    "utility_downloads_mean_lower",
    "utility_downloads_mean",
    "utility_downloads_mean_upper",
    "utility_revenue_mean_lower",
    "utility_revenue_mean",
    "utility_revenue_mean_upper",
    "median_downloads",
    "median_revenue_usd",
    "mean_downloads",
    "mean_revenue_usd",
    "prob_downloads_gt_threshold",
    "prob_revenue_gt_threshold",
    "std_utility_downloads",
    "std_utility_revenue",
    "std_downloads",
    "std_revenue_usd",
    "rank_by_utility_downloads_lower",
]

GENRES_COLUMNS = ["genre_id", "genre_name"]
GAME_GENRES_COLUMNS = ["appid", "genre_id", "genre_name", "genre_position"]
EXPORT_METADATA_COLUMNS = ["key", "value"]

TABLE_COLUMNS = {
    "games.csv": GAMES_COLUMNS,
    "tags.csv": TAGS_COLUMNS,
    "game_tags.csv": GAME_TAGS_COLUMNS,
    "tag_members.csv": TAG_MEMBERS_COLUMNS,
    "tag_stats.csv": TAG_STATS_COLUMNS,
    "genres.csv": GENRES_COLUMNS,
    "game_genres.csv": GAME_GENRES_COLUMNS,
    "export_metadata.csv": EXPORT_METADATA_COLUMNS,
}

UTILITY_CHOICES = ("log", "linear", "sqrt")


@dataclass(frozen=True)
class ExportConfig:
    input_path: Path
    output_dir: Path = Path("data") / "powerbi"
    tag_size: int = 1
    review_multiplier: float = 30.0
    downloads_threshold: float = 1_200.0
    revenue_threshold_usd: float = 10_000.0
    utility: str = "log"
    include_free_in_analysis: bool = False
    period_label: str | None = None


def load_app_data(path: Path) -> list[dict[str, Any]]:
    """Load list-shaped or appid-keyed app_data JSON."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        records = raw
    elif isinstance(raw, dict):
        records = []
        for appid, value in raw.items():
            if isinstance(value, dict):
                rec = dict(value)
                rec.setdefault("appid", appid)
                records.append(rec)
    else:
        raise ValueError("app_data JSON must be an array or object")

    normalized = [_normalize_app(rec) for rec in records if isinstance(rec, dict)]
    return sorted(normalized, key=_game_sort_key)


def export_powerbi_csvs(config: ExportConfig) -> dict[str, Path]:
    if config.tag_size < 1:
        raise ValueError("--tag-size must be at least 1")
    if config.utility not in UTILITY_CHOICES:
        raise ValueError(f"--utility must be one of: {', '.join(UTILITY_CHOICES)}")

    games = load_app_data(config.input_path)
    package = build_powerbi_tables(games, config)

    config.output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for filename, columns in TABLE_COLUMNS.items():
        path = config.output_dir / filename
        _write_csv(path, package[filename], columns)
        written[filename] = path
    return written


def build_powerbi_tables(
    games: list[dict[str, Any]],
    config: ExportConfig,
) -> dict[str, list[dict[str, Any]]]:
    tags = sorted({tag for game in games for tag in game["tags"]})
    genres = sorted({genre for game in games for genre in game["genres"]})
    tag_ids = {tag: idx for idx, tag in enumerate(tags, start=1)}
    genre_ids = {genre: idx for idx, genre in enumerate(genres, start=1)}

    games_rows: list[dict[str, Any]] = []
    game_tags_rows: list[dict[str, Any]] = []
    game_genres_rows: list[dict[str, Any]] = []
    analysis_rows: list[dict[str, Any]] = []

    for game in games:
        appid = game["appid"]
        analysis_price, exclude_reason = _analysis_price_and_exclusion(game, config)
        total_reviews = _to_float(game.get("total_reviews"))
        est_downloads = _estimate_downloads(total_reviews, config.review_multiplier)
        est_revenue = (
            est_downloads * analysis_price
            if est_downloads is not None and analysis_price is not None
            else None
        )
        utility_downloads = _utility(est_downloads, config.utility) if est_downloads is not None else None
        utility_revenue = _utility(est_revenue, config.utility) if est_revenue is not None else None
        included = exclude_reason == ""

        games_rows.append({
            "appid": appid,
            "name": game.get("name"),
            "release_date": game.get("release_date"),
            "release_year": _release_year(game.get("release_date")),
            "coming_soon": game.get("coming_soon"),
            "is_free": game.get("is_free"),
            "initial_price_usd": game.get("initial_price_usd"),
            "snapshot_price_usd": game.get("snapshot_price_usd"),
            "snapshot_discount": game.get("snapshot_discount"),
            "positive_reviews": game.get("positive_reviews"),
            "total_reviews": game.get("total_reviews"),
            "review_score": _review_score(game.get("positive_reviews"), game.get("total_reviews")),
            "tag_count": len(game["tags"]),
            "genre_count": len(game["genres"]),
            "included_in_analysis": included,
            "exclude_reason": exclude_reason,
            "analysis_price_usd": analysis_price,
            "est_downloads": est_downloads,
            "est_revenue_usd": est_revenue,
            "utility_downloads": utility_downloads,
            "utility_revenue": utility_revenue,
        })

        for position, tag in enumerate(game["tags"], start=1):
            game_tags_rows.append({
                "appid": appid,
                "tag_id": tag_ids[tag],
                "tag_name": tag,
                "tag_position": position,
            })

        for position, genre in enumerate(game["genres"], start=1):
            game_genres_rows.append({
                "appid": appid,
                "genre_id": genre_ids[genre],
                "genre_name": genre,
                "genre_position": position,
            })

        if included:
            for tag_group in _tag_groups(game["tags"], config.tag_size):
                tag_key = "+".join(tag_group)
                analysis_rows.append({
                    "appid": appid,
                    "tag_key": tag_key,
                    "tag_members": tag_group,
                    "tag_size": config.tag_size,
                    "est_downloads": est_downloads,
                    "est_revenue_usd": est_revenue,
                    "utility_downloads": utility_downloads,
                    "utility_revenue": utility_revenue,
                })

    tag_members_rows = _build_tag_members(analysis_rows, tag_ids)
    tag_stats_rows = _build_tag_stats(analysis_rows, config)
    metadata_rows = _build_metadata(games_rows, analysis_rows, config)

    return {
        "games.csv": games_rows,
        "tags.csv": [{"tag_id": tag_ids[tag], "tag_name": tag} for tag in tags],
        "game_tags.csv": sorted(game_tags_rows, key=lambda row: (row["appid"], row["tag_position"])),
        "tag_members.csv": tag_members_rows,
        "tag_stats.csv": tag_stats_rows,
        "genres.csv": [{"genre_id": genre_ids[genre], "genre_name": genre} for genre in genres],
        "game_genres.csv": sorted(game_genres_rows, key=lambda row: (row["appid"], row["genre_position"])),
        "export_metadata.csv": metadata_rows,
    }


def _normalize_app(record: dict[str, Any]) -> dict[str, Any]:
    appid = _to_int(record.get("appid"))
    if appid is None:
        raise ValueError(f"Missing or invalid appid in record: {record!r}")
    return {
        "appid": appid,
        "name": record.get("name") or "",
        "release_date": _clean_str(record.get("release_date")),
        "coming_soon": _to_bool(record.get("coming_soon")),
        "genres": _dedupe_strings(record.get("genres")),
        "is_free": _to_bool(record.get("is_free")),
        "initial_price_usd": _to_float(record.get("initial_price_usd")),
        "snapshot_price_usd": _to_float(record.get("snapshot_price_usd")),
        "snapshot_discount": _to_float(record.get("snapshot_discount")),
        "positive_reviews": _to_int(record.get("positive_reviews")),
        "total_reviews": _to_int(record.get("total_reviews")),
        "tags": _dedupe_strings(record.get("tags")),
    }


def _analysis_price_and_exclusion(game: dict[str, Any], config: ExportConfig) -> tuple[float | None, str]:
    if game.get("coming_soon") is True:
        return None, "coming_soon"
    if game.get("total_reviews") is None:
        return None, "missing_reviews"
    if not game.get("tags"):
        return None, "no_tags"

    is_free = game.get("is_free") is True
    price = game.get("initial_price_usd")
    if is_free:
        if config.include_free_in_analysis:
            return 0.0, ""
        return None, "free_game"
    if price is None:
        return None, "missing_price"
    return float(price), ""


def _build_tag_members(
    analysis_rows: list[dict[str, Any]],
    tag_ids: dict[str, int],
) -> list[dict[str, Any]]:
    tag_groups = {
        row["tag_key"]: tuple(row["tag_members"])
        for row in analysis_rows
    }
    rows = []
    for tag_key, members in sorted(tag_groups.items()):
        for position, tag_name in enumerate(members, start=1):
            rows.append({
                "tag_key": tag_key,
                "tag_size": len(members),
                "tag_id": tag_ids[tag_name],
                "tag_name": tag_name,
                "member_position": position,
            })
    return rows


def _build_tag_stats(
    analysis_rows: list[dict[str, Any]],
    config: ExportConfig,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in analysis_rows:
        grouped.setdefault(row["tag_key"], []).append(row)

    global_utility_downloads = [row["utility_downloads"] for row in analysis_rows if row["utility_downloads"] is not None]
    global_utility_revenue = [row["utility_revenue"] for row in analysis_rows if row["utility_revenue"] is not None]
    global_std_utility_downloads = _population_std(global_utility_downloads)
    global_std_utility_revenue = _population_std(global_utility_revenue)
    cheb_k = math.sqrt(10)

    rows = []
    for tag_key, group in grouped.items():
        downloads = [row["est_downloads"] for row in group if row["est_downloads"] is not None]
        revenues = [row["est_revenue_usd"] for row in group if row["est_revenue_usd"] is not None]
        utility_downloads = [row["utility_downloads"] for row in group if row["utility_downloads"] is not None]
        utility_revenue = [row["utility_revenue"] for row in group if row["utility_revenue"] is not None]
        n = len(group)

        mean_utility_downloads = _mean(utility_downloads)
        mean_utility_revenue = _mean(utility_revenue)
        se_utility_downloads = global_std_utility_downloads / math.sqrt(n) if n else 0.0
        se_utility_revenue = global_std_utility_revenue / math.sqrt(n) if n else 0.0

        rows.append({
            "tag_key": tag_key,
            "tag_size": config.tag_size,
            "game_count": n,
            "utility_downloads_mean_lower": max(0.0, mean_utility_downloads - cheb_k * se_utility_downloads),
            "utility_downloads_mean": mean_utility_downloads,
            "utility_downloads_mean_upper": mean_utility_downloads + cheb_k * se_utility_downloads,
            "utility_revenue_mean_lower": max(0.0, mean_utility_revenue - cheb_k * se_utility_revenue),
            "utility_revenue_mean": mean_utility_revenue,
            "utility_revenue_mean_upper": mean_utility_revenue + cheb_k * se_utility_revenue,
            "median_downloads": _median(downloads),
            "median_revenue_usd": _median(revenues),
            "mean_downloads": _mean(downloads),
            "mean_revenue_usd": _mean(revenues),
            "prob_downloads_gt_threshold": _prob_gt(downloads, config.downloads_threshold),
            "prob_revenue_gt_threshold": _prob_gt(revenues, config.revenue_threshold_usd),
            "std_utility_downloads": _sample_std(utility_downloads),
            "std_utility_revenue": _sample_std(utility_revenue),
            "std_downloads": _sample_std(downloads),
            "std_revenue_usd": _sample_std(revenues),
            "rank_by_utility_downloads_lower": None,
        })

    rows.sort(key=lambda row: (-row["utility_downloads_mean_lower"], row["tag_key"]))
    for rank, row in enumerate(rows, start=1):
        row["rank_by_utility_downloads_lower"] = rank
    return rows


def _build_metadata(
    games_rows: list[dict[str, Any]],
    analysis_rows: list[dict[str, Any]],
    config: ExportConfig,
) -> list[dict[str, Any]]:
    tag_keys = {row["tag_key"] for row in analysis_rows}
    included_appids = {row["appid"] for row in analysis_rows}
    period_label = config.period_label or _period_label_from_input(config.input_path)
    values = {
        "exported_at_utc": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "input_path": str(config.input_path),
        "input_file": config.input_path.name,
        "period_label": period_label,
        "app_count": len(games_rows),
        "included_games_count": len(included_appids),
        "analysis_row_count": len(analysis_rows),
        "tag_key_count": len(tag_keys),
        "tag_size": config.tag_size,
        "review_multiplier": config.review_multiplier,
        "downloads_threshold": config.downloads_threshold,
        "revenue_threshold_usd": config.revenue_threshold_usd,
        "utility": config.utility,
        "include_free_in_analysis": config.include_free_in_analysis,
        "output_tables": ",".join(TABLE_COLUMNS.keys()),
    }
    return [{"key": key, "value": value} for key, value in values.items()]


def _tag_groups(tags: list[str], tag_size: int) -> Iterable[tuple[str, ...]]:
    for tag_group in combinations(tags, tag_size):
        yield tuple(sorted(tag_group))


def _write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: _csv_value(row.get(column)) for column in columns})


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return repr(value)
    return value


def _estimate_downloads(total_reviews: float | None, review_multiplier: float) -> float | None:
    return total_reviews * review_multiplier if total_reviews is not None else None


def _utility(value: float, utility_name: str) -> float:
    if utility_name == "linear":
        return value
    if utility_name == "sqrt":
        return math.sqrt(max(0.0, value))
    if utility_name == "log":
        return math.log10(max(0.0, value) + 1.0)
    raise ValueError(f"Unsupported utility: {utility_name}")


def _review_score(positive_reviews: Any, total_reviews: Any) -> float | None:
    positive = _to_float(positive_reviews)
    total = _to_float(total_reviews)
    if positive is None or total is None or total == 0:
        return None
    return positive / total


def _release_year(release_date: str | None) -> int | None:
    if not release_date or len(release_date) < 4:
        return None
    year = release_date[:4]
    return int(year) if year.isdigit() else None


def _period_label_from_input(path: Path) -> str:
    stem = path.stem
    if stem.startswith("app_data_"):
        stem = stem.removeprefix("app_data_")
    return stem.replace("_", " - ")


def _dedupe_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = value.split(",")
    elif isinstance(value, list):
        raw_items = value
    else:
        return []

    seen = set()
    result = []
    for item in raw_items:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y"}:
            return True
        if lowered in {"false", "0", "no", "n"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    return result


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _prob_gt(values: list[float], threshold: float) -> float:
    return sum(1 for value in values if value > threshold) / len(values) if values else 0.0


def _population_std(values: list[float]) -> float:
    if not values:
        return 0.0
    mean_value = _mean(values)
    return math.sqrt(sum((value - mean_value) ** 2 for value in values) / len(values))


def _sample_std(values: list[float]) -> float:
    if len(values) <= 1:
        return 0.0
    mean_value = _mean(values)
    return math.sqrt(sum((value - mean_value) ** 2 for value in values) / (len(values) - 1))


def _game_sort_key(game: dict[str, Any]) -> tuple[str, int]:
    return (game.get("release_date") or "9999-99-99", game["appid"])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export Power BI-ready CSV tables from app_data JSON")
    parser.add_argument("--input", required=True, type=Path, help="Path to app_data JSON")
    parser.add_argument("--output-dir", default=Path("data") / "powerbi", type=Path,
                        help="Directory for CSV package (default: data/powerbi)")
    parser.add_argument("--tag-size", default=1, type=int,
                        help="Tag n-gram size for tag_stats.csv (default: 1)")
    parser.add_argument("--review-multiplier", default=30.0, type=float,
                        help="Reviews-to-downloads multiplier (default: 30)")
    parser.add_argument("--downloads-threshold", default=1_200.0, type=float,
                        help="Threshold for prob_downloads_gt_threshold (default: 1200)")
    parser.add_argument("--revenue-threshold-usd", default=10_000.0, type=float,
                        help="Threshold for prob_revenue_gt_threshold (default: 10000)")
    parser.add_argument("--utility", choices=UTILITY_CHOICES, default="log",
                        help="Utility transform for ranking (default: log)")
    parser.add_argument("--include-free-in-analysis", action="store_true",
                        help="Include free games in tag_stats with analysis price 0")
    parser.add_argument("--period-label", default=None,
                        help="Optional period label stored in export_metadata.csv")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = ExportConfig(
        input_path=args.input,
        output_dir=args.output_dir,
        tag_size=args.tag_size,
        review_multiplier=args.review_multiplier,
        downloads_threshold=args.downloads_threshold,
        revenue_threshold_usd=args.revenue_threshold_usd,
        utility=args.utility,
        include_free_in_analysis=args.include_free_in_analysis,
        period_label=args.period_label,
    )
    written = export_powerbi_csvs(config)
    print(f"Power BI CSV package written to: {config.output_dir}")
    for filename in TABLE_COLUMNS:
        print(f"  {filename}: {written[filename]}")


if __name__ == "__main__":
    main()
