import json
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase


class GdeltBackfillCommandTests(SimpleTestCase):
    def test_completed_backfill_persists_recovery_counts_and_query_cursor(self):
        search = {
            "scope": "india",
            "equipment_group": "lift_elevator",
            "incident_type": "fatal",
            "query": '(lift) (fatal OR electrocution)',
            "start_date": "2026-10-01",
            "end_date": "2026-10-30",
            "start_datetime": "20261001000000",
            "end_datetime": "20261030235959",
        }
        article = {
            "url": "https://publisher.example/goa-report",
            "source": "Publisher Example",
            "country": "India",
            "incident": {"primary_category": "fatal"},
        }
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            output = StringIO()
            with (
                patch("news.management.commands.backfill_gdelt_news.timezone.localdate", return_value=date(2026, 10, 31)),
                patch("news.management.commands.backfill_gdelt_news.settings.NEWS_CACHE_PATH", cache_path),
                patch("news.management.commands.backfill_gdelt_news.build_gdelt_backfill_plan", return_value=[search]),
                patch("news.management.commands.backfill_gdelt_news.get_articles", side_effect=[[], [article]]),
                patch("news.management.commands.backfill_gdelt_news.refresh_sources", return_value={
                    "sources_failed": 0,
                    "sources_succeeded": 1,
                    "diagnostics": {
                        "received_from_source": 4,
                        "rejected_unrelated": 2,
                        "rejected_missing_url": 0,
                        "rejected_invalid_url": 1,
                        "rejected_missing_date": 0,
                        "rejected_outside_retention_window": 0,
                        "duplicates_removed": 1,
                    },
                }) as refresh_sources,
            ):
                call_command(
                    "backfill_gdelt_news",
                    start_date=date(2026, 10, 1),
                    end_date=date(2026, 10, 30),
                    stdout=output,
                )

            progress = json.loads(cache_path.with_name("gdelt-backfill-progress.json").read_text(encoding="utf-8"))

        self.assertEqual(refresh_sources.call_args.kwargs["gdelt_search_specs"], (search,))
        self.assertEqual(progress["next_query_index"], 1)
        self.assertTrue(progress["completed"])
        self.assertEqual(progress["total_records_discovered"], 4)
        self.assertEqual(progress["newly_recovered"], 1)
        self.assertEqual(progress["by_country"], {"India": 1})
        self.assertEqual(progress["by_category"], {"fatal": 1})
        self.assertEqual(progress["rejection_counts"]["rejected_unrelated"], 2)
        self.assertEqual(progress["rejection_counts"]["rejected_invalid_url"], 1)
        self.assertIn('"newly_recovered": 1', output.getvalue())
