import json
import os
from urllib.error import URLError
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.conf import settings
from tempfile import TemporaryDirectory
from pathlib import Path

from news.services.scheduler import request_api_refresh, resolve_refresh_url
from news.management.commands import run_news_scheduler


class SchedulerServiceTests(SimpleTestCase):
    def test_global_refresh_cadence_is_two_minutes(self):
        self.assertEqual(settings.NEWS_REFRESH_INTERVAL_SECONDS, 120)
        self.assertEqual(3600 // settings.NEWS_REFRESH_INTERVAL_SECONDS, 30)

    def test_scheduler_process_lock_rejects_second_process(self):
        with TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "news-cache.json"
            with override_settings(NEWS_CACHE_PATH=cache_path):
                with run_news_scheduler._scheduler_process_lock():
                    with self.assertRaisesRegex(RuntimeError, "already running"):
                        with run_news_scheduler._scheduler_process_lock():
                            pass
    @override_settings(DEBUG=True, NEWS_SCHEDULER_TOKEN="scheduler-test-token")
    def test_api_refresh_timeout_allows_the_multi_source_refresh_to_finish(self):
        response = type("Response", (), {
            "__enter__": lambda self: self,
            "__exit__": lambda self, *args: None,
            "read": lambda self: json.dumps({"sources_succeeded": 1}).encode(),
        })()
        with patch("news.services.scheduler.urlopen", return_value=response) as urlopen:
            result = request_api_refresh("http://127.0.0.1:8000/api/news/refresh/")
        self.assertEqual(result["sources_succeeded"], 1)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 300)

    @override_settings(DEBUG=False, NEWS_SCHEDULER_TOKEN="scheduler-test-token")
    def test_production_scheduler_requires_https_and_a_configured_token(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            resolve_refresh_url("http://news.example/api/news/refresh/")
        with self.assertRaisesRegex(ValueError, "loopback"):
            resolve_refresh_url("https://localhost/api/news/refresh/")
        self.assertEqual(
            resolve_refresh_url("https://news.example/api/news/refresh/"),
            "https://news.example/api/news/refresh/",
        )

    @override_settings(DEBUG=True)
    def test_local_scheduler_defaults_to_localhost_and_rejects_remote_targets(self):
        with patch.dict(os.environ, {"NEWS_API_REFRESH_URL": ""}):
            self.assertEqual(
                resolve_refresh_url(),
                "http://127.0.0.1:8000/api/news/refresh/",
            )
        with self.assertRaisesRegex(ValueError, "loopback"):
            resolve_refresh_url("https://news.example/api/news/refresh/")

    def test_scheduler_retries_temporary_request_failures(self):
        result = {"sources_succeeded": 1}
        with (
            patch(
                "news.management.commands.run_news_scheduler.request_api_refresh",
                side_effect=[URLError("temporary failure"), result],
            ) as request,
            patch("news.management.commands.run_news_scheduler.time.sleep") as sleep,
        ):
            response = run_news_scheduler.Command()._request_with_retries(
                "http://127.0.0.1:8000/api/news/refresh/",
                heartbeat=True,
            )

        self.assertEqual(response, result)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(1)
