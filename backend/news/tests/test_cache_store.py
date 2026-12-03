from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase

from news.services import fetcher
from news.services.cache_store import load_articles, save_articles


class ArticleCacheTests(SimpleTestCase):
    def test_scheduler_heartbeat_is_persisted_and_loaded_from_cache_directory(self):
        heartbeat_at = datetime(2026, 10, 31, 9, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with patch.object(fetcher.settings, "NEWS_CACHE_PATH", cache_path), patch.object(
                fetcher, "_last_scheduler_heartbeat_at", None
            ):
                fetcher.record_scheduler_heartbeat(heartbeat_at)
                fetcher._last_scheduler_heartbeat_at = None

                self.assertEqual(
                    (Path(temporary_directory) / "scheduler-heartbeat.txt").read_text(
                        encoding="utf-8"
                    ),
                    heartbeat_at.isoformat(),
                )
                self.assertEqual(fetcher._get_scheduler_heartbeat(), heartbeat_at)
                (Path(temporary_directory) / "scheduler-heartbeat.txt").unlink()
                fetcher._last_scheduler_heartbeat_at = heartbeat_at
                self.assertEqual(fetcher._get_scheduler_heartbeat(), heartbeat_at)

    def test_articles_survive_a_cache_store_reload(self):
        article = {
            "source": "Elevator World",
            "title": "Lift modernization announced",
            "url": "https://elevatorworld.com/article/lift-modernization/",
            "published_at": "2026-10-31T09:00:00+00:00",
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [article])
            self.assertEqual(load_articles(path), [article])

            with patch.object(fetcher, "_articles", [article]), patch.object(
                fetcher.settings,
                "NEWS_CACHE_PATH",
                path,
            ), patch.object(fetcher, "_last_refresh_at", datetime(2026, 10, 31, 9, 0, tzinfo=timezone.utc)):
                fetcher._persist_article_cache()
                fetcher._articles.clear()
                fetcher._restore_article_cache()
                restored = fetcher.get_articles()
                self.assertEqual(len(restored), 1)
                self.assertEqual(restored[0]["title"], article["title"])
                self.assertEqual(restored[0]["url"], article["url"])
                self.assertEqual(restored[0]["relevance_status"], "accepted")
                self.assertEqual(fetcher.get_runtime_status()["scheduler"]["last_refresh_at"], "2026-10-31T09:00:00+00:00")

    def test_refresh_retention_removes_articles_outside_the_two_month_cache_window(self):
        now = datetime(2026, 10, 31, 6, 0, tzinfo=timezone.utc)
        articles = [
            {"title": "At the retention boundary", "url": "https://example.com/in-window", "published_at": "2026-08-31T12:00:00+05:30"},
            {"title": "Before the retention boundary", "url": "https://example.com/out-of-window", "published_at": "2026-08-30T23:59:00+05:30"},
        ]
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            with patch.object(fetcher, "_articles", articles), patch.object(
                fetcher.settings,
                "NEWS_CACHE_PATH",
                path,
            ):
                retained = fetcher.prune_expired_articles(now=now)
                self.assertEqual(
                    [item["title"] for item in retained],
                    ["At the retention boundary"],
                )
                self.assertEqual(load_articles(path), retained)

    def test_restore_reprocesses_cached_youtube_relevance_without_erasing_rejected_records(self):
        horror = {
            "source": "Kahani Studio",
            "feed_source": "YouTube Data API - Global VT Search",
            "title": "At 11 PM a girl who died entered the lift #horror",
            "summary": "Fictional horror story",
            "url": "https://www.youtube.com/watch?v=horror-id",
            "video_id": "horror-id",
            "published_at": "2026-10-31T08:00:00+00:00",
            "published_on": "2026-10-31",
            "incident": {"fatal": True, "primary_category": "fatal", "categories": ["fatal"]},
        }
        japanese_fatal = {
            "source": "ANNnewsCH",
            "feed_source": "YouTube Data API - Global VT Search",
            "title": "エレベーターに挟まれ男性作業員（67）が死亡　奈良・天理市",
            "summary": "男性がエレベーターと壁の間に体を挟まれて死亡しました。",
            "url": "https://www.youtube.com/watch?v=japanese-fatal",
            "video_id": "japanese-fatal",
            "published_at": "2026-10-17T08:00:00+00:00",
            "published_on": "2026-10-17",
            "incident": {"primary_category": "industry_news", "categories": ["industry_news"]},
        }
        steel_injury = {
            "source": "Local News",
            "feed_source": "YouTube Data API - Global VT Search",
            "title": "Worker injured by falling steel beam",
            "summary": "A steel beam fell at a construction site.",
            "url": "https://www.youtube.com/watch?v=steel-injury",
            "video_id": "steel-injury",
            "published_at": "2026-10-17T08:00:00+00:00",
            "published_on": "2026-10-17",
            "incident": {"injuries": True, "primary_category": "injuries", "categories": ["injuries"]},
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [horror, japanese_fatal, steel_injury])
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()
                stored = load_articles(path)
        self.assertEqual([item["title"] for item in visible], [japanese_fatal["title"]])
        self.assertEqual(visible[0]["incident"]["primary_category"], "fatal")
        self.assertEqual(len(stored), 3)
        rejected = [item for item in stored if item["relevance_status"] == "rejected"]
        self.assertEqual(len(rejected), 2)
        self.assertEqual(
            {item["relevance_rejection_reason"] for item in rejected},
            {"entertainment_or_fiction", "no_approved_equipment_evidence"},
        )

    def test_restore_uses_cached_translation_when_rechecking_relevance(self):
        article = {
            "source": "Publisher Feed",
            "feed_source": "Publisher Feed",
            "title": "ऊर्ध्व परिवहन परियोजना की घोषणा",
            "translated_title": "Elevator modernization contract announced",
            "translation_source_language": "hi",
            "translation_target_language": "en",
            "translation_provider": "Google Translate via deep-translator",
            "url": "https://publisher.example/news/lift-modernization/",
            "published_at": "2026-10-17T09:00:00+00:00",
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [article])
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()

        self.assertEqual(len(visible), 1)
        self.assertEqual(visible[0]["title"], article["title"])
        self.assertEqual(visible[0]["translated_title"], article["translated_title"])

    def test_restore_rejects_trolling_video_without_deleting_cached_record(self):
        article = {
            "source": "Purr Pop News",
            "feed_source": "YouTube Data API - Global VT Search",
            "title": "Police stuck in elevator trolled.",
            "summary": "",
            "url": "https://www.youtube.com/watch?v=0ahLW3-mw_k",
            "video_id": "0ahLW3-mw_k",
            "published_at": "2026-11-21T04:00:22+00:00",
            "published_on": "2026-11-21",
            "relevance_status": "accepted",
            "relevance_evidence": [
                "approved_equipment:lift_elevator",
                "incident_or_industry_context:stuck",
                "reporting_channel:Purr Pop News",
                "report_detail:Police",
            ],
            "incident": {
                "trapped_rescue": True,
                "classification": "trapped_rescue",
                "primary_category": "trapped_rescue",
                "categories": ["trapped_rescue"],
            },
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [article])
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()
                stored = load_articles(path)

        self.assertEqual(visible, [])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["url"], article["url"])
        self.assertEqual(stored[0]["relevance_status"], "rejected")
        self.assertEqual(stored[0]["relevance_rejection_reason"], "entertainment_or_fiction")

    def test_restore_revalidates_truncated_industry_summaries_without_stale_tags(self):
        incident = {
            "fatal": False,
            "trapped_rescue": False,
            "injuries": False,
            "other_accident": False,
            "classification": "unconfirmed",
            "primary_category": "industry_news",
            "categories": ["industry_news"],
            "classification_basis": "automated_keyword_match",
        }
        articles = [
            {
                "source": "LEIA",
                "title": "Building owners urged to check lift emergency communications",
                "url": "https://www.leia.co.uk/building-owners-urged-to-check-lift-emergency-communications/",
                "published_on": "2026-10-30",
                "summary": (
                    "LEIA is urging building owners to check their lift emergency "
                    "communication systems before the UK telephone network changes."
                ),
                "relevance_status": "accepted",
                "relevance_evidence": [
                    "approved_equipment:lift_elevator",
                    "incident_or_industry_context:maintenance",
                ],
                "incident": {**incident, "fatal_evidence": [], "trapped_evidence": [], "injury_evidence": [], "other_accident_evidence": []},
            },
            {
                "source": "LEIA",
                "title": "LEIA appoints Dave Campbell as Head of Membership & Events",
                "url": "https://www.leia.co.uk/leia-appoints-dave-campbell-as-head-of-membership-events/",
                "published_on": "2026-10-19",
                "summary": (
                    "Dave Campbell joined LEIA in a new membership and events role "
                    "after working at several professional trade bodies."
                ),
                "relevance_status": "accepted",
                "relevance_evidence": [
                    "approved_equipment:lift_elevator",
                    "approved_equipment:escalator",
                    "incident_or_industry_context:maintain",
                ],
                "incident": {**incident, "fatal_evidence": [], "trapped_evidence": [], "injury_evidence": [], "other_accident_evidence": []},
            },
            {
                "source": "Times of India",
                "title": "Rs 462cr station revamp set to miss yet another deadline",
                "url": "https://timesofindia.indiatimes.com/city/test/station-revamp/articleshow/123456.cms",
                "published_on": "2026-10-19",
                "summary": "",
                "relevance_status": "accepted",
                "relevance_evidence": [
                    "approved_equipment:lift_elevator",
                    "incident_or_industry_context:project",
                ],
                "incident": {**incident, "fatal_evidence": [], "trapped_evidence": [], "injury_evidence": [], "other_accident_evidence": []},
            },
        ]
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, articles)
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()
                stored = load_articles(path)

        visible_by_url = {item["url"]: item for item in visible}
        self.assertEqual(
            set(visible_by_url),
            {articles[0]["url"], articles[2]["url"]},
        )
        self.assertEqual(len(stored), 3)
        self.assertTrue(any(
            "emergency communication" in evidence
            for evidence in visible_by_url[articles[0]["url"]]["relevance_evidence"]
        ))
        self.assertEqual(
            visible_by_url[articles[2]["url"]]["relevance_evidence"],
            articles[2]["relevance_evidence"],
        )
        appointment = next(item for item in stored if item["url"] == articles[1]["url"])
        self.assertEqual(appointment["relevance_status"], "rejected")

    def test_restore_rejects_stale_cached_gujarati_road_crash_match(self):
        article = {
            "source": "Gujarat Samachar News Sitemap",
            "feed_source": "Gujarat Samachar News Sitemap",
            "title": (
                "ઉત્તરાખંડમાં દર્દનાક અકસ્માત! 300 ફૂટ ઊંડી ખીણમાં વાહન પડતાં "
                "ડ્રાઈવર સહિત 8 મહિલાઓના મોત"
            ),
            "url": "https://www.gujaratsamachar.com/news/national/uttarakhand-vehicle-crash",
            "published_on": "2026-11-28",
            "summary": "A vehicle fell into a deep gorge, killing the driver and eight women.",
            "relevance_status": "accepted",
            "relevance_evidence": [
                "approved_equipment:lift_elevator",
                "incident_or_industry_context:accident",
            ],
            "incident": {
                "fatal": True,
                "trapped_rescue": False,
                "injuries": False,
                "other_accident": False,
                "classification": "fatal",
                "primary_category": "fatal",
                "categories": ["fatal"],
                "classification_basis": "automated_keyword_match",
                "fatal_evidence": [
                    "A vehicle fell into a deep gorge, killing the driver and eight women."
                ],
                "trapped_evidence": [],
                "injury_evidence": [],
                "other_accident_evidence": [],
            },
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [article])
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()
                stored = load_articles(path)

        self.assertEqual(visible, [])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["url"], article["url"])
        self.assertEqual(stored[0]["relevance_status"], "rejected")
        self.assertEqual(
            stored[0]["relevance_rejection_reason"],
            "no_approved_equipment_evidence",
        )

    def test_restore_preserves_body_verified_accident_without_copying_article_body(self):
        article = {
            "source": "Regional News",
            "feed_source": "The Indian Express",
            "title": "Passengers rescued after sudden stoppage",
            "url": "https://indianexpress.com/article/cities/test/rescue-123/",
            "published_on": "2026-11-24",
            "summary": "Passengers were rescued after a sudden stoppage.",
            "relevance_status": "accepted",
            "relevance_evidence": [
                "approved_equipment:moving_walk",
                "incident_or_industry_context:near miss",
            ],
            "incident": {
                "fatal": False,
                "trapped_rescue": False,
                "injuries": False,
                "other_accident": True,
                "classification": "other_accident",
                "primary_category": "other_accident",
                "categories": ["other_accident"],
                "classification_basis": "automated_keyword_match",
                "fatal_evidence": [],
                "trapped_evidence": [],
                "injury_evidence": [],
                "other_accident_evidence": ["A moving walkway experienced a near miss."],
            },
        }
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "news-cache.json"
            save_articles(path, [article])
            with (
                patch.object(fetcher, "_articles", []),
                patch.object(fetcher.settings, "NEWS_CACHE_PATH", path),
                patch.object(fetcher, "_last_refresh_at", None),
            ):
                fetcher._restore_article_cache()
                visible = fetcher.get_articles()

        self.assertEqual(len(visible), 1)
        self.assertEqual(visible[0]["url"], article["url"])
        self.assertEqual(visible[0]["incident"]["primary_category"], "other_accident")
        self.assertEqual(visible[0]["relevance_evidence"], article["relevance_evidence"])
