import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from src.export.powerbi import (
    EXPORT_METADATA_COLUMNS,
    GAME_GENRES_COLUMNS,
    GAME_TAGS_COLUMNS,
    GAMES_COLUMNS,
    GENRES_COLUMNS,
    TAG_MEMBERS_COLUMNS,
    TAG_STATS_COLUMNS,
    TAGS_COLUMNS,
    ExportConfig,
    export_powerbi_csvs,
)


class PowerBiExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.input_path = self.root / "app_data_fixture.json"
        self.output_dir = self.root / "powerbi"
        self.input_path.write_text(json.dumps(self.fixture()), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def fixture(self):
        return [
            {
                "appid": 1,
                "name": "Paid A",
                "release_date": "2026-01-01",
                "coming_soon": False,
                "genres": ["Indie", "Action", "Indie"],
                "is_free": False,
                "initial_price_usd": 10.0,
                "snapshot_price_usd": 10.0,
                "snapshot_discount": 0,
                "positive_reviews": 8,
                "total_reviews": 10,
                "tags": ["Action", "RPG", "Action"],
            },
            {
                "appid": 2,
                "name": "Paid B",
                "release_date": "2026-01-02",
                "coming_soon": False,
                "genres": ["Action"],
                "is_free": False,
                "initial_price_usd": 20.0,
                "snapshot_price_usd": 20.0,
                "snapshot_discount": 0,
                "positive_reviews": 10,
                "total_reviews": 20,
                "tags": ["Action"],
            },
            {
                "appid": 3,
                "name": "Free C",
                "release_date": "2026-01-03",
                "coming_soon": False,
                "genres": ["Casual"],
                "is_free": True,
                "initial_price_usd": None,
                "positive_reviews": 50,
                "total_reviews": 100,
                "tags": ["Action"],
            },
            {
                "appid": 4,
                "name": "Future D",
                "release_date": "2026-05-01",
                "coming_soon": True,
                "genres": ["RPG"],
                "is_free": False,
                "initial_price_usd": 5.0,
                "positive_reviews": 4,
                "total_reviews": 10,
                "tags": ["RPG"],
            },
            {
                "appid": 5,
                "name": "No Price E",
                "release_date": "2026-01-04",
                "coming_soon": False,
                "genres": ["Adventure"],
                "is_free": False,
                "initial_price_usd": None,
                "positive_reviews": 4,
                "total_reviews": 10,
                "tags": ["RPG"],
            },
            {
                "appid": 6,
                "name": "No Tags F",
                "release_date": "2026-01-05",
                "coming_soon": False,
                "genres": ["Puzzle"],
                "is_free": False,
                "initial_price_usd": 5.0,
                "positive_reviews": 4,
                "total_reviews": 10,
                "tags": [],
            },
        ]

    def export(self, **overrides):
        config = ExportConfig(
            input_path=self.input_path,
            output_dir=self.output_dir,
            utility="linear",
            downloads_threshold=400,
            revenue_threshold_usd=5_000,
            **overrides,
        )
        return export_powerbi_csvs(config)

    def read_csv(self, filename):
        with (self.output_dir / filename).open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def read_header(self, filename):
        with (self.output_dir / filename).open(encoding="utf-8", newline="") as f:
            return next(csv.reader(f))

    def test_writes_all_csvs_with_stable_columns(self):
        written = self.export()
        expected_columns = {
            "games.csv": GAMES_COLUMNS,
            "tags.csv": TAGS_COLUMNS,
            "game_tags.csv": GAME_TAGS_COLUMNS,
            "tag_members.csv": TAG_MEMBERS_COLUMNS,
            "tag_stats.csv": TAG_STATS_COLUMNS,
            "genres.csv": GENRES_COLUMNS,
            "game_genres.csv": GAME_GENRES_COLUMNS,
            "export_metadata.csv": EXPORT_METADATA_COLUMNS,
        }

        self.assertEqual(set(expected_columns), set(written))
        for filename, columns in expected_columns.items():
            self.assertTrue((self.output_dir / filename).exists(), filename)
            self.assertEqual(columns, self.read_header(filename))
            self.read_csv(filename)

    def test_game_tags_and_genres_are_deduped(self):
        self.export()

        game_tags = [row for row in self.read_csv("game_tags.csv") if row["appid"] == "1"]
        self.assertEqual(["Action", "RPG"], [row["tag_name"] for row in game_tags])
        self.assertEqual(["1", "2"], [row["tag_position"] for row in game_tags])

        game_genres = [row for row in self.read_csv("game_genres.csv") if row["appid"] == "1"]
        self.assertEqual(["Indie", "Action"], [row["genre_name"] for row in game_genres])
        self.assertEqual(["1", "2"], [row["genre_position"] for row in game_genres])

    def test_games_keep_all_apps_with_exclusion_flags(self):
        self.export()

        games = {row["appid"]: row for row in self.read_csv("games.csv")}
        self.assertEqual("6", str(len(games)))
        self.assertEqual("true", games["1"]["included_in_analysis"])
        self.assertEqual("", games["1"]["exclude_reason"])
        self.assertEqual("free_game", games["3"]["exclude_reason"])
        self.assertEqual("coming_soon", games["4"]["exclude_reason"])
        self.assertEqual("missing_price", games["5"]["exclude_reason"])
        self.assertEqual("no_tags", games["6"]["exclude_reason"])

    def test_tag_stats_match_expected_calculations(self):
        self.export()

        stats = {row["tag_key"]: row for row in self.read_csv("tag_stats.csv")}
        action = stats["Action"]

        self.assertEqual("2", action["game_count"])
        self.assertAlmostEqual(450.0, float(action["mean_downloads"]))
        self.assertAlmostEqual(7_500.0, float(action["mean_revenue_usd"]))
        self.assertAlmostEqual(450.0, float(action["median_downloads"]))
        self.assertAlmostEqual(0.5, float(action["prob_downloads_gt_threshold"]))
        self.assertAlmostEqual(0.5, float(action["prob_revenue_gt_threshold"]))
        self.assertAlmostEqual(math.sqrt(45_000), float(action["std_downloads"]))
        self.assertAlmostEqual(math.sqrt(40_500_000), float(action["std_revenue_usd"]))

        global_std = math.sqrt(((300 - 400) ** 2 + (300 - 400) ** 2 + (600 - 400) ** 2) / 3)
        expected_lower = 450 - math.sqrt(10) * global_std / math.sqrt(2)
        self.assertAlmostEqual(expected_lower, float(action["utility_downloads_mean_lower"]))
        self.assertEqual("1", action["rank_by_utility_downloads_lower"])

    def test_tag_members_for_pair_export(self):
        self.export(tag_size=2)

        stats = self.read_csv("tag_stats.csv")
        self.assertEqual(["Action+RPG"], [row["tag_key"] for row in stats])

        members = self.read_csv("tag_members.csv")
        self.assertEqual(["Action", "RPG"], [row["tag_name"] for row in members])
        self.assertEqual(["1", "2"], [row["member_position"] for row in members])

    def test_appid_keyed_input_is_supported(self):
        keyed_input = {
            "10": {
                "name": "Keyed",
                "release_date": "2026-01-01",
                "coming_soon": False,
                "genres": "Action,Indie",
                "is_free": False,
                "initial_price_usd": 1.0,
                "positive_reviews": 1,
                "total_reviews": 2,
                "tags": "Action,RPG",
            }
        }
        self.input_path.write_text(json.dumps(keyed_input), encoding="utf-8")
        self.export()

        games = self.read_csv("games.csv")
        self.assertEqual("10", games[0]["appid"])
        self.assertEqual("true", games[0]["included_in_analysis"])


if __name__ == "__main__":
    unittest.main()
