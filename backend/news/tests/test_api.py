from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import requests
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from news.services import fetcher
from news.services.source_registry import Source


def article(title, published_at, incident):
    return {
        "source": "The Indian Express",
        "title": title,
        "url": f"https://indianexpress.com/article/india/{title.lower().replace(' ', '-')}-123/",
        "published_at": published_at,
        "summary": "",
        "retrieved_at": "2026-10-17T10:00:00+00:00",
        "incident": {
            "fatal": incident == "fatal",
            "injuries": incident == "injuries",
            "classification": incident,
            "primary_category": incident if incident in {"fatal", "injuries", "trapped_rescue", "other_accident"} else "industry_news",
            "categories": [incident] if incident in {"fatal", "injuries", "trapped_rescue", "other_accident"} else ["industry_news"],
            "fatal_evidence": ["one died"] if incident == "fatal" else [],
            "injury_evidence": ["one injured"] if incident == "injuries" else [],
        },
    }


class NewsApiTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = datetime.now(timezone.utc)
        self.source_state_persist_patch = patch.object(fetcher, "_persist_source_state")
        self.source_state_persist_patch.start()
        self.addCleanup(self.source_state_persist_patch.stop)
        self.cache = [
            article("Lift worker died", (self.now - timedelta(minutes=5)).isoformat(), "fatal"),
            article("Escalator user injured", (self.now - timedelta(minutes=2)).isoformat(), "injuries"),
            article("Lift checks announced", (self.now - timedelta(days=1, minutes=20)).isoformat(), "unconfirmed"),
        ]
        self.cache_patch = patch.object(fetcher, "_articles", self.cache)
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)

    def test_api_returns_serialized_cached_articles_and_freshness(self):
        response = self.client.get("/api/news/", {"date": "today"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(response.data["results"][0]["source"], "The Indian Express")
        self.assertIn("freshness", response.data)
        self.assertIn("incident", response.data["results"][0])

    def test_api_defaults_to_all_dates(self):
        response = self.client.get("/api/news/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual(response.data["limit"], 1000)
        self.assertEqual(response.data["filters"]["date"], "all")

    def test_api_reports_per_source_eligible_and_returned_counts(self):
        self.cache[0]["feed_source"] = "Indian Express RSS"
        self.cache[1]["feed_source"] = "The Hindu RSS"
        response = self.client.get("/api/news/", {"date": "today", "limit": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["eligible_by_source"], {
            "Indian Express RSS": 1,
            "The Hindu RSS": 1,
        })
        self.assertEqual(response.data["returned_by_source"], {"Indian Express RSS": 1})
        self.assertEqual(response.data["results"][0]["feed_source"], "Indian Express RSS")

    def test_status_distinguishes_cached_article_domains_from_gdelt_discovery(self):
        cached = [dict(item) for item in self.cache]
        cached[0]["feed_source"] = "Indian Express RSS"
        cached[1].update({
            "feed_source": "The Hindu RSS",
            "url": "https://www.thehindu.com/news/cities/chennai/example/article123.ece",
        })
        cached[2].update({
            "feed_source": "Facebook - Authorized Page",
            "url": "https://www.facebook.com/example/posts/123",
        })
        with patch.object(fetcher, "_articles", cached):
            response = self.client.get("/api/news/status/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["cache_eligible_article_count"], 3)
        self.assertEqual(
            {item["domain"] for item in response.data["cached_publishers"]},
            {"indianexpress.com", "www.thehindu.com"},
        )

    def test_api_preserves_original_language_and_exposes_translation_separately(self):
        self.cache[0].update({
            "language": "Hindi",
            "title": "लिफ्ट दुर्घटना",
            "summary": "मूल हिंदी सारांश।",
            "translated_title": "Lift accident",
            "translation_source_language": "hi",
            "translation_target_language": "en",
            "translation_provider": "Google Translate via deep-translator",
        })
        response = self.client.get("/api/news/", {"date": "today"})
        translated_article = next(
            item for item in response.data["results"] if item["language"] == "Hindi"
        )
        self.assertEqual(translated_article["title"], "लिफ्ट दुर्घटना")
        self.assertEqual(translated_article["summary"], "मूल हिंदी सारांश।")
        self.assertEqual(translated_article["translated_title"], "Lift accident")
        self.assertNotIn("translated_summary", translated_article)

    def test_date_sections_respect_india_calendar_day_boundaries(self):
        fixed_now = datetime(2026, 10, 17, 18, 35, tzinfo=timezone.utc)
        fixed_cache = [
            article("Lift worker died", (fixed_now - timedelta(minutes=5)).isoformat(), "fatal"),
            article("Escalator user injured", (fixed_now - timedelta(minutes=2)).isoformat(), "injuries"),
            article("Lift checks announced", (fixed_now - timedelta(hours=23, minutes=30)).isoformat(), "unconfirmed"),
            article("Escalator renewal plan", (fixed_now - timedelta(days=14, hours=4)).isoformat(), "unconfirmed"),
        ]
        with (
            patch.object(fetcher, "_articles", fixed_cache),
            patch("news.services.fetcher._now", return_value=fixed_now),
        ):
            today = self.client.get("/api/news/", {"date": "today"})
            yesterday = self.client.get("/api/news/", {"date": "yesterday"})
            previous = self.client.get("/api/news/", {"date": "previous"})
        self.assertEqual(today.data["count"], 2)
        self.assertEqual(yesterday.data["count"], 1)
        self.assertEqual(yesterday.data["results"][0]["title"], "Lift checks announced")
        self.assertEqual(previous.data["count"], 1)
        self.assertEqual(previous.data["results"][0]["title"], "Escalator renewal plan")

    def test_previous_section_includes_two_calendar_months_but_not_older_records(self):
        fixed_now = datetime(2026, 10, 17, 18, 35, tzinfo=timezone.utc)
        fixed_cache = [
            article("At two-month boundary", "2026-08-18T00:00:00+05:30", "unconfirmed"),
            article("Outside two-month boundary", "2026-08-17T23:59:00+05:30", "unconfirmed"),
        ]
        with (
            patch.object(fetcher, "_articles", fixed_cache),
            patch("news.services.fetcher._now", return_value=fixed_now),
        ):
            previous = self.client.get("/api/news/", {"date": "previous"})
        self.assertEqual(previous.data["count"], 1)
        self.assertEqual(previous.data["results"][0]["title"], "At two-month boundary")

    def test_all_filter_includes_history_and_invalid_filter_values_return_http_400(self):
        fixed_now = datetime(2026, 10, 17, 18, 35, tzinfo=timezone.utc)
        fixed_cache = [
            article("Current lift report", "2026-10-17T18:30:00+00:00", "fatal"),
            article("Older escalator report", "2026-07-17T18:30:00+00:00", "injuries"),
            article("Undated record", None, "fatal"),
            article("Malformed date record", "not-a-date", "fatal"),
        ]
        with (
            patch.object(fetcher, "_articles", fixed_cache),
            patch("news.services.fetcher._now", return_value=fixed_now),
        ):
            response = self.client.get("/api/news/", {"date": "all"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(
            {item["title"] for item in response.data["results"]},
            {"Current lift report", "Older escalator report"},
        )
        self.assertEqual(self.client.get("/api/news/", {"date": "week"}).status_code, 400)
        self.assertEqual(self.client.get("/api/news/", {"incident": "accidents"}).status_code, 400)
        self.assertEqual(self.client.get("/api/news/", {"priority": "unknown"}).status_code, 400)

    def test_priority_filter_is_applied_within_the_selected_date_section(self):
        response = self.client.get("/api/news/", {"date": "today", "priority": "fatal"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Lift worker died")
        self.assertEqual(response.data["filters"], {"date": "today", "priority": "fatal"})

    def test_api_identifies_provider_seen_dates_without_claiming_publication_time(self):
        self.cache[0].update({
            "published_at": None,
            "published_on": self.now.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat(),
            "source_seen_at": self.now.isoformat(),
            "date_basis": "source_seen_at",
        })
        response = self.client.get("/api/news/", {"date": "today"})
        seen_article = next(item for item in response.data["results"] if item["title"] == "Lift worker died")
        self.assertIsNone(seen_article["published_at"])
        self.assertEqual(seen_article["publication_precision"], "source_seen_date")
        self.assertEqual(seen_article["date_basis"], "source_seen_at")
        self.assertIsNotNone(seen_article["source_seen_at"])

    def test_default_priority_order_puts_fatal_reports_first(self):
        response = self.client.get("/api/news/", {"date": "today"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["title"], "Lift worker died")

    def test_api_returns_up_to_1000_articles_and_rejects_larger_limits(self):
        self.cache[:] = [
            article(f"Lift news {index}", self.now.isoformat(), "industry_news")
            for index in range(1001)
        ]

        response = self.client.get("/api/news/", {"limit": "1000"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["limit"], 1000)
        self.assertEqual(response.data["count"], 1001)
        self.assertEqual(len(response.data["results"]), 1000)
        self.assertTrue(response.data["truncated"])
        self.assertEqual(
            self.client.get("/api/news/", {"limit": "1001"}).status_code,
            400,
        )

    def test_status_exposes_discovered_candidates_and_scheduler_truth(self):
        response = self.client.get("/api/news/status/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["sources"]), len(fetcher.SOURCES))
        self.assertFalse(response.data["scheduler"]["running"])
        self.assertIn("last_http_status", response.data["sources"][0])
        self.assertIn("parsed_successfully", response.data["sources"][0])
        self.assertIn("enabled", response.data["sources"][0])
        self.assertIn("endpoint", response.data["sources"][0])
        self.assertIn("limitation", response.data["sources"][0])

    def test_status_reports_google_translate_without_credentials(self):
        response = self.client.get("/api/news/status/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["translation"]["provider"],
            "Google Translate via deep-translator",
        )
        self.assertEqual(response.data["translation"]["status"], "no_credentials_required")
        self.assertEqual(response.data["translation"]["required_credentials"], [])

    def test_status_never_exposes_youtube_api_key(self):
        test_key = "youtube-secret-test-value"
        with patch.object(fetcher.settings, "YOUTUBE_DATA_API_KEY", test_key):
            response = self.client.get("/api/news/status/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(test_key, response.content.decode("utf-8"))

    def test_status_reconstructs_discovered_publishers_from_persisted_gdelt_articles(self):
        discovered = article("Escalator project opens", self.now.isoformat(), "industry_news")
        discovered.update({
            "source": "publisher.example",
            "feed_source": "GDELT Global and India News Search",
            "url": "https://publisher.example/news/escalator-project",
            "retrieved_at": self.now.isoformat(),
            "country": "India",
            "language": "Hindi",
        })
        with patch.object(fetcher, "_articles", [discovered]):
            response = self.client.get("/api/news/status/")
        publisher = response.data["discovered_publishers"][0]
        self.assertEqual(publisher["domain"], "publisher.example")
        self.assertEqual(publisher["countries"], ["India"])
        self.assertEqual(publisher["languages"], ["Hindi"])
        self.assertIn("not independently verified", publisher["verification_status"])

    def test_one_source_failure_does_not_block_successful_sources(self):
        def fake_request(source, headers):
            if source.name == "The Indian Express":
                raise requests.Timeout("test timeout")
            return [], SimpleNamespace(headers={}, status_code=200), False

        with (
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_last_refresh_error", ""),
            patch.object(fetcher, "_request_source", side_effect=fake_request),
            patch.object(fetcher, "_persist_article_cache"),
        ):
            result = fetcher.refresh_sources(force=True)
            source_states = {source["name"]: source for source in fetcher.get_runtime_status()["sources"]}

        self.assertGreater(result["sources_succeeded"], 0)
        self.assertIn("The Indian Express", [error.split(":", 1)[0] for error in result["errors"]])
        self.assertEqual(source_states["The Indian Express"]["status"], "temporarily_unavailable")
        self.assertEqual(source_states["The Hindu"]["status"], "operational_no_eligible_articles")

    def test_partial_facebook_permission_error_preserves_prior_source_records(self):
        source = Source(
            "Facebook - Approved Public Pages",
            "graph.facebook.com",
            "https://graph.facebook.com/v26.0",
            "facebook_public_pages",
        )
        prior = {
            "source": "Existing Facebook Page",
            "feed_source": source.name,
            "title": "Lift modernization project announced",
            "url": "https://www.facebook.com/page/posts/existing-post",
            "published_at": "2026-11-01T08:00:00+00:00",
            "published_on": "2026-11-01",
            "summary": "A confirmed lift modernization project.",
            "retrieved_at": "2026-11-01T08:05:00+00:00",
            "relevance_status": "accepted",
            "incident": {},
        }
        returned = fetcher.ParsedItems([{
            "title": "Escalator maintenance contract awarded",
            "url": "https://www.facebook.com/page/posts/new-post",
            "published_at": "2026-11-01T09:00:00+00:00",
            "summary": "The transit operator confirmed an escalator maintenance contract.",
            "publisher": "Local News Page",
            "publisher_domain": "facebook.com",
        }], metadata={
            "page_ids_queried": ["public-page-id"],
            "posts_discovered": 1,
            "videos_discovered": 0,
            "pages_fetched": {"posts": 1, "videos": 0},
            "pagination_complete": True,
            "connection_errors": [{
                "page_id": "public-page-id",
                "connection": "videos",
                "http_status": 403,
                "graph_error_code": 200,
                "error": "Facebook permission denied.",
            }],
        })
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", [prior]),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch("news.services.fetcher._now", return_value=datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)),
            patch.object(fetcher, "_request_source", return_value=(
                returned,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
        ):
            fetcher.refresh_sources(force=True)
            articles = fetcher.get_articles()
            status = fetcher.get_runtime_status()["sources"][0]

        self.assertEqual(
            {item["url"] for item in articles},
            {
                "https://www.facebook.com/page/posts/existing-post",
                "https://www.facebook.com/page/posts/new-post",
            },
        )
        self.assertEqual(status["diagnostics"]["errors"][0]["connection"], "videos")

    def test_refresh_reports_pipeline_stage_counts_and_rejection_reasons(self):
        source = Source("Elevator World India", "elevatorworld.com", "https://elevatorworld.com/feed/", "rss")
        received = fetcher.ParsedItems([
            {
                "title": "Elevator modernization contract announced",
                "url": "https://elevatorworld.com/industry/modernization-project/",
                "published_at": "2026-10-17T09:00:00+00:00",
                "summary": "A verified industry announcement.",
            },
            {
                "title": "National political update",
                "url": "https://elevatorworld.com/politics/update/",
                "published_at": "2026-10-17T09:10:00+00:00",
                "summary": "",
            },
            {
                "title": "Lift inspection programme announced",
                "url": "",
                "published_at": "2026-10-17T09:15:00+00:00",
                "summary": "",
            },
            {
                "title": "Escalator maintenance programme announced",
                "url": "https://elevatorworld.com/industry/maintenance/",
                "published_at": "17 October 2026",
                "summary": "",
            },
            {
                "title": "Elevator modernization contract announced",
                "url": "https://elevatorworld.com/industry/modernization-project/",
                "published_at": "2026-10-17T09:00:00+00:00",
                "summary": "A verified industry announcement.",
            },
        ], received_count=6)

        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch.object(fetcher, "_request_source", return_value=(
                received,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
        ):
            result = fetcher.refresh_sources(force=True)
            status = fetcher.get_runtime_status()["sources"][0]

        self.assertEqual(result["sources_attempted"], 1)
        self.assertEqual(result["diagnostics"]["received_from_source"], 6)
        self.assertEqual(result["diagnostics"]["parsed"], 5)
        self.assertEqual(result["diagnostics"]["relevant"], 4)
        self.assertEqual(result["diagnostics"]["date_valid_candidates"], 4)
        self.assertEqual(result["diagnostics"]["relevant_and_date_valid"], 3)
        self.assertIn(
            "legacy source-specific",
            result["diagnostics"]["stage_definitions"]["date_valid"],
        )
        self.assertEqual(result["diagnostics"]["rejected_unrelated"], 1)
        self.assertEqual(result["diagnostics"]["rejected_missing_url"], 1)
        self.assertEqual(result["diagnostics"]["rejected_missing_date"], 1)
        self.assertEqual(result["diagnostics"]["duplicates_removed"], 1)
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 1)
        self.assertEqual(status["rejected_reasons"], {
            "no_approved_equipment_evidence": 1,
            "missing_url": 1,
            "missing_date": 1,
        })

    def test_relevance_matches_full_body_when_feed_title_and_summary_do_not(self):
        source = Source("Publisher Feed", "publisher.example", "https://publisher.example/rss/", "rss")
        records = fetcher.ParsedItems([{
            "title": "Station changes announced",
            "url": "https://publisher.example/news/station-change/",
            "published_at": "2026-10-31T08:00:00+00:00",
            "summary": "A general transit update.",
            "body": "The project adds a moving walkway to the station.",
        }])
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
        ):
            result = fetcher.refresh_sources(force=True)
            articles = fetcher.get_articles()
        self.assertEqual(result["diagnostics"]["relevant"], 1)
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["url"], "https://publisher.example/news/station-change/")

    def test_non_english_candidate_is_translated_before_relevance_rejection(self):
        source = Source("Publisher Feed", "publisher.example", "https://publisher.example/rss/", "rss")
        original_title = "ऊर्ध्व परिवहन परियोजना की घोषणा"
        records = fetcher.ParsedItems([{
            "title": original_title,
            "url": "https://publisher.example/news/lift-modernization/",
            "published_at": "2026-10-17T09:00:00+00:00",
            "language": "Hindi",
        }])
        translation = {
            "translated_title": "Elevator modernization contract announced",
            "translation_source_language": "hi",
            "translation_target_language": "en",
            "translation_provider": "Google Translate via deep-translator",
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
            patch.object(fetcher, "translate_article", return_value=translation) as translate,
            patch.object(fetcher, "_persist_article_cache"),
        ):
            result = fetcher.refresh_sources(force=True)
            articles = fetcher.get_articles()

        self.assertEqual(translate.call_count, 1)
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 1)
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], original_title)
        self.assertEqual(articles[0]["translated_title"], translation["translated_title"])

    def test_refresh_removes_relevant_articles_older_than_two_months(self):
        source = Source("Publisher Feed", "publisher.example", "https://publisher.example/rss/", "rss")
        existing_historic_article = {
            "source": "Publisher Feed",
            "feed_source": source.name,
            "title": "Historic lift safety inspection report",
            "url": "https://publisher.example/news/historic-lift-inspection/",
            "published_at": "2026-08-20T12:00:00+05:30",
            "summary": "A historic lift inspection report.",
            "relevance_status": "accepted",
            "incident": {"primary_category": "industry_news", "categories": ["industry_news"]},
        }
        records = fetcher.ParsedItems([{
            "title": "Old lift inspection record",
            "url": "https://publisher.example/news/old-inspection/",
            "published_at": "2026-08-30T12:00:00+05:30",
            "summary": "A lift inspection report.",
        }])
        fixed_now = datetime(2026, 10, 31, 6, 0, tzinfo=timezone.utc)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_articles", [existing_historic_article]),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_conditional_headers", {}),
            patch.object(fetcher, "_last_refresh_at", None),
            patch("news.services.fetcher._now", return_value=fixed_now),
            patch.object(fetcher, "_request_source", return_value=(
                records,
                SimpleNamespace(headers={}, status_code=200),
                False,
            )),
            patch.object(fetcher, "_persist_article_cache"),
        ):
            result = fetcher.refresh_sources(force=True)
            source_status = fetcher.get_runtime_status()["sources"][0]
            articles = fetcher.get_articles()
        with patch.object(fetcher, "_articles", [existing_historic_article]):
            retained_after_prune = fetcher.prune_expired_articles(
                now=fixed_now,
                persist=False,
            )
        self.assertEqual(retained_after_prune, [])
        self.assertEqual(result["diagnostics"]["accepted_into_cache"], 1)
        self.assertNotIn("outside_retention_window", source_status["rejected_reasons"])
        self.assertEqual(articles, [])

    def test_stale_cache_age_is_reported(self):
        old_success = datetime(2026, 10, 17, 8, 0, tzinfo=timezone.utc)
        with patch.object(fetcher, "_last_refresh_at", old_success), patch.object(
            fetcher, "_now", return_value=datetime(2026, 10, 17, 10, 0, tzinfo=timezone.utc)
        ):
            result = fetcher.get_runtime_status()["scheduler"]
        self.assertEqual(result["cache_age_seconds"], 7200)

    @override_settings(DEBUG=True, NEWS_SCHEDULER_TOKEN="")
    def test_one_shot_refresh_does_not_claim_recurring_scheduler_is_running(self):
        with (
            patch("news.views._last_refresh_request", 0),
            patch("news.views.refresh_sources", return_value={
                "attempted_at": "2026-10-17T10:00:00+00:00",
                "sources_attempted": 0,
                "sources_succeeded": 0,
                "sources_skipped_for_interval": 0,
                "article_count": 0,
                "errors": [],
            }),
            patch("news.views.record_scheduler_heartbeat") as heartbeat,
            patch.object(fetcher, "_last_scheduler_heartbeat_at", None),
        ):
            response = self.client.post(
                "/api/news/refresh/",
                data={},
                format="json",
                HTTP_X_NLETA_SCHEDULER="1",
                HTTP_X_NLETA_SCHEDULER_MODE="one-shot",
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["scheduler_running"])
        heartbeat.assert_not_called()

    @override_settings(DEBUG=True, NEWS_SCHEDULER_TOKEN="")
    def test_refresh_accepts_a_configured_source_allowlist(self):
        source_names = ["New Indian Express News Sitemap", "News9 Live News Sitemap"]
        refresh_result = {
            "attempted_at": "2026-10-17T10:00:00+00:00",
            "sources_attempted": 2,
            "sources_succeeded": 2,
            "sources_skipped_for_interval": 0,
            "article_count": 0,
            "errors": [],
        }
        with (
            patch("news.views._last_refresh_request", 0),
            patch("news.views.refresh_sources", return_value=refresh_result) as refresh,
        ):
            response = self.client.post(
                "/api/news/refresh/",
                data={"source_names": source_names},
                format="json",
                HTTP_X_NLETA_SCHEDULER="1",
                HTTP_X_NLETA_SCHEDULER_MODE="one-shot",
            )

        self.assertEqual(response.status_code, 200)
        refresh.assert_called_once_with(source_names=source_names)

    @override_settings(DEBUG=True, NEWS_SCHEDULER_TOKEN="")
    def test_refresh_rejects_unconfigured_source_names_without_running_collectors(self):
        with (
            patch("news.views._last_refresh_request", 0),
            patch("news.views.refresh_sources") as refresh,
        ):
            response = self.client.post(
                "/api/news/refresh/",
                data={"source_names": ["Unconfigured Publisher"]},
                format="json",
                HTTP_X_NLETA_SCHEDULER="1",
                HTTP_X_NLETA_SCHEDULER_MODE="one-shot",
            )

        self.assertEqual(response.status_code, 400)
        refresh.assert_not_called()

    @override_settings(DEBUG=True, NEWS_SCHEDULER_TOKEN="")
    def test_scheduler_heartbeat_is_recorded_when_refresh_is_in_cooldown(self):
        with (
            patch("news.views._last_refresh_request", 3599),
            patch("news.views.time.monotonic", return_value=3600),
            patch("news.views.record_scheduler_heartbeat") as heartbeat,
            patch("news.views.refresh_sources") as refresh,
        ):
            response = self.client.post(
                "/api/news/refresh/",
                data={},
                format="json",
                HTTP_X_NLETA_SCHEDULER="1",
            )
        self.assertEqual(response.status_code, 429)
        heartbeat.assert_called_once_with()
        refresh.assert_not_called()

    def test_refresh_accepts_authenticated_remote_scheduler(self):
        client = APIClient(enforce_csrf_checks=True)
        refresh_result = {
            "attempted_at": "2026-10-17T10:00:00+00:00",
            "sources_attempted": 0,
            "sources_succeeded": 0,
            "sources_skipped_for_interval": 0,
            "article_count": 0,
            "errors": [],
        }
        with (
            override_settings(DEBUG=False, NEWS_SCHEDULER_TOKEN="remote-worker-token"),
            patch("news.views._last_refresh_request", 0),
            patch("news.views.refresh_sources", return_value=refresh_result) as refresh,
            patch("news.views.record_scheduler_heartbeat"),
        ):
            response = client.post(
                "/api/news/refresh/",
                data={},
                format="json",
                REMOTE_ADDR="198.51.100.10",
                HTTP_X_NLETA_SCHEDULER="remote-worker-token",
            )

        self.assertEqual(response.status_code, 200)
        refresh.assert_called_once_with(source_names=None)

    def test_refresh_rejects_remote_scheduler_without_a_configured_token(self):
        with (
            override_settings(DEBUG=False, NEWS_SCHEDULER_TOKEN=""),
            patch("news.views.refresh_sources") as refresh,
        ):
            response = self.client.post(
                "/api/news/refresh/",
                data={},
                format="json",
                REMOTE_ADDR="198.51.100.10",
                HTTP_X_NLETA_SCHEDULER="1",
            )

        self.assertEqual(response.status_code, 403)
        refresh.assert_not_called()
