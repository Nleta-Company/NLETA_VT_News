import smtplib
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from news.services import daily_email, fetcher
from news.services.source_registry import Source


class DailyNewsDigestTests(SimpleTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.source_state_persist_patch = patch.object(fetcher, "_persist_source_state")
        self.source_state_persist_patch.start()
        self.addCleanup(self.source_state_persist_patch.stop)
        self.state_path = Path(self.temporary_directory.name) / "digest-state.json"
        self.today = datetime(2026, 11, 2, tzinfo=timezone.utc).date()
        self.article = {
            "title": "Lift accident report",
            "url": "https://publisher.example/lift-accident",
            "source": "Publisher Example",
            "feed_source": "Publisher Example feed",
            "published_at": "2026-11-02T10:30:00+05:30",
            "summary": "A verified incident report.",
            "incident": {
                "classification": "fatal",
                "primary_category": "fatal",
                "categories": ["fatal"],
            },
        }

    def test_digest_html_uses_readable_article_cards(self):
        message = daily_email.build_daily_news_email(
            "digest@example.com",
            [self.article],
            self.today,
        )
        html_content = next(
            content
            for content, content_type in message.alternatives
            if content_type == "text/html"
        )
        if not isinstance(html_content, str):
            self.fail("Expected the HTML alternative to be a string.")
        html = html_content

        self.assertIn("Daily News", html)
        self.assertIn("Total articles:", html)
        self.assertIn("PUBLISHER", html)
        self.assertIn("Publisher Example", html)
        self.assertIn("NEWS CATEGORY", html)
        self.assertIn("Lift accident report", html)
        self.assertIn("Read original article", html)
        self.assertIn("<table role=\"presentation\"", html)
        self.assertIn("border:1px solid #e4e8ed", html)

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_successful_refresh_sends_full_today_digest(self):
        categories = ("fatal", "injuries", "trapped_rescue", "other_accident", "industry_news")
        articles = []
        for index in range(125):
            item = dict(self.article)
            item["title"] = f"Today's verified report {index:03d}"
            item["url"] = f"https://publisher.example/report-{index:03d}"
            item["incident"] = {
                "classification": categories[index % len(categories)],
                "primary_category": categories[index % len(categories)],
                "categories": [categories[index % len(categories)]],
            }
            articles.append(item)
        source = Source("Test publisher", "publisher.example", "https://publisher.example/feed", "rss", 0)
        fixed_now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        response = SimpleNamespace(status_code=304, headers={})
        built_messages = []
        original_builder = daily_email.build_daily_news_email

        def capture_message(*args, **kwargs):
            message = original_builder(*args, **kwargs)
            built_messages.append(message)
            return message

        with (
            override_settings(NEWS_CACHE_PATH=self.state_path.with_name("news-cache.json")),
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_articles", articles),
            patch.object(fetcher, "_now", return_value=fixed_now),
            patch.object(fetcher, "_request_source", return_value=([], response, True)),
            patch.object(daily_email.settings, "NEWS_DIGEST_RECIPIENT", "digest@example.com"),
            patch.object(daily_email, "_save_digest_state") as save_state,
            patch.object(
                daily_email,
                "build_daily_news_email",
                side_effect=capture_message,
            ),
            patch.object(daily_email.EmailMultiAlternatives, "send", return_value=1) as send,
        ):
            result = fetcher.refresh_sources(force=True)

        self.assertEqual(result["sources_succeeded"], 1)
        self.assertEqual(send.call_count, 1)
        message = built_messages[0]
        self.assertEqual(message.to, ["digest@example.com"])
        self.assertIn("Total articles: 125", message.body)
        for item in articles:
            self.assertIn(item["title"], message.body)
            self.assertIn(item["url"], message.body)
        for category in ("FATAL", "INJURIES", "TRAPPED", "OTHER", "INDUSTRY NEWS"):
            self.assertIn(category, message.body)
        save_state.assert_called_once()

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_no_change_refresh_does_not_send_duplicate_digest(self):
        articles = [dict(self.article)]
        source = Source("Test publisher", "publisher.example", "https://publisher.example/feed", "rss", 0)
        fixed_now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        response = SimpleNamespace(status_code=304, headers={})
        settings_patch = override_settings(
            NEWS_CACHE_PATH=self.state_path.with_name("news-cache.json"),
            NEWS_DIGEST_RECIPIENT="digest@example.com",
        )
        settings_patch.enable()
        self.addCleanup(settings_patch.disable)
        with (
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_articles", articles),
            patch.object(fetcher, "_now", return_value=fixed_now),
            patch.object(fetcher, "_request_source", return_value=([], response, True)),
            patch.object(daily_email.EmailMultiAlternatives, "send", return_value=1) as send,
        ):
            self.assertEqual(fetcher.refresh_sources(force=True)["sources_succeeded"], 1)
            self.assertEqual(fetcher.refresh_sources(force=True)["sources_succeeded"], 1)

        self.assertEqual(send.call_count, 1)

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_new_article_in_successful_refresh_sends_updated_complete_digest(self):
        source = Source("Test publisher", "publisher.example", "https://publisher.example/feed", "rss", 0)
        fixed_now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        first_raw_article = {
            "title": "Lift accident report",
            "url": "https://publisher.example/lift-accident",
            "published_at": fixed_now.isoformat(),
            "summary": "A lift accident was reported today.",
        }
        added_raw_article = {
            "title": "Escalator rescue operation",
            "url": "https://publisher.example/escalator-rescue",
            "published_at": fixed_now.isoformat(),
            "summary": "Passengers trapped in an escalator were rescued.",
        }
        response = SimpleNamespace(status_code=200, headers={})
        cache_path = self.state_path.with_name("news-cache.json")
        built_messages = []
        original_builder = daily_email.build_daily_news_email

        def capture_message(*args, **kwargs):
            message = original_builder(*args, **kwargs)
            built_messages.append(message)
            return message

        with (
            override_settings(NEWS_CACHE_PATH=cache_path),
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_articles", []),
            patch.object(fetcher, "_now", return_value=fixed_now),
            patch.object(
                fetcher,
                "_request_source",
                side_effect=[
                    ([first_raw_article], response, False),
                    ([first_raw_article, added_raw_article], response, False),
                ],
            ),
            patch.object(
                daily_email,
                "build_daily_news_email",
                side_effect=capture_message,
            ),
            patch.object(daily_email.EmailMultiAlternatives, "send", return_value=1) as send,
        ):
            first_refresh = fetcher.refresh_sources(force=True)
            second_refresh = fetcher.refresh_sources(force=True)

        self.assertEqual(first_refresh["sources_succeeded"], 1)
        self.assertEqual(second_refresh["sources_succeeded"], 1)
        self.assertEqual(send.call_count, 2)
        updated_message = built_messages[-1]
        self.assertIn(first_raw_article["title"], updated_message.body)
        self.assertIn(added_raw_article["title"], updated_message.body)
        self.assertIn("INDUSTRY NEWS", updated_message.body)

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_smtp_failure_does_not_interrupt_refresh_or_mark_digest_sent(self):
        articles = [dict(self.article)]
        source = Source("Test publisher", "publisher.example", "https://publisher.example/feed", "rss", 0)
        fixed_now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        response = SimpleNamespace(status_code=304, headers={})

        with (
            override_settings(NEWS_CACHE_PATH=self.state_path.with_name("news-cache.json")),
            patch.object(fetcher, "SOURCES", (source,)),
            patch.object(fetcher, "_source_state", {}),
            patch.object(fetcher, "_articles", articles),
            patch.object(fetcher, "_now", return_value=fixed_now),
            patch.object(fetcher, "_request_source", return_value=([], response, True)),
            patch.object(daily_email, "_save_digest_state") as save_state,
            patch.object(
                daily_email.EmailMultiAlternatives,
                "send",
                side_effect=smtplib.SMTPAuthenticationError(535, b"credentials redacted"),
            ),
        ):
            result = fetcher.refresh_sources(force=True)

        self.assertEqual(result["sources_succeeded"], 1)
        save_state.assert_not_called()

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_concurrent_refreshes_send_only_one_matching_digest(self):
        def delayed_success(fail_silently=False):
            time.sleep(0.05)
            return 1

        with patch.object(
            daily_email.EmailMultiAlternatives,
            "send",
            side_effect=delayed_success,
        ) as send:
            with ThreadPoolExecutor(max_workers=5) as executor:
                results = list(executor.map(
                    lambda _: daily_email.send_daily_news_digest(
                        [self.article], self.today, state_path=self.state_path
                    ),
                    range(5),
                ))

        self.assertEqual(send.call_count, 1)
        self.assertEqual(results.count("sent"), 1)
        self.assertEqual(results.count("unchanged"), 4)

    @override_settings(NEWS_DIGEST_RECIPIENT="digest@example.com")
    def test_empty_or_unconfigured_digest_does_not_send(self):
        with patch.object(daily_email.EmailMultiAlternatives, "send") as send:
            self.assertEqual(
                daily_email.send_daily_news_digest([], self.today, state_path=self.state_path),
                "no_articles",
            )
            self.assertEqual(
                daily_email.send_daily_news_digest(
                    [self.article], self.today, recipient_email="", state_path=self.state_path
                ),
                "recipient_not_configured",
            )
        send.assert_not_called()
