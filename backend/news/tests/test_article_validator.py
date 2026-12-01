from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from news.services.article_validator import (
    normalize_article_url,
    normalize_media_url,
    parse_published_at,
    publication_is_future,
    validate_article,
)
from news.services.deduplicator import deduplicate_articles
from news.services.fetcher import parse_cpsc_recalls, parse_elevatorworld_html, parse_rss, parse_social_records
from news.services.source_registry import SOURCES


class ArticleValidatorTests(SimpleTestCase):
    def setUp(self):
        self.source = next(source for source in SOURCES if source.name == "The Indian Express")
        self.retrieved_at = datetime(2026, 10, 17, 10, 0, tzinfo=timezone.utc)

    def test_rss_parsing_includes_cdata_and_source_publication_timestamp(self):
        xml = b"""<?xml version="1.0"?><rss version="2.0"><channel><item>
        <title><![CDATA[Elevator safety update]]></title>
        <link>https://indianexpress.com/article/india/elevator-safety-update-123/</link>
        <pubDate>Sat, 17 Oct 2026 09:00:00 +0000</pubDate>
        <description><![CDATA[Official safety standards news]]></description>
        </item></channel></rss>"""
        articles = parse_rss(xml)
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], "Elevator safety update")
        self.assertEqual(articles[0]["published_at"], "Sat, 17 Oct 2026 09:00:00 +0000")

    def test_rss_parsing_accepts_utf8_bom_and_whitespace_before_xml_declaration(self):
        xml = (
            b"\xef\xbb\xbf \r\n"
            b'<?xml version="1.0"?><rss version="2.0"><channel><item>'
            b"<title>Lift safety bulletin</title>"
            b"<link>https://leia.co.uk/lift-safety-bulletin/</link>"
            b"<pubDate>Sat, 17 Oct 2026 09:00:00 +0000</pubDate>"
            b"</item></channel></rss>"
        )

        articles = parse_rss(xml)

        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], "Lift safety bulletin")

    def test_atom_parsing_handles_namespaces_and_relative_links(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Escalator upgrade</title><link href="https://indianexpress.com/article/cities/escalator-upgrade-123/"/>
        <published>2026-10-17T09:00:00Z</published><summary><![CDATA[Station upgrade]]></summary>
        </entry></feed>"""
        self.assertEqual(parse_rss(atom)[0]["title"], "Escalator upgrade")

    def test_updated_only_atom_entry_is_preserved_for_dated_rejection_diagnostics(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Lift update</title><link href="https://indianexpress.com/article/india/lift-update-123/"/>
        <updated>2026-10-17T09:00:00Z</updated>
        </entry></feed>"""
        parsed = parse_rss(atom)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["published_at"], "")
        self.assertEqual(parsed.received_count, 1)

    def test_timezone_aware_dates_are_parsed_but_naive_dates_are_rejected(self):
        self.assertIsNotNone(parse_published_at("2026-10-17T09:00:00+05:30"))
        self.assertIsNone(parse_published_at("2026-10-17 09:00:00"))
        self.assertIsNone(parse_published_at("not a timestamp"))

    def test_future_publication_dates_are_rejected_with_clock_skew_tolerance(self):
        # Within 6-hour tolerance window → not considered future
        self.assertFalse(publication_is_future(
            {"published_at": "2026-10-17T15:59:00+00:00"},
            self.retrieved_at,
        ))
        # More than 6 hours ahead → genuinely future, should be rejected
        self.assertTrue(publication_is_future(
            {"published_at": "2026-10-17T16:01:00+00:00"},
            self.retrieved_at,
        ))
        self.assertTrue(publication_is_future(
            {"published_on": "2026-10-18"},
            self.retrieved_at,
        ))
        raw = {
            "title": "Lift incident scheduled for later",
            "url": "https://indianexpress.com/article/india/lift-incident-123/",
            "published_at": "2026-10-17T16:01:00+00:00",
        }
        self.assertIsNone(validate_article(raw, self.source, self.retrieved_at))

    def test_url_normalization_removes_tracking_and_retains_required_parameters(self):
        normalized = normalize_article_url(
            "/article/elevator-accident-123/?utm_source=rss&id=abc&fbclid=track",
            self.source.domain,
            "https://indianexpress.com/feed/",
        )
        self.assertEqual(normalized, "https://indianexpress.com/article/elevator-accident-123/?id=abc")

    def test_untrusted_hosts_and_section_pages_are_rejected(self):
        self.assertIsNone(normalize_article_url("https://example.com/article/1", self.source.domain))
        self.assertIsNone(normalize_article_url("https://indianexpress.com/search/", self.source.domain))
        self.assertIsNone(normalize_article_url("javascript:alert(1)", self.source.domain))

    def test_article_requires_source_url_and_timezone_aware_publication_date(self):
        raw = {
            "title": "Elevator standards",
            "url": "https://indianexpress.com/article/india/elevator-standards-123/",
            "published_at": "Sat, 17 Oct 2026 09:00:00 +0000",
            "summary": "Standards update",
        }
        article = validate_article(raw, self.source, self.retrieved_at)
        self.assertEqual(article["source"], "The Indian Express")
        self.assertEqual(article["url"], raw["url"])
        self.assertIsNone(validate_article({**raw, "published_at": "2026-10-17"}, self.source, self.retrieved_at))
        self.assertIsNone(validate_article({**raw, "url": "https://example.com/a"}, self.source, self.retrieved_at))

    def test_verified_hindu_article_metadata_preserves_original_url_and_timestamp(self):
        hindu = next(source for source in SOURCES if source.name == "The Hindu")
        raw = {
            "title": "Chennai Metro Rail\u2019s Phase II stations plagued by minor leakages",
            "url": "https://www.thehindu.com/news/cities/chennai/metro-rails-phase-ii-stations-plagued-by-minor-leakages/article71589070.ece",
            "published_at": "2026-10-15T23:49:34+05:30",
            "summary": "Chennai Metro Phase II faces minor leakages and information display glitches at several stations after rains, persisting from Phase I.",
        }
        article = validate_article(raw, hindu, self.retrieved_at)
        self.assertEqual(article["source"], "The Hindu")
        self.assertEqual(article["url"], raw["url"])
        self.assertEqual(article["published_at"], raw["published_at"])

    def test_duplicate_article_urls_are_removed(self):
        one = {"url": "https://indianexpress.com/article/india/elevator-123/", "retrieved_at": "2026-10-17T09:00:00+00:00"}
        two = {**one, "retrieved_at": "2026-10-17T10:00:00+00:00"}
        alternate_slash = {**one, "url": "https://indianexpress.com/article/india/elevator-123"}
        self.assertEqual(deduplicate_articles([one, alternate_slash, two]), [two])

    def test_elevatorworld_html_parsing_extracts_cards_and_dates(self):
        html = """<article>
        <a class="content" href="/news/snapped-freight-lift-cable-results-in-death-for-49-year-old-worker-in-bangkok/">
          <div class="info">
            <h3 class="title">Snapped Freight Lift Cable Results in Death for 49-Year-Old Worker in Bangkok</h3>
            <p class="details">By Elevator World | October 13, 2026</p>
          </div>
        </a>
        </article>"""
        items = parse_elevatorworld_html(html, "https://elevatorworld.com/news/")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Snapped Freight Lift Cable Results in Death for 49-Year-Old Worker in Bangkok")
        self.assertEqual(items[0]["url"], "https://elevatorworld.com/news/snapped-freight-lift-cable-results-in-death-for-49-year-old-worker-in-bangkok/")
        self.assertEqual(items[0]["published_on"], "2026-10-13")

    def test_cpsc_recalls_json_parsing_and_validation(self):
        cpsc_source = next(source for source in SOURCES if source.name == "U.S. CPSC Recalls")
        json_data = b"""[
            {
                "RecallID": 10804,
                "RecallDate": "2026-06-04T00:00:00",
                "Title": "SUNS International Recalls Residential Elevator Interlock Switches Due to Fall and Crushing Hazard",
                "URL": "https://www.cpsc.gov/Recalls/2026/SUNS-International-Recalls-Residential-Elevator-Interlock-Switches",
                "Description": "Recall of solenoid interlock switches used in residential elevators."
            }
        ]"""
        items = parse_cpsc_recalls(json_data)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["published_on"], "2026-06-04")
        article = validate_article(items[0], cpsc_source, self.retrieved_at)
        self.assertIsNotNone(article)
        self.assertEqual(article["source"], "U.S. CPSC Recalls")
        self.assertEqual(article["published_on"], "2026-06-04")
        self.assertIsNone(article["published_at"])

    def test_rss_media_metadata_is_preserved_for_card_rendering(self):
        xml = b"""<?xml version="1.0"?><rss version="2.0"><channel><item>
        <title>Lift inspection notice</title>
        <link>https://indianexpress.com/article/india/lift-inspection-notice/</link>
        <pubDate>Fri, 17 Oct 2026 08:00:00 +0000</pubDate>
        <description>Inspection update.</description>
        <media:content xmlns:media="http://search.yahoo.com/mrss/" url="https://images.example.com/lift.png" medium="image"/>
        <enclosure url="https://videos.example.com/lift.mp4" type="video/mp4"/>
        </item></channel></rss>"""
        items = parse_rss(xml)
        self.assertEqual(items[0]["image_url"], "https://images.example.com/lift.png")
        self.assertEqual(items[0]["video_url"], "https://videos.example.com/lift.mp4")

    def test_rss_body_language_publisher_and_video_metadata_are_preserved(self):
        xml = b"""<?xml version="1.0"?><rss version="2.0"><channel><language>en-IN</language><item>
        <title>Transit upgrade announced</title>
        <source url="https://publisher.example">Verified Publisher</source>
        <link>https://indianexpress.com/article/transit-upgrade-123/</link>
        <pubDate>Sat, 17 Oct 2026 09:00:00 +0000</pubDate>
        <description>Station work has started.</description>
        <content:encoded xmlns:content="http://purl.org/rss/1.0/modules/content/"><![CDATA[Full report covers the moving walkway installation.]]></content:encoded>
        <media:content xmlns:media="http://search.yahoo.com/mrss/" url="https://videos.example.com/report.mp4" medium="video" type="video/mp4"/>
        </item></channel></rss>"""
        item = parse_rss(xml)[0]
        self.assertEqual(item["language"], "en-IN")
        self.assertEqual(item["publisher"], "Verified Publisher")
        self.assertIn("moving walkway", item["body"])
        self.assertEqual(item["video_url"], "https://videos.example.com/report.mp4")
        self.assertEqual(item["video_type"], "video/mp4")

    def test_media_urls_reject_non_http_schemes_and_credentials(self):
        self.assertEqual(normalize_media_url("javascript:alert(1)"), "")
        self.assertEqual(normalize_media_url("https://user:pass@media.example/video.mp4"), "")
        self.assertEqual(normalize_media_url("https://cdn.example/image.jpg"), "https://cdn.example/image.jpg")

    def test_authorized_meta_records_keep_original_post_links_and_media(self):
        facebook_items = parse_social_records(
            b'{"data":[{"message":"Escalator maintenance update","permalink_url":"https://www.facebook.com/page/posts/123","created_time":"2026-10-17T09:00:00+00:00","full_picture":"https://cdn.example/image.jpg"}]}',
            "facebook",
        )
        self.assertEqual(facebook_items[0]["url"], "https://www.facebook.com/page/posts/123")
        self.assertEqual(facebook_items[0]["publisher_domain"], "facebook.com")
        self.assertEqual(facebook_items[0]["image_url"], "https://cdn.example/image.jpg")

        instagram_items = parse_social_records(
            b'{"data":[{"caption":"Moving walkway service notice","permalink":"https://www.instagram.com/p/ABC/","timestamp":"2026-10-17T09:00:00+00:00","media_type":"VIDEO","media_url":"https://cdn.example/video.mp4","thumbnail_url":"https://cdn.example/thumb.jpg"}]}',
            "instagram",
        )
        self.assertEqual(instagram_items[0]["url"], "https://www.instagram.com/p/ABC/")
        self.assertEqual(instagram_items[0]["video_url"], "https://cdn.example/video.mp4")
        self.assertEqual(instagram_items[0]["image_url"], "https://cdn.example/thumb.jpg")
