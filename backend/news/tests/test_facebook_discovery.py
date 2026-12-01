import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from news.services import fetcher
from news.services.discovery import FACEBOOK_SEARCH_PLAN
from news.services.source_registry import Source


class FacebookKeywordDiscoveryTests(SimpleTestCase):
    def test_search_cursor_rotates_and_persists(self):
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path):
                first = fetcher._next_facebook_search_specs()
                second = fetcher._next_facebook_search_specs()
            cursor = json.loads(
                cache_path.with_name("facebook-search-cursor.json").read_text(
                    encoding="utf-8"
                )
            )

        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0]["query"], second[0]["query"])
        self.assertEqual(cursor["next_index"], 2)

    def test_cached_facebook_articles_are_reclassified_to_one_strict_category(self):
        articles = fetcher._reprocess_cached_articles([{
            "title": "Elevator accident killed one passenger and injured two",
            "summary": "A verified incident report.",
            "source": "Facebook - Keyword Page Discovery",
            "feed_source": "Facebook - Keyword Page Discovery",
            "url": "https://www.facebook.com/publisher/posts/incident",
        }])

        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["incident"]["categories"], ["fatal"])
        self.assertEqual(articles[0]["incident"]["primary_category"], "fatal")

    @override_settings(
        META_ACCESS_TOKEN="test-token",
        META_GRAPH_API_VERSION="v26.0",
        META_FACEBOOK_PAGE_ID="nleta-page",
        META_FACEBOOK_PUBLIC_CONTENT_ACCESS=True,
    )
    def test_fetcher_uses_keyword_page_discovery_and_reports_real_counts(self):
        source = Source(
            "Facebook - Keyword Page Discovery",
            "graph.facebook.com",
            "https://graph.facebook.com/v26.0",
            "facebook_keyword_discovery",
        )
        response = SimpleNamespace(status_code=200)
        metadata = {
            "query_count": 1,
            "queries_attempted": [{"query": "elevator accident", "pages_returned": 1}],
            "independent_publishers_discovered": 1,
            "pages_discovered": 1,
            "posts_discovered": 2,
            "videos_discovered": 1,
            "reels_discovered": 0,
            "pages_fetched": {"posts": 1, "videos": 1},
            "pagination_complete": True,
            "connection_errors": [],
        }
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch(
                    "news.services.fetcher.collect_facebook_keyword_items",
                    return_value=(
                        [{"url": "https://www.facebook.com/page/posts/1"}],
                        metadata,
                        response,
                    ),
                ) as collect,
            ):
                records, returned_response, not_modified = fetcher._request_source(
                    source,
                    {},
                )

        self.assertIs(returned_response, response)
        self.assertFalse(not_modified)
        self.assertEqual(records.received_count, 3)
        self.assertEqual(records.metadata["query_count"], 1)
        self.assertEqual(records.metadata["independent_publishers_discovered"], 1)
        self.assertEqual(
            collect.call_args.kwargs["excluded_page_ids"],
            ("nleta-page",),
        )
        self.assertEqual(
            collect.call_args.args[1][0]["query"],
            FACEBOOK_SEARCH_PLAN[0]["query"],
        )
