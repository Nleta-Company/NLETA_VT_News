import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from news.services.facebook import (
    FacebookGraphAPIError,
    collect_facebook_keyword_items,
    collect_facebook_page_items,
    parse_facebook_records,
    request_graph_api,
)
from news.services.incident_classifier import classify_facebook_incident


class FacebookGraphAPITests(SimpleTestCase):
    def test_graph_requests_use_bearer_auth_and_retry_rate_limits(self):
        limited = SimpleNamespace(
            ok=False,
            status_code=429,
            headers={"Retry-After": "0"},
            json=lambda: {"error": {"message": "Rate limited", "code": 4}},
        )
        successful = SimpleNamespace(
            ok=True,
            status_code=200,
            headers={},
            json=lambda: {"data": []},
        )
        with (
            patch("news.services.facebook.requests.get", side_effect=[limited, successful]) as get,
            patch("news.services.facebook.time.sleep") as sleep,
        ):
            response, payload = request_graph_api(
                "https://graph.facebook.com/v26.0/me",
                {"fields": "id,name"},
                "test-access-token",
            )
        self.assertIs(response, successful)
        self.assertEqual(payload, {"data": []})
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer test-access-token")
        self.assertNotIn("access_token", get.call_args.kwargs["params"])
        sleep.assert_called_once_with(1)

    def test_expired_token_error_never_echoes_the_token(self):
        token = "test-access-token"
        response = SimpleNamespace(
            ok=False,
            status_code=400,
            headers={},
            json=lambda: {
                "error": {
                    "message": f"Invalid OAuth access token: {token}",
                    "code": 190,
                    "type": "OAuthException",
                },
            },
        )
        with patch("news.services.facebook.requests.get", return_value=response):
            with self.assertRaises(FacebookGraphAPIError) as context:
                request_graph_api("https://graph.facebook.com/v26.0/me", {}, token)
        self.assertIn("expired or invalid", str(context.exception))
        self.assertNotIn(token, str(context.exception))
        self.assertEqual(context.exception.graph_code, 190)

    def test_facebook_post_and_video_parsers_preserve_real_fields_without_fallbacks(self):
        post = parse_facebook_records([{
            "message": "Escalator incident update\nMore detail",
            "permalink_url": "/page/posts/post-id",
            "created_time": "2026-11-01T10:00:00+0000",
            "from": {"name": "Local News Page"},
        }])[0]
        video = parse_facebook_records([{
            "description": "Lift rescue coverage",
            "permalink_url": "https://www.facebook.com/page/videos/video-id",
            "created_time": "2026-11-01T11:00:00+0000",
            "picture": "https://scontent.example/thumb.jpg",
        }], content_kind="video")[0]
        self.assertEqual(post["title"], "Escalator incident update")
        self.assertEqual(post["summary"], "Escalator incident update\nMore detail")
        self.assertEqual(post["publisher"], "Local News Page")
        self.assertEqual(post["url"], "https://www.facebook.com/page/posts/post-id")
        self.assertEqual(video["url"], "https://www.facebook.com/page/videos/video-id")
        self.assertEqual(video["image_url"], "https://scontent.example/thumb.jpg")
        self.assertEqual(video["publisher"], "")
        self.assertEqual(video["video_url"], "")

    def test_video_permission_error_does_not_discard_successful_posts(self):
        posts_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"data": [{
                "message": "Escalator incident report",
                "permalink_url": "https://www.facebook.com/page/posts/post-id",
                "created_time": "2026-11-01T10:00:00+0000",
            }]},
        )
        videos_response = SimpleNamespace(
            ok=False,
            status_code=403,
            headers={},
            json=lambda: {
                "error": {
                    "message": "You do not have permission to access Page videos.",
                    "code": 200,
                    "type": "PermissionsError",
                },
            },
        )
        with patch(
            "news.services.facebook.requests.get",
            side_effect=[posts_response, videos_response],
        ):
            records, metadata, last_response = collect_facebook_page_items(
                "https://graph.facebook.com/v26.0",
                ("page-id",),
                "test-access-token",
            )
        self.assertIs(last_response, posts_response)
        self.assertEqual(len(records), 1)
        self.assertEqual(metadata["posts_discovered"], 1)
        self.assertEqual(metadata["videos_discovered"], 0)
        self.assertEqual(metadata["connection_errors"][0]["connection"], "videos")
        self.assertEqual(metadata["connection_errors"][0]["http_status"], 403)
        self.assertEqual(metadata["connection_errors"][0]["graph_error_code"], 200)

    def test_keyword_discovery_collects_independent_pages_posts_and_videos(self):
        response = SimpleNamespace(status_code=200)
        api_responses = [
            (response, {"data": [
                {"id": "nleta-page", "name": "NLETA"},
                {"id": "publisher-1", "name": "Independent News"},
            ]}),
            (response, {"data": [{
                "message": "Elevator rescue report",
                "permalink_url": "https://www.facebook.com/publisher/posts/1",
                "created_time": "2026-11-01T10:00:00+0000",
            }]}),
            (response, {"data": [{
                "description": "Escalator incident video",
                "permalink_url": "https://www.facebook.com/reel/2/",
                "created_time": "2026-11-01T11:00:00+0000",
            }]}),
        ]
        with patch(
            "news.services.facebook.request_graph_api",
            side_effect=api_responses,
        ) as request:
            records, metadata, last_response = collect_facebook_keyword_items(
                "https://graph.facebook.com/v26.0",
                ({"query": "elevator rescue", "equipment_group": "lift_elevator"},),
                "test-access-token",
                excluded_page_ids=("nleta-page",),
            )

        self.assertIs(last_response, response)
        self.assertEqual([record["facebook_page_id"] for record in records], [
            "publisher-1",
            "publisher-1",
        ])
        self.assertEqual(metadata["query_count"], 1)
        self.assertEqual(metadata["independent_publishers_discovered"], 1)
        self.assertEqual(metadata["posts_discovered"], 1)
        self.assertEqual(metadata["videos_discovered"], 1)
        self.assertEqual(metadata["reels_discovered"], 1)
        self.assertEqual(request.call_count, 3)
        self.assertIn("/search", request.call_args_list[0].args[0])

    def test_keyword_search_error_retains_failed_query_diagnostics(self):
        error = FacebookGraphAPIError(
            "Facebook permission denied (Graph API error 200): Permissions error.",
            400,
            200,
            "PermissionsError",
        )
        with patch(
            "news.services.facebook.request_graph_api",
            side_effect=error,
        ):
            with self.assertRaises(FacebookGraphAPIError) as context:
                collect_facebook_keyword_items(
                    "https://graph.facebook.com/v26.0",
                    ({"query": "elevator fatal"},),
                    "test-access-token",
                )

        metadata = context.exception.facebook_search_metadata
        self.assertEqual(metadata["query_count"], 1)
        self.assertEqual(metadata["queries_attempted"][0]["query"], "elevator fatal")
        self.assertEqual(metadata["connection_errors"][0]["graph_error_code"], 200)

    def test_facebook_incident_classification_has_one_category_and_required_priority(self):
        outcomes = (
            ("Elevator accident killed one passenger and injured two", "fatal"),
            ("Escalator rescue: passenger injured after incident", "injuries"),
            ("Passenger trapped in elevator", "trapped_rescue"),
            ("Lift cable failure reported", "other_accident"),
            ("Elevator modernization completed", "industry_news"),
        )
        for title, expected in outcomes:
            with self.subTest(title=title):
                result = classify_facebook_incident(title)
                self.assertEqual(result["categories"], [expected])
                self.assertEqual(result["primary_category"], expected)

    @override_settings(META_ACCESS_TOKEN="", META_GRAPH_API_VERSION="v26.0")
    def test_access_diagnostic_reports_missing_token_without_api_requests(self):
        output = StringIO()
        with patch("news.services.facebook.requests.get") as get:
            call_command("check_facebook_access", stdout=output)
        report = json.loads(output.getvalue())
        self.assertFalse(report["configured"])
        self.assertEqual(report["missing_environment_variables"], ["META_ACCESS_TOKEN"])
        self.assertEqual(report["api_requests_made"], 0)
        get.assert_not_called()

    @override_settings(
        META_ACCESS_TOKEN="test-access-token",
        META_GRAPH_API_VERSION="v26.0",
        META_FACEBOOK_PAGE_ID="815312134999319",
        META_FACEBOOK_PUBLIC_PAGE_IDS=(),
        META_FACEBOOK_PUBLIC_CONTENT_ACCESS=False,
    )
    def test_access_diagnostic_probes_configured_page_when_accounts_is_empty(self):
        def response(payload):
            return SimpleNamespace(
                ok=True,
                status_code=200,
                headers={},
                json=lambda: payload,
            )

        api_responses = [
            response({"id": "user-id", "name": "Page Manager"}),
            response({"data": [{"permission": "pages_read_engagement", "status": "granted"}]}),
            response({"data": []}),
            response({"id": "815312134999319", "name": "National Lift Escalator Testing Agency"}),
            response({"data": []}),
            response({"data": []}),
        ]
        output = StringIO()
        with patch(
            "news.services.facebook.requests.get",
            side_effect=api_responses,
        ) as get:
            call_command("check_facebook_access", stdout=output)

        report = json.loads(output.getvalue())
        self.assertEqual(report["managed_page_count"], 0)
        self.assertTrue(report["nleta_page_accessible"])
        self.assertEqual(report["configured_page"]["id"], "815312134999319")
        self.assertTrue(report["configured_page"]["matches_nleta_page"])
        self.assertEqual(report["configured_page"]["posts"]["http_status"], 200)
        self.assertEqual(report["configured_page"]["videos"]["http_status"], 200)
        self.assertIsNone(report["page_public_content_access_approved"])
        self.assertFalse(report["page_public_content_access_configured"])
        self.assertEqual(report["api_requests_made"], 6)
        self.assertEqual(get.call_count, 6)
