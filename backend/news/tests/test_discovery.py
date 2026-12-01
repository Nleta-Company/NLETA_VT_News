import json
import requests
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from news.services import fetcher
from news.services.fetcher import (
    parse_news_sitemap,
    parse_timesofindia_archive_sitemap,
    parse_timesofindia_sitemap_root,
)
from news.services.discovery import (
    COUNTRY_CODES,
    EQUIPMENT_GROUPS,
    GDELT_PAGE_SIZE,
    GDELT_QUERY_MAX_BYTES,
    GDELT_REQUEST_TIMEOUT,
    INCIDENT_GROUPS,
    YOUTUBE_DAILY_REQUEST_BUDGET,
    YOUTUBE_DAILY_SCHEDULED_BUDGET,
    YOUTUBE_DAILY_PAGINATION_RESERVE,
    YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
    YOUTUBE_SEARCH_INTERVAL_SECONDS,
    YOUTUBE_REGION_LANGUAGES,
    YOUTUBE_BASE_SEARCH_PLAN,
    YOUTUBE_PRIORITY_SEARCH_PLAN,
    YOUTUBE_SEARCH_PLAN,
    YOUTUBE_QUERY,
    build_gdelt_backfill_plan,
    build_gdelt_query,
    build_gdelt_query_parts,
    build_gdelt_search_plan,
    parse_gdelt_articles,
    parse_youtube_videos,
)
from news.services.source_registry import SOURCES, Source
from news.services.relevance import analyze_vertical_transportation_relevance


class DiscoveryParsingTests(SimpleTestCase):
    def test_public_news_sitemap_extracts_only_original_link_metadata(self):
        content = b"""<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
                xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
          <url>
            <loc>https://publisher.example/lift-rescue/</loc>
            <news:news>
              <news:publication>
                <news:name>Publisher Example</news:name>
                <news:language>en</news:language>
              </news:publication>
              <news:publication_date>2026-11-27T09:30:00+05:30</news:publication_date>
              <news:title>Passengers rescued after elevator failure</news:title>
              <news:keywords>elevator, rescue, vertical transportation</news:keywords>
            </news:news>
          </url>
          <url><loc>https://publisher.example/missing-title/</loc></url>
        </urlset>"""

        parsed = parse_news_sitemap(content)

        self.assertEqual(parsed.received_count, 2)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], "Passengers rescued after elevator failure")
        self.assertEqual(parsed[0]["url"], "https://publisher.example/lift-rescue/")
        self.assertEqual(parsed[0]["published_at"], "2026-11-27T09:30:00+05:30")
        self.assertEqual(parsed[0]["publisher"], "Publisher Example")
        self.assertEqual(parsed[0]["language"], "en")
        self.assertEqual(parsed[0]["keywords"], "elevator, rescue, vertical transportation")
        self.assertEqual(parsed[0]["summary"], "")
        self.assertTrue(
            analyze_vertical_transportation_relevance(
                "Passengers rescued",
                parsed[0]["keywords"],
            )["relevant"]
        )
        self.assertFalse(
            analyze_vertical_transportation_relevance(
                "Villagers rescued",
                "lift irrigation",
            )["relevant"]
        )
        self.assertEqual(parsed.metadata["parser_rejections"], {"missing_title": 1})

    def test_timesofindia_archive_sitemap_uses_slugs_only_as_article_candidates(self):
        content = b"""<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url>
            <loc>https://timesofindia.indiatimes.com/city/pune/pune-student-trapped-in-college-lift-rescued/articleshow/123.cms</loc>
            <lastmod>2026-11-22T17:34:23+05:30</lastmod>
          </url>
          <url>
            <loc>https://timesofindia.indiatimes.com/city/lucknow/no-need-to-lift-railway-coaches/articleshow/456.cms</loc>
            <lastmod>2026-11-26T20:44:00+05:30</lastmod>
          </url>
        </urlset>"""

        parsed = parse_timesofindia_archive_sitemap(content)

        self.assertEqual(parsed.received_count, 2)
        self.assertEqual(len(parsed), 1)
        self.assertIn("student trapped in college lift rescued", parsed[0]["title"])
        self.assertEqual(parsed[0]["published_at"], "")
        self.assertEqual(parsed[0]["_sitemap_lastmod"], "2026-11-22T17:34:23+05:30")
        self.assertFalse(parsed.metadata["lastmod_used_as_publication_date"])

    def test_timesofindia_daily_sitemap_supports_both_index_and_direct_news_xml(self):
        index = b"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <sitemap><loc>https://timesofindia.indiatimes.com/staticsitemap/toi/news/sitemap-today-1.xml</loc></sitemap>
        </sitemapindex>"""
        direct = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
        <url><loc>https://timesofindia.indiatimes.com/city/pune/lift-rescue/articleshow/123.cms</loc>
        <news:news><news:publication><news:name>Times of India</news:name></news:publication>
        <news:publication_date>2026-11-27T09:30:00+05:30</news:publication_date>
        <news:title>Passenger rescued from a lift</news:title></news:news></url>
        </urlset>"""

        root_type, locations = parse_timesofindia_sitemap_root(index)
        self.assertEqual(root_type, "sitemapindex")
        self.assertEqual(len(locations), 1)

        root_type, articles = parse_timesofindia_sitemap_root(direct)
        self.assertEqual(root_type, "urlset")
        self.assertEqual(articles[0]["title"], "Passenger rescued from a lift")

    def test_article_extraction_reads_jsonld_body_and_publisher_metadata(self):
        html = b"""<html><head>
        <meta property="og:title" content="Passengers rescued from a lift">
        <script type="application/ld+json">
        {"@type":"NewsArticle","headline":"Passengers rescued from a lift",
         "datePublished":"2026-11-22T17:34:23+05:30",
         "articleBody":"Firefighters rescued a passenger who was trapped in a lift."}
        </script></head><body></body></html>"""
        response = SimpleNamespace(
            status_code=200,
            ok=True,
            url="https://publisher.example/news/123",
            headers={"Content-Type": "text/html"},
            content=html,
        )
        source = SimpleNamespace(domain="publisher.example")

        with (
            patch.object(fetcher, "_robots_policy", return_value=(None, "robots_allowed")),
            patch.object(fetcher.requests, "get", return_value=response),
        ):
            body, details = fetcher._extract_public_article_body(
                source,
                "https://publisher.example/news/123",
            )

        self.assertIn("Firefighters rescued", body)
        self.assertEqual(details["article_title"], "Passengers rescued from a lift")
        self.assertEqual(details["published_at"], "2026-11-22T17:34:23+05:30")

    def test_major_indian_news_sitemaps_are_registered_with_bounded_refresh_intervals(self):
        sources = {
            source.name: source
            for source in SOURCES
            if source.method == "news_sitemap"
        }

        self.assertEqual(set(sources), {
            "News18 India News Sitemap",
            "India Today News Sitemap",
            "India TV News Sitemap",
            "Hindustan Times News Sitemap",
            "Gujarat Samachar News Sitemap",
            "New Indian Express News Sitemap",
            "News9 Live News Sitemap",
            "ABP Live Google News Sitemap",
            "Amar Ujala News Sitemap",
            "Dainik Jagran News Sitemap",
            "Patrika Google News Sitemap",
            "Jansatta News Sitemap",
            "Aaj Tak News Sitemap",
            "Deccan Herald News Sitemap",
            "Business Standard",
            "Dainik Bhaskar Google News Sitemap",
        })
        self.assertTrue(all(source.minimum_interval >= 900 for source in sources.values()))
        self.assertTrue(all(source.feed_url.startswith("https://") for source in sources.values()))

    def test_new_public_sitemaps_use_bounded_article_context_only_for_selected_sources(self):
        expected_urls = {
            "Gujarat Samachar News Sitemap": "https://www.gujaratsamachar.com/news-sitemap.xml",
            "New Indian Express News Sitemap": "https://www.newindianexpress.com/news_sitemap.xml",
            "News9 Live News Sitemap": "https://www.news9live.com/news-sitemap.xml",
            "ABP Live Google News Sitemap": "https://www.abplive.com/google-news-sitemap.xml",
            "Amar Ujala News Sitemap": "https://www.amarujala.com/sitemap-news-v1.xml",
            "Dainik Jagran News Sitemap": "https://www.jagran.com/news-sitemap.xml",
            "Patrika Google News Sitemap": "https://www.patrika.com/google-news-sitemap-v1.xml",
            "Jansatta News Sitemap": "https://www.jansatta.com/news-sitemap.xml",
            "Aaj Tak News Sitemap": "https://www.aajtak.in/rssfeeds/news-sitemap.xml",
            "Deccan Herald News Sitemap": "https://www.deccanherald.com/news_sitemap.xml",
            "Business Standard": "https://www.business-standard.com/sitemap/news-sitemap.xml",
            "Dainik Bhaskar Google News Sitemap": "https://www.bhaskar.com/sitemaps-v1--sitemap-google-news-1.xml",
        }
        sources = {source.name: source for source in SOURCES}

        for name, url in expected_urls.items():
            with self.subTest(source=name):
                self.assertEqual(sources[name].feed_url, url)
                self.assertEqual(sources[name].method, "news_sitemap")
        for name in (
            "Gujarat Samachar News Sitemap",
            "New Indian Express News Sitemap",
            "News9 Live News Sitemap",
            "ABP Live Google News Sitemap",
            "Amar Ujala News Sitemap",
        ):
            self.assertIn(name, fetcher._ARTICLE_ENRICHMENT_SOURCES)
        self.assertNotIn("Business Standard", fetcher._ARTICLE_ENRICHMENT_SOURCES)
        # Hindi/Gujarati sitemap sources are now enrichment-enabled so incident
        # article bodies can be fetched and classified correctly.
        self.assertIn("Dainik Bhaskar Google News Sitemap", fetcher._ARTICLE_ENRICHMENT_SOURCES)
        self.assertIn("Dainik Jagran News Sitemap", fetcher._ARTICLE_ENRICHMENT_SOURCES)
        self.assertIn("Jansatta News Sitemap", fetcher._ARTICLE_ENRICHMENT_SOURCES)
        self.assertIn("Aaj Tak News Sitemap", fetcher._ARTICLE_ENRICHMENT_SOURCES)
        self.assertIn("Patrika Google News Sitemap", fetcher._ARTICLE_ENRICHMENT_SOURCES)

    def test_social_platform_registry_separates_configured_adapters_from_access_requirements(self):
        sources = {source.name: source for source in SOURCES}

        self.assertIn("YouTube Data API - Global VT Search", sources)
        self.assertIn("Facebook - Authorized Page", sources)
        self.assertIn("Instagram - Authorized Professional Account", sources)
        for name in ("X / Twitter - Official API", "LinkedIn - Official Posts API"):
            with self.subTest(source=name):
                self.assertEqual(sources[name].feed_url, "")
                self.assertEqual(sources[name].initial_status, "credentials_required")

    def test_registered_news_sitemap_uses_bounded_article_context_enrichment(self):
        source = next(
            source for source in SOURCES
            if source.name == "News9 Live News Sitemap"
        )
        records = fetcher.ParsedItems([{
            "title": "Passengers rescued after a station emergency",
            "url": "https://www.news9live.com/india/rescue-report",
            "published_at": "2026-11-27T08:00:00+00:00",
            "summary": "",
        }], received_count=1)
        response = SimpleNamespace(headers={}, status_code=200)

        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(records, response, False)),
            patch.object(fetcher, "_enrich_rss_articles", return_value=(records, [])) as enrich,
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
            patch.object(fetcher, "send_daily_news_digest", return_value="no_articles"),
        ):
            fetcher.refresh_sources(force=True, source_names=(source.name,))

        enrich.assert_called_once_with(source, records, max_pages=None)

    def test_timesofindia_uses_robots_listed_sitemap_collection_not_rss(self):
        source = next(source for source in SOURCES if source.name == "Times of India")

        self.assertEqual(source.method, "timesofindia_sitemap")
        self.assertEqual(source.feed_url, "https://timesofindia.indiatimes.com/sitemap/today")
        self.assertGreaterEqual(source.minimum_interval, 3600)

    def test_sitemap_candidates_without_equipment_in_headline_get_bounded_article_context(self):
        source = next(
            source for source in SOURCES
            if source.name == "News18 India News Sitemap"
        )
        articles = [{
            "title": "Several passengers rescued after a city station incident",
            "url": "https://www.news18.com/india/rescue-report.html",
            "summary": "",
        }]
        extracted_text = "Firefighters freed passengers trapped inside an elevator."

        with patch.object(
            fetcher,
            "_extract_public_article_body",
            return_value=(extracted_text, {"outcome": "article_text_extracted"}),
        ) as extract:
            enriched, diagnostics = fetcher._enrich_rss_articles(source, articles)

        extract.assert_called_once_with(source, articles[0]["url"])
        self.assertEqual(enriched[0]["body"], extracted_text)
        self.assertEqual(diagnostics[0]["outcome"], "article_text_extracted")

    def test_timesofindia_article_context_candidates_rotate_between_refreshes(self):
        source = next(item for item in SOURCES if item.name == "Times of India")
        articles = [
            {
                "title": "Passengers rescued after station incident",
                "url": "https://timesofindia.indiatimes.com/city/pune/first/articleshow/1.cms",
            },
            {
                "title": "Passenger trapped during a city incident",
                "url": "https://timesofindia.indiatimes.com/city/surat/second/articleshow/2.cms",
            },
        ]

        with (
            patch.object(
                fetcher,
                "_source_snapshot",
                return_value={"diagnostics": {"article_page_extraction_cursor": 1}},
            ),
            patch.object(
                fetcher,
                "_extract_public_article_body",
                return_value=("A passenger was trapped inside an elevator.", {"outcome": "article_text_extracted"}),
            ) as extract,
        ):
            enriched, _ = fetcher._enrich_rss_articles(source, articles, max_pages=1)

        extract.assert_called_once_with(source, articles[1]["url"])
        self.assertIn("elevator", enriched[1]["body"])

    def test_timesofindia_article_context_prioritizes_local_transport_candidates(self):
        source = next(item for item in SOURCES if item.name == "Times of India")
        articles = [
            {
                "title": "Game preview and injury reports",
                "url": "https://timesofindia.indiatimes.com/sports/nba/preview/articleshow/1.cms",
            },
            {
                "title": "Passengers rescued after station incident",
                "url": "https://timesofindia.indiatimes.com/city/pune/rescue/articleshow/2.cms",
            },
        ]

        with (
            patch.object(
                fetcher,
                "_source_snapshot",
                return_value={"diagnostics": {"article_page_extraction_cursor": 0}},
            ),
            patch.object(
                fetcher,
                "_extract_public_article_body",
                return_value=("A passenger was trapped inside an elevator.", {"outcome": "article_text_extracted"}),
            ) as extract,
        ):
            fetcher._enrich_rss_articles(source, articles, max_pages=1)

        extract.assert_called_once_with(source, articles[1]["url"])

    def test_indian_express_ahmedabad_rss_is_registered_for_local_discovery(self):
        source = next(source for source in SOURCES if source.name == "The Indian Express - Ahmedabad")
        self.assertEqual(source.feed_url, "https://indianexpress.com/section/cities/ahmedabad/feed/")
        self.assertEqual(source.method, "rss")
        self.assertEqual(source.domain, "indianexpress.com")

    def test_gdelt_query_covers_all_equipment_groups_and_dedicated_india_incidents(self):
        global_query = build_gdelt_query("global")
        for term in ("elevator", "escalator", "travelator", "moving walkway", "construction hoist"):
            with self.subTest(term=term):
                self.assertIn(term, global_query)

        india_query = build_gdelt_query("india", incident_type="trapped_rescue")
        self.assertIn("sourcecountry:IN", india_query)
        self.assertIn("trapped", india_query)
        injuries_query = build_gdelt_query("india", incident_type="injuries")
        self.assertIn("injured", injuries_query)

    def test_targeted_plan_searches_each_equipment_group_and_prioritizes_incidents(self):
        plan = build_gdelt_search_plan()
        self.assertEqual(len(plan), 50 + 3 * len(COUNTRY_CODES))
        self.assertEqual(
            {query["equipment_group"] for query in plan},
            set(EQUIPMENT_GROUPS) | {"all_equipment"},
        )
        self.assertEqual(
            {query["incident_type"] for query in plan},
            {"fatal", "trapped_rescue", "injuries", "other_accident", "industry_news"},
        )
        self.assertEqual(plan[0]["incident_type"], "fatal")
        self.assertIn("electrocution", plan[0]["query"])
        self.assertEqual(
            {query["scope"] for query in plan if query["incident_type"] == "fatal"},
            {"global", "india"} | {f"country:{code}" for code in COUNTRY_CODES},
        )
        self.assertIn("sourcecountry:BR", build_gdelt_query("country:BR", incident_type="fatal"))

    def test_gdelt_query_parts_fit_limit_and_preserve_every_term(self):
        parts = build_gdelt_query_parts(
            "global", "construction_hoist", "other_accident"
        )
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(
            len(part.encode("utf-8")) <= GDELT_QUERY_MAX_BYTES for part in parts
        ))
        combined = " ".join(parts)
        for term in EQUIPMENT_GROUPS["construction_hoist"]:
            self.assertIn(term, combined)
        for term in INCIDENT_GROUPS["other_accident"]:
            self.assertIn(term, combined)

    def test_source_diagnostics_persist_across_restart_without_social_source_data(self):
        source = next(item for item in SOURCES if item.name == "The Indian Express")
        social_source = next(item for item in SOURCES if item.name.startswith("Facebook -"))
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            source_state = {
                source.name: {
                    "name": source.name,
                    "status": "operational_no_eligible_articles",
                    "diagnostics": {"parsed": 18, "candidate_samples": []},
                },
                social_source.name: {
                    "name": social_source.name,
                    "status": "should_not_be_persisted",
                    "last_attempt_at": "2026-11-25T10:00:00+00:00",
                    "diagnostics": {"token": "must not be copied"},
                },
            }
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_source_state", source_state),
                patch.object(fetcher, "_last_refresh_diagnostics", {"parsed": 18}),
            ):
                fetcher._persist_source_state()
                persisted = json.loads(
                    cache_path.with_name("source-status.json").read_text(encoding="utf-8")
                )
                self.assertNotIn("diagnostics", persisted["sources"][social_source.name])
                self.assertNotIn("status", persisted["sources"][social_source.name])
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_source_state", {}),
                patch.object(fetcher, "_source_state_loaded", False),
                patch.object(fetcher, "_last_refresh_diagnostics", {}),
            ):
                fetcher._initialize_source_state()
                loaded = fetcher._source_state
                self.assertEqual(loaded[source.name]["diagnostics"]["parsed"], 18)
                self.assertEqual(
                    loaded[social_source.name]["last_attempt_at"],
                    "2026-11-25T10:00:00+00:00",
                )
                self.assertEqual(fetcher._last_refresh_diagnostics, {"parsed": 18})

    def test_backfill_splits_three_month_search_period_into_date_windows(self):
        plan = build_gdelt_backfill_plan("2026-07-31", "2026-10-31")
        windows = {(query["start_date"], query["end_date"]) for query in plan}
        self.assertEqual(len(windows), 4)
        self.assertEqual(len(plan), 4 * len(build_gdelt_search_plan()))
        one_day = build_gdelt_backfill_plan("2026-07-31", "2026-07-31")[0]
        self.assertEqual(one_day["start_datetime"], "20260730183000")
        self.assertEqual(one_day["end_datetime"], "20260731182959")

    def test_recurring_search_cursor_persists_across_backend_restarts(self):
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path):
                first_batch = fetcher._next_gdelt_search_specs()
                second_batch = fetcher._next_gdelt_search_specs()
                self.assertEqual(first_batch[0]["query"], second_batch[0]["query"])
                for part_index in range(first_batch[0]["query_part_count"]):
                    current_batch = fetcher._next_gdelt_search_specs()
                    self.assertEqual(current_batch[0]["query_part_index"], part_index)
                    fetcher._commit_gdelt_search(current_batch[0], 0, set())
                next_batch = fetcher._next_gdelt_search_specs()
            cursor = json.loads(cache_path.with_name("gdelt-search-cursor.json").read_text(encoding="utf-8"))
        self.assertEqual(len(first_batch), 1)
        self.assertEqual(len(second_batch), 1)
        self.assertNotEqual(first_batch[0]["query"], next_batch[0]["query"])
        self.assertEqual(cursor["next_index"], 1)
        self.assertEqual(cursor["query_part_index"], 0)
        self.assertEqual(cursor["refresh_cycle"], 1)

    def test_failed_gdelt_request_leaves_the_search_cursor_queued(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_last_gdelt_request_at", None),
                patch("news.services.fetcher.time.sleep"),
                patch("news.services.fetcher.time.monotonic", return_value=0),
                patch(
                    "news.services.fetcher.requests.get",
                    side_effect=requests.Timeout("upstream timed out"),
                ) as get,
            ):
                with self.assertRaisesRegex(ValueError, "query remains queued"):
                    fetcher._request_source(source, {})
                with self.assertRaisesRegex(ValueError, "backing off"):
                    fetcher._next_gdelt_search_specs()
            cursor_path = cache_path.with_name("gdelt-search-cursor.json")
            cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
            self.assertEqual(cursor["next_index"], 0)
            self.assertEqual(cursor["start_record"], 1)
            self.assertEqual(cursor["failure_count"], 1)
            self.assertGreaterEqual(
                datetime.fromisoformat(cursor["backoff_until"]),
                datetime.now(timezone.utc) + timedelta(minutes=4),
            )
        self.assertEqual(get.call_count, 2)

    def test_gdelt_http_429_leaves_the_search_cursor_queued(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
        )
        response = SimpleNamespace(
            status_code=429,
            headers={"Retry-After": "60"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_last_gdelt_request_at", None),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                search_spec = fetcher._next_gdelt_search_specs()[0]
                with self.assertRaisesRegex(ValueError, "Retry-After=60"):
                    fetcher._request_source(source, {}, (search_spec,))
                with self.assertRaisesRegex(ValueError, "backing off"):
                    fetcher._next_gdelt_search_specs()
            cursor_path = cache_path.with_name("gdelt-search-cursor.json")
            cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
            self.assertEqual(cursor["next_index"], 0)
            self.assertEqual(cursor["start_record"], 1)
            self.assertEqual(cursor["failure_count"], 1)
            self.assertEqual(cursor["last_failure"]["retry_after"], "60")
        self.assertEqual(get.call_count, 1)

    def test_malformed_gdelt_200_records_backoff_without_advancing_the_query(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
        )
        response = SimpleNamespace(
            status_code=200,
            headers={"Content-Type": "application/json"},
            content=b"{}",
            text="{}",
            raise_for_status=lambda: None,
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_last_gdelt_request_at", None),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                search_spec = fetcher._next_gdelt_search_specs()[0]
                with self.assertRaisesRegex(ValueError, "query remains queued until"):
                    fetcher._request_source(source, {}, (search_spec,))
                cursor = json.loads(
                    cache_path.with_name("gdelt-search-cursor.json").read_text(encoding="utf-8")
                )
                with self.assertRaisesRegex(ValueError, "backing off"):
                    fetcher._next_gdelt_search_specs()
        self.assertEqual(cursor["next_index"], 0)
        self.assertEqual(cursor["start_record"], 1)
        self.assertEqual(cursor["query_part_index"], 0)
        self.assertEqual(cursor["failure_count"], 1)
        self.assertEqual(get.call_count, 1)

    def test_gdelt_parser_preserves_original_publisher_country_language_and_image(self):
        payload = {
            "articles": [{
                "url": "https://publisher.example/metro/escalator-report",
                "domain": "publisher.example",
                "title": "Metro report released",
                "seendate": "20261017T082300Z",
                "socialimage": "https://publisher.example/images/report.jpg",
                "language": "Hindi",
                "sourcecountry": "India",
            }]
        }
        records, received = parse_gdelt_articles(json.dumps(payload).encode())
        self.assertEqual(received, 1)
        self.assertEqual(records[0]["publisher"], "publisher.example")
        self.assertEqual(records[0]["country"], "India")
        self.assertEqual(records[0]["language"], "Hindi")
        self.assertEqual(records[0]["url"], payload["articles"][0]["url"])
        self.assertEqual(records[0]["image_url"], payload["articles"][0]["socialimage"])
        self.assertEqual(records[0]["published_at"], "")
        self.assertEqual(records[0]["published_on"], "2026-10-17")
        self.assertEqual(records[0]["source_seen_at"], "2026-10-17T08:23:00+00:00")
        self.assertEqual(records[0]["date_basis"], "source_seen_at")
        self.assertTrue(records[0]["full_text_relevance"])

    def test_gdelt_parser_reports_malformed_records_and_missing_source_urls(self):
        records, received = parse_gdelt_articles(json.dumps({
            "articles": [
                {"domain": "publisher.example", "title": "Missing URL"},
                {"url": "https://publisher.example/article", "title": "Missing domain"},
                "not-an-article-object",
            ],
        }))
        self.assertEqual(received, 3)
        self.assertEqual(len(records), 0)
        self.assertEqual(
            records.rejected_reasons,
            {"missing_url": 1, "invalid_url": 1, "invalid_record": 1},
        )

    def test_gdelt_malformed_response_diagnostic_includes_http_metadata_and_body_excerpt(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
            query_scope="global",
        )
        response = SimpleNamespace(
            status_code=200,
            headers={"Content-Type": "text/html"},
            content=b"<html>temporary upstream error</html>",
            text="<html>temporary upstream error</html>",
            raise_for_status=lambda: None,
        )
        search_spec = {
            "scope": "global",
            "query": build_gdelt_query("global", "lift_elevator", "fatal"),
            "equipment_group": "lift_elevator",
            "incident_type": "fatal",
        }
        with (
            patch("news.services.fetcher.requests.get", return_value=response),
            patch.object(fetcher, "_last_gdelt_request_at", None),
        ):
            with self.assertRaisesRegex(
                ValueError,
                r"HTTP 200, Content-Type text/html.*temporary upstream error",
            ):
                fetcher._request_source(source, {}, gdelt_search_specs=(search_spec,))

    def test_gdelt_search_query_is_not_enough_when_article_context_is_unavailable(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
            query_scope="global",
        )
        records = fetcher.ParsedItems([{
            "title": "Transit station upgrade announced",
            "url": "https://publisher.example/news/station-upgrade",
            "published_at": "2026-10-17T08:23:00+00:00",
            "summary": "",
            "publisher": "publisher.example",
            "publisher_domain": "publisher.example",
            "country": "India",
            "language": "English",
            "full_text_relevance": True,
            "incident_type": "fatal",
            "discovery_provider": "GDELT DOC 2.0",
        }], received_count=1)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                records,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(force=True)
            articles = fetcher.get_articles()

        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 0)
        self.assertEqual(result["diagnostics"]["rejected_unrelated"], 1)
        self.assertEqual(articles, [])

    def test_non_english_headlines_are_translated_before_search_metadata_is_ignored(self):
        source = Source(
            "Gujarati Test Feed",
            "publisher.example",
            "https://publisher.example/rss.xml",
            "rss",
        )
        unrelated_title = (
            "ઉત્તરાખંડમાં દર્દનાક અકસ્માત! 300 ફૂટ ઊંડી ખીણમાં વાહન પડતાં "
            "ડ્રાઈવર સહિત 8 મહિલાઓના મોત"
        )
        relevant_title = "ગતિશીલ સીડી અચાનક બંધ, મુસાફરો ફસાયા"
        published_at = datetime.now(timezone.utc).isoformat()
        records = fetcher.ParsedItems([
            {
                "title": unrelated_title,
                "url": "https://publisher.example/news/vehicle-crash",
                "published_at": published_at,
                "summary": "",
                "body": "A vehicle fell into a gorge, killing eight women and the driver.",
                "keywords": "elevator accident",
                "matched_query": "elevator accident",
                "publisher": "Gujarati Test Feed",
                "language": "Gujarati",
            },
            {
                "title": relevant_title,
                "url": "https://publisher.example/news/escalator-incident",
                "published_at": published_at,
                "summary": "",
                "publisher": "Gujarati Test Feed",
                "language": "Gujarati",
            },
        ], received_count=2)

        def translated_article(article):
            translated_title = (
                "Vehicle falls into a gorge, killing eight women and the driver"
                if article["title"] == unrelated_title
                else "Escalator suddenly stops, trapping passengers"
            )
            return {
                "translated_title": translated_title,
                "translation_source_language": "Gujarati",
                "translation_target_language": "en",
                "translation_provider": "mock",
            }

        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                records,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "translate_article", side_effect=translated_article) as translate,
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(force=True)
            articles = fetcher.get_articles()

        self.assertEqual(translate.call_count, 2)
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 1)
        self.assertEqual(result["diagnostics"]["rejected_unrelated"], 1)
        self.assertEqual([item["title"] for item in articles], [relevant_title])
        self.assertEqual(
            articles[0]["translated_title"],
            "Escalator suddenly stops, trapping passengers",
        )

    def test_gdelt_rejects_a_publisher_domain_that_does_not_match_original_url(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
            query_scope="global",
        )
        records = fetcher.ParsedItems([{
            "title": "Escalator project opens",
            "url": "https://attacker.example/article",
            "published_at": "2026-10-17T08:23:00+00:00",
            "summary": "",
            "publisher_domain": "publisher.example",
            "full_text_relevance": True,
        }], received_count=1)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                records,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(force=True)
        self.assertEqual(result["diagnostics"]["rejected_invalid_url"], 1)
        self.assertEqual(result["article_count"], 0)

    def test_successful_gdelt_query_merges_new_records_without_dropping_cached_history(self):
        source = Source(
            "GDELT Global and India News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
            query_scope="rotating",
        )
        old_article = {
            "source": "publisher.example",
            "feed_source": source.name,
            "title": "Earlier lift safety report",
            "url": "https://publisher.example/earlier-report",
            "published_at": "2026-10-10T08:00:00+00:00",
            "published_on": "2026-10-10",
            "retrieved_at": "2026-10-10T09:00:00+00:00",
            "summary": "",
            "incident": {"primary_category": "industry_news", "categories": ["industry_news"]},
        }
        new_records = fetcher.ParsedItems([{
            "title": "Lift installation project announced",
            "url": "https://publisher.example/new-report",
            "published_on": "2026-10-17",
            "published_at": "",
            "summary": "",
            "publisher": "publisher.example",
            "publisher_domain": "publisher.example",
            "full_text_relevance": True,
            "incident_type": "industry_news",
        }], received_count=1)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", [old_article]),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                new_records,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(
                force=True,
                source_names=(source.name,),
                gdelt_search_specs=({"scope": "global", "query": "lift"},),
            )
            urls = {article["url"] for article in fetcher.get_articles()}
        self.assertEqual(result["sources_succeeded"], 1)
        self.assertEqual(
            urls,
            {"https://publisher.example/earlier-report", "https://publisher.example/new-report"},
        )

    def test_successful_source_refresh_preserves_rejected_source_records_but_hides_them(self):
        source = Source(
            "Publisher RSS",
            "publisher.example",
            "https://publisher.example/feed.xml",
            "rss",
        )
        rejected = {
            "source": "YouTube Channel",
            "feed_source": source.name,
            "title": "Haunted elevator prank",
            "url": "https://publisher.example/haunted-video",
            "published_at": "2026-10-30T08:00:00+00:00",
            "published_on": "2026-10-30",
            "summary": "Fictional horror prank.",
            "relevance_status": "rejected",
            "relevance_rejection_reason": "entertainment_or_fiction",
            "incident": {"primary_category": "industry_news"},
        }
        new_record = fetcher.ParsedItems([{
            "title": "Elevator maintenance project announced",
            "url": "https://publisher.example/elevator-maintenance",
            "published_at": "2026-10-31T08:00:00+00:00",
            "summary": "An elevator maintenance contract was awarded.",
        }], received_count=1)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", [rejected]),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                new_record,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(force=True, source_names=(source.name,))
            visible = fetcher.get_articles()
            stored_urls = {article["url"] for article in fetcher._articles}
        self.assertEqual(result["sources_succeeded"], 1)
        self.assertIn(rejected["url"], stored_urls)
        self.assertEqual({article["url"] for article in visible}, {new_record[0]["url"]})

    def test_gdelt_request_uses_real_search_api_and_three_month_window(self):
        source = Source(
            "GDELT India Incident Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
            query_scope="india",
        )
        response = SimpleNamespace(
            status_code=200,
            content=b'{"articles":[]}',
            headers={"Content-Type": "application/json"},
            raise_for_status=lambda: None,
        )
        with (
            patch.object(fetcher, "_last_gdelt_request_at", None),
            patch("news.services.fetcher.requests.get", return_value=response) as get,
        ):
            records, returned_response, not_modified = fetcher._request_source(source, {})
        self.assertEqual(records.received_count, 0)
        self.assertIs(returned_response, response)
        self.assertFalse(not_modified)
        self.assertEqual(get.call_args.kwargs["params"]["timespan"], "3m")
        self.assertEqual(get.call_args.kwargs["params"]["startrecord"], 1)
        self.assertEqual(get.call_args.kwargs["timeout"], GDELT_REQUEST_TIMEOUT)
        self.assertIn("sourcecountry:IN", get.call_args.kwargs["params"]["query"])

    def test_gdelt_paginates_one_page_per_refresh_and_keeps_query_evidence(self):
        source = Source(
            "GDELT Global News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
        )
        first_page = {
            "articles": [{
                "url": f"https://publisher.example/article/{index}",
                "domain": "publisher.example",
                "title": f"Report {index}",
                "seendate": "20261017T082300Z",
            } for index in range(GDELT_PAGE_SIZE)]
        }
        final_page = {
            "articles": [{
                "url": "https://publisher.example/article/final",
                "domain": "publisher.example",
                "title": "Final report",
                "seendate": "20261017T082300Z",
            }]
        }
        responses = [
            SimpleNamespace(status_code=200, content=json.dumps(payload).encode(), raise_for_status=lambda: None)
            for payload in (first_page, final_page)
        ]
        with (
            TemporaryDirectory() as temporary_directory,
        ):
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_last_gdelt_request_at", None),
                patch("news.services.fetcher.time.sleep"),
                patch("news.services.fetcher.time.monotonic", return_value=0),
                patch("news.services.fetcher.requests.get", side_effect=responses) as get,
            ):
                search_spec = fetcher._next_gdelt_search_specs()[0]
                first_records, _, _ = fetcher._request_source(source, {}, [search_spec])
                next_spec = fetcher._next_gdelt_search_specs()[0]
                final_records, _, _ = fetcher._request_source(source, {}, [next_spec])
                cursor = json.loads(
                    cache_path.with_name("gdelt-search-cursor.json").read_text(encoding="utf-8")
                )
        self.assertEqual(len(first_records), GDELT_PAGE_SIZE)
        self.assertTrue(first_records.metadata["pagination"]["continuation_pending"])
        self.assertEqual(len(final_records), 1)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            [call.kwargs["params"]["startrecord"] for call in get.call_args_list],
            [1, GDELT_PAGE_SIZE + 1],
        )
        self.assertEqual(first_records[0]["incident_type"], "fatal")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["timespan"], "1week")
        self.assertEqual(cursor["next_index"], 0)
        self.assertEqual(cursor["query_part_index"], 1)
        self.assertEqual(cursor["start_record"], 1)

    def test_gdelt_timeout_diagnostics_identify_the_failed_targeted_query(self):
        source = Source(
            "GDELT Global and India News Search",
            "api.gdeltproject.org",
            "https://api.gdeltproject.org/api/v2/doc/doc",
            "gdelt_doc",
        )
        search_spec = {
            "scope": "india",
            "equipment_group": "lift_elevator",
            "incident_type": "fatal",
            "query": 'sourcecountry:IN (lift OR elevator) (fatal OR electrocution)',
            "start_datetime": "20261030000000",
            "end_datetime": "20261031235959",
        }
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_last_gdelt_request_at", None),
            patch("news.services.fetcher.requests.get", side_effect=requests.Timeout("test timeout")),
            patch("news.services.fetcher.time.monotonic", return_value=0),
            patch.object(fetcher, "_persist_article_cache"),
            patch.object(fetcher, "_persist_source_state"),
        ):
            result = fetcher.refresh_sources(
                force=True,
                source_names=(source.name,),
                gdelt_search_specs=(search_spec,),
            )
            status = fetcher.get_runtime_status()["sources"][0]
        self.assertEqual(result["sources_failed"], 1)
        self.assertEqual(status["diagnostics"]["failed_searches"][0]["equipment_group"], "lift_elevator")
        self.assertEqual(status["diagnostics"]["failed_searches"][0]["incident_type"], "fatal")
        self.assertIn("test timeout", status["error"])

    def test_youtube_parser_preserves_video_link_description_and_thumbnail(self):
        payload = {
            "items": [{
                "id": {"kind": "youtube#video", "videoId": "abc123"},
                "snippet": {
                    "title": "Escalator rescue report",
                    "description": "A public incident report.",
                    "publishedAt": "2026-10-17T08:23:00Z",
                    "channelTitle": "Local News",
                    "defaultLanguage": "en",
                    "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/abc123/hqdefault.jpg"}},
                },
            }]
        }
        records, received = parse_youtube_videos(json.dumps(payload).encode())
        self.assertEqual(received, 1)
        self.assertEqual(records[0]["url"], "https://www.youtube.com/watch?v=abc123")
        self.assertEqual(records[0]["video_id"], "abc123")
        self.assertEqual(records[0]["channel_name"], "Local News")
        self.assertEqual(records[0]["video_url"], records[0]["url"])
        self.assertEqual(records[0]["summary"], "A public incident report.")
        self.assertEqual(records[0]["image_url"], payload["items"][0]["snippet"]["thumbnails"]["high"]["url"])
        self.assertEqual(records[0]["language"], "en")
        self.assertIn("elevator", YOUTUBE_QUERY)

    def test_youtube_plan_covers_all_equipment_and_priority_categories(self):
        self.assertEqual(len(YOUTUBE_BASE_SEARCH_PLAN), 5 * 5 * len(YOUTUBE_REGION_LANGUAGES))
        self.assertEqual(len(YOUTUBE_PRIORITY_SEARCH_PLAN), YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET)
        self.assertEqual(YOUTUBE_SEARCH_PLAN[:len(YOUTUBE_BASE_SEARCH_PLAN)], YOUTUBE_BASE_SEARCH_PLAN)
        self.assertEqual(YOUTUBE_SEARCH_PLAN[-len(YOUTUBE_PRIORITY_SEARCH_PLAN):], YOUTUBE_PRIORITY_SEARCH_PLAN)
        self.assertEqual(
            [query["priority_location"] for query in YOUTUBE_PRIORITY_SEARCH_PLAN],
            ["Surat"] * 5 + ["Gujarat"] * 5,
        )
        self.assertEqual(
            {query["equipment_group"] for query in YOUTUBE_SEARCH_PLAN},
            set(EQUIPMENT_GROUPS),
        )
        self.assertEqual(
            {query["incident_type"] for query in YOUTUBE_SEARCH_PLAN},
            {
                "fatal", "trapped_rescue", "injuries", "other_accident",
                "industry_news", "priority_incident",
            },
        )
        self.assertTrue(any(query["relevance_language"] == "hi" for query in YOUTUBE_SEARCH_PLAN))
        self.assertTrue(any(query["region_code"] == "JP" for query in YOUTUBE_SEARCH_PLAN))
        self.assertEqual(YOUTUBE_SEARCH_PLAN[0]["incident_type"], "fatal")
        self.assertEqual(YOUTUBE_SEARCH_PLAN[0]["region_code"], "")
        self.assertTrue(any(query["region_code"] == "JP" for query in YOUTUBE_SEARCH_PLAN))
        self.assertTrue(any("cable failure" in query["query"] for query in YOUTUBE_SEARCH_PLAN))
        global_queries = [query for query in YOUTUBE_SEARCH_PLAN if not query["region_code"]]
        self.assertEqual(len(global_queries), 25)
        self.assertEqual(
            {query["equipment_group"] for query in global_queries},
            set(EQUIPMENT_GROUPS),
        )
        self.assertEqual(
            {query["incident_type"] for query in global_queries},
            {"fatal", "trapped_rescue", "injuries", "other_accident", "industry_news"},
        )

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_search_uses_official_api_and_configured_key(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                records, returned_response, not_modified = fetcher._request_source(source, {})
        self.assertIs(returned_response, response)
        self.assertFalse(not_modified)
        self.assertEqual(records.received_count, 0)
        self.assertEqual(get.call_args.args[0], source.feed_url)
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["key"], "test-key")
        self.assertEqual(params["type"], "video")
        self.assertEqual(params["publishedAfter"], records.metadata["searches"][0]["published_after"])
        self.assertEqual(params["publishedBefore"], records.metadata["searches"][0]["published_before"])
        self.assertEqual(params["regionCode"], "IN")
        self.assertEqual(params["relevanceLanguage"], "en")
        self.assertEqual(records.metadata["searches"][0]["priority_location"], "Surat")

    def test_youtube_publication_window_includes_today_and_yesterday_in_ist(self):
        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                current = datetime(2026, 11, 3, 18, 30, tzinfo=timezone.utc)
                return current.astimezone(tz) if tz else current.replace(tzinfo=None)

        with patch.object(fetcher, "datetime", FrozenDateTime):
            start, end = fetcher._youtube_previous_window()

        self.assertEqual(start, "2026-09-03T18:30:00Z")
        self.assertEqual(end, "2026-11-04T18:29:59Z")

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_search_prioritizes_current_window_and_preserves_old_pending_pages(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )
        old_window = ("2026-09-01T18:30:00Z", "2026-10-31T18:29:59Z")
        current_window = ("2026-09-03T18:30:00Z", "2026-11-04T18:29:59Z")
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            cursor_path = cache_path.with_name("youtube-search-cursor.json")
            cursor_path.write_text(json.dumps({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": 7,
                "page_tokens": {"7": "pending-page"},
                "window_start": old_window[0],
                "window_end": old_window[1],
                "request_date": datetime.now(timezone.utc).date().isoformat(),
                "quota_date": fetcher._youtube_quota_day().isoformat(),
                "daily_requests": 0,
                "scheduled_requests": 0,
                "pagination_requests": 0,
                "last_request_at": "",
                "quota_exceeded": False,
            }), encoding="utf-8")
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_youtube_previous_window", return_value=current_window),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                fetcher._request_source(source, {})
                fetcher._request_source(source, {})
                cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
                self.assertEqual(cursor["deferred_page_tokens"], [{
                    "query_index": 7,
                    "page_token": "pending-page",
                    "window_start": old_window[0],
                    "window_end": old_window[1],
                }])
                self.assertEqual(cursor["daily_requests"], 2)
                self.assertEqual(cursor["scheduled_requests"], 2)
                cursor.update({
                    "daily_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                    "scheduled_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                    "pagination_requests": 0,
                    "last_request_at": "",
                })
                cursor_path.write_text(json.dumps(cursor), encoding="utf-8")
                fetcher._request_source(source, {})

        first_params = get.call_args_list[0].kwargs["params"]
        second_params = get.call_args_list[1].kwargs["params"]
        self.assertNotIn("pageToken", second_params)
        self.assertNotIn("pageToken", first_params)
        self.assertEqual(second_params["publishedAfter"], current_window[0])
        self.assertEqual(second_params["publishedBefore"], current_window[1])
        self.assertEqual(first_params["publishedAfter"], current_window[0])
        self.assertEqual(first_params["publishedBefore"], current_window[1])
        deferred_params = get.call_args_list[2].kwargs["params"]
        self.assertEqual(deferred_params["pageToken"], "pending-page")
        self.assertEqual(deferred_params["publishedAfter"], old_window[0])
        self.assertEqual(deferred_params["publishedBefore"], old_window[1])

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_search_round_robins_queries_and_persists_page_tokens(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        first_page = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[],"nextPageToken":"next-page"}',
            headers={"Content-Type": "application/json"},
        )
        second_page = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )
        third_page = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[],"nextPageToken":"another-query-page"}',
            headers={"Content-Type": "application/json"},
        )
        fourth_page = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch(
                    "news.services.fetcher.YOUTUBE_BASE_SEARCH_PLAN",
                    (YOUTUBE_SEARCH_PLAN[0], YOUTUBE_SEARCH_PLAN[25]),
                ),
                patch(
                    "news.services.fetcher.YOUTUBE_SEARCH_PLAN",
                    (YOUTUBE_SEARCH_PLAN[0], YOUTUBE_SEARCH_PLAN[25])
                    + YOUTUBE_PRIORITY_SEARCH_PLAN,
                ),
                patch(
                    "news.services.fetcher.requests.get",
                    side_effect=[first_page, second_page, third_page, fourth_page],
                ) as get,
            ):
                cache_path.with_name("youtube-search-cursor.json").write_text(json.dumps({
                    "plan_size": 2 + len(YOUTUBE_PRIORITY_SEARCH_PLAN),
                    "next_index": 0,
                    "page_tokens": {},
                    "request_date": datetime.now(timezone.utc).date().isoformat(),
                    "quota_date": fetcher._youtube_quota_day().isoformat(),
                    "daily_requests": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
                    "scheduled_requests": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
                    "pagination_requests": 0,
                    "priority_scheduled_requests": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
                    "priority_next_index": 0,
                    "last_request_at": "",
                    "quota_exceeded": False,
                }), encoding="utf-8")
                first_records, first_response, first_not_modified = fetcher._request_source(source, {})
                second_records, second_response, second_not_modified = fetcher._request_source(source, {})
                third_records, third_response, third_not_modified = fetcher._request_source(source, {})
                records, response, not_modified = fetcher._request_source(source, {})
            cursor = json.loads(
                cache_path.with_name("youtube-search-cursor.json").read_text(encoding="utf-8")
            )
        self.assertFalse(not_modified)
        self.assertFalse(second_not_modified)
        self.assertFalse(third_not_modified)
        self.assertFalse(first_not_modified)
        self.assertIs(response, fourth_page)
        self.assertIs(third_response, third_page)
        self.assertIs(second_response, second_page)
        self.assertIs(first_response, first_page)
        self.assertEqual(first_records.metadata["pagination"]["continuation_pending"], True)
        self.assertEqual(second_records.metadata["pagination"]["continuation_pending"], False)
        self.assertEqual(third_records.metadata["pagination"]["continuation_pending"], True)
        self.assertEqual(records.received_count, 0)
        self.assertEqual(records.metadata["pagination"]["pages_fetched"], 1)
        self.assertEqual(get.call_count, 4)
        self.assertNotIn("pageToken", get.call_args_list[0].kwargs["params"])
        self.assertEqual(get.call_args_list[1].kwargs["params"]["pageToken"], "next-page")
        self.assertEqual(get.call_args_list[2].kwargs["params"]["regionCode"], "IN")
        self.assertEqual(get.call_args_list[2].kwargs["params"]["relevanceLanguage"], "en")
        self.assertNotIn("pageToken", get.call_args_list[2].kwargs["params"])
        self.assertEqual(get.call_args_list[3].kwargs["params"]["pageToken"], "another-query-page")
        self.assertEqual(cursor["next_index"], 0)
        self.assertEqual(cursor["page_tokens"], {})
        self.assertEqual(cursor["daily_requests"], YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET + 4)
        self.assertEqual(cursor["scheduled_requests"], YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET + 2)
        self.assertEqual(cursor["pagination_requests"], 2)

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_quota_error_is_reported_without_exposing_key(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        response = SimpleNamespace(
            ok=False,
            status_code=403,
            json=lambda: {
                "error": {
                    "message": "Daily Limit Exceeded for key test-key",
                    "errors": [{"reason": "quotaExceeded"}],
                },
            },
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", return_value=response),
            ):
                with self.assertRaisesRegex(ValueError, "quota/rate limit reached") as error:
                    fetcher._request_source(source, {})
        self.assertNotIn("test-key", str(error.exception))

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_request_interval_prevents_a_second_search_call(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=YOUTUBE_SEARCH_INTERVAL_SECONDS,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                fetcher._request_source(source, {})
                with self.assertRaisesRegex(ValueError, "interval has not elapsed"):
                    fetcher._request_source(source, {})
        self.assertEqual(get.call_count, 1)

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_concurrent_youtube_requests_are_serialized_across_threads(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=YOUTUBE_SEARCH_INTERVAL_SECONDS,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[]}',
            headers={"Content-Type": "application/json"},
        )

        def delayed_response(*args, **kwargs):
            time.sleep(0.05)
            return response

        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", side_effect=delayed_response) as get,
            ):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    first = executor.submit(fetcher._request_source, source, {})
                    second = executor.submit(fetcher._request_source, source, {})
                    results = []
                    for future in (first, second):
                        try:
                            results.append(future.result())
                        except ValueError as error:
                            results.append(error)

        self.assertEqual(get.call_count, 1)
        self.assertEqual(sum(isinstance(item, ValueError) for item in results), 1)
        self.assertTrue(any("interval has not elapsed" in str(item) for item in results))

    def test_youtube_quota_status_includes_daily_usage_and_reset_fields(self):
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            quota_day = fetcher._youtube_quota_day().isoformat()
            cache_path.with_name("youtube-search-cursor.json").write_text(json.dumps({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": 3,
                "page_tokens": {},
                "request_date": datetime.now(timezone.utc).date().isoformat(),
                "quota_date": quota_day,
                "daily_requests": 12,
                "scheduled_requests": 12,
                "pagination_requests": 0,
                "last_request_at": datetime.now(timezone.utc).isoformat(),
                "quota_exceeded": False,
            }), encoding="utf-8")
            with patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path):
                status = fetcher._youtube_quota_status()

        self.assertEqual(status["daily_limit"], 100)
        self.assertEqual(status["used"], 12)
        self.assertEqual(status["remaining"], 88)
        self.assertEqual(status["scheduled_limit"], YOUTUBE_DAILY_SCHEDULED_BUDGET)
        self.assertEqual(status["scheduled_used"], 12)
        self.assertEqual(status["scheduled_remaining"], 78)
        self.assertEqual(status["pagination_reserve"], YOUTUBE_DAILY_PAGINATION_RESERVE)
        self.assertEqual(status["pagination_remaining"], YOUTUBE_DAILY_PAGINATION_RESERVE)
        self.assertEqual(status["queue_position"], 4)
        self.assertEqual(status["queue_length"], len(YOUTUBE_SEARCH_PLAN))
        self.assertEqual(status["base_queue_length"], len(YOUTUBE_BASE_SEARCH_PLAN))
        self.assertEqual(status["priority_queue_length"], len(YOUTUBE_PRIORITY_SEARCH_PLAN))
        self.assertEqual(status["priority_daily_used"], 0)
        self.assertEqual(
            status["priority_daily_remaining"],
            YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
        )
        self.assertGreater(status["estimated_full_rotation_days"], 4)
        self.assertEqual(status["minimum_interval_seconds"], YOUTUBE_SEARCH_INTERVAL_SECONDS)
        self.assertIn("last_request_at", status)
        self.assertIn("next_request_at", status)
        self.assertIn("quota_reset_at", status)

    def test_youtube_daily_quota_and_priority_budget_reset_at_pacific_midnight(self):
        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                current = datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
                return current.astimezone(tz) if tz else current.replace(tzinfo=None)

        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            cache_path.with_name("youtube-search-cursor.json").write_text(json.dumps({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": 87,
                "page_tokens": {},
                "request_date": "2026-11-25",
                "quota_date": "2026-11-24",
                "daily_requests": 12,
                "scheduled_requests": 12,
                "pagination_requests": 0,
                "priority_scheduled_requests": 2,
                "priority_next_index": 4,
                "last_request_at": "2026-11-25T07:43:00+00:00",
                "quota_exceeded": False,
            }), encoding="utf-8")
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "datetime", FrozenDateTime),
            ):
                state = fetcher._read_youtube_search_state()

        self.assertEqual(state["quota_date"], "2026-11-25")
        self.assertEqual(state["daily_requests"], 0)
        self.assertEqual(state["scheduled_requests"], 0)
        self.assertEqual(state["pagination_requests"], 0)
        self.assertEqual(state["priority_scheduled_requests"], 0)
        self.assertEqual(state["priority_next_index"], 0)
        self.assertEqual(state["next_index"], 87)

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_quota_exceeded_response_is_not_retried_until_pacific_reset(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        response = SimpleNamespace(
            ok=False,
            status_code=403,
            json=lambda: {
                "error": {
                    "message": "Daily quota exceeded",
                    "errors": [{"reason": "quotaExceeded"}],
                },
            },
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                with self.assertRaisesRegex(ValueError, "quota/rate limit reached"):
                    fetcher._request_source(source, {})
                with self.assertRaisesRegex(ValueError, "quota was exceeded"):
                    fetcher._request_source(source, {})
        self.assertEqual(get.call_count, 1)

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_scheduled_budget_leaves_reserve_only_for_pagination(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=b'{"items":[],"nextPageToken":"next-reserved-page"}',
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            cursor_path = cache_path.with_name("youtube-search-cursor.json")
            cursor_path.write_text(json.dumps({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": 0,
                "page_tokens": {},
                "quota_date": fetcher._youtube_quota_day().isoformat(),
                "daily_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                "scheduled_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                "pagination_requests": 0,
                "last_request_at": "",
                "quota_exceeded": False,
            }), encoding="utf-8")
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get", return_value=response) as get,
            ):
                with self.assertRaisesRegex(ValueError, "scheduled-search budget reached"):
                    fetcher._request_source(source, {})
                cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
                cursor.update({
                    "page_tokens": {"0": "page-token"},
                    "daily_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                    "scheduled_requests": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                    "pagination_requests": 0,
                })
                cursor_path.write_text(json.dumps(cursor), encoding="utf-8")
                fetcher._request_source(source, {})
                status = fetcher._youtube_quota_status()
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.kwargs["params"]["pageToken"], "page-token")
            self.assertEqual(status["used"], YOUTUBE_DAILY_SCHEDULED_BUDGET + 1)
            self.assertEqual(status["scheduled_remaining"], 0)
            self.assertEqual(status["pagination_used"], 1)
            self.assertTrue(status["pagination_pending"])

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_videos_flow_through_relevance_validation_and_persistent_article_cache(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
            minimum_interval=0,
        )
        payload = {
            "items": [{
                "id": {"kind": "youtube#video", "videoId": "real-video-id"},
                "snippet": {
                    "title": "Passengers rescued after escalator malfunction",
                    "description": "Firefighters rescued passengers from a stalled escalator.",
                    "publishedAt": "2026-10-31T08:23:00Z",
                    "channelTitle": "Regional News",
                    "defaultLanguage": "en",
                    "thumbnails": {
                        "high": {"url": "https://i.ytimg.com/vi/real-video-id/hqdefault.jpg"},
                    },
                },
            }],
        }
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        second_payload = {
            "items": [{
                "id": {"kind": "youtube#video", "videoId": "second-real-video-id"},
                "snippet": {
                    "title": "Worker injured in elevator shaft fall in Osaka",
                    "description": "Police said the 34-year-old worker was hospitalized.",
                    "publishedAt": "2026-10-30T08:23:00Z",
                    "channelTitle": "Osaka News",
                    "defaultLanguage": "en",
                    "thumbnails": {
                        "high": {
                            "url": "https://i.ytimg.com/vi/second-real-video-id/hqdefault.jpg",
                        },
                    },
                },
            }],
        }
        second_response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=json.dumps(second_payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "SOURCES", (source,)),
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher, "_source_state", {}),
                patch.object(fetcher, "_conditional_headers", {}),
                patch.object(fetcher, "_last_refresh_at", None),
                patch.object(fetcher, "_last_refresh_error", ""),
                patch("news.services.fetcher.requests.get", side_effect=[response, second_response]),
            ):
                result = fetcher.refresh_sources(force=True, source_names=(source.name,))
                result = fetcher.refresh_sources(force=True, source_names=(source.name,))
                cached = fetcher.get_articles()
                state = fetcher.get_runtime_status()["sources"][0]
                persisted = json.loads(cache_path.read_text(encoding="utf-8"))["articles"]
        self.assertEqual(result["sources_succeeded"], 1)
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 2)
        cached_by_id = {article["video_id"]: article for article in cached}
        self.assertEqual(set(cached_by_id), {"real-video-id", "second-real-video-id"})
        first_video = cached_by_id["real-video-id"]
        self.assertEqual(first_video["channel_name"], "Regional News")
        self.assertEqual(first_video["url"], "https://www.youtube.com/watch?v=real-video-id")
        self.assertEqual(first_video["video_url"], first_video["url"])
        self.assertIn("i.ytimg.com", first_video["image_url"])
        self.assertEqual(first_video["incident"]["primary_category"], "trapped_rescue")
        self.assertEqual(len(persisted), 2)
        self.assertEqual(state["diagnostics"]["queries_attempted"], 1)
        self.assertEqual(state["diagnostics"]["videos_discovered"], 1)
        self.assertEqual(state["diagnostics"]["videos_relevant"], 1)
        self.assertEqual(state["diagnostics"]["videos_retained"], 2)

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_refresh_rejects_entertainment_and_accepts_reported_incidents(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
        )
        snippets = [
            (
                "horror-video",
                "At 11 PM a girl who died years ago entered the lift #HorrorStory",
                "A fictional story.",
                "Kahani Studio",
                "en",
            ),
            (
                "japanese-fatal",
                "エレベーターに挟まれ男性作業員（67）が死亡　奈良・天理市",
                "男性がエレベーターと壁の間に体を挟まれて死亡しました。",
                "ANNnewsCH",
                "ja",
            ),
            (
                "goa-electrocution",
                "Man electrocuted while installing new lift in Canacona CHC",
                "Man electrocuted while installing new lift in Canacona CHC.",
                "In Goa 24x7",
                "en",
            ),
            (
                "stair-health",
                "엘리베이터 대신 계단! 심혈관질환 사망 위험 39% 낮췄다",
                "계단 오르기는 심혈관 건강에 좋습니다.",
                "Local Health",
                "ko",
            ),
            (
                "cached-fiction",
                "Trapped in an Elevator for 24 Hours. #Shorts",
                "What would you do for 24 hours stuck in an elevator?",
                "Chol Atem Juach",
                "en",
            ),
            (
                "cached-drone",
                "MultiDrone Swarm Heavy Lift: Ideal for Emergency Rescue",
                "Heavy-lift drone technology for emergency logistics.",
                "TristaZhong-smartproducts",
                "en",
            ),
            (
                "escalator-rescue",
                "Passengers trapped in a stalled escalator rescued by firefighters",
                "Firefighters rescued passengers from a stalled escalator.",
                "Regional News",
                "en",
            ),
        ]
        payload = {
            "items": [{
                "id": {"kind": "youtube#video", "videoId": video_id},
                "snippet": {
                    "title": title,
                    "description": description,
                    "publishedAt": "2026-10-31T08:23:00Z",
                    "channelTitle": channel,
                    "defaultLanguage": language,
                },
            } for video_id, title, description, channel, language in snippets],
        }
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "SOURCES", (source,)),
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher, "_source_state", {}),
                patch.object(fetcher, "_conditional_headers", {}),
                patch.object(fetcher, "_last_refresh_at", None),
                patch.object(fetcher, "_last_refresh_error", ""),
                patch("news.services.fetcher.requests.get", return_value=response),
                patch("news.services.translation.GoogleTranslator") as translator,
            ):
                translations = {
                    snippets[1][1]: "A 67-year-old worker died after being caught in an elevator.",
                    snippets[3][1]: "Using stairs instead of elevators reduced cardiovascular disease death risk by 39%.",
                }
                translator.return_value.translate.side_effect = (
                    lambda title: translations.get(title, title)
                )
                result = fetcher.refresh_sources(force=True, source_names=(source.name,))
                visible = fetcher.get_articles()
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 3)
        self.assertEqual(result["diagnostics"]["rejected_unrelated"], 4)
        self.assertEqual(
            {article["video_id"] for article in visible},
            {"japanese-fatal", "goa-electrocution", "escalator-rescue"},
        )
        by_video_id = {article["video_id"]: article for article in visible}
        self.assertEqual(by_video_id["japanese-fatal"]["incident"]["primary_category"], "fatal")
        self.assertEqual(by_video_id["goa-electrocution"]["incident"]["primary_category"], "other_accident")
        self.assertEqual(by_video_id["escalator-rescue"]["incident"]["primary_category"], "trapped_rescue")

    @override_settings(YOUTUBE_DATA_API_KEY="test-key")
    def test_youtube_daily_safety_budget_stops_before_an_api_request(self):
        source = Source(
            "YouTube Data API - Global VT Search",
            "youtube.com",
            "https://www.googleapis.com/youtube/v3/search",
            "youtube_data_api",
        )
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            cursor_path = cache_path.with_name("youtube-search-cursor.json")
            cursor_path.write_text(json.dumps({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": 0,
                "page_token": "",
                "request_date": datetime.now(timezone.utc).date().isoformat(),
                "daily_requests": YOUTUBE_DAILY_REQUEST_BUDGET,
            }), encoding="utf-8")
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch("news.services.fetcher.requests.get") as get,
            ):
                with self.assertRaisesRegex(ValueError, "daily safety budget reached"):
                    fetcher._request_source(source, {})
        get.assert_not_called()

    def test_youtube_plan_append_preserves_cursor_and_daily_quota_usage(self):
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            cursor_path = cache_path.with_name("youtube-search-cursor.json")
            current_window = fetcher._youtube_previous_window()
            cursor_path.write_text(json.dumps({
                "plan_size": len(YOUTUBE_BASE_SEARCH_PLAN),
                "next_index": 1,
                "page_tokens": {"1": "old-plan-page-token"},
                "window_start": current_window[0],
                "window_end": current_window[1],
                "request_date": datetime.now(timezone.utc).date().isoformat(),
                "quota_date": fetcher._youtube_quota_day().isoformat(),
                "daily_requests": 7,
                "scheduled_requests": 7,
                "pagination_requests": 0,
                "priority_scheduled_requests": 0,
                "priority_next_index": 0,
            }), encoding="utf-8")
            with (
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path),
                patch.object(fetcher, "_youtube_previous_window", return_value=current_window),
            ):
                state = fetcher._read_youtube_search_state()
        self.assertEqual(state["next_index"], 1)
        self.assertEqual(state["page_tokens"], {"1": "old-plan-page-token"})
        self.assertEqual(state["window_start"], current_window[0])
        self.assertEqual(state["daily_requests"], 7)
        self.assertEqual(state["plan_size"], len(YOUTUBE_SEARCH_PLAN))

    @override_settings(
        META_ACCESS_TOKEN="test-token",
        META_INSTAGRAM_USER_ID="ig-user",
        META_INSTAGRAM_PUBLIC_CONTENT_ACCESS=True,
        META_INSTAGRAM_HASHTAGS=("elevator",),
    )
    def test_instagram_hashtag_search_uses_approved_public_content_api(self):
        source = Source(
            "Instagram - Approved Public Hashtag Search",
            "graph.facebook.com",
            "https://graph.facebook.com/v26.0",
            "instagram_hashtag_graph",
        )
        hashtag_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"data": [{"id": "hashtag-id"}]},
        )
        media_response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=json.dumps({"data": [{
                "caption": "Elevator modernization report",
                "media_type": "IMAGE",
                "media_url": "https://cdn.instagram.example/image.jpg",
                "permalink": "https://www.instagram.com/p/post-id/",
                "timestamp": "2026-10-17T08:23:00+0000",
                "username": "localnews",
            }], "paging": {"cursors": {"after": "next-page"}}}).encode(),
        )
        next_media_response = SimpleNamespace(
            ok=True,
            status_code=200,
            content=json.dumps({"data": []}).encode(),
        )
        with patch(
            "news.services.fetcher.requests.get",
            side_effect=[hashtag_response, media_response, next_media_response],
        ) as get:
            records, response, not_modified = fetcher._request_source(source, {})
        self.assertIs(response, next_media_response)
        self.assertFalse(not_modified)
        self.assertEqual(records.received_count, 1)
        self.assertEqual(records[0]["url"], "https://www.instagram.com/p/post-id/")
        self.assertEqual(records[0]["publisher"], "localnews")
        self.assertTrue(records[0]["equipment_hashtag_match"])
        self.assertEqual(records.metadata["hashtags_queried"], ["elevator"])
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args_list[2].kwargs["params"]["after"], "next-page")
        self.assertEqual(get.call_args_list[0].kwargs["headers"]["Authorization"], "Bearer test-token")

    @override_settings(
        META_ACCESS_TOKEN="test-token",
        META_GRAPH_API_VERSION="v26.0",
        META_FACEBOOK_PUBLIC_CONTENT_ACCESS=True,
        META_FACEBOOK_PUBLIC_PAGE_IDS=("public-page-id",),
    )
    def test_facebook_public_page_adapter_uses_explicit_page_and_original_post(self):
        source = Source(
            "Facebook - Approved Public Pages",
            "graph.facebook.com",
            "https://graph.facebook.com/v26.0",
            "facebook_public_pages",
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"data": [{
                "message": "Escalator rescue report",
                "from": {"name": "Public News Page"},
                "permalink_url": "https://www.facebook.com/public-page/posts/123",
                "created_time": "2026-10-17T08:23:00+0000",
            }], "paging": {"cursors": {"after": "next-page"}}},
        )
        next_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"data": []},
        )
        video_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"data": [{
                "description": "Escalator maintenance video",
                "permalink_url": "https://www.facebook.com/public-page/videos/456",
                "created_time": "2026-10-18T08:23:00+0000",
                "picture": "https://scontent.example/video-thumb.jpg",
                "from": {"name": "Public News Page"},
            }]},
        )
        with patch(
            "news.services.facebook.requests.get",
            side_effect=[response, next_response, video_response],
        ) as get:
            records, returned_response, not_modified = fetcher._request_source(source, {})
        self.assertIs(returned_response, video_response)
        self.assertFalse(not_modified)
        self.assertEqual(records[0]["url"], "https://www.facebook.com/public-page/posts/123")
        self.assertEqual(records[0]["publisher"], "Public News Page")
        self.assertEqual(records[1]["url"], "https://www.facebook.com/public-page/videos/456")
        self.assertEqual(records[1]["image_url"], "https://scontent.example/video-thumb.jpg")
        self.assertEqual(records.metadata["page_ids_queried"], ["public-page-id"])
        self.assertEqual(records.metadata["posts_discovered"], 1)
        self.assertEqual(records.metadata["videos_discovered"], 1)
        self.assertEqual(records.metadata["pages_fetched"], {"posts": 2, "videos": 1})
        self.assertTrue(records.metadata["pagination_complete"])
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args_list[1].kwargs["params"]["after"], "next-page")
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertTrue(get.call_args.kwargs["params"]["since"])
