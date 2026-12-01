import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase
from rest_framework.test import APIClient

from news.services import fetcher
from news.services.elevatorworld_global import (
    analyze_elevatorworld_accident,
    collect_elevatorworld_global,
    elevatorworld_date_window,
    parse_elevatorworld_article,
    parse_elevatorworld_archive_page,
)
from news.services.source_registry import SOURCES


class MockResponse:
    def __init__(
        self,
        content,
        url,
        status_code=200,
        content_type="text/html",
        headers=None,
        json_payload=None,
    ):
        self.content = content.encode() if isinstance(content, str) else content
        self.url = url
        self.status_code = status_code
        self.headers = {"Content-Type": content_type, **(headers or {})}
        self.history = []
        self.json_payload = json_payload

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self.json_payload is not None:
            return self.json_payload
        return json.loads(self.content)


class ElevatorWorldGlobalTests(SimpleTestCase):
    def setUp(self):
        self.source = next(
            source for source in SOURCES
            if source.name == "Elevator World - Global News"
        )
        self.now = datetime(2026, 11, 27, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))

    def test_two_month_window_uses_local_calendar_date_and_rejects_bad_dates(self):
        boundary = elevatorworld_date_window(
            {"published_at": "2026-09-26T19:00:00+00:00"},
            now=self.now,
        )
        before_boundary = elevatorworld_date_window(
            {"published_at": "2026-09-26T18:29:00+00:00"},
            now=self.now,
        )
        future = elevatorworld_date_window(
            {"published_on": "2026-11-28"},
            now=self.now,
        )
        naive = elevatorworld_date_window(
            {"published_at": "2026-10-13T09:26:54"},
            now=self.now,
        )
        missing = elevatorworld_date_window({}, now=self.now)

        self.assertTrue(boundary["valid"])
        self.assertEqual(boundary["published_on"], "2026-09-27")
        self.assertEqual(before_boundary["reason"], "outside_two_month_window")
        self.assertEqual(future["reason"], "future_publication_date")
        self.assertEqual(naive["reason"], "invalid_publication_timestamp_timezone")
        self.assertEqual(missing["reason"], "missing_publication_date")

    def test_accident_classifier_uses_article_body_and_preserves_uncertainty(self):
        fatal = analyze_elevatorworld_accident(
            "Worker dies in Bangkok",
            article_context="A snapped freight lift cable caused the fatal incident.",
        )
        trapped = analyze_elevatorworld_accident(
            "Passengers rescued after stoppage",
            article_context="Several people were trapped in an elevator.",
        )
        preliminary = analyze_elevatorworld_accident(
            "Lift breakdown injures passenger",
            article_context="The incident is under investigation; officials have not confirmed the cause.",
        )
        routine_replacement = analyze_elevatorworld_accident(
            "Old elevators replaced at office tower",
            article_context="The upgrade replaces the building's elevators with modern units.",
        )
        service_status_feature = analyze_elevatorworld_accident(
            "Vonovia App Provides Real-Time Elevator Updates",
            article_context=(
                "Residents can receive real-time status updates in case an elevator "
                "in their building is out of service."
            ),
        )
        policy_notice = analyze_elevatorworld_accident(
            "NYC Implements Rule To Improve Accessibility",
            article_context=(
                "The rule provides alternative accommodations for tenants when a "
                "building's elevator is out of service."
            ),
        )
        emissions_report = analyze_elevatorworld_accident(
            "Apex Lifts Awarded Planet Mark Certification for Fourth Year",
            article_context=(
                "Apex's Scope 1 and Scope 2 emissions fell by 22.1%."
            ),
        )
        equipment_outage = analyze_elevatorworld_accident(
            "Hippodrome Elevator — Florida's Oldest — Down for Repairs",
            article_context=(
                "The elevator serving the theatre, installed by Otis in 1911, is "
                "down for repairs to its brake assembly and controller."
            ),
        )

        self.assertTrue(fatal["relevant"])
        self.assertTrue(fatal["incident"]["fatal"])
        self.assertIn("fatal", fatal["incident"]["categories"])
        self.assertTrue(trapped["relevant"])
        self.assertTrue(trapped["incident"]["trapped_rescue"])
        self.assertEqual(preliminary["verification_status"], "preliminary")
        self.assertFalse(routine_replacement["relevant"])
        self.assertEqual(routine_replacement["reason"], "not_an_accident_report")
        self.assertFalse(service_status_feature["relevant"])
        self.assertFalse(policy_notice["relevant"])
        self.assertFalse(emissions_report["relevant"])
        self.assertTrue(equipment_outage["relevant"])
        self.assertEqual(
            equipment_outage["incident"]["primary_category"],
            "other_accident",
        )

    def test_archive_and_article_parsers_extract_dates_text_and_media(self):
        archive = """
        <article>
          <a class="content" href="/news/lift-cable-incident/">
            <h3 class="title">Lift Cable Incident Reported</h3>
            <p class="details">By Elevator World | October 13, 2026</p>
            <img data-src="/media/lift.jpg" srcset="/media/lift-small.jpg 1x, /media/lift-large.jpg 2x">
          </a>
        </article>
        <a rel="next" href="/news/page/2/">Next</a>
        """
        records, metadata = parse_elevatorworld_archive_page(
            archive, "https://elevatorworld.com/news/"
        )
        self.assertEqual(records[0]["published_on"], "2026-10-13")
        self.assertEqual(records[0]["url"], "https://elevatorworld.com/news/lift-cable-incident/")
        self.assertEqual(metadata["next_url"], "https://elevatorworld.com/news/page/2/")
        self.assertEqual(len(records[0]["image_urls"]), 3)

        article_html = """
        <html lang="en"><head>
          <title>Lift Cable Incident | Elevator World</title>
          <meta property="og:title" content="Lift Cable Incident">
          <meta property="article:published_time" content="2026-10-13T09:26:54-05:00">
          <meta property="og:description" content="A worker died after a freight lift cable snapped.">
          <meta property="og:image" content="/media/hero.jpg">
          <link rel="canonical" href="https://elevatorworld.com/news/lift-cable-incident/">
        </head><body>
          <article><div class="article-body">
            A freight lift cable snapped and a worker died.
            <img data-lazy-src="/media/body.jpg">
            <iframe src="https://www.youtube.com/embed/example"></iframe>
          </div></article>
        </body></html>
        """
        detail = parse_elevatorworld_article(
            article_html, "https://elevatorworld.com/news/lift-cable-incident/"
        )
        self.assertEqual(detail["published_at"], "2026-10-13T09:26:54-05:00")
        self.assertIn("worker died", detail["article_context"])
        self.assertIn("https://elevatorworld.com/media/hero.jpg", detail["image_urls"])
        self.assertIn("https://elevatorworld.com/media/body.jpg", detail["image_urls"])
        self.assertEqual(detail["video_url"], "https://www.youtube.com/embed/example")

    def test_collector_records_blocked_archive_page_and_keeps_first_page_article(self):
        listing_url = "https://elevatorworld.com/news/"
        article_url = "https://elevatorworld.com/news/lift-cable-incident/"
        first_page = MockResponse(
            f"""
            <article>
              <a class="content" href="{article_url}">
                <h3 class="title">Worker dies in freight lift cable incident</h3>
                <p class="details">By Elevator World | October 13, 2026</p>
              </a>
            </article>
            <a rel="next" href="/news/page/2/">Next</a>
            """,
            listing_url,
        )
        blocked_page = MockResponse(
            "Forbidden",
            "https://elevatorworld.com/news/page/2/",
            status_code=403,
        )
        article_page = MockResponse(
            """
            <html><head>
              <meta property="article:published_time" content="2026-10-13T09:26:54-05:00">
              <meta property="og:description" content="A freight lift cable snapped and a worker died.">
            </head><body><article class="article-body">
              A freight lift cable snapped and a worker died.
            </article></body></html>
            """,
            article_url,
        )
        wordpress_api_page = MockResponse(
            "[]",
            "https://elevatorworld.com/wp-json/wp/v2/posts?page=1",
            content_type="application/json",
            headers={"X-WP-TotalPages": "1"},
            json_payload=[],
        )
        request = patch(
            "news.services.elevatorworld_global.requests.get",
            side_effect=[
                first_page,
                blocked_page,
                wordpress_api_page,
                article_page,
            ],
        )
        with request:
            records, response, metadata = collect_elevatorworld_global(
                self.source,
                {"User-Agent": "test"},
                lambda _url: (None, "robots_allowed"),
                sleep=lambda _seconds: None,
                now=self.now,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["published_at"], "2026-10-13T09:26:54-05:00")
        self.assertNotIn("published_on", records[0])
        self.assertIn("worker died", records[0]["article_context"])
        self.assertTrue(metadata["pagination"]["complete"])
        self.assertFalse(metadata["pagination"]["archive_complete"])
        self.assertEqual(
            metadata["pagination"]["wordpress_api"]["stop_reason"],
            "wordpress_api_pagination_complete",
        )
        self.assertEqual(metadata["pagination"]["stop_reason"], "wordpress_api_pagination_complete")
        self.assertEqual(metadata["pagination"]["errors"][0]["http_status"], 403)
        self.assertEqual(metadata["article_page_extractions"][0]["outcome"], "article_page_parsed")

    def test_collector_discovers_recent_articles_from_paginated_wordpress_api(self):
        listing = MockResponse(
            "<html><body>No archive cards</body></html>",
            "https://elevatorworld.com/news/",
        )
        wordpress_page_one = MockResponse(
            "[]",
            "https://elevatorworld.com/wp-json/wp/v2/posts",
            content_type="application/json",
            headers={"X-WP-TotalPages": "2"},
            json_payload=[{
                "date": "2026-10-25T10:00:00",
                "link": "https://elevatorworld.com/news/elevator-rescue/",
                "title": {"rendered": "Passengers rescued after elevator stoppage"},
                "excerpt": {
                    "rendered": "<p>Passengers were trapped before firefighters rescued them.</p>"
                },
            }],
        )
        wordpress_page_two = MockResponse(
            "[]",
            "https://elevatorworld.com/wp-json/wp/v2/posts",
            content_type="application/json",
            headers={"X-WP-TotalPages": "2"},
            json_payload=[{
                "date": "2026-10-13T09:26:54",
                "link": "https://elevatorworld.com/news/lift-cable-failure/",
                "title": {"rendered": "Fatal lift cable failure reported"},
                "excerpt": {
                    "rendered": "<p>A worker died when the freight lift cable snapped.</p>"
                },
            }],
        )
        article_pages = [
            MockResponse(
                """
                <html><head>
                  <meta property="article:published_time" content="2026-10-25T10:00:00-05:00">
                </head><body><article class="article-body">
                  Passengers were trapped after an elevator stopped. Firefighters rescued them.
                </article></body></html>
                """,
                "https://elevatorworld.com/news/elevator-rescue/",
            ),
            MockResponse(
                """
                <html><head>
                  <meta property="article:published_time" content="2026-10-13T09:26:54-05:00">
                </head><body><article class="article-body">
                  A freight lift cable snapped and a worker died.
                </article></body></html>
                """,
                "https://elevatorworld.com/news/lift-cable-failure/",
            ),
        ]
        request = patch(
            "news.services.elevatorworld_global.requests.get",
            side_effect=[
                listing,
                wordpress_page_one,
                wordpress_page_two,
                *article_pages,
            ],
        )
        with request as mocked_request:
            records, response, metadata = collect_elevatorworld_global(
                self.source,
                {"User-Agent": "test"},
                lambda _url: (None, "robots_allowed"),
                sleep=lambda _seconds: None,
                now=self.now,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(records), 2)
        self.assertEqual(
            [record["discovery_method"] for record in records],
            ["wordpress_rest_api", "wordpress_rest_api"],
        )
        api_diagnostics = metadata["pagination"]["wordpress_api"]
        self.assertEqual(api_diagnostics["pages_fetched"], 2)
        self.assertEqual(api_diagnostics["posts_discovered"], 2)
        self.assertTrue(api_diagnostics["complete"])
        self.assertEqual(
            mocked_request.call_args_list[1].kwargs["params"]["after"],
            "2026-09-27T00:00:00",
        )
        self.assertEqual(
            mocked_request.call_args_list[2].kwargs["params"]["page"],
            2,
        )
        self.assertEqual(
            metadata["article_page_extractions"][0]["outcome"],
            "article_page_parsed",
        )

    def test_cache_reprocessing_preserves_source_verified_elevator_world_incident(self):
        cached = {
            "source": "Elevator World",
            "feed_source": self.source.name,
            "title": "Hippodrome Elevator — Florida’s Oldest — Down for Repairs",
            "url": (
                "https://elevatorworld.com/news/usa-news/"
                "hippodrome-elevator-floridas-oldest-down-for-repairs/"
            ),
            "published_at": "2026-10-22T08:52:11-05:00",
            "published_on": "2026-10-22",
            "summary": (
                "The elevator serving the Hippodrome Theatre in Gainesville, Florida, "
                "installed by Otis in 1911 and the oldest in the state is down for repairs."
            ),
            "relevance_status": "accepted",
            "relevance_evidence": [
                "approved_equipment:lift_elevator",
                "incident_or_industry_context:Repairs",
                "publisher_reported_incident:out of service",
            ],
            "incident": {
                "fatal": False,
                "injuries": False,
                "trapped_rescue": False,
                "other_accident": True,
                "classification": "other_accident",
                "primary_category": "other_accident",
                "categories": ["other_accident"],
                "classification_basis": "elevatorworld_publisher_report",
            },
        }
        unrelated_source = {
            **cached,
            "feed_source": "Other Publisher",
        }

        with patch.object(fetcher, "_articles", [cached, unrelated_source]):
            processed = fetcher._reprocess_cached_articles(
                [cached, unrelated_source]
            )

        by_source = {item["feed_source"]: item for item in processed}
        self.assertEqual(
            by_source[self.source.name]["relevance_status"], "accepted"
        )
        self.assertEqual(
            by_source[self.source.name]["incident"]["classification_basis"],
            "elevatorworld_publisher_report",
        )
        self.assertEqual(
            by_source[self.source.name]["relevance_evidence"],
            cached["relevance_evidence"],
        )
        self.assertEqual(len(processed), 1)
        self.assertEqual(
            {item["feed_source"] for item in processed},
            {self.source.name},
        )

    def test_api_exposes_source_verification_and_multiple_images(self):
        now = self.now
        cache = [{
            "source": self.source.name,
            "feed_source": self.source.name,
            "title": "Worker dies in freight lift cable incident",
            "url": "https://elevatorworld.com/news/lift-cable-incident/",
            "published_at": "2026-10-13T09:26:54-05:00",
            "published_on": "2026-10-13",
            "summary": "A freight lift cable snapped and a worker died.",
            "retrieved_at": now.isoformat(),
            "image_url": "https://elevatorworld.com/media/hero.jpg",
            "image_urls": [
                "https://elevatorworld.com/media/hero.jpg",
                "https://elevatorworld.com/media/body.jpg",
            ],
            "verification_status": "publisher_reported_unverified",
            "incident": {
                "fatal": True,
                "injuries": False,
                "classification": "fatal",
                "fatal_evidence": ["worker died"],
                "injury_evidence": [],
                "trapped_rescue": False,
                "other_accident": True,
                "primary_category": "fatal",
                "categories": ["fatal", "other_accident"],
                "classification_basis": "elevatorworld_publisher_report",
            },
        }]
        with (
            patch.object(fetcher, "_articles", cache),
            patch("news.services.fetcher._now", return_value=now),
        ):
            response = APIClient().get("/api/news/", {"date": "all"})

        self.assertEqual(response.status_code, 200)
        result = response.data["results"][0]
        self.assertEqual(result["verification_status"], "publisher_reported_unverified")
        self.assertEqual(len(result["image_urls"]), 2)
