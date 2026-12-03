import json
import hashlib
import logging
import os
import re
import tempfile
import uuid
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.utils.dateparse import parse_datetime
from django.utils import timezone as django_timezone

from news.services.article_validator import (
    normalize_article_url,
    normalize_media_url,
    parse_published_at,
    parse_published_on,
    publication_is_future,
    validate_article,
)
from news.services.cache_store import load_cache, save_articles
from news.services.daily_email import send_daily_news_digest
from news.services.deduplicator import deduplicate_articles
from news.services.discovery import (
    FACEBOOK_DISCOVERED_PAGES_PER_REFRESH,
    FACEBOOK_SEARCH_PLAN,
    GDELT_PAGE_SIZE,
    GDELT_QUERY_MAX_BYTES,
    GDELT_MAX_PAGES_PER_REFRESH,
    GDELT_QUERY_BATCH_SIZE,
    GDELT_REQUEST_TIMEOUT,
    GDELT_RETRY_BACKOFF_SECONDS,
    GDELT_TIMEOUT_RETRIES,
    YOUTUBE_BASE_SEARCH_PLAN,
    YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
    YOUTUBE_DAILY_REQUEST_BUDGET,
    YOUTUBE_DAILY_SCHEDULED_BUDGET,
    YOUTUBE_DAILY_PAGINATION_RESERVE,
    YOUTUBE_LEGACY_DAILY_REQUEST_BUDGET,
    YOUTUBE_PRIORITY_SEARCH_PLAN,
    YOUTUBE_SEARCH_INTERVAL_SECONDS,
    YOUTUBE_SEARCH_PLAN,
    build_gdelt_search_plan,
    build_gdelt_query,
    build_gdelt_query_parts,
    parse_gdelt_articles,
    parse_youtube_videos,
)
from news.services.incident_classifier import classify_facebook_incident, classify_incident
from news.services.elevatorworld_global import (
    analyze_elevatorworld_accident,
    collect_elevatorworld_global,
    elevatorworld_date_window,
)
from news.services.facebook import (
    collect_facebook_keyword_items,
    collect_facebook_page_items,
    parse_facebook_records,
)
from news.services.relevance import (
    analyze_vertical_transportation_relevance,
    analyze_youtube_video_relevance,
)
from news.services.source_registry import SOURCES
from news.services.translation import (
    TranslationProviderError,
    get_translation_metrics,
    needs_translation,
    translate_article,
)

logger = logging.getLogger(__name__)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 "
    "(compatible; NLETA-VT-News/1.0; +https://nleta-vt-news.local)"
)
_state_lock = threading.RLock()
_articles = []
_source_state = {}
_last_refresh_at = None
_last_scheduler_heartbeat_at = None
_last_refresh_started_at = None
_last_refresh_error = ""
_last_cache_persist_error = ""
_last_refresh_diagnostics = {}
_last_retention_metrics = {}
_last_source_status_persist_error = ""
_source_state_loaded = False
_conditional_headers = {}
_gdelt_request_lock = threading.Lock()
_gdelt_cursor_lock = threading.Lock()
_last_gdelt_request_at = None
_facebook_search_cursor_lock = threading.Lock()
_youtube_search_thread_lock = threading.Lock()
_robots_cache = {}
_robots_cache_lock = threading.Lock()
_ARTICLE_ENRICHMENT_SOURCES = {
    "The Indian Express",
    "The Indian Express - Ahmedabad",
    "The Hindu",
    "The Hindu - Chennai",
    "Hindustan Times",
    "NDTV",
    "News18 India News Sitemap",
    "India Today News Sitemap",
    "India TV News Sitemap",
    "Hindustan Times News Sitemap",
    "Gujarat Samachar News Sitemap",
    "New Indian Express News Sitemap",
    "News9 Live News Sitemap",
    "ABP Live Google News Sitemap",
    "Amar Ujala News Sitemap",
    "Times of India",
    # Hindi / Gujarati / Marathi sitemap sources — enrichment enabled
    "Dainik Bhaskar Google News Sitemap",
    "Dainik Jagran News Sitemap",
    "Jansatta News Sitemap",
    "Aaj Tak News Sitemap",
    "Patrika Google News Sitemap",
    "Deccan Herald News Sitemap",
    # English business / general news RSS
    "Livemint",
    "Business Standard RSS",
    "OneIndia News RSS",
    "Republic World India RSS",
    "News18 India RSS",
    "Sakshi Telugu RSS",
    "Mathrubhumi RSS",
}
_ARTICLE_ENRICHMENT_LIMIT = min(
    max(int(os.environ.get("NEWS_ARTICLE_ENRICHMENT_LIMIT", "6")), 1),
    12,
)
_VT_DISCOVERY_TERMS = re.compile(
    r"\b(?:lift|lifts|elevator|elevators|escalator|escalators|travelator|"
    r"moving\s+walk(?:way)?|walkalator|hoist|vertical\s+transportation)\b|"
    r"लिफ्ट|एस्केलेटर|लिफ़्ट|लिफ्ट में|फंसे|उठाने|एलिवेटर|"
    r"લિફ્ટ|એસ્કેલેટર|સિડીચાલક|"
    r"লিফট|লিফটের|এস্কালেটর|লিফটে|"
    r"लिफ्ट|लिफ़्ट|एलीवेटर|एलिवेटर|एस्केलेटर|मालवाहक|मशीन|"
    r"li phat|lift accident|lift crash|lift fall|"
    r"梯子|エレベーター|エスカレーター|电梯|扶梯",
    re.IGNORECASE,
)
_CACHED_INFRASTRUCTURE_PROJECT = re.compile(
    r"\b(?:station|metro|railway|railroad|airport|terminal)\b.{0,80}"
    r"\b(?:project|revamp|redevelopment|upgrade|construction)\b|"
    r"\b(?:project|revamp|redevelopment|upgrade|construction)\b.{0,80}"
    r"\b(?:station|metro|railway|railroad|airport|terminal)\b",
    re.IGNORECASE,
)
_INCIDENT_CANDIDATE = re.compile(
    # English incident keywords
    r"\b(?:accident|incident|malfunction|breakdown|failure|collision|crash|"
    r"collapse|trapped|stuck|rescue|rescued|evacuated|injur(?:y|ies|ed)|"
    r"killed|died|fatal|death|near[-\s]?miss|stoppage|sudden\s+stop)\b|"
    # Hindi incident keywords
    r"हादसा|दुर्घटना|फंसे|फँसे|घायल|मौत|मृत्यु|बचाए|रेस्क्यू|"
    # Bengali incident keywords
    r"ফাঁদে|আহত|মৃত্যু|"
    # Gujarati incident keywords
    r"ફસાયા|અકસ્માત|ઘાયલ|મોત|બચાવ|"
    # Marathi incident keywords
    r"अडकले|जखमी|मृत्यू|बचाव|दुर्घटनाग्रस्त|"
    # Expanded regional VT accident terms
    r"लिफ्ट.*(?:हादसा|दुर्घटना|मौत|मृत्यु|घायल|फंसा|फँसा|खराब)|"
    r"एस्केलेटर.*(?:हादसा|दुर्घटना|गिर|घायल|खराब)|"
    r"lift.*(?:accident|trapped|stuck|injured|died|death|malfunction|breakdown)|"
    r"elevator.*(?:accident|trapped|stuck|injured|died|death|malfunction|breakdown)|"
    r"escalator.*(?:accident|fall|injured|died|breakdown|malfunction)",
    re.IGNORECASE,
)
_DIAGNOSTIC_CANDIDATE = re.compile(
    r"\b(?:lift|elevator|escalator|travelator|walkalator|moving\s+walkway|"
    r"construction\s+hoist|accident|incident|malfunction|breakdown|failure|"
    r"trapped|rescue|injur(?:y|ies|ed)|fatal|died|killed|near[-\s]?miss|stoppage)\b",
    re.IGNORECASE,
)


class ParsedItems(list):
    def __init__(self, records=(), received_count=0, metadata=None):
        super().__init__(records)
        self.received_count = received_count
        self.metadata = metadata or {}


class SourceFetchError(ValueError):
    def __init__(self, message, http_status, search_metadata=None, response=None):
        super().__init__(message)
        self.http_status = http_status
        self.search_metadata = search_metadata or {}
        self.response = response


def _now():
    return django_timezone.now()


def _local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element, *names):
    for child in element.iter():
        if _local_name(child.tag) in names and child.text:
            return child.text.strip()
    return ""


def _direct_text(element, *names):
    for child in element:
        if _local_name(child.tag) in names:
            return "".join(child.itertext()).strip()
    return ""


def _clean_markup(value):
    if not value:
        return ""
    return BeautifulSoup(unescape(value), "html.parser").get_text(" ", strip=True)


def _element_media_source(element, *attribute_names):
    if element is None:
        return ""
    for attribute in attribute_names:
        value = element.get(attribute, "").strip()
        if value:
            return value.split(",", 1)[0].split()[0]
    return ""


def parse_rss(content, base_url=""):
    if isinstance(content, bytes):
        content = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    elif isinstance(content, str):
        content = content.lstrip("\ufeff \t\r\n")
    root = ElementTree.fromstring(content)
    root_name = _local_name(root.tag)
    if root_name == "feed":
        entries = [entry for entry in root if _local_name(entry.tag) == "entry"]
    elif root_name == "rss":
        channel = next((child for child in root if _local_name(child.tag) == "channel"), None)
        entries = [entry for entry in channel or [] if _local_name(entry.tag) == "item"]
    elif root_name == "rdf":
        entries = [entry for entry in root if _local_name(entry.tag) == "item"]
    else:
        raise ValueError(f"Unexpected XML root: {root_name}")

    feed_language = root.attrib.get("{http://www.w3.org/XML/1998/namespace}lang", "")
    feed_language = feed_language or _child_text(root, "language")
    parsed = []
    for entry in entries:
        title = _direct_text(entry, "title")
        published = _direct_text(entry, "pubdate", "published", "date")
        description = _direct_text(entry, "description", "summary")
        body = _direct_text(entry, "encoded", "content")
        summary = _clean_markup(description or body)
        link = ""
        image_url = ""
        video_url = ""
        video_type = ""
        publisher = _direct_text(entry, "source")
        for item in entry.iter():
            tag_name = _local_name(item.tag)
            if tag_name == "link":
                relation = item.attrib.get("rel", "")
                item_type = item.attrib.get("type", "")
                if relation == "enclosure" and item.attrib.get("href"):
                    if item_type.startswith("video/"):
                        video_url = requests.compat.urljoin(base_url, item.attrib["href"].strip())
                        video_type = item_type
                    elif item_type.startswith("image/") and not image_url:
                        image_url = requests.compat.urljoin(base_url, item.attrib["href"].strip())
                elif relation not in {"self", "enclosure"} and not link:
                    link = item.attrib.get("href", "").strip() or (item.text or "").strip()
            elif tag_name in {"content", "thumbnail", "image", "enclosure"}:
                if item.attrib.get("url"):
                    raw_url = item.attrib.get("url", "").strip()
                    media_type = item.attrib.get("type", "")
                    if item.attrib.get("medium") == "video" or media_type.startswith("video/"):
                        video_url = requests.compat.urljoin(base_url, raw_url)
                        video_type = media_type
                    elif media_type.startswith("image/") and not image_url:
                        image_url = requests.compat.urljoin(base_url, raw_url)
                    elif not image_url:
                        if tag_name in {"thumbnail", "image"} or item.attrib.get("medium") == "image":
                            image_url = requests.compat.urljoin(base_url, raw_url)
            if tag_name in {"image", "thumbnail"} and item.text and not image_url:
                image_url = requests.compat.urljoin(base_url, item.text.strip())
        language = (
            entry.attrib.get("{http://www.w3.org/XML/1998/namespace}lang")
            or entry.attrib.get("lang")
            or feed_language
        )
        parsed.append({
            "title": title,
            "url": link,
            "published_at": published,
            "summary": summary,
            "body": _clean_markup(body),
            "publisher": publisher,
            "language": language,
            "image_url": image_url,
            "video_url": video_url,
            "video_type": video_type,
        })
    return ParsedItems(parsed, received_count=len(entries))


def parse_news_sitemap(content):
    if isinstance(content, bytes):
        content = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    elif isinstance(content, str):
        content = content.lstrip("\ufeff \t\r\n")
    root = ElementTree.fromstring(content)
    if _local_name(root.tag) != "urlset":
        raise ValueError(f"Unexpected news sitemap root: {_local_name(root.tag)}")

    entries = [entry for entry in root if _local_name(entry.tag) == "url"]
    parsed = []
    rejections = {}
    for entry in entries:
        url = _direct_text(entry, "loc")
        news = next(
            (child for child in entry if _local_name(child.tag) == "news"),
            None,
        )
        title = _child_text(news, "title") if news is not None else ""
        publication = next(
            (
                child
                for child in news or []
                if _local_name(child.tag) == "publication"
            ),
            None,
        )
        published_at = _child_text(news, "publication_date") if news is not None else ""
        if not published_at and publication is not None:
            published_at = _child_text(publication, "date")
        publisher = _child_text(publication, "name") if publication is not None else ""
        language = _child_text(publication, "language") if publication is not None else ""
        keywords = _child_text(news, "keywords") if news is not None else ""
        if not title:
            rejections["missing_title"] = rejections.get("missing_title", 0) + 1
            continue
        if not url:
            rejections["missing_url"] = rejections.get("missing_url", 0) + 1
            continue
        parsed.append({
            "title": title,
            "url": url,
            "published_at": published_at,
            "summary": "",
            "publisher": publisher,
            "language": language,
            "keywords": keywords,
        })
    return ParsedItems(
        parsed,
        received_count=len(entries),
        metadata={"parser_rejections": rejections},
    )


def parse_timesofindia_archive_sitemap(content):
    if isinstance(content, bytes):
        content = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    elif isinstance(content, str):
        content = content.lstrip("\ufeff \t\r\n")
    root = ElementTree.fromstring(content)
    if _local_name(root.tag) != "urlset":
        raise ValueError(f"Unexpected Times of India sitemap root: {_local_name(root.tag)}")

    entries = [entry for entry in root if _local_name(entry.tag) == "url"]
    parsed = []
    candidate_count = 0
    for entry in entries:
        url = _direct_text(entry, "loc")
        if not _host_is_source(urlsplit(url).hostname, "timesofindia.indiatimes.com"):
            continue
        slug_match = re.search(r"/([^/]+)/articleshow/", urlsplit(url).path)
        if not slug_match:
            continue
        title = slug_match.group(1).replace("-", " ").strip()
        last_modified = _direct_text(entry, "lastmod")
        relevance = analyze_vertical_transportation_relevance(title)
        incident_candidate = bool(_INCIDENT_CANDIDATE.search(title))
        if not relevance["relevant"] and not incident_candidate:
            continue
        candidate_count += 1
        parsed.append({
            "title": title,
            "url": url,
            "published_at": "",
            "summary": "",
            "publisher": "The Times of India",
            "_sitemap_lastmod": last_modified,
            "_title_relevant": relevance["relevant"],
        })
    parsed.sort(key=lambda item: item.get("_sitemap_lastmod", ""), reverse=True)
    parsed.sort(key=lambda item: not item["_title_relevant"])
    return ParsedItems(
        parsed,
        received_count=len(entries),
        metadata={
            "archive_candidates_discovered": candidate_count,
            "lastmod_used_as_publication_date": False,
        },
    )


def parse_timesofindia_sitemap_root(content):
    root = ElementTree.fromstring(content)
    root_name = _local_name(root.tag)
    if root_name == "urlset":
        return root_name, parse_news_sitemap(content)
    if root_name == "sitemapindex":
        locations = [
            _direct_text(entry, "loc")
            for entry in root
            if _local_name(entry.tag) == "sitemap" and _direct_text(entry, "loc")
        ]
        return root_name, locations
    raise ValueError(f"Unexpected Times of India sitemap root: {root_name}")


def _host_is_source(host, source_domain):
    normalized_host = (host or "").lower().rstrip(".")
    normalized_domain = (source_domain or "").lower().rstrip(".")
    return bool(
        normalized_host
        and normalized_domain
        and (
            normalized_host == normalized_domain
            or normalized_host.endswith(f".{normalized_domain}")
        )
    )


def _robots_policy(source_url):
    parsed_url = urlsplit(source_url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        return None, "invalid_article_url"
    origin = urlunsplit((parsed_url.scheme, parsed_url.netloc, "", "", ""))
    now = time.monotonic()
    with _robots_cache_lock:
        cached = _robots_cache.get(origin)
        if cached and now - cached["checked_at"] < 12 * 60 * 60:
            return cached["parser"], cached["outcome"]

    robots_url = urlunsplit((parsed_url.scheme, parsed_url.netloc, "/robots.txt", "", ""))
    try:
        response = requests.get(
            robots_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/plain"},
            timeout=(4, 8),
            allow_redirects=True,
        )
    except requests.RequestException as error:
        outcome = f"robots_request_failed:{type(error).__name__}"
        parser = None
    else:
        if response.status_code != 200:
            outcome = f"robots_http_{response.status_code}; extraction_skipped"
            parser = None
        else:
            parser = RobotFileParser(robots_url)
            parser.parse(response.text.splitlines())
            outcome = "robots_allowed" if parser.can_fetch(USER_AGENT, source_url) else "robots_disallowed"
            if outcome == "robots_disallowed":
                parser = None
    with _robots_cache_lock:
        _robots_cache[origin] = {
            "checked_at": now,
            "parser": parser,
            "outcome": outcome,
        }
    return parser, outcome


def _extract_public_article_body(source, article_url):
    parsed_url = urlsplit(article_url)
    if parsed_url.scheme not in {"http", "https"} or not _host_is_source(
        parsed_url.hostname, source.domain
    ):
        return "", {"outcome": "skipped_cross_domain_or_invalid_url"}

    _, robots_outcome = _robots_policy(article_url)
    if robots_outcome != "robots_allowed":
        return "", {"outcome": robots_outcome}

    try:
        response = requests.get(
            article_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            },
            timeout=(5, 12),
            allow_redirects=True,
        )
    except requests.RequestException as error:
        return "", {"outcome": f"article_request_failed:{type(error).__name__}"}

    content_type = response.headers.get("Content-Type", "").lower()
    final_url = response.url
    if not _host_is_source(urlsplit(final_url).hostname, source.domain):
        return "", {
            "outcome": "redirected_outside_source_domain",
            "http_status": response.status_code,
            "final_url": final_url,
            "content_type": content_type,
            "response_bytes": len(response.content),
        }
    if not response.ok:
        return "", {
            "outcome": "article_http_error",
            "http_status": response.status_code,
            "final_url": final_url,
            "content_type": content_type,
            "response_bytes": len(response.content),
        }
    if "html" not in content_type:
        return "", {
            "outcome": "non_html_article_response",
            "http_status": response.status_code,
            "final_url": final_url,
            "content_type": content_type,
            "response_bytes": len(response.content),
        }

    soup = BeautifulSoup(response.content, "html.parser")
    page_title = ""
    page_published_at = ""
    page_image_url = ""
    page_video_url = ""
    page_video_type = ""
    structured_bodies = []
    for selector, attribute in (
        ('meta[property="og:image"], meta[name="twitter:image"]', "content"),
        ('meta[property="og:video"], meta[property="og:video:url"]', "content"),
    ):
        element = soup.select_one(selector)
        if element:
            value = str(element.get(attribute) or "").strip()
            if "image" in selector:
                page_image_url = value
            elif value:
                page_video_url = value
    video_type_meta = soup.select_one('meta[property="og:video:type"]')
    if video_type_meta:
        page_video_type = str(video_type_meta.get("content") or "").strip()
    title_meta = soup.select_one('meta[property="og:title"], meta[name="title"]')
    if title_meta:
        page_title = str(title_meta.get("content") or "").strip()
    published_meta = soup.select_one(
        'meta[property="article:published_time"], meta[name="pubdate"], '
        'meta[name="publishdate"], meta[name="date"]'
    )
    if published_meta:
        page_published_at = str(published_meta.get("content") or "").strip()
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(script.string or script.get_text())
        except (TypeError, ValueError):
            continue
        pending = payload if isinstance(payload, list) else [payload]
        while pending:
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(item)
            elif isinstance(item, dict):
                item_title = item.get("headline") or item.get("name")
                if not page_title and isinstance(item_title, str):
                    page_title = item_title.strip()
                item_date = item.get("datePublished")
                if not page_published_at and isinstance(item_date, str):
                    page_published_at = item_date.strip()
                body = item.get("articleBody")
                if isinstance(body, str) and body.strip():
                    structured_bodies.append(body.strip())
                pending.extend(
                    value for value in item.values()
                    if isinstance(value, (dict, list))
                )
    body_text = max(structured_bodies, key=len, default="")
    for element in soup.select("script, style, nav, header, footer, noscript"):
        element.decompose()
    for selector in (
        '[itemprop="articleBody"]',
        ".article-body",
        ".articleBody",
        ".artText",
        ".article_content",
        ".story_details",
        "article",
        "main",
    ):
        candidates = soup.select(selector)
        if not candidates:
            continue
        candidate_text = max(
            (" ".join(candidate.stripped_strings) for candidate in candidates),
            key=len,
            default="",
        )
        if len(candidate_text) > len(body_text):
            body_text = candidate_text
        if len(body_text) >= 160:
            break
    body_text = " ".join(body_text.split())[:12000]
    return body_text, {
        "outcome": "article_text_extracted" if body_text else "article_text_not_found",
        "http_status": response.status_code,
        "final_url": final_url,
        "content_type": content_type,
        "response_bytes": len(response.content),
        "extracted_characters": len(body_text),
        "article_title": page_title,
        "published_at": page_published_at,
        "article_image_url": normalize_media_url(page_image_url),
        "article_video_url": normalize_media_url(page_video_url),
        "article_video_type": page_video_type,
    }


def _enrich_rss_articles(source, articles, max_pages=None):
    if source.name not in _ARTICLE_ENRICHMENT_SOURCES:
        return articles, []
    page_limit = max_pages if max_pages is not None else _ARTICLE_ENRICHMENT_LIMIT
    extraction_diagnostics = []
    candidates = []
    for raw in articles:
        title = str(raw.get("title") or "")
        existing_text = " ".join(
            str(raw.get(field) or "")
            for field in ("summary", "body")
        )
        relevance = analyze_vertical_transportation_relevance(title, existing_text)
        discovery_text = f"{title} {existing_text}"
        vt_discovery = bool(_VT_DISCOVERY_TERMS.search(discovery_text))
        incident_discovery = bool(_INCIDENT_CANDIDATE.search(discovery_text))
        if not (
            vt_discovery
            or incident_discovery
            or relevance["relevant"]
        ):
            continue
        if raw.get("url"):
            candidates.append(raw)

    if source.name == "India Today News Sitemap":
        seen_urls = {
            str(article.get("url") or "")
            for article in get_articles()
        }
        candidates.sort(key=lambda raw: (
            str(raw.get("url") or "") not in seen_urls,
            bool(_VT_DISCOVERY_TERMS.search(
                f"{raw.get('title') or ''} {raw.get('summary') or ''}"
            )),
            str(raw.get("published_at") or raw.get("published_on") or ""),
        ), reverse=True)

    start_index = 0
    if source.name == "Times of India" and candidates:
        candidates.sort(key=lambda raw: (
            urlsplit(str(raw.get("url") or "")).path.casefold().startswith("/sports/"),
            not bool(re.search(
                r"\b(?:passengers?|station|metro|terminal|airport|building|"
                r"trapped|stuck|stranded|evacuated|rescue|rescued)\b",
                str(raw.get("title") or ""),
                re.IGNORECASE,
            )),
        ))
        previous_cursor = _source_snapshot(source).get(
            "diagnostics", {}
        ).get("article_page_extraction_cursor", 0)
        if isinstance(previous_cursor, int) and not isinstance(previous_cursor, bool):
            start_index = previous_cursor % len(candidates)
        selected = [
            candidates[(start_index + offset) % len(candidates)]
            for offset in range(min(page_limit, len(candidates)))
        ]
        if isinstance(getattr(articles, "metadata", None), dict):
            articles.metadata["article_page_candidate_count"] = len(candidates)
            articles.metadata["article_page_extraction_cursor"] = (
                start_index + len(selected)
            ) % len(candidates)
    else:
        selected = candidates[:page_limit]

    for raw in selected:
        title = str(raw.get("title") or "")
        article_url = str(raw.get("url") or "")
        body_text, details = _extract_public_article_body(source, article_url)
        raw["_article_page_extraction"] = details
        if body_text:
            raw["body"] = body_text
        extraction_diagnostics.append({
            "title": title[:240],
            "published_at": str(raw.get("published_at") or raw.get("published_on") or ""),
            "url": article_url,
            **details,
        })
    return articles, extraction_diagnostics


def _article_body_sentences(text):
    return [
        " ".join(sentence.split())
        for sentence in re.split(r"(?<=[.!?。！？।])\s+|[\r\n]+", str(text or ""))
        if sentence.strip()
    ]


def _redact_url(url):
    if not url:
        return ""
    parsed = urlsplit(url)
    sensitive_keys = {"key", "api_key", "access_token", "token", "client_secret"}
    query = [
        (name, "[REDACTED]" if name.lower() in sensitive_keys else value)
        for name, value in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        urlencode(query),
        parsed.fragment,
    ))


def _response_evidence(source, response, observed_at):
    history = getattr(response, "history", []) or []
    initial_request = (
        getattr(history[0], "request", None)
        if history else getattr(response, "request", None)
    )
    final_request = getattr(response, "request", None)
    requested_url = getattr(initial_request, "url", "") or source.feed_url
    final_url = getattr(response, "url", "") or getattr(final_request, "url", "")
    elapsed = getattr(response, "elapsed", None)
    elapsed_seconds = elapsed.total_seconds() if elapsed else None
    request_finished_at = observed_at
    request_started_at = (
        (request_finished_at - timedelta(seconds=elapsed_seconds)).isoformat()
        if elapsed_seconds is not None else None
    )
    return {
        "requested_url": _redact_url(requested_url),
        "final_url": _redact_url(final_url),
        "request_started_at": request_started_at,
        "response_observed_at": request_finished_at.isoformat(),
        "http_status": getattr(response, "status_code", None),
        "redirects": [
            {"http_status": getattr(item, "status_code", None), "url": _redact_url(getattr(item, "url", ""))}
            for item in history
        ],
        "content_type": getattr(response, "headers", {}).get("Content-Type", ""),
        "response_bytes": len(getattr(response, "content", b"") or b""),
        "elapsed_ms": round(elapsed_seconds * 1000) if elapsed_seconds is not None else None,
    }


def parse_cpsc_recalls(content):
    records = json.loads(content)
    if not isinstance(records, list):
        raise ValueError("Expected a JSON array of CPSC recall records.")
    parsed = []
    for record in records:
        if not isinstance(record, dict):
            parsed.append({})
            continue
        recall_date = str(record.get("RecallDate") or "")
        parsed.append({
            "title": str(record.get("Title") or ""),
            "url": str(record.get("URL") or ""),
            "published_on": recall_date[:10],
            "summary": str(record.get("Description") or ""),
        })
    return ParsedItems(parsed, received_count=len(records))


def parse_social_records(content, platform):
    payload = json.loads(content)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Expected an authorized Meta Graph API data array.")
    if platform == "facebook":
        records = parse_facebook_records(payload["data"])
        return ParsedItems(records, received_count=len(payload["data"]))

    parsed = []
    for record in payload["data"]:
        if not isinstance(record, dict):
            continue
        if platform == "instagram":
            caption = str(record.get("caption") or "")
            media_type = str(record.get("media_type") or "").upper()
            thumbnail = str(record.get("thumbnail_url") or "")
            media_url = str(record.get("media_url") or "")
            parsed.append({
                "title": caption.splitlines()[0][:240] if caption else "",
                "url": str(record.get("permalink") or ""),
                "published_at": str(record.get("timestamp") or ""),
                "summary": caption,
                "body": caption,
                "image_url": thumbnail or (media_url if media_type == "IMAGE" else ""),
                "video_url": media_url if media_type in {"VIDEO", "REELS"} else "",
                "publisher": str(record.get("username") or "Instagram"),
                "publisher_domain": "instagram.com",
            })
            continue

    return ParsedItems(parsed, received_count=len(payload["data"]))


def _parse_html_articles(content, base_url):
    soup = BeautifulSoup(content, "html.parser")
    parsed = []
    cards = soup.select("article")
    for card in cards:
        anchor = card.select_one("h1 a[href], h2 a[href], h3 a[href], a[href]")
        title = anchor.get_text(" ", strip=True) if anchor else ""
        time_element = card.select_one("time[datetime], time")
        published = (time_element.get("datetime") or time_element.get_text(" ", strip=True)) if time_element else ""
        summary_element = card.select_one("p")
        summary = summary_element.get_text(" ", strip=True) if summary_element else ""
        image_element = card.select_one("img[src], img[data-src], img[data-lazy-src], source[srcset]")
        video_element = card.select_one("video[src], video[data-src], video source[src], video source[data-src]")
        image_source = _element_media_source(image_element, "src", "data-src", "data-lazy-src", "srcset")
        video_source = _element_media_source(video_element, "src", "data-src")
        parsed.append({
            "title": title,
            "url": requests.compat.urljoin(base_url, anchor.get("href", "")) if anchor else "",
            "published_at": published,
            "summary": summary,
            "image_url": requests.compat.urljoin(base_url, image_source) if image_source else "",
            "video_url": requests.compat.urljoin(base_url, video_source) if video_source else "",
            "video_type": video_element.get("type", "") if video_element else "",
        })
    return ParsedItems(parsed, received_count=len(cards))


def _request_timesofindia_sitemap(source, headers):
    source_domain = "timesofindia.indiatimes.com"
    request_evidence = []
    errors = []
    robots_checks = []
    parsed_articles = []
    article_page_extractions = []
    discovered_count = 0
    pages_discovered = 0
    pages_parsed = 0
    last_response = None

    def request_xml(url, request_type):
        nonlocal last_response
        if request_evidence or robots_checks:
            time.sleep(0.5)
        _, robots_outcome = _robots_policy(url)
        robots_checks.append({"url": _redact_url(url), "outcome": robots_outcome})
        if robots_outcome != "robots_allowed":
            errors.append(f"{request_type}: {robots_outcome}")
            return None
        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=(5, 20),
                allow_redirects=True,
            )
        except requests.RequestException as error:
            errors.append(f"{request_type}: {type(error).__name__}")
            return None
        evidence = _response_evidence(source, response, _now())
        evidence["request_type"] = request_type
        request_evidence.append(evidence)
        last_response = response
        if not _host_is_source(urlsplit(response.url).hostname, source_domain):
            errors.append(f"{request_type}: redirected outside publisher domain")
            return None
        if not response.ok:
            errors.append(f"{request_type}: HTTP {response.status_code}")
            return None
        content_type = response.headers.get("Content-Type", "").lower()
        if "xml" not in content_type and not response.content.lstrip().startswith(b"<?xml"):
            errors.append(f"{request_type}: unexpected content type {content_type or 'missing'}")
            return None
        return response

    def sitemap_locations(content, expected_root):
        root = ElementTree.fromstring(content)
        if _local_name(root.tag) != expected_root:
            raise ValueError(f"Unexpected sitemap root: {_local_name(root.tag)}")
        return [
            _direct_text(entry, "loc")
            for entry in root
            if _local_name(entry.tag) == "sitemap" and _direct_text(entry, "loc")
        ]

    def allowed_news_sitemap_url(url):
        parsed = urlsplit(url)
        return (
            _host_is_source(parsed.hostname, source_domain)
            and parsed.path.startswith("/staticsitemap/toi/news/")
            and parsed.path.lower().endswith(".xml")
        )

    for window in ("today", "yesterday"):
        index_url = f"https://{source_domain}/sitemap/{window}"
        index_response = request_xml(index_url, f"{window}_index")
        if index_response is None:
            continue
        try:
            root_type, sitemap_data = parse_timesofindia_sitemap_root(
                index_response.content
            )
        except (ElementTree.ParseError, ValueError) as error:
            errors.append(f"{window}_index: malformed sitemap XML ({type(error).__name__})")
            continue
        if root_type == "urlset":
            pages_discovered += 1
            pages_parsed += 1
            discovered_count += sitemap_data.received_count
            parsed_articles.extend(sitemap_data)
            continue
        child_urls = sitemap_data
        pages_discovered += len(child_urls)
        for child_url in child_urls:
            if not allowed_news_sitemap_url(child_url):
                errors.append(f"{window}_index: rejected untrusted sitemap URL")
                continue
            page_response = request_xml(child_url, f"{window}_news_sitemap")
            if page_response is None:
                continue
            try:
                page_articles = parse_news_sitemap(page_response.content)
            except (ElementTree.ParseError, ValueError) as error:
                errors.append(f"{window}_news_sitemap: malformed news XML ({type(error).__name__})")
                continue
            pages_parsed += 1
            discovered_count += page_articles.received_count
            parsed_articles.extend(page_articles)

    archive_index_url = (
        f"https://{source_domain}/staticsitemap/toi/news/sitemap-index.xml"
    )
    archive_index_response = request_xml(archive_index_url, "archive_index")
    archive_candidates_discovered = 0
    archive_candidate_extractions = []
    archive_urls = []
    archive_index = None
    if archive_index_response is not None:
        try:
            archive_urls = sitemap_locations(
                archive_index_response.content,
                "sitemapindex",
            )
        except (ElementTree.ParseError, ValueError) as error:
            errors.append(f"archive_index: malformed sitemap XML ({type(error).__name__})")
            archive_urls = []
        local_today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        recent_months = {
            (local_today - relativedelta(months=offset)).strftime("%Y-%B").casefold()
            for offset in range(3)
        }
        archive_urls = [
            url for url in archive_urls
            if allowed_news_sitemap_url(url)
            and any(month in url.casefold() for month in recent_months)
        ]
        if archive_urls:
            pages_discovered += len(archive_urls)
            prior_state = _source_snapshot(source)
            prior_archive_index = (
                prior_state.get("diagnostics", {}).get("archive_sitemap_index", -1)
            )
            archive_index = (
                (prior_archive_index + 1) % len(archive_urls)
                if isinstance(prior_archive_index, int)
                and not isinstance(prior_archive_index, bool)
                else 0
            )
            archive_url = archive_urls[archive_index]
            archive_response = request_xml(archive_url, "archive_news_sitemap")
            if archive_response is not None:
                try:
                    archive_articles = parse_timesofindia_archive_sitemap(
                        archive_response.content
                    )
                except (ElementTree.ParseError, ValueError) as error:
                    errors.append(
                        f"archive_news_sitemap: malformed archive XML ({type(error).__name__})"
                    )
                else:
                    pages_parsed += 1
                    discovered_count += archive_articles.received_count
                    archive_candidates_discovered = archive_articles.metadata.get(
                        "archive_candidates_discovered",
                        len(archive_articles),
                    )
                    archive_candidate_extractions.append({
                        "sitemap_url": archive_url,
                        "sitemap_index": archive_index,
                        "sitemap_count": len(archive_urls),
                        "candidate_count": archive_candidates_discovered,
                    })
                    candidate = next(iter(archive_articles), None)
                    if candidate:
                        body, extraction = _extract_public_article_body(
                            source,
                            candidate["url"],
                        )
                        extraction.update({
                            "discovery_method": "monthly_sitemap_candidate",
                            "sitemap_lastmod": candidate.get("_sitemap_lastmod", ""),
                        })
                        article_page_extractions.append(extraction)
                        article_title = extraction.get("article_title", "").strip()
                        if article_title:
                            candidate["title"] = article_title
                            candidate["published_at"] = extraction.get("published_at", "")
                            if body:
                                candidate["body"] = body
                            candidate["_article_page_extraction"] = extraction
                            parsed_articles.append(candidate)
                        else:
                            archive_candidate_extractions.append({
                                "url": candidate["url"],
                                "outcome": "article_title_not_found",
                                **extraction,
                            })

    if last_response is None:
        raise SourceFetchError(
            "All robots-listed Times of India sitemap requests failed.",
            None,
            {
                "discovery_requests": request_evidence,
                "robots_checks": robots_checks,
                "errors": errors,
            },
        )
    if not any(request.get("http_status") == 200 for request in request_evidence):
        raise SourceFetchError(
            "No Times of India sitemap request succeeded.",
            last_response.status_code,
            {
                "discovery_requests": request_evidence,
                "robots_checks": robots_checks,
                "errors": errors,
            },
            response=last_response,
        )
    return ParsedItems(
        parsed_articles,
        received_count=discovered_count,
        metadata={
            "discovery_requests": request_evidence,
            "robots_checks": robots_checks,
            "errors": errors,
            "pages_discovered": pages_discovered,
            "pages_parsed": pages_parsed,
            "archive_candidates_discovered": archive_candidates_discovered,
            "archive_candidate_extractions": archive_candidate_extractions,
            "article_page_extractions": article_page_extractions,
            "archive_sitemap_index": archive_index if archive_urls else None,
            "archive_sitemap_count": len(archive_urls),
            "archive_publication_date_basis": "article JSON-LD or publisher metadata, never sitemap lastmod",
        },
    ), last_response, False


def parse_elevatorworld_html(content, base_url):
    soup = BeautifulSoup(content, "html.parser")
    cards = soup.select("article")
    parsed = []
    for card in cards:
        anchor = card.select_one("a.content[href], a[href]")
        if not anchor:
            continue
        url = requests.compat.urljoin(base_url, anchor.get("href", ""))
        title_element = card.select_one("h1, h2, h3, h4, .title")
        if not title_element:
            continue
        title = title_element.get_text(" ", strip=True)
        details_element = card.select_one("p.details, .date, time")
        published_on = ""
        published_at = ""
        if details_element:
            time_tag = card.select_one("time[datetime]")
            if time_tag and time_tag.get("datetime"):
                published_at = time_tag["datetime"]
            else:
                m = re.search(r"([A-Za-z]+\s+\d{1,2},\s+\d{4})", details_element.get_text(" ", strip=True))
                if m:
                    try:
                        parsed_date = date_parser.parse(m.group(1)).date()
                        published_on = parsed_date.isoformat()
                    except (ValueError, TypeError):
                        pass
        summary_element = card.select_one(".summary, .excerpt, p:not(.details):not(.category)")
        summary = summary_element.get_text(" ", strip=True) if summary_element else ""
        image_element = card.select_one("img[src], img[data-src], img[data-lazy-src], source[srcset]")
        video_element = card.select_one("video[src], video[data-src], video source[src], video source[data-src]")
        image_source = _element_media_source(image_element, "src", "data-src", "data-lazy-src", "srcset")
        video_source = _element_media_source(video_element, "src", "data-src")
        parsed.append({
            "title": title,
            "url": url,
            "published_at": published_at,
            "published_on": published_on,
            "summary": summary,
            "image_url": requests.compat.urljoin(base_url, image_source) if image_source else "",
            "video_url": requests.compat.urljoin(base_url, video_source) if video_source else "",
            "video_type": video_element.get("type", "") if video_element else "",
        })
    return ParsedItems(parsed, received_count=len(cards))


def _next_gdelt_search_specs():
    plan = build_gdelt_search_plan()
    cursor_path = Path(settings.NEWS_CACHE_PATH).with_name("gdelt-search-cursor.json")
    try:
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        cursor = {}
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read GDELT search cursor at {cursor_path}: {error}") from error
    if not isinstance(cursor, dict):
        raise ValueError(f"Invalid GDELT search cursor format at {cursor_path}.")
    last_failure = cursor.get("last_failure", {})
    if not isinstance(last_failure, dict):
        raise ValueError(f"Invalid GDELT last failure metadata at {cursor_path}.")
    backoff_until = cursor.get("backoff_until", "")
    if backoff_until:
        if not isinstance(backoff_until, str):
            raise ValueError(f"Invalid GDELT backoff value at {cursor_path}.")
        try:
            retry_at = datetime.fromisoformat(backoff_until)
        except ValueError as error:
            raise ValueError(f"Invalid GDELT backoff timestamp at {cursor_path}.") from error
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) < retry_at:
            raise SourceFetchError(
                f"GDELT is backing off after an upstream failure until {retry_at.isoformat()}; "
                "the queued search will resume automatically.",
                last_failure.get("http_status", 429),
            )
    plan_size = cursor.get("plan_size", len(plan))
    start = cursor.get("next_index", 0)
    cycle = cursor.get("refresh_cycle", 0)
    start_record = cursor.get("start_record", 1)
    query_part_index = cursor.get("query_part_index", 0)
    current_timespan = cursor.get("current_timespan", "")
    if plan_size != len(plan):
        raise ValueError(
            f"GDELT search plan changed from {plan_size} to {len(plan)} entries; "
            f"the existing cursor at {cursor_path} was left unchanged."
        )
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not 0 <= start < len(plan)
        or not isinstance(cycle, int)
        or isinstance(cycle, bool)
        or cycle < 0
        or not isinstance(start_record, int)
        or isinstance(start_record, bool)
        or start_record < 1
        or not isinstance(query_part_index, int)
        or isinstance(query_part_index, bool)
        or query_part_index < 0
        or not isinstance(current_timespan, str)
    ):
        raise ValueError(f"Invalid GDELT search cursor values at {cursor_path}.")
    end = start + GDELT_QUERY_BATCH_SIZE
    selected = [plan[index % len(plan)] for index in range(start, end)]
    timespan = current_timespan or ("3m" if (cycle + 1) % 12 == 0 else "1week")
    queued_searches = []
    for index, search in enumerate(selected):
        query_parts = build_gdelt_query_parts(
            search["scope"],
            search["equipment_group"],
            search["incident_type"],
        )
        if query_part_index >= len(query_parts):
            raise ValueError(f"Invalid GDELT query part index at {cursor_path}.")
        queued_searches.append({
            **search,
            "query": query_parts[query_part_index],
            "query_part_index": query_part_index,
            "query_part_count": len(query_parts),
            "timespan": timespan,
            "start_record": start_record,
            "_cursor_index": start + index,
            "_cursor_start_record": start_record,
            "_cursor_part_index": query_part_index,
            "_cursor_part_count": len(query_parts),
        })
    return queued_searches


def _record_gdelt_failure(search_spec, http_status, retry_after=""):
    if "_cursor_index" not in search_spec:
        return None
    plan = build_gdelt_search_plan()
    cursor_path = Path(settings.NEWS_CACHE_PATH).with_name("gdelt-search-cursor.json")
    with _gdelt_cursor_lock:
        try:
            cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cursor = {
                "plan_size": len(plan),
                "next_index": 0,
                "refresh_cycle": 0,
                "start_record": 1,
                "query_part_index": 0,
            }
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(
                f"Cannot read GDELT search cursor at {cursor_path}: {error}"
            ) from error
        if (
            cursor.get("plan_size", len(plan)) != len(plan)
            or cursor.get("next_index", 0) != search_spec["_cursor_index"]
            or cursor.get("start_record", 1) != search_spec["_cursor_start_record"]
            or cursor.get("query_part_index", 0) != search_spec["_cursor_part_index"]
        ):
            raise ValueError(
                "GDELT search cursor changed before the failed request could be recorded; "
                "the cursor was left unchanged."
            )
        failure_count = cursor.get("failure_count", 0)
        if not isinstance(failure_count, int) or isinstance(failure_count, bool) or failure_count < 0:
            raise ValueError(f"Invalid GDELT failure count at {cursor_path}.")
        failure_count += 1
        backoff_seconds = min(6 * 60 * 60, 5 * 60 * (2 ** min(failure_count - 1, 7)))
        retry_after_seconds = 0
        if retry_after:
            try:
                retry_after_seconds = max(0, int(retry_after))
            except (TypeError, ValueError):
                try:
                    retry_at = date_parser.parse(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    retry_after_seconds = max(
                        0,
                        int((retry_at.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds()),
                    )
                except (TypeError, ValueError, OverflowError):
                    retry_after_seconds = 0
        backoff_seconds = max(backoff_seconds, retry_after_seconds)
        failed_at = datetime.now(timezone.utc)
        retry_at = failed_at + timedelta(seconds=backoff_seconds)
        cursor.update({
            "plan_size": len(plan),
            "failure_count": failure_count,
            "backoff_until": retry_at.isoformat(),
            "last_failure": {
                "at": failed_at.isoformat(),
                "http_status": http_status,
                "retry_after": str(retry_after or ""),
                "backoff_seconds": backoff_seconds,
                "query_part_index": search_spec["_cursor_part_index"],
                "query_length_bytes": len(search_spec["query"].encode("utf-8")),
            },
        })
        _persist_gdelt_search_cursor(cursor_path, cursor)
    return {
        "failure_count": failure_count,
        "backoff_until": retry_at.isoformat(),
        "backoff_seconds": backoff_seconds,
    }


def _persist_gdelt_search_cursor(cursor_path, cursor):
    temporary_path = None
    try:
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=cursor_path.parent,
            prefix=f".{cursor_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as cursor_file:
            temporary_path = cursor_file.name
            json.dump(cursor, cursor_file)
            cursor_file.flush()
            os.fsync(cursor_file.fileno())
        os.replace(temporary_path, cursor_path)
    except OSError as error:
        raise ValueError(f"Cannot persist GDELT search cursor at {cursor_path}: {error}") from error
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _commit_gdelt_search(search_spec, received_count, page_urls):
    if "_cursor_index" not in search_spec:
        return {
            "query_advanced": False,
            "next_start_record": None,
            "repeated_page": False,
        }
    plan = build_gdelt_search_plan()
    cursor_path = Path(settings.NEWS_CACHE_PATH).with_name("gdelt-search-cursor.json")
    with _gdelt_cursor_lock:
        try:
            cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cursor = {
                "plan_size": len(plan),
                "next_index": 0,
                "refresh_cycle": 0,
                "start_record": 1,
                "query_part_index": 0,
            }
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(
                f"Cannot read GDELT search cursor at {cursor_path}: {error}"
            ) from error
        expected_index = search_spec["_cursor_index"]
        expected_start_record = search_spec["_cursor_start_record"]
        if (
            cursor.get("plan_size", len(plan)) != len(plan)
            or cursor.get("next_index", 0) != expected_index
            or cursor.get("start_record", 1) != expected_start_record
            or cursor.get("query_part_index", 0) != search_spec["_cursor_part_index"]
        ):
            raise ValueError(
                "GDELT search cursor changed before the successful response could be recorded; "
                "the cursor was not advanced."
            )
        page_fingerprint = hashlib.sha256(
            "\n".join(sorted(page_urls)).encode("utf-8")
        ).hexdigest()
        repeated_page = (
            expected_start_record > 1
            and cursor.get("last_page_fingerprint") == page_fingerprint
        )
        query_advanced = received_count < GDELT_PAGE_SIZE or repeated_page
        if query_advanced:
            next_part_index = search_spec["_cursor_part_index"] + 1
            if next_part_index < search_spec["_cursor_part_count"]:
                cursor["next_index"] = expected_index
                cursor["query_part_index"] = next_part_index
            else:
                cursor["next_index"] = (expected_index + 1) % len(plan)
                cursor["query_part_index"] = 0
                cursor["refresh_cycle"] = cursor.get("refresh_cycle", 0) + 1
            cursor["start_record"] = 1
            cursor["current_timespan"] = ""
            cursor["last_page_fingerprint"] = ""
        else:
            cursor["start_record"] = expected_start_record + GDELT_PAGE_SIZE
            cursor["current_timespan"] = search_spec["timespan"]
            cursor["last_page_fingerprint"] = page_fingerprint
        cursor["plan_size"] = len(plan)
        cursor["failure_count"] = 0
        cursor["backoff_until"] = ""
        cursor["last_success_at"] = datetime.now(timezone.utc).isoformat()
        _persist_gdelt_search_cursor(cursor_path, cursor)
    return {
        "query_advanced": query_advanced,
        "next_start_record": None if query_advanced else expected_start_record + GDELT_PAGE_SIZE,
        "repeated_page": repeated_page,
    }


def _youtube_search_cursor_path():
    return Path(settings.NEWS_CACHE_PATH).with_name("youtube-search-cursor.json")


def _youtube_quota_day(now=None):
    now = now or datetime.now(timezone.utc)
    return now.astimezone(ZoneInfo("America/Los_Angeles")).date()


def _youtube_quota_reset_at(now=None):
    now = now or datetime.now(timezone.utc)
    pacific_now = now.astimezone(ZoneInfo("America/Los_Angeles"))
    next_midnight = datetime.combine(
        pacific_now.date() + timedelta(days=1),
        datetime.min.time(),
        tzinfo=ZoneInfo("America/Los_Angeles"),
    )
    return next_midnight.astimezone(timezone.utc)


@contextmanager
def _youtube_search_state_lock():
    lock_path = _youtube_search_cursor_path().with_name("youtube-search-cursor.json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _youtube_search_thread_lock:
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                while True:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _next_facebook_search_specs():
    cursor_path = Path(settings.NEWS_CACHE_PATH).with_name("facebook-search-cursor.json")
    with _facebook_search_cursor_lock:
        try:
            cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cursor = {}
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(
                f"Cannot read Facebook search cursor at {cursor_path}: {error}"
            ) from error
        if not isinstance(cursor, dict):
            raise ValueError(f"Invalid Facebook search cursor format at {cursor_path}.")
        index = cursor.get("next_index", 0)
        if (
            cursor.get("plan_size", len(FACEBOOK_SEARCH_PLAN)) != len(FACEBOOK_SEARCH_PLAN)
            or not isinstance(index, int)
            or isinstance(index, bool)
            or not 0 <= index < len(FACEBOOK_SEARCH_PLAN)
        ):
            index = 0

        temporary_path = None
        try:
            cursor_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=cursor_path.parent,
                prefix=f".{cursor_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as cursor_file:
                temporary_path = cursor_file.name
                json.dump({
                    "plan_size": len(FACEBOOK_SEARCH_PLAN),
                    "next_index": (index + 1) % len(FACEBOOK_SEARCH_PLAN),
                }, cursor_file)
                cursor_file.flush()
                os.fsync(cursor_file.fileno())
            os.replace(temporary_path, cursor_path)
        except OSError as error:
            raise ValueError(
                f"Cannot persist Facebook search cursor at {cursor_path}: {error}"
            ) from error
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)
        return (FACEBOOK_SEARCH_PLAN[index],)


def _youtube_previous_window():
    local_tz = ZoneInfo("Asia/Kolkata")
    local_today = datetime.now(local_tz).date()
    start_day = local_today - relativedelta(months=2)
    end_day = local_today
    start = datetime.combine(start_day, datetime.min.time(), tzinfo=local_tz)
    end = datetime.combine(end_day, datetime.max.time().replace(microsecond=0), tzinfo=local_tz)
    return (
        start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    )


def _read_youtube_search_state():
    cursor_path = _youtube_search_cursor_path()
    try:
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        has_cursor = True
    except FileNotFoundError:
        cursor = {}
        has_cursor = False
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read YouTube search cursor at {cursor_path}: {error}") from error
    if not isinstance(cursor, dict):
        raise ValueError(f"Invalid YouTube search cursor format at {cursor_path}.")
    stored_plan_size = cursor.get("plan_size", len(YOUTUBE_BASE_SEARCH_PLAN))
    append_only_plan_expansion = (
        stored_plan_size == len(YOUTUBE_BASE_SEARCH_PLAN)
        and YOUTUBE_SEARCH_PLAN[:stored_plan_size] == YOUTUBE_BASE_SEARCH_PLAN
    )
    if stored_plan_size != len(YOUTUBE_SEARCH_PLAN) and not append_only_plan_expansion:
        raise ValueError(
            f"YouTube search plan changed from {stored_plan_size} to "
            f"{len(YOUTUBE_SEARCH_PLAN)} entries without an append-only migration; "
            f"the existing cursor at {cursor_path} was left unchanged."
        )
    index = cursor.get("next_index", 0)
    if (
        not isinstance(index, int)
        or isinstance(index, bool)
        or not 0 <= index < len(YOUTUBE_BASE_SEARCH_PLAN)
    ):
        raise ValueError(f"Invalid YouTube search cursor value at {cursor_path}.")

    utc_today = datetime.now(timezone.utc).date().isoformat()
    request_date = cursor.get("request_date", utc_today)
    daily_requests = cursor.get("daily_requests", 0)
    if not isinstance(daily_requests, int) or isinstance(daily_requests, bool) or daily_requests < 0:
        raise ValueError(f"Invalid YouTube daily request count at {cursor_path}.")
    scheduled_requests = cursor.get("scheduled_requests", daily_requests)
    pagination_requests = cursor.get("pagination_requests", 0)
    priority_scheduled_requests = cursor.get("priority_scheduled_requests", 0)
    priority_next_index = cursor.get("priority_next_index", 0)
    if scheduled_requests is None:
        scheduled_requests = daily_requests
    if pagination_requests is None:
        pagination_requests = 0
    if (
        not isinstance(scheduled_requests, int)
        or isinstance(scheduled_requests, bool)
        or scheduled_requests < 0
        or not isinstance(pagination_requests, int)
        or isinstance(pagination_requests, bool)
        or pagination_requests < 0
        or scheduled_requests + pagination_requests > daily_requests
        or not isinstance(priority_scheduled_requests, int)
        or isinstance(priority_scheduled_requests, bool)
        or not 0 <= priority_scheduled_requests <= YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET
        or priority_scheduled_requests > scheduled_requests
        or not isinstance(priority_next_index, int)
        or isinstance(priority_next_index, bool)
        or not 0 <= priority_next_index < len(YOUTUBE_PRIORITY_SEARCH_PLAN)
    ):
        raise ValueError(f"Invalid YouTube scheduled/pagination request counters at {cursor_path}.")
    quota_date = _youtube_quota_day().isoformat()
    stored_quota_date = cursor.get("quota_date")
    if stored_quota_date is not None and not isinstance(stored_quota_date, str):
        raise ValueError(f"Invalid YouTube quota date at {cursor_path}.")
    quota_exceeded = cursor.get("quota_exceeded", False)
    if not isinstance(quota_exceeded, bool):
        raise ValueError(f"Invalid YouTube quota status at {cursor_path}.")
    last_request_at = cursor.get("last_request_at", "")
    if not isinstance(last_request_at, str):
        raise ValueError(f"Invalid YouTube last request timestamp at {cursor_path}.")

    if stored_quota_date is None and has_cursor:
        if request_date == utc_today:
            # The prior UTC-based counter may have reset midway through today's
            # Pacific quota day. Account for the previous legacy budget too.
            daily_requests = min(
                YOUTUBE_DAILY_REQUEST_BUDGET,
                daily_requests + YOUTUBE_LEGACY_DAILY_REQUEST_BUDGET,
            )
        else:
            daily_requests = YOUTUBE_DAILY_REQUEST_BUDGET
        quota_exceeded = False
        scheduled_requests = daily_requests
        pagination_requests = 0
        priority_scheduled_requests = 0
        priority_next_index = 0
    elif stored_quota_date is None:
        daily_requests = 0
        quota_exceeded = False
        priority_scheduled_requests = 0
        priority_next_index = 0
    elif stored_quota_date != quota_date:
        daily_requests = 0
        scheduled_requests = 0
        pagination_requests = 0
        priority_scheduled_requests = 0
        priority_next_index = 0
        quota_exceeded = False
        last_request_at = ""
    page_tokens = cursor.get("page_tokens", {})
    if not isinstance(page_tokens, dict) or any(
        not isinstance(key, str)
        or not key.isdigit()
        or int(key) >= len(YOUTUBE_SEARCH_PLAN)
        or not isinstance(value, str)
        for key, value in page_tokens.items()
    ):
        raise ValueError(f"Invalid YouTube pagination tokens at {cursor_path}.")
    if not page_tokens and cursor.get("page_token"):
        page_tokens[str(index)] = cursor["page_token"]
    window_start = cursor.get("window_start", "")
    window_end = cursor.get("window_end", "")
    if not isinstance(window_start, str) or not isinstance(window_end, str):
        raise ValueError(f"Invalid YouTube publication window at {cursor_path}.")
    deferred_page_tokens = cursor.get("deferred_page_tokens", [])
    if not isinstance(deferred_page_tokens, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("query_index"), int)
        or isinstance(item.get("query_index"), bool)
        or not 0 <= item["query_index"] < len(YOUTUBE_SEARCH_PLAN)
        or not isinstance(item.get("page_token"), str)
        or not item["page_token"]
        or not isinstance(item.get("window_start"), str)
        or not isinstance(item.get("window_end"), str)
        for item in deferred_page_tokens
    ):
        raise ValueError(f"Invalid deferred YouTube pagination state at {cursor_path}.")
    current_window_end = _youtube_previous_window()[1]
    if page_tokens and window_end and window_end < current_window_end:
        deferred_page_tokens.extend(
            {
                "query_index": int(query_index),
                "page_token": page_token,
                "window_start": window_start,
                "window_end": window_end,
            }
            for query_index, page_token in page_tokens.items()
        )
        page_tokens = {}
        window_start = ""
        window_end = ""
    return {
        "plan_size": len(YOUTUBE_SEARCH_PLAN),
        "next_index": index,
        "page_tokens": page_tokens,
        "deferred_page_tokens": deferred_page_tokens,
        "window_start": window_start,
        "window_end": window_end,
        "request_date": utc_today,
        "quota_date": quota_date,
        "daily_requests": daily_requests,
        "scheduled_requests": scheduled_requests,
        "pagination_requests": pagination_requests,
        "priority_scheduled_requests": priority_scheduled_requests,
        "priority_next_index": priority_next_index,
        "last_request_at": last_request_at,
        "quota_exceeded": quota_exceeded,
    }


def _persist_youtube_search_state(state):
    cursor_path = _youtube_search_cursor_path()
    temporary_path = None
    try:
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=cursor_path.parent,
            prefix=f".{cursor_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as cursor_file:
            temporary_path = cursor_file.name
            json.dump({
                "plan_size": len(YOUTUBE_SEARCH_PLAN),
                "next_index": state["next_index"],
                "page_tokens": state["page_tokens"],
                "deferred_page_tokens": state["deferred_page_tokens"],
                "window_start": state["window_start"],
                "window_end": state["window_end"],
                "request_date": state["request_date"],
                "quota_date": state["quota_date"],
                "daily_requests": state["daily_requests"],
                "scheduled_requests": state["scheduled_requests"],
                "pagination_requests": state["pagination_requests"],
                "priority_scheduled_requests": state["priority_scheduled_requests"],
                "priority_next_index": state["priority_next_index"],
                "last_request_at": state["last_request_at"],
                "quota_exceeded": state["quota_exceeded"],
            }, cursor_file)
            cursor_file.flush()
            os.fsync(cursor_file.fileno())
        os.replace(temporary_path, cursor_path)
    except OSError as error:
        raise ValueError(f"Cannot persist YouTube search cursor at {cursor_path}: {error}") from error
    finally:
        if temporary_path and os.path.exists(temporary_path):
            try:
                os.unlink(temporary_path)
            except OSError:
                logger.warning("Could not remove temporary YouTube cursor file %s.", temporary_path)


def _youtube_api_error(response, api_key):
    try:
        payload = response.json()
    except ValueError:
        return ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return ""
    details = error.get("errors", [])
    reasons = [
        str(item.get("reason", "")).strip()
        for item in details
        if isinstance(item, dict) and item.get("reason")
    ] if isinstance(details, list) else []
    reason = ", ".join(dict.fromkeys(reasons))
    message = str(error.get("message") or "").replace(api_key, "[redacted]").strip()
    if any(item.casefold() in {
        "quotaexceeded",
        "dailylimitexceeded",
        "userratelimitexceeded",
        "ratelimitexceeded",
    } for item in reasons):
        label = "YouTube API quota/rate limit reached"
    elif any(item.casefold() in {"keyinvalid", "accessnotconfigured", "iprefererblocked"} for item in reasons):
        label = "YouTube API key or project configuration rejected"
    else:
        label = "YouTube API request rejected"
    context = "; ".join(part for part in (reason, message) if part)
    return f"{label}: {context}" if context else label


def _youtube_quota_status():
    now = datetime.now(timezone.utc)
    reset_at = _youtube_quota_reset_at(now)
    base_searches_per_day = max(
        1,
        YOUTUBE_DAILY_SCHEDULED_BUDGET - YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
    )
    base_rotation_hours = (
        len(YOUTUBE_BASE_SEARCH_PLAN) / base_searches_per_day * 24
    )
    full_rotation_days = max(
        len(YOUTUBE_BASE_SEARCH_PLAN) / base_searches_per_day,
        len(YOUTUBE_PRIORITY_SEARCH_PLAN)
        / max(1, YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET),
    )
    try:
        state = _read_youtube_search_state()
    except ValueError as error:
        logger.error("YouTube quota state is unavailable: %s", error)
        return {
            "status": "unavailable",
            "daily_limit": YOUTUBE_DAILY_REQUEST_BUDGET,
            "used": None,
            "remaining": None,
            "scheduled_limit": YOUTUBE_DAILY_SCHEDULED_BUDGET,
            "scheduled_used": None,
            "scheduled_remaining": None,
            "pagination_reserve": YOUTUBE_DAILY_PAGINATION_RESERVE,
            "pagination_used": None,
            "pagination_remaining": None,
            "pagination_pending": None,
            "queue_position": None,
            "queue_length": len(YOUTUBE_SEARCH_PLAN),
            "base_queue_length": len(YOUTUBE_BASE_SEARCH_PLAN),
            "priority_queue_length": len(YOUTUBE_PRIORITY_SEARCH_PLAN),
            "priority_daily_limit": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
            "priority_daily_used": None,
            "priority_daily_remaining": None,
            "base_searches_per_day": base_searches_per_day,
            "estimated_base_rotation_hours": round(base_rotation_hours, 2),
            "estimated_full_rotation_days": round(full_rotation_days, 2),
            "minimum_interval_seconds": YOUTUBE_SEARCH_INTERVAL_SECONDS,
            "last_request_at": None,
            "next_request_at": None,
            "quota_reset_at": reset_at.isoformat(),
            "error": str(error),
        }

    last_request_at = state["last_request_at"] or None
    next_request_at = now
    if state["last_request_at"]:
        try:
            previous_request = datetime.fromisoformat(state["last_request_at"])
            if previous_request.tzinfo is None:
                previous_request = previous_request.replace(tzinfo=timezone.utc)
            next_request_at = max(
                now,
                previous_request + timedelta(seconds=YOUTUBE_SEARCH_INTERVAL_SECONDS),
            )
        except ValueError:
            next_request_at = now
    pending_pagination = bool(state["page_tokens"] or state["deferred_page_tokens"])
    pagination_available = (
        pending_pagination
        and state["pagination_requests"] < YOUTUBE_DAILY_PAGINATION_RESERVE
    )
    scheduled_budget_blocked = (
        state["scheduled_requests"] >= YOUTUBE_DAILY_SCHEDULED_BUDGET
        and not pagination_available
    )
    if (
        state["quota_exceeded"]
        or state["daily_requests"] >= YOUTUBE_DAILY_REQUEST_BUDGET
        or scheduled_budget_blocked
    ):
        next_request_at = reset_at
    return {
        "status": (
            "quota_exceeded"
            if state["quota_exceeded"]
            else "daily_limit_reached"
            if state["daily_requests"] >= YOUTUBE_DAILY_REQUEST_BUDGET
            else "scheduled_budget_reached"
            if scheduled_budget_blocked
            else "available"
        ),
        "quota_day": state["quota_date"],
        "daily_limit": YOUTUBE_DAILY_REQUEST_BUDGET,
        "used": state["daily_requests"],
        "remaining": max(0, YOUTUBE_DAILY_REQUEST_BUDGET - state["daily_requests"]),
        "scheduled_limit": YOUTUBE_DAILY_SCHEDULED_BUDGET,
        "scheduled_used": state["scheduled_requests"],
        "scheduled_remaining": max(
            0, YOUTUBE_DAILY_SCHEDULED_BUDGET - state["scheduled_requests"]
        ),
        "pagination_reserve": YOUTUBE_DAILY_PAGINATION_RESERVE,
        "pagination_used": state["pagination_requests"],
        "pagination_remaining": max(
            0, YOUTUBE_DAILY_PAGINATION_RESERVE - state["pagination_requests"]
        ),
        "pagination_pending": pending_pagination,
        "queue_position": state["next_index"] + 1,
        "queue_length": len(YOUTUBE_SEARCH_PLAN),
        "base_queue_length": len(YOUTUBE_BASE_SEARCH_PLAN),
        "priority_queue_length": len(YOUTUBE_PRIORITY_SEARCH_PLAN),
        "priority_daily_limit": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
        "priority_daily_used": state["priority_scheduled_requests"],
        "priority_daily_remaining": max(
            0,
            YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET
            - state["priority_scheduled_requests"],
        ),
        "priority_next_search": {
            "location": YOUTUBE_PRIORITY_SEARCH_PLAN[
                state["priority_next_index"]
            ]["priority_location"],
            "equipment_group": YOUTUBE_PRIORITY_SEARCH_PLAN[
                state["priority_next_index"]
            ]["equipment_group"],
        },
        "base_searches_per_day": base_searches_per_day,
        "estimated_base_rotation_hours": round(base_rotation_hours, 2),
        "estimated_full_rotation_days": round(full_rotation_days, 2),
        "minimum_interval_seconds": YOUTUBE_SEARCH_INTERVAL_SECONDS,
        "last_request_at": last_request_at,
        "next_request_at": next_request_at.isoformat(),
        "quota_reset_at": reset_at.isoformat(),
    }


def _request_youtube_source(source, headers):
    api_key = settings.YOUTUBE_DATA_API_KEY
    if not api_key:
        raise SourceFetchError("YOUTUBE_DATA_API_KEY is required for YouTube search.", None)

    with _youtube_search_state_lock():
        search_state = _read_youtube_search_state()
        now = datetime.now(timezone.utc)
        reset_at = _youtube_quota_reset_at(now)
        if search_state["quota_exceeded"]:
            raise SourceFetchError(
                f"YouTube API quota was exceeded; searches resume at {reset_at.isoformat()}.",
                429,
            )
        if search_state["daily_requests"] >= YOUTUBE_DAILY_REQUEST_BUDGET:
            raise SourceFetchError(
                "YouTube Data API daily safety budget reached "
                f"({YOUTUBE_DAILY_REQUEST_BUDGET} search.list requests). "
                f"Requests resume at {reset_at.isoformat()}.",
                429,
            )
        pending_indexes = sorted(
            (int(index) for index in search_state["page_tokens"]),
            key=lambda index: (index < len(YOUTUBE_BASE_SEARCH_PLAN), index),
        )
        priority_due = (
            search_state["priority_scheduled_requests"]
            < YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET
            and search_state["scheduled_requests"]
            < YOUTUBE_DAILY_SCHEDULED_BUDGET
        )
        has_priority_page = any(
            index >= len(YOUTUBE_BASE_SEARCH_PLAN) for index in pending_indexes
        )
        if priority_due and not has_priority_page and pending_indexes:
            search_state["deferred_page_tokens"].extend(
                {
                    "query_index": query_index,
                    "page_token": search_state["page_tokens"][str(query_index)],
                    "window_start": search_state["window_start"],
                    "window_end": search_state["window_end"],
                }
                for query_index in pending_indexes
            )
            search_state["page_tokens"] = {}
            search_state["window_start"] = ""
            search_state["window_end"] = ""
            pending_indexes = []
        if (
            pending_indexes
            and search_state["pagination_requests"] >= YOUTUBE_DAILY_PAGINATION_RESERVE
            and search_state["scheduled_requests"] < YOUTUBE_DAILY_SCHEDULED_BUDGET
        ):
            search_state["deferred_page_tokens"].extend(
                {
                    "query_index": query_index,
                    "page_token": search_state["page_tokens"][str(query_index)],
                    "window_start": search_state["window_start"],
                    "window_end": search_state["window_end"],
                }
                for query_index in pending_indexes
            )
            search_state["page_tokens"] = {}
            search_state["window_start"] = ""
            search_state["window_end"] = ""
            pending_indexes = []
        is_deferred_pagination = (
            not pending_indexes
            and search_state["scheduled_requests"] >= YOUTUBE_DAILY_SCHEDULED_BUDGET
            and bool(search_state["deferred_page_tokens"])
        )
        if (
            (pending_indexes or is_deferred_pagination)
            and search_state["pagination_requests"] >= YOUTUBE_DAILY_PAGINATION_RESERVE
        ):
            raise SourceFetchError(
                "YouTube Data API pagination reserve reached "
                f"({YOUTUBE_DAILY_PAGINATION_RESERVE} search.list requests). "
                f"Requests resume at the next Pacific quota reset.",
                429,
            )
        if (
            not pending_indexes
            and not is_deferred_pagination
            and search_state["scheduled_requests"] >= YOUTUBE_DAILY_SCHEDULED_BUDGET
        ):
            raise SourceFetchError(
                "YouTube Data API scheduled-search budget reached "
                f"({YOUTUBE_DAILY_SCHEDULED_BUDGET} search.list requests); "
                f"the {YOUTUBE_DAILY_PAGINATION_RESERVE}-request pagination reserve is only "
                "available for pending pages. Requests resume at the next Pacific quota reset.",
                429,
            )
        if search_state["last_request_at"]:
            previous_request = datetime.fromisoformat(search_state["last_request_at"])
            if previous_request.tzinfo is None:
                previous_request = previous_request.replace(tzinfo=timezone.utc)
            next_allowed_at = previous_request + timedelta(seconds=source.minimum_interval)
            if now < next_allowed_at:
                raise SourceFetchError(
                    "YouTube search request interval has not elapsed; "
                    f"the next request is available at {next_allowed_at.isoformat()}.",
                    429,
                )

        is_priority_search = (
            priority_due
            and not any(
                index >= len(YOUTUBE_BASE_SEARCH_PLAN)
                for index in pending_indexes
            )
            and not is_deferred_pagination
        )
        is_pagination = bool(pending_indexes) or is_deferred_pagination
        deferred_page = (
            search_state["deferred_page_tokens"][0]
            if is_deferred_pagination
            else None
        )
        query_index = (
            len(YOUTUBE_BASE_SEARCH_PLAN) + search_state["priority_next_index"]
            if is_priority_search
            else pending_indexes[0]
            if pending_indexes
            else deferred_page["query_index"]
            if deferred_page
            else search_state["next_index"]
        )
        search_spec = YOUTUBE_SEARCH_PLAN[query_index]
        if deferred_page:
            window_start = deferred_page["window_start"]
            window_end = deferred_page["window_end"]
        elif pending_indexes:
            window_start = search_state["window_start"]
            window_end = search_state["window_end"]
        else:
            window_start, window_end = _youtube_previous_window()
            search_state["window_start"] = window_start
            search_state["window_end"] = window_end
        if not window_start or not window_end:
            search_state["window_start"], search_state["window_end"] = _youtube_previous_window()
            window_start = search_state["window_start"]
            window_end = search_state["window_end"]
        params = {
            "part": "snippet",
            "type": "video",
            "q": search_spec["query"],
            "maxResults": 50,
            "order": "date",
            "publishedAfter": window_start,
            "publishedBefore": window_end,
            "key": api_key,
        }
        if search_spec["region_code"]:
            params["regionCode"] = search_spec["region_code"]
        if search_spec["relevance_language"]:
            params["relevanceLanguage"] = search_spec["relevance_language"]
        page_token = (
            deferred_page["page_token"]
            if deferred_page
            else search_state["page_tokens"].get(str(query_index), "")
        )
        if page_token:
            params["pageToken"] = page_token

        search_state["daily_requests"] += 1
        if is_pagination:
            search_state["pagination_requests"] += 1
        else:
            search_state["scheduled_requests"] += 1
            if is_priority_search:
                search_state["priority_scheduled_requests"] += 1
                search_state["priority_next_index"] = (
                    search_state["priority_next_index"] + 1
                ) % len(YOUTUBE_PRIORITY_SEARCH_PLAN)
        search_state["last_request_at"] = now.isoformat()
        search_state["quota_date"] = _youtube_quota_day(now).isoformat()
        _persist_youtube_search_state(search_state)

        try:
            response = requests.get(
                source.feed_url,
                params=params,
                headers=headers,
                timeout=(5, 20),
                allow_redirects=True,
            )
        except requests.RequestException as error:
            search_state["last_request_at"] = datetime.now(timezone.utc).isoformat()
            _persist_youtube_search_state(search_state)
            raise SourceFetchError(
                "YouTube Data API request failed before an HTTP response was received "
                f"({type(error).__name__}); the quota safety counter was conservatively advanced.",
                None,
            ) from error
        completed_at = datetime.now(timezone.utc)
        search_state["last_request_at"] = completed_at.isoformat()
        _persist_youtube_search_state(search_state)
        if not response.ok:
            provider_error = _youtube_api_error(response, api_key)
            if provider_error.startswith("YouTube API quota/rate limit reached"):
                search_state["quota_exceeded"] = True
                _persist_youtube_search_state(search_state)
            detail = provider_error or f"YouTube Data API returned HTTP {response.status_code}."
            raise SourceFetchError(detail, response.status_code)
        content_type = response.headers.get("Content-Type", "").lower()
        if "json" not in content_type:
            raise SourceFetchError(
                f"YouTube Data API returned unexpected Content-Type "
                f"{content_type or 'missing'} (HTTP {response.status_code}).",
                response.status_code,
            )
        try:
            articles, received_count = parse_youtube_videos(response.content)
            payload = json.loads(response.content)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
            raise SourceFetchError(
                f"Malformed YouTube Data API response (HTTP {response.status_code}): {error}",
                response.status_code,
            ) from error
        next_page_token = payload.get("nextPageToken", "") if isinstance(payload, dict) else ""
        if deferred_page:
            if next_page_token and next_page_token != page_token:
                deferred_page["page_token"] = next_page_token
            else:
                search_state["deferred_page_tokens"].pop(0)
        elif next_page_token and next_page_token != page_token:
            search_state["page_tokens"][str(query_index)] = next_page_token
        else:
            search_state["page_tokens"].pop(str(query_index), None)
            if query_index < len(YOUTUBE_BASE_SEARCH_PLAN):
                search_state["next_index"] = (
                    query_index + 1
                ) % len(YOUTUBE_BASE_SEARCH_PLAN)
        if search_state["next_index"] == 0 and not search_state["page_tokens"]:
            search_state["window_start"] = ""
            search_state["window_end"] = ""
        _persist_youtube_search_state(search_state)
        return ParsedItems(
            articles,
            received_count=received_count,
            metadata={
                "searches": [{
                    "equipment_group": search_spec["equipment_group"],
                    "incident_type": search_spec["incident_type"],
                    "region_code": search_spec["region_code"],
                    "relevance_language": search_spec["relevance_language"],
                    "priority_location": search_spec.get("priority_location", ""),
                    "published_after": params["publishedAfter"],
                    "published_before": params["publishedBefore"],
                    "query": search_spec["query"],
                }],
                "pagination": {
                    "pages_fetched": 1,
                    "continuation_pending": bool(next_page_token),
                    "page_token_saved_for_query": bool(next_page_token),
                },
                "daily_search_requests": search_state["daily_requests"],
                "daily_request_budget": YOUTUBE_DAILY_REQUEST_BUDGET,
                "daily_scheduled_budget": YOUTUBE_DAILY_SCHEDULED_BUDGET,
                "daily_scheduled_requests": search_state["scheduled_requests"],
                "daily_pagination_reserve": YOUTUBE_DAILY_PAGINATION_RESERVE,
                "daily_pagination_requests": search_state["pagination_requests"],
                "daily_priority_budget": YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET,
                "daily_priority_requests": search_state["priority_scheduled_requests"],
                "daily_requests_remaining": max(
                    0,
                    YOUTUBE_DAILY_REQUEST_BUDGET - search_state["daily_requests"],
                ),
                "last_request_at": search_state["last_request_at"],
                "next_request_at": (
                    completed_at + timedelta(seconds=source.minimum_interval)
                ).isoformat(),
                "quota_reset_at": reset_at.isoformat(),
            },
        ), response, False


def _request_source(source, existing_headers, gdelt_search_specs=None):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/rss+xml,application/atom+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    headers.update(existing_headers)
    endpoint = source.feed_url
    if source.name == "Elevator World - Global News":
        records, response, metadata = collect_elevatorworld_global(
            source,
            headers,
            _robots_policy,
        )
        return ParsedItems(
            records,
            received_count=metadata["pagination"].get(
                "links_discovered",
                len(records),
            ),
            metadata=metadata,
        ), response, False
    if source.method == "gdelt_doc":
        global _last_gdelt_request_at
        if gdelt_search_specs is None:
            if source.query_scope in {"global", "india"}:
                gdelt_search_specs = [{
                    "scope": source.query_scope,
                    "query": build_gdelt_query(source.query_scope),
                    "equipment_group": "all_equipment",
                    "incident_type": "",
                }]
            else:
                gdelt_search_specs = _next_gdelt_search_specs()
        if not gdelt_search_specs:
            raise ValueError("GDELT search batch must contain at least one query.")
        expanded_search_specs = []
        for search_spec in gdelt_search_specs:
            query = str(search_spec.get("query", ""))
            if len(query.encode("utf-8")) <= GDELT_QUERY_MAX_BYTES:
                expanded_search_specs.append(search_spec)
                continue
            query_parts = build_gdelt_query_parts(
                search_spec.get("scope", "global"),
                search_spec.get("equipment_group"),
                search_spec.get("incident_type"),
            )
            expanded_search_specs.extend(
                {
                    **search_spec,
                    "query": query_part,
                    "query_part_index": part_index,
                    "query_part_count": len(query_parts),
                }
                for part_index, query_part in enumerate(query_parts)
            )
        gdelt_search_specs = expanded_search_specs

        articles = []
        received_count = 0
        last_response = None
        query_scopes = []
        query_metadata = []
        pages_fetched = 0
        repeated_pages = 0
        request_attempts = 0
        parser_rejections = {}
        page_received = 0
        cursor_progress = {
            "query_advanced": False,
            "next_start_record": None,
            "repeated_page": False,
        }
        for search_spec in gdelt_search_specs:
            query_scope = search_spec.get("scope", "global")
            query_scopes.append(query_scope)
            query_metadata.append({
                key: search_spec.get(key, "")
                for key in (
                    "scope",
                    "equipment_group",
                    "incident_type",
                    "query",
                    "query_part_index",
                    "query_part_count",
                    "start_datetime",
                    "end_datetime",
                    "timespan",
                    "start_record",
                )
            })
            query_metadata[-1]["query_length_bytes"] = len(
                search_spec.get("query", "").encode("utf-8")
            )
            start_record = search_spec.get("start_record", 1)
            params = {
                "query": search_spec["query"],
                "mode": "ArtList",
                "format": "json",
                "maxrecords": GDELT_PAGE_SIZE,
                "startrecord": start_record,
                "sort": "HybridRel",
            }
            if len(params["query"].encode("utf-8")) > GDELT_QUERY_MAX_BYTES:
                raise ValueError(
                    f"GDELT query exceeds the {GDELT_QUERY_MAX_BYTES}-byte request limit."
                )
            if search_spec.get("start_datetime") and search_spec.get("end_datetime"):
                params["startdatetime"] = search_spec["start_datetime"]
                params["enddatetime"] = search_spec["end_datetime"]
            else:
                params["timespan"] = search_spec.get("timespan", "3m")

            response = None
            last_timeout = None
            for attempt in range(GDELT_TIMEOUT_RETRIES + 1):
                with _gdelt_request_lock:
                    if _last_gdelt_request_at is not None:
                        delay = 5.0 - (time.monotonic() - _last_gdelt_request_at)
                        if delay > 0:
                            time.sleep(delay)
                    _last_gdelt_request_at = time.monotonic()
                    request_attempts += 1
                    try:
                        response = requests.get(
                            endpoint,
                            params=params,
                            headers=headers,
                            timeout=GDELT_REQUEST_TIMEOUT,
                            allow_redirects=True,
                        )
                    except requests.Timeout as error:
                        last_timeout = error
                        response = None
                    except requests.RequestException as error:
                        backoff = _record_gdelt_failure(search_spec, None)
                        raise SourceFetchError(
                            f"GDELT request failed before an HTTP response was received "
                            f"({type(error).__name__}); query remains queued"
                            + (
                                f" until {backoff['backoff_until']}."
                                if backoff else " for the next refresh."
                            ),
                            None,
                            search_spec,
                            response=getattr(error, "response", None),
                        ) from error
                if response is not None:
                    break
                if attempt < GDELT_TIMEOUT_RETRIES:
                    time.sleep(GDELT_RETRY_BACKOFF_SECONDS * (attempt + 1))
            if response is None:
                timeout_detail = str(last_timeout).strip() if last_timeout else ""
                if len(timeout_detail) > 160:
                    timeout_detail = f"{timeout_detail[:157]}..."
                backoff = _record_gdelt_failure(search_spec, None)
                raise SourceFetchError(
                    f"GDELT request timed out after {request_attempts} bounded attempt(s) "
                    f"({type(last_timeout).__name__}"
                    f"{': ' + timeout_detail if timeout_detail else ''}); "
                    f"query remains queued; retry after "
                    f"{backoff['backoff_until'] if backoff else 'the next refresh'}.",
                    None,
                    search_spec,
                ) from last_timeout
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                backoff = _record_gdelt_failure(search_spec, 429, retry_after)
                retry_detail = (
                    f"; Retry-After={retry_after}" if retry_after
                    else ""
                )
                raise SourceFetchError(
                    "GDELT DOC API throttled the query (HTTP 429); "
                    f"query remains queued until "
                    f"{backoff['backoff_until'] if backoff else 'the next refresh'}"
                    f"{retry_detail}.",
                    429,
                    search_spec,
                    response=response,
                )
            try:
                response.raise_for_status()
            except requests.RequestException as error:
                backoff = (
                    _record_gdelt_failure(search_spec, response.status_code)
                    if response.status_code >= 500 else None
                )
                raise SourceFetchError(
                    f"GDELT returned HTTP {response.status_code}; query remains queued"
                    + (
                        f" until {backoff['backoff_until']}."
                        if backoff else " for the next refresh."
                    ),
                    response.status_code,
                    search_spec,
                    response=response,
                ) from error
            try:
                page_articles, page_received = parse_gdelt_articles(response.content, search_spec)
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                content_type = response.headers.get("Content-Type", "missing")
                body_preview = " ".join(response.text[:400].split()) or "<empty body>"
                backoff = _record_gdelt_failure(search_spec, response.status_code)
                raise SourceFetchError(
                    f"Malformed GDELT DOC API response (HTTP {response.status_code}, "
                    f"Content-Type {content_type}): {error}; body starts: {body_preview}; "
                    "query remains queued"
                    + (
                        f" until {backoff['backoff_until']}."
                        if backoff else " for the next refresh."
                    ),
                    response.status_code,
                    search_spec,
                    response=response,
                ) from error

            last_response = response
            pages_fetched += 1
            received_count += page_received
            for reason, count in getattr(page_articles, "rejected_reasons", {}).items():
                parser_rejections[reason] = parser_rejections.get(reason, 0) + count
            articles.extend(page_articles)
            cursor_progress = _commit_gdelt_search(
                search_spec,
                page_received,
                {article["url"] for article in page_articles},
            )
            repeated_pages += int(cursor_progress["repeated_page"])

        return ParsedItems(
            articles,
            received_count=received_count,
            metadata={
                "query_scope": sorted(set(query_scopes)),
                "searches": query_metadata,
                "pagination": {
                    "pages_fetched": pages_fetched,
                    "repeated_pages": repeated_pages,
                    "page_limit_per_refresh": GDELT_MAX_PAGES_PER_REFRESH,
                    "continuation_pending": (
                        bool(last_response)
                        and page_received >= GDELT_PAGE_SIZE
                        and not cursor_progress["query_advanced"]
                    ),
                    "next_start_record": (
                        cursor_progress["next_start_record"] if last_response else None
                    ),
                },
                "request_attempts": request_attempts,
                "parser_rejections": parser_rejections,
            },
        ), last_response, False
    if source.method == "youtube_data_api":
        return _request_youtube_source(source, headers)
    if source.method == "facebook_keyword_discovery":
        if not settings.META_ACCESS_TOKEN:
            raise SourceFetchError("The configured Meta Graph API access token is missing.", None)
        if not settings.META_FACEBOOK_PUBLIC_CONTENT_ACCESS:
            raise SourceFetchError(
                "Page Public Content Access must be approved and enabled for Meta Page Search; "
                "the local environment flag alone does not establish approval.",
                None,
            )
        api_version = settings.META_GRAPH_API_VERSION.strip()
        if not api_version:
            raise SourceFetchError(
                "META_GRAPH_API_VERSION is required for Facebook keyword discovery.",
                None,
            )
        searches = _next_facebook_search_specs()
        records, metadata, response = collect_facebook_keyword_items(
            f"https://graph.facebook.com/{api_version}",
            searches,
            settings.META_ACCESS_TOKEN,
            excluded_page_ids=(settings.META_FACEBOOK_PAGE_ID,),
            page_limit=FACEBOOK_DISCOVERED_PAGES_PER_REFRESH,
        )
        if response is None:
            raise SourceFetchError(
                "Facebook Page Search completed without an API response.",
                None,
            )
        return ParsedItems(
            records,
            received_count=metadata["posts_discovered"] + metadata["videos_discovered"],
            metadata=metadata,
        ), response, False
    if source.method in {"facebook_graph", "facebook_public_pages"}:
        if not settings.META_ACCESS_TOKEN:
            raise SourceFetchError("The configured Meta Graph API access token is missing.", None)
        api_version = settings.META_GRAPH_API_VERSION.strip()
        if not api_version:
            path_parts = urlsplit(source.feed_url).path.strip("/").split("/")
            api_version = path_parts[0] if path_parts and path_parts[0].startswith("v") else ""
        if not api_version:
            raise SourceFetchError("META_GRAPH_API_VERSION is required for Facebook collection.", None)
        base_url = f"https://graph.facebook.com/{api_version}"
        if source.method == "facebook_public_pages":
            page_ids = settings.META_FACEBOOK_PUBLIC_PAGE_IDS
            if not settings.META_FACEBOOK_PUBLIC_CONTENT_ACCESS or not page_ids:
                raise SourceFetchError(
                    "Approved Page Public Content Access and META_FACEBOOK_PUBLIC_PAGE_IDS are required.",
                    None,
                )
        else:
            page_id = source.api_account_id or settings.META_FACEBOOK_PAGE_ID
            if not page_id:
                raise SourceFetchError("META_FACEBOOK_PAGE_ID is required for the authorized Page source.", None)
            page_ids = (page_id,)
        records, metadata, response = collect_facebook_page_items(
            base_url,
            page_ids,
            settings.META_ACCESS_TOKEN,
        )
        if response is None:
            raise SourceFetchError("Facebook collection completed without an API response.", None)
        return ParsedItems(records, received_count=len(records), metadata=metadata), response, False

    if source.method in {"instagram_graph", "instagram_hashtag_graph"}:
        if not settings.META_ACCESS_TOKEN:
            raise SourceFetchError("The configured Meta Graph API access token is missing.", None)
        headers["Authorization"] = f"Bearer {settings.META_ACCESS_TOKEN}"
    if source.method == "instagram_hashtag_graph":
        if source.method == "instagram_hashtag_graph":
            hashtags = tuple(dict.fromkeys(settings.META_INSTAGRAM_HASHTAGS))[:30]
            if not (
                settings.META_INSTAGRAM_PUBLIC_CONTENT_ACCESS
                and settings.META_INSTAGRAM_USER_ID
                and hashtags
            ):
                raise SourceFetchError(
                    "Approved Instagram Public Content Access, an authorized Instagram account, and hashtags are required.",
                    None,
                )
            parsed = []
            received_count = 0
            last_response = None
            for hashtag in hashtags:
                hashtag_response = requests.get(
                    f"{endpoint}/ig_hashtag_search",
                    params={"user_id": settings.META_INSTAGRAM_USER_ID, "q": hashtag},
                    headers=headers,
                    timeout=(5, 15),
                    allow_redirects=True,
                )
                if not hashtag_response.ok:
                    raise SourceFetchError(
                        f"Instagram hashtag search returned HTTP {hashtag_response.status_code}.",
                        hashtag_response.status_code,
                    )
                try:
                    hashtag_data = hashtag_response.json().get("data", [])
                except (ValueError, AttributeError) as error:
                    raise SourceFetchError(
                        "Malformed Instagram hashtag search response.",
                        hashtag_response.status_code,
                    ) from error
                hashtag_id = hashtag_data[0].get("id") if hashtag_data and isinstance(hashtag_data[0], dict) else ""
                if not hashtag_id:
                    last_response = hashtag_response
                    continue
                media_response = requests.get(
                    f"{endpoint}/{hashtag_id}/recent_media",
                    params={
                        "user_id": settings.META_INSTAGRAM_USER_ID,
                        "fields": "id,caption,media_type,media_url,permalink,timestamp,thumbnail_url,username",
                        "limit": 50,
                    },
                    headers=headers,
                    timeout=(5, 15),
                    allow_redirects=True,
                )
                after = ""
                seen_cursors = set()
                while True:
                    if not media_response.ok:
                        raise SourceFetchError(
                            f"Instagram hashtag media request returned HTTP {media_response.status_code}.",
                            media_response.status_code,
                        )
                    hashtag_records = parse_social_records(media_response.content, "instagram")
                    received_count += hashtag_records.received_count
                    for record in hashtag_records:
                        record["equipment_hashtag_match"] = hashtag in {
                            "elevator", "escalator", "travelator", "walkalator",
                            "movingwalk", "movingwalkway", "constructionhoist",
                            "builderhoist", "materialhoist", "personnelhoist",
                        }
                        record["discovery_provider"] = "Instagram Hashtag Search API"
                        record["searched_hashtag"] = hashtag
                    parsed.extend(hashtag_records)
                    last_response = media_response
                    page_payload = json.loads(media_response.content)
                    after = (
                        page_payload.get("paging", {}).get("cursors", {}).get("after", "")
                        if isinstance(page_payload, dict)
                        else ""
                    )
                    if not after or after in seen_cursors:
                        break
                    seen_cursors.add(after)
                    media_response = requests.get(
                        f"{endpoint}/{hashtag_id}/recent_media",
                        params={
                            "user_id": settings.META_INSTAGRAM_USER_ID,
                            "fields": "id,caption,media_type,media_url,permalink,timestamp,thumbnail_url,username",
                            "limit": 50,
                            "after": after,
                        },
                        headers=headers,
                        timeout=(5, 15),
                        allow_redirects=True,
                    )
            if last_response is None:
                raise SourceFetchError("Instagram hashtag search returned no query responses.", None)
            return ParsedItems(
                parsed,
                received_count=received_count,
                metadata={"hashtags_queried": list(hashtags)},
            ), last_response, False

    if source.method == "timesofindia_sitemap":
        return _request_timesofindia_sitemap(source, headers)

    response = requests.get(endpoint, headers=headers, timeout=(5, 15), allow_redirects=True)
    if response.status_code == 304:
        return [], response, True
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "").lower()
    if source.method == "news_sitemap":
        if "xml" not in content_type and not response.content.lstrip().startswith(b"<?xml"):
            raise SourceFetchError(
                f"Unexpected news sitemap content type: {content_type or 'missing'}",
                response.status_code,
            )
        try:
            return parse_news_sitemap(response.content), response, False
        except ElementTree.ParseError as error:
            raise SourceFetchError(
                f"Malformed news sitemap XML: {error}",
                response.status_code,
                response=response,
            ) from error
    if source.method in {"rss", "google_news_rss", "news_sitemap"}:
        if "xml" not in content_type and "rss" not in content_type and not response.content.lstrip().startswith(b"<?xml"):
            raise SourceFetchError(f"Unexpected RSS content type: {content_type or 'missing'}", response.status_code)
        try:
            return parse_rss(response.content, response.url), response, False
        except ElementTree.ParseError as error:
            raise SourceFetchError(
                f"Malformed RSS/Atom XML: {error}",
                response.status_code,
                response=response,
            ) from error
    if source.method == "instagram_graph":
        if "json" not in content_type:
            raise SourceFetchError(f"Unexpected Meta Graph API content type: {content_type or 'missing'}", response.status_code)
        try:
            return parse_social_records(response.content, "instagram"), response, False
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
            raise SourceFetchError(f"Malformed Meta Graph API response: {error}", response.status_code) from error
    if source.method == "elevatorworld_html":
        if "html" not in content_type:
            raise SourceFetchError(f"Unexpected HTML content type: {content_type or 'missing'}", response.status_code)
        return parse_elevatorworld_html(response.text, response.url), response, False
    if source.method == "permitted_public_html":
        if "html" not in content_type:
            raise SourceFetchError(f"Unexpected HTML content type: {content_type or 'missing'}", response.status_code)
        return _parse_html_articles(response.text, response.url), response, False
    if source.method == "cpsc_json":
        if "json" not in content_type:
            raise SourceFetchError(f"Unexpected JSON content type: {content_type or 'missing'}", response.status_code)
        try:
            return parse_cpsc_recalls(response.content), response, False
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise SourceFetchError(f"Malformed CPSC recall JSON: {error}", response.status_code) from error
    raise ValueError(f"Unsupported adapter method: {source.method}")


def _source_snapshot(source):
    with _state_lock:
        return dict(_source_state.get(source.name, {}))


def _is_social_source(source):
    return any(
        term in source.name.casefold() or term in source.method.casefold()
        for term in ("facebook", "instagram")
    )


def _source_status_path():
    return Path(settings.NEWS_CACHE_PATH).with_name("source-status.json")


def _persist_source_state():
    global _last_source_status_persist_error
    status_path = _source_status_path()
    temporary_path = None
    source_by_name = {source.name: source for source in SOURCES}
    with _state_lock:
        status_data = {
            "sources": {
                name: (
                    {
                        key: state[key]
                        for key in ("last_attempt_at", "last_success_at")
                        if state.get(key)
                    }
                    if _is_social_source(source_by_name[name])
                    else state
                )
                for name, state in _source_state.items()
                if name in source_by_name
            },
            "last_refresh_diagnostics": _last_refresh_diagnostics,
            "last_refresh_at": _last_refresh_at.isoformat() if _last_refresh_at else None,
            "last_refresh_started_at": (
                _last_refresh_started_at.isoformat() if _last_refresh_started_at else None
            ),
            "last_refresh_error": _last_refresh_error,
        }
    try:
        status_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=status_path.parent,
            prefix=f".{status_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as status_file:
            temporary_path = status_file.name
            json.dump(status_data, status_file, ensure_ascii=False)
            status_file.flush()
            os.fsync(status_file.fileno())
        os.replace(temporary_path, status_path)
        _last_source_status_persist_error = ""
    except OSError as error:
        _last_source_status_persist_error = (
            f"Could not persist source diagnostics ({type(error).__name__})."
        )
        logger.warning(
            "Source diagnostics persistence failed (%s).",
            type(error).__name__,
        )
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _initialize_source_state():
    global _source_state_loaded, _last_refresh_diagnostics
    global _last_refresh_at, _last_refresh_started_at, _last_refresh_error
    global _last_source_status_persist_error
    with _state_lock:
        for source in SOURCES:
            _source_state.setdefault(source.name, {
                "name": source.name,
                "domain": source.domain or None,
                "endpoint": source.feed_url or None,
                "enabled": bool(source.feed_url),
                "method": source.method,
                "status": source.initial_status,
                "limitation": source.note,
                "last_attempt_at": None,
                "last_success_at": None,
                "last_http_status": None,
                "parsed_successfully": None,
                "discovered_count": 0,
                "eligible_count": 0,
                "error": source.note or "No verified adapter is configured.",
                "diagnostics": {
                    "received_from_source": 0,
                    "parsed": 0,
                    "validated_urls": 0,
                    "relevant": 0,
                    "date_valid_candidates": 0,
                    "relevant_and_date_valid": 0,
                    "rejected_unrelated": 0,
                    "rejected_missing_title": 0,
                    "rejected_invalid_record": 0,
                    "rejected_missing_url": 0,
                    "rejected_invalid_url": 0,
                    "rejected_missing_date": 0,
                    "rejected_future_publication_date": 0,
                    "rejected_outside_retention_window": 0,
                    "duplicates_removed": 0,
                    "accepted_into_cache": 0,
                    "errors": [],
                },
                "rejected_reasons": {},
                "diagnostics_updated_at": None,
                "diagnostics_scope": "no successful fetch yet",
            })
        if _source_state_loaded:
            return
        try:
            persisted = json.loads(_source_status_path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            persisted = {}
        except (OSError, json.JSONDecodeError) as error:
            _last_source_status_persist_error = (
                f"Could not read persisted source diagnostics ({type(error).__name__})."
            )
            logger.warning(
                "Persisted source diagnostics could not be loaded (%s).",
                type(error).__name__,
            )
            persisted = {}
        if isinstance(persisted, dict):
            persisted_sources = persisted.get("sources", {})
            if isinstance(persisted_sources, dict):
                source_by_name = {source.name: source for source in SOURCES}
                for name, state in persisted_sources.items():
                    source = source_by_name.get(name)
                    if source and isinstance(state, dict):
                        if _is_social_source(source):
                            safe_state = {
                                key: value
                                for key, value in state.items()
                                if key in {"last_attempt_at", "last_success_at"}
                                and isinstance(value, str)
                            }
                            _source_state[name].update(safe_state)
                        else:
                            _source_state[name].update(state)
            diagnostics = persisted.get("last_refresh_diagnostics")
            if isinstance(diagnostics, dict):
                _last_refresh_diagnostics = diagnostics
            for key, global_name in (
                ("last_refresh_at", "_last_refresh_at"),
                ("last_refresh_started_at", "_last_refresh_started_at"),
            ):
                value = persisted.get(key)
                if isinstance(value, str):
                    try:
                        parsed_value = datetime.fromisoformat(value)
                    except ValueError:
                        continue
                    if global_name == "_last_refresh_at":
                        _last_refresh_at = parsed_value
                    else:
                        _last_refresh_started_at = parsed_value
            if isinstance(persisted.get("last_refresh_error"), str):
                _last_refresh_error = persisted["last_refresh_error"]
        _source_state_loaded = True


def refresh_sources(force=False, source_names=None, gdelt_search_specs=None):
    global _articles, _last_refresh_at, _last_refresh_started_at, _last_refresh_error
    global _last_refresh_diagnostics
    _initialize_source_state()
    started = _now()
    _last_refresh_started_at = started
    with _state_lock:
        existing_articles = list(_articles)
        translated_fields = (
            "translated_title",
            "translation_source_language",
            "translation_target_language",
            "translation_provider",
        )
        cached_translations = {
            article.get("url"): {
                key: article[key] for key in translated_fields if article.get(key)
            }
            for article in _articles
            if article.get("url") and article.get("translated_title")
        }
    existing_article_keys = {
        (
            urlsplit(article["url"]).scheme.lower(),
            urlsplit(article["url"]).netloc.lower(),
            urlsplit(article["url"]).path.rstrip("/"),
            urlsplit(article["url"]).query,
        )
        for article in existing_articles
        if article.get("url")
    }
    eligible_per_source = {}
    successful_sources = set()
    source_failures = []
    refresh_diagnostics = {
        "run_id": uuid.uuid4().hex,
        "received_from_source": 0,
        "parsed": 0,
        "validated_urls": 0,
        "relevant": 0,
        "date_valid": 0,
        "date_valid_candidates": 0,
        "relevant_and_date_valid": 0,
        "rejected_unrelated": 0,
        "rejected_missing_title": 0,
        "rejected_invalid_record": 0,
        "rejected_missing_url": 0,
        "rejected_invalid_url": 0,
        "rejected_missing_date": 0,
        "rejected_future_publication_date": 0,
        "rejected_outside_retention_window": 0,
        "duplicates_removed": 0,
        "accepted_into_cache": 0,
        "newly_added_to_cache": 0,
        "cache_records_after_refresh": len(existing_articles),
        "not_modified": 0,
        "translation_completed": 0,
        "translation_failed": 0,
        "stage_definitions": {
            "date_valid": (
                "legacy source-specific count; for some collectors it is measured "
                "after relevance and URL checks"
            ),
            "date_valid_candidates": (
                "parsed candidates with a valid source publication date before "
                "relevance filtering"
            ),
            "relevant_and_date_valid": (
                "candidates classified relevant that also have a valid publication date, "
                "before URL validation"
            ),
        },
    }

    allowed_sources = set(source_names) if source_names is not None else None
    active = [
        source for source in SOURCES
        if source.feed_url and (allowed_sources is None or source.name in allowed_sources)
    ]
    with ThreadPoolExecutor(max_workers=min(4, max(len(active), 1))) as executor:
        futures = {}
        for source in active:
            last_attempt_value = _source_snapshot(source).get("last_attempt_at")
            if not force and last_attempt_value:
                try:
                    last_attempt = datetime.fromisoformat(last_attempt_value)
                    elapsed = (started - last_attempt).total_seconds()
                    if elapsed < source.minimum_interval:
                        with _state_lock:
                            skipped = dict(_source_state[source.name])
                            skipped.update({
                                "status": "skipped",
                                "run_id": refresh_diagnostics["run_id"],
                                "skip_reason": (
                                    f"minimum interval {source.minimum_interval}s "
                                    f"not elapsed; {int(source.minimum_interval - elapsed)}s remaining"
                                ),
                                "current_run_attempted": False,
                            })
                            _source_state[source.name] = skipped
                        continue
                except (TypeError, ValueError):
                    pass
            conditional = _conditional_headers.get(source.name, {})
            query_specs = (
                gdelt_search_specs
                if source.method == "gdelt_doc" and gdelt_search_specs is not None
                else None
            )
            if query_specs is None:
                future = executor.submit(_request_source, source, conditional)
            else:
                future = executor.submit(_request_source, source, conditional, query_specs)
            futures[future] = source

        for future in as_completed(futures):
            source = futures[future]
            current = _source_snapshot(source)
            current["last_attempt_at"] = started.isoformat()
            current["run_id"] = refresh_diagnostics["run_id"]
            current["current_run_attempted"] = True
            try:
                raw_articles, response, not_modified = future.result()
                retrieved_at = _now()
                request_evidence = _response_evidence(source, response, retrieved_at)
                if not_modified:
                    successful_sources.add(source.name)
                    refresh_diagnostics["not_modified"] += 1
                    current.update({
                        "status": "operational_with_articles" if current["eligible_count"] else "operational_no_eligible_articles",
                        "last_success_at": retrieved_at.isoformat(),
                        "last_http_status": response.status_code,
                        "parsed_successfully": True,
                        "error": "",
                        "diagnostics": {
                            **current.get("diagnostics", {}),
                            "request": request_evidence,
                            "pages_discovered": 0,
                            "pages_parsed": 0,
                        },
                        "diagnostics_scope": "last parsed fetch; this request returned not modified",
                    })
                    eligible_per_source[source.name] = None
                else:
                    source_metadata = getattr(raw_articles, "metadata", {})
                    elevatorworld_global = (
                        source.name == "Elevator World - Global News"
                    )
                    article_page_extractions = []
                    if source.method in {
                        "rss",
                        "google_news_rss",
                        "news_sitemap",
                        "timesofindia_sitemap",
                    }:
                        raw_articles, article_page_extractions = _enrich_rss_articles(
                            source,
                            raw_articles,
                            max_pages=1 if source.method == "timesofindia_sitemap" else None,
                        )
                    discovered = getattr(raw_articles, "received_count", len(raw_articles))
                    accepted = []
                    candidate_samples = []
                    diagnostics = {
                        "received_from_source": discovered,
                        "parsed": len(raw_articles),
                        "pages_discovered": (
                            getattr(raw_articles, "metadata", {})
                            .get("pagination", {})
                            .get("pages_fetched", 1)
                        ),
                        "pages_parsed": (
                            getattr(raw_articles, "metadata", {})
                            .get("pagination", {})
                            .get("pages_fetched", 1)
                        ),
                        "request": request_evidence,
                        "validated_urls": 0,
                        "relevant": 0,
                        "date_valid": 0,
                        "date_valid_candidates": 0,
                        "relevant_and_date_valid": 0,
                        "date_valid_scope": (
                            "legacy source-specific gate; use date_valid_candidates "
                            "and relevant_and_date_valid for comparable counts"
                        ),
                        "rejected_unrelated": 0,
                        "rejected_missing_title": 0,
                        "rejected_invalid_record": 0,
                        "rejected_missing_url": 0,
                        "rejected_invalid_url": 0,
                        "rejected_missing_date": 0,
                        "rejected_future_publication_date": 0,
                        "rejected_outside_retention_window": 0,
                        "duplicates_removed": 0,
                        "accepted_into_cache": 0,
                        "translation_completed": 0,
                        "translation_failed": 0,
                        "translation_not_needed": 0,
                        "article_page_extractions": [
                            *article_page_extractions,
                            *source_metadata.get("article_page_extractions", []),
                        ],
                        "candidate_samples": candidate_samples,
                        "image_urls_found": sum(bool(item.get("image_url")) for item in raw_articles),
                        "video_urls_found": sum(bool(item.get("video_url")) for item in raw_articles),
                        "media_rendering": "not_observed_by_backend",
                        "errors": [],
                    }
                    diagnostics["errors"].extend(source_metadata.get("errors", []))
                    extraction_records = diagnostics["article_page_extractions"]
                    extraction_attempted = len(extraction_records)
                    extraction_succeeded = sum(
                        1
                        for record in extraction_records
                        if record.get("outcome") == "article_text_extracted"
                        and int(record.get("extracted_characters", 0) or 0) > 0
                    )
                    diagnostics["article_page_extraction_attempted"] = extraction_attempted
                    diagnostics["article_page_extraction_succeeded"] = extraction_succeeded
                    diagnostics["article_page_extraction_failed"] = (
                        extraction_attempted - extraction_succeeded
                    )
                    diagnostics["article_page_extraction_success_rate"] = (
                        round((extraction_succeeded / extraction_attempted) * 100, 1)
                        if extraction_attempted
                        else 0.0
                    )
                    if source_metadata.get("discovery_requests") is not None:
                        diagnostics["discovery_requests"] = source_metadata["discovery_requests"]
                        diagnostics["robots_checks"] = source_metadata.get("robots_checks", [])
                        diagnostics["archive_candidates_discovered"] = source_metadata.get(
                            "archive_candidates_discovered",
                            0,
                        )
                        diagnostics["archive_candidate_extractions"] = source_metadata.get(
                            "archive_candidate_extractions",
                            [],
                        )
                        diagnostics["archive_sitemap_index"] = source_metadata.get(
                            "archive_sitemap_index"
                        )
                        diagnostics["archive_sitemap_count"] = source_metadata.get(
                            "archive_sitemap_count",
                            0,
                        )
                        diagnostics["archive_publication_date_basis"] = source_metadata.get(
                            "archive_publication_date_basis",
                            "",
                        )
                        diagnostics["article_page_candidate_count"] = source_metadata.get(
                            "article_page_candidate_count",
                            0,
                        )
                        diagnostics["article_page_extraction_cursor"] = source_metadata.get(
                            "article_page_extraction_cursor",
                            0,
                        )
                        diagnostics["pages_discovered"] = source_metadata.get(
                            "pages_discovered",
                            diagnostics["pages_discovered"],
                        )
                        diagnostics["pages_parsed"] = source_metadata.get(
                            "pages_parsed",
                            diagnostics["pages_parsed"],
                        )
                    if elevatorworld_global:
                        pagination = source_metadata.get("pagination", {})
                        diagnostics.update({
                            "pagination": pagination,
                            "links_discovered": pagination.get("links_discovered", discovered),
                            "unique_article_urls": pagination.get(
                                "unique_article_urls", len(raw_articles)
                            ),
                            "duplicate_links": pagination.get("duplicate_links", 0),
                            "article_pages_fetched": source_metadata.get(
                                "article_pages_fetched", 0
                            ),
                            "accident_relevant": 0,
                            "classified_by_category": {},
                            "verification_status_counts": {},
                            "date_window": {},
                        })
                        diagnostics["errors"].extend(
                            pagination.get("errors", [])
                        )
                        diagnostics["errors"].extend(
                            extraction
                            for extraction in diagnostics["article_page_extractions"]
                            if str(extraction.get("outcome", "")).startswith(
                                ("article_http_", "article_request_failed")
                            )
                        )

                    def record_candidate_sample(raw, title, decision, reason):
                        sample_text = " ".join(
                            str(raw.get(field) or "")
                            for field in ("title", "summary", "body", "caption")
                        )
                        if (
                            len(candidate_samples) >= 10
                            or not _DIAGNOSTIC_CANDIDATE.search(sample_text)
                        ):
                            return
                        sample = {
                            "title": str(title or "")[:240],
                            "published_at": str(
                                raw.get("published_at") or raw.get("published_on") or ""
                            ),
                            "url": str(raw.get("url") or ""),
                            "text_excerpt": sample_text[:280],
                            "decision": decision,
                            "reason": reason,
                        }
                        if raw.get("_article_page_extraction"):
                            sample["article_page_extraction"] = raw["_article_page_extraction"]
                        candidate_samples.append(sample)

                    rejected_reasons = {}
                    parser_rejections = getattr(
                        raw_articles, "metadata", {}
                    ).get("parser_rejections", {})
                    for reason, count in parser_rejections.items():
                        diagnostic_key = f"rejected_{reason}"
                        if diagnostic_key in diagnostics:
                            diagnostics[diagnostic_key] += count
                        rejected_reasons[reason] = rejected_reasons.get(reason, 0) + count
                    for raw in raw_articles:
                        title = raw.get("title", "")
                        if not isinstance(title, str) or not title.strip():
                            diagnostics["rejected_missing_title"] += 1
                            rejected_reasons["missing_title"] = (
                                rejected_reasons.get("missing_title", 0) + 1
                            )
                            record_candidate_sample(raw, title, "rejected", "missing_title")
                            continue
                        if publication_is_future(raw, retrieved_at):
                            diagnostics["rejected_future_publication_date"] += 1
                            rejected_reasons["future_publication_date"] = (
                                rejected_reasons.get("future_publication_date", 0) + 1
                            )
                            record_candidate_sample(
                                raw,
                                title,
                                "rejected",
                                "future_publication_date",
                            )
                            continue
                        has_reliable_date = None
                        if not elevatorworld_global:
                            has_reliable_date = (
                                parse_published_on(raw.get("published_on")) is not None
                                or parse_published_at(raw.get("published_at")) is not None
                            )
                            if has_reliable_date:
                                diagnostics["date_valid_candidates"] += 1
                        date_result = None
                        if elevatorworld_global:
                            date_result = elevatorworld_date_window(
                                raw,
                                now=retrieved_at,
                            )
                            diagnostics["date_window"] = {
                                "cutoff": date_result["cutoff"],
                                "window_end": date_result["window_end"],
                                "timezone": str(
                                    django_timezone.get_default_timezone()
                                ),
                                "basis": "publisher_reported_publication_date",
                            }
                            if not date_result["valid"]:
                                reason = date_result["reason"]
                                if reason in {
                                    "missing_publication_date",
                                    "invalid_publication_date",
                                    "invalid_publication_timestamp_timezone",
                                }:
                                    diagnostics["rejected_missing_date"] += 1
                                elif reason == "outside_two_month_window":
                                    diagnostics["rejected_outside_retention_window"] += 1
                                rejected_reasons[reason] = (
                                    rejected_reasons.get(reason, 0) + 1
                                )
                                record_candidate_sample(
                                    raw,
                                    title,
                                    "rejected",
                                    reason,
                                )
                                continue
                            diagnostics["date_valid"] += 1
                            diagnostics["date_valid_candidates"] += 1
                        summary = raw.get("summary", "")
                        body_text = str(raw.get("body") or "")
                        relevance_text = " ".join(
                            str(raw.get(field) or "")
                            for field in ("summary", "caption")
                        )
                        channel_name = str(raw.get("channel_name") or raw.get("publisher") or "")
                        relevance_translation = None
                        translation_attempted_for_relevance = False
                        translation_failed_for_relevance = False
                        relevance_title = title
                        if elevatorworld_global:
                            relevance = analyze_elevatorworld_accident(
                                title,
                                summary,
                                raw.get("article_context", ""),
                            )
                        else:
                            relevance_analyzer = (
                                analyze_youtube_video_relevance
                                if source.method == "youtube_data_api"
                                else analyze_vertical_transportation_relevance
                            )
                            relevance = relevance_analyzer(
                                title,
                                relevance_text,
                                channel_name,
                            )
                            if (
                                not relevance["relevant"]
                                and relevance["reason"] in {
                                    "no_approved_equipment_evidence",
                                    "no_incident_or_industry_context",
                                }
                                and needs_translation(
                                    {
                                        "title": title,
                                        "language": raw.get("language", ""),
                                    }
                                )
                            ):
                                translation_attempted_for_relevance = True
                                try:
                                    relevance_translation = translate_article(
                                        {
                                            "title": title,
                                            "summary": relevance_text,
                                            "language": raw.get("language", ""),
                                        }
                                    )
                                except TranslationProviderError as error:
                                    translation_failed_for_relevance = True
                                    diagnostics["translation_failed"] += 1
                                    diagnostics["errors"].append(
                                        f"English translation unavailable: {error}"
                                    )
                                    logger.warning(
                                        "Translation failed while checking relevance for %s: %s",
                                        source.name,
                                        error,
                                    )
                                if relevance_translation:
                                    relevance_title = " ".join(
                                        part
                                        for part in (
                                            title,
                                            relevance_translation.get("translated_title", ""),
                                            relevance_translation.get("translated_summary", ""),
                                        )
                                        if part
                                    )
                                    relevance = relevance_analyzer(
                                        relevance_title,
                                        relevance_text,
                                        channel_name,
                                    )
                            if (
                                not relevance["relevant"]
                                and relevance["reason"] in {
                                    "no_approved_equipment_evidence",
                                    "no_incident_or_industry_context",
                                }
                                and body_text
                            ):
                                if needs_translation(
                                    {
                                        "title": title,
                                        "language": raw.get("language", ""),
                                    }
                                ):
                                    try:
                                        body_translation = translate_article(
                                            {
                                                "title": title,
                                                "summary": " ".join(
                                                    body_text.split()
                                                )[:4000],
                                                "language": raw.get("language", ""),
                                            }
                                        )
                                    except TranslationProviderError:
                                        body_translation = None
                                    if body_translation:
                                        translated_body = body_translation.get(
                                            "translated_summary",
                                            "",
                                        )
                                        if translated_body:
                                            translated_relevance = relevance_analyzer(
                                                " ".join(
                                                    (
                                                        title,
                                                        relevance_translation.get(
                                                            "translated_title", ""
                                                        )
                                                        if relevance_translation
                                                        else "",
                                                        translated_body,
                                                    )
                                                ),
                                                translated_body,
                                                channel_name,
                                            )
                                            if translated_relevance["relevant"]:
                                                relevance = translated_relevance
                                headline_has_equipment = bool(relevance.get("equipment"))
                                for body_sentence in _article_body_sentences(body_text):
                                    if headline_has_equipment:
                                        body_relevance = relevance_analyzer(
                                            relevance_title,
                                            f"{relevance_text} {body_sentence}",
                                            channel_name,
                                        )
                                    else:
                                        body_relevance = relevance_analyzer(
                                            body_sentence,
                                            "",
                                            channel_name,
                                        )
                                    if body_relevance["relevant"]:
                                        relevance = body_relevance
                                        break
                        if not relevance["relevant"]:
                            diagnostics["rejected_unrelated"] += 1
                            reason = relevance["reason"]
                            rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1
                            record_candidate_sample(raw, title, "rejected", reason)
                            continue
                        diagnostics["relevant"] += 1
                        if elevatorworld_global or has_reliable_date:
                            diagnostics["relevant_and_date_valid"] += 1
                        if elevatorworld_global:
                            diagnostics["accident_relevant"] += 1
                        raw_url = (
                            raw.get("canonical_url") or raw.get("url", "")
                            if elevatorworld_global
                            else raw.get("url", "")
                        )
                        publisher_domain = raw.get("publisher_domain") or source.domain
                        if source.method in {"facebook_graph", "facebook_public_pages"}:
                            publisher_domain = "facebook.com"
                        elif source.method in {"instagram_graph", "instagram_hashtag_graph"}:
                            publisher_domain = "instagram.com"
                        elif source.method == "gdelt_doc":
                            article_host = (urlsplit(raw_url).hostname or "").lower().rstrip(".")
                            publisher_domain = str(publisher_domain or "").lower().rstrip(".")
                            if not publisher_domain or not (
                                article_host == publisher_domain
                                or article_host.endswith(f".{publisher_domain}")
                            ):
                                diagnostics["rejected_invalid_url"] += 1
                                rejected_reasons["invalid_url"] = rejected_reasons.get("invalid_url", 0) + 1
                                record_candidate_sample(raw, title, "rejected", "invalid_url")
                                continue
                        url = normalize_article_url(raw_url, publisher_domain, source.feed_url or f"https://{publisher_domain}/")
                        if url is None:
                            reason = "missing_url" if not raw_url else "invalid_url"
                            diagnostics[f"rejected_{reason}"] += 1
                            rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1
                            record_candidate_sample(raw, title, "rejected", reason)
                            continue
                        diagnostics["validated_urls"] += 1
                        if not elevatorworld_global:
                            if not has_reliable_date:
                                diagnostics["rejected_missing_date"] += 1
                                rejected_reasons["missing_date"] = rejected_reasons.get("missing_date", 0) + 1
                                record_candidate_sample(raw, title, "rejected", "missing_date")
                                continue
                            diagnostics["date_valid"] += 1
                        article = validate_article(
                            {**raw, "url": url, "publisher_domain": publisher_domain},
                            source,
                            retrieved_at,
                        )
                        if article is None:
                            diagnostics["rejected_invalid_url"] += 1
                            rejected_reasons["invalid_url"] = rejected_reasons.get("invalid_url", 0) + 1
                            record_candidate_sample(raw, title, "rejected", "invalid_article_record")
                            logger.warning("Rejected invalid article from %s: missing/invalid title, URL, or timezone-aware publication date", source.name)
                            continue
                        article["relevance_status"] = "accepted"
                        article["relevance_evidence"] = relevance["evidence"]
                        if elevatorworld_global:
                            article["verification_status"] = relevance[
                                "verification_status"
                            ]
                            article["image_urls"] = list(dict.fromkeys(
                                normalized
                                for image_url in raw.get("image_urls", [])
                                if (normalized := normalize_media_url(image_url))
                            ))
                            article["incident"] = relevance["incident"]
                            category = article["incident"]["primary_category"]
                            categories = diagnostics["classified_by_category"]
                            categories[category] = categories.get(category, 0) + 1
                            verification_status = relevance["verification_status"]
                            verification_counts = diagnostics[
                                "verification_status_counts"
                            ]
                            verification_counts[verification_status] = (
                                verification_counts.get(verification_status, 0) + 1
                            )
                            if raw.get("language"):
                                article["language"] = raw["language"]
                        incident_arguments = (
                            article["title"],
                            " ".join((article["summary"], str(raw.get("body") or ""))),
                        )
                        if source.method in {
                            "facebook_graph",
                            "facebook_public_pages",
                            "facebook_keyword_discovery",
                        }:
                            article["incident"] = classify_facebook_incident(
                                *incident_arguments,
                                metadata=str(raw.get("channel_name") or raw.get("publisher") or ""),
                            )
                        elif not elevatorworld_global:
                            incident = classify_incident(
                                *incident_arguments,
                                provider_category=raw.get("incident_type", ""),
                                provider_full_text_match=raw.get("full_text_relevance") is True,
                                metadata=str(raw.get("channel_name") or raw.get("publisher") or ""),
                            )
                            if source.method == "timesofindia_sitemap" and raw.get("body"):
                                headline_incident = classify_incident(
                                    article["title"],
                                    article["summary"],
                                    metadata=str(
                                        raw.get("channel_name")
                                        or raw.get("publisher")
                                        or ""
                                    ),
                                )
                                for evidence_key in (
                                    "fatal_evidence",
                                    "trapped_evidence",
                                    "injury_evidence",
                                    "other_accident_evidence",
                                ):
                                    incident[evidence_key] = headline_incident[evidence_key]
                                incident["article_body_used_for_classification"] = True
                            article["incident"] = incident
                        if article["url"] in cached_translations:
                            article.update(cached_translations[article["url"]])
                        elif relevance_translation:
                            article.update(relevance_translation)
                            if not article["language"] and relevance_translation.get(
                                "translation_source_language"
                            ):
                                article["language"] = relevance_translation[
                                    "translation_source_language"
                                ]
                            diagnostics["translation_completed"] += 1
                        elif not translation_attempted_for_relevance:
                            try:
                                translation = translate_article(article)
                            except TranslationProviderError as error:
                                diagnostics["translation_failed"] += 1
                                diagnostics["errors"].append(
                                    f"English translation unavailable: {error}"
                                )
                                logger.warning(
                                    "Translation failed for an article from %s: %s",
                                    source.name,
                                    error,
                                )
                            else:
                                if translation:
                                    article.update(translation)
                                    if not article["language"] and translation.get("translation_source_language"):
                                        article["language"] = translation["translation_source_language"]
                                    diagnostics["translation_completed"] += 1
                                else:
                                    diagnostics["translation_not_needed"] += 1
                        elif not translation_failed_for_relevance:
                            diagnostics["translation_not_needed"] += 1
                        accepted.append(article)
                        record_candidate_sample(raw, title, "eligible", "accepted")
                    if source.method == "gdelt_doc":
                        diagnostics["discovery_provider"] = "GDELT DOC 2.0 full-text search"
                        diagnostics["query_scope"] = getattr(raw_articles, "metadata", {}).get(
                            "query_scope", source.query_scope
                        )
                        diagnostics["searches"] = getattr(raw_articles, "metadata", {}).get(
                            "searches", []
                        )
                        diagnostics["pagination"] = getattr(raw_articles, "metadata", {}).get(
                            "pagination", {}
                        )
                        diagnostics["parser_rejections"] = parser_rejections
                        diagnostics["publishers_seen"] = sorted({
                            str(raw.get("publisher_domain") or "").lower()
                            for raw in raw_articles
                            if raw.get("publisher_domain")
                        })[:100]
                        diagnostics["countries_seen"] = sorted({
                            str(raw.get("country") or "")
                            for raw in raw_articles
                            if raw.get("country")
                        })
                        diagnostics["languages_seen"] = sorted({
                            str(raw.get("language") or "")
                            for raw in raw_articles
                            if raw.get("language")
                        })
                    if source.method == "instagram_hashtag_graph":
                        diagnostics["hashtags_queried"] = getattr(raw_articles, "metadata", {}).get(
                            "hashtags_queried", []
                        )
                    if source.method in {
                        "facebook_graph",
                        "facebook_public_pages",
                        "facebook_keyword_discovery",
                    }:
                        facebook_metadata = getattr(raw_articles, "metadata", {})
                        diagnostics["page_ids_queried"] = facebook_metadata.get("page_ids_queried", [])
                        diagnostics["posts_discovered"] = facebook_metadata.get("posts_discovered", 0)
                        diagnostics["videos_discovered"] = facebook_metadata.get("videos_discovered", 0)
                        diagnostics["pages_discovered"] = facebook_metadata.get("pages_discovered", 0)
                        diagnostics["independent_publishers_discovered"] = facebook_metadata.get(
                            "independent_publishers_discovered", 0
                        )
                        diagnostics["searches"] = facebook_metadata.get(
                            "queries_attempted", []
                        )
                        diagnostics["queries_attempted"] = facebook_metadata.get(
                            "query_count", len(diagnostics["searches"])
                        )
                        diagnostics["reels_discovered"] = facebook_metadata.get("reels_discovered", 0)
                        diagnostics["pagination"] = {
                            "pages_fetched": facebook_metadata.get("pages_fetched", {}),
                            "complete": facebook_metadata.get("pagination_complete", False),
                        }
                        diagnostics["errors"].extend(facebook_metadata.get("connection_errors", []))
                    if source.method == "youtube_data_api":
                        youtube_metadata = getattr(raw_articles, "metadata", {})
                        diagnostics["searches"] = youtube_metadata.get("searches", [])
                        diagnostics["queries_attempted"] = len(diagnostics["searches"])
                        diagnostics["pagination"] = youtube_metadata.get("pagination", {})
                        diagnostics["videos_discovered"] = discovered
                        diagnostics["videos_rejected_unrelated"] = diagnostics["rejected_unrelated"]
                        diagnostics["daily_search_requests"] = youtube_metadata.get(
                            "daily_search_requests", 0
                        )
                        diagnostics["daily_request_budget"] = YOUTUBE_DAILY_REQUEST_BUDGET
                        diagnostics["daily_requests_remaining"] = max(
                            0,
                            YOUTUBE_DAILY_REQUEST_BUDGET
                            - diagnostics["daily_search_requests"],
                        )
                    current_accepted = accepted
                    if source.method == "youtube_data_api":
                        with _state_lock:
                            prior_youtube_videos = [
                                article
                                for article in _articles
                                if article.get("feed_source", article.get("source")) == source.name
                                and article.get("relevance_status") != "rejected"
                            ]
                        accepted = [*prior_youtube_videos, *current_accepted]
                    elif source.method in {
                        "facebook_graph",
                        "facebook_public_pages",
                        "facebook_keyword_discovery",
                    }:
                        facebook_metadata = getattr(raw_articles, "metadata", {})
                        if facebook_metadata.get("connection_errors"):
                            with _state_lock:
                                prior_facebook_articles = [
                                    article
                                    for article in _articles
                                    if article.get("feed_source", article.get("source")) == source.name
                                    and article.get("relevance_status") != "rejected"
                                ]
                            accepted = [*prior_facebook_articles, *current_accepted]
                    successful_sources.add(source.name)
                    deduped = deduplicate_articles(accepted)
                    diagnostics["duplicates_removed"] = max(0, len(accepted) - len(deduped))
                    diagnostics["accepted_into_cache"] = len(deduped)
                    if source.method == "youtube_data_api":
                        diagnostics["videos_relevant"] = len(deduplicate_articles(current_accepted))
                        diagnostics["videos_retained"] = len(deduped)
                    partial_elevatorworld_result = (
                        elevatorworld_global
                        and (
                            not diagnostics["pagination"].get("complete", False)
                            or any(
                                extraction.get("outcome")
                                != "article_page_parsed"
                                for extraction in diagnostics[
                                    "article_page_extractions"
                                ]
                            )
                        )
                    )
                    partial_timesofindia_result = (
                        source.method == "timesofindia_sitemap"
                        and bool(source_metadata.get("errors"))
                    )
                    for key in refresh_diagnostics:
                        if key in diagnostics:
                            refresh_diagnostics[key] += diagnostics[key]
                    current.update({
                        "status": (
                            "partially_operational_with_articles"
                            if (partial_elevatorworld_result or partial_timesofindia_result) and deduped
                            else "partially_operational_no_eligible_articles"
                            if partial_elevatorworld_result or partial_timesofindia_result
                            else "operational_with_articles"
                            if deduped
                            else "operational_no_eligible_articles"
                        ),
                        "last_success_at": retrieved_at.isoformat(),
                        "last_http_status": response.status_code,
                        "parsed_successfully": True,
                        "discovered_count": discovered,
                        "eligible_count": len(deduped),
                        "diagnostics": diagnostics,
                        "rejected_reasons": rejected_reasons,
                        "diagnostics_updated_at": retrieved_at.isoformat(),
                        "diagnostics_scope": "this source's latest parsed response",
                        "error": "",
                    })
                    eligible_per_source[source.name] = deduped
                    _conditional_headers[source.name] = {
                        key: response.headers[key]
                        for key in ("ETag", "Last-Modified")
                        if key in response.headers
                    }
                current["domain"] = source.domain
                current["endpoint"] = source.feed_url or None
                current["enabled"] = bool(source.feed_url)
                current["method"] = source.method
            except (requests.RequestException, ElementTree.ParseError, ValueError, TypeError) as error:
                logger.warning("Source fetch failed for %s: %s", source.name, error)
                current.update({
                    "status": "temporarily_unavailable",
                    "error": str(error)[:500],
                    "last_http_status": getattr(error, "http_status", None)
                    or getattr(getattr(error, "response", None), "status_code", None),
                    "parsed_successfully": False,
                    "diagnostics": {
                        **current.get("diagnostics", {}),
                        "request": (
                            _response_evidence(
                                source,
                                error.response,
                                _now(),
                            )
                            if getattr(error, "response", None) is not None
                            else {
                                "requested_url": _redact_url(source.feed_url),
                                "final_url": "",
                                "request_started_at": started.isoformat(),
                                "response_observed_at": _now().isoformat(),
                                "http_status": getattr(error, "http_status", None),
                                "redirects": [],
                                "content_type": "",
                                "response_bytes": 0,
                                "error": str(error)[:300],
                            }
                        ),
                    },
                    "domain": source.domain,
                    "endpoint": source.feed_url or None,
                    "enabled": bool(source.feed_url),
                    "method": source.method,
                })
                diagnostics = current.get("diagnostics", {})
                diagnostics["errors"] = [str(error)[:300]]
                if source.method == "gdelt_doc":
                    failed_search = getattr(error, "search_metadata", {})
                    diagnostics["query_scope"] = (
                        [failed_search.get("scope", "")]
                        if failed_search
                        else sorted({spec.get("scope", "") for spec in gdelt_search_specs})
                        if gdelt_search_specs
                        else source.query_scope or "rotating"
                    )
                    diagnostics["failed_searches"] = [{
                        key: failed_search.get(key, "")
                        for key in (
                            "scope", "equipment_group", "incident_type", "query",
                            "query_part_index", "query_part_count",
                            "start_datetime", "end_datetime", "timespan",
                        )
                    }] if failed_search else []
                elif source.method == "facebook_keyword_discovery":
                    facebook_metadata = getattr(error, "facebook_search_metadata", {})
                    diagnostics.update({
                        "queries_attempted": facebook_metadata.get("query_count", 0),
                        "searches": facebook_metadata.get("queries_attempted", []),
                        "failed_queries": facebook_metadata.get("connection_errors", []),
                        "pages_discovered": facebook_metadata.get("pages_discovered", 0),
                        "independent_publishers_discovered": facebook_metadata.get(
                            "independent_publishers_discovered", 0
                        ),
                        "posts_discovered": facebook_metadata.get("posts_discovered", 0),
                        "videos_discovered": facebook_metadata.get("videos_discovered", 0),
                        "reels_discovered": facebook_metadata.get("reels_discovered", 0),
                    })
                elif source.method == "timesofindia_sitemap":
                    source_metadata = getattr(error, "search_metadata", {})
                    diagnostics.update({
                        "discovery_requests": source_metadata.get("discovery_requests", []),
                        "robots_checks": source_metadata.get("robots_checks", []),
                        "errors": source_metadata.get("errors", [str(error)[:300]]),
                    })
                current["diagnostics"] = diagnostics
                current["diagnostics_scope"] = (
                    "latest request failed; pipeline counts remain from the last successful parsed response"
                )
                source_failures.append(f"{source.name}: {error}")
            with _state_lock:
                _source_state[source.name] = current

    with _state_lock:
        if successful_sources:
            updated = [
                article
                for articles in eligible_per_source.values()
                if articles is not None
                for article in articles
            ]
            unique_updated = deduplicate_articles(updated)
            refresh_diagnostics["duplicates_removed"] += len(updated) - len(unique_updated)
            refresh_diagnostics["accepted_into_cache"] = len(unique_updated)
            winners_by_url = {}
            for article in updated:
                parsed_url = urlsplit(article["url"])
                key = (parsed_url.scheme.lower(), parsed_url.netloc.lower(), parsed_url.path.rstrip("/"), parsed_url.query)
                previous = winners_by_url.get(key)
                if previous is None or article.get("retrieved_at", "") > previous.get("retrieved_at", ""):
                    winners_by_url[key] = article
            accepted_by_source = {}
            newly_added_by_source = {}
            duplicate_by_source = {}
            for article in updated:
                feed_source = article.get("feed_source", article["source"])
                parsed_url = urlsplit(article["url"])
                key = (parsed_url.scheme.lower(), parsed_url.netloc.lower(), parsed_url.path.rstrip("/"), parsed_url.query)
                if winners_by_url.get(key) is article:
                    accepted_by_source[feed_source] = accepted_by_source.get(feed_source, 0) + 1
                    if key not in existing_article_keys:
                        newly_added_by_source[feed_source] = (
                            newly_added_by_source.get(feed_source, 0) + 1
                        )
                else:
                    duplicate_by_source[feed_source] = duplicate_by_source.get(feed_source, 0) + 1
            _articles = deduplicate_articles(_articles + updated)
            refresh_diagnostics["newly_added_to_cache"] = sum(newly_added_by_source.values())
            refresh_diagnostics["cache_records_after_refresh"] = len(_articles)
            for source_name in eligible_per_source:
                state = _source_state.get(source_name)
                if not state or state.get("diagnostics_scope") != "this source's latest parsed response":
                    continue
                state["diagnostics"]["accepted_into_cache"] = accepted_by_source.get(source_name, 0)
                state["diagnostics"]["newly_added_to_cache"] = newly_added_by_source.get(
                    source_name, 0
                )
                state["diagnostics"]["eligible_after_global_deduplication"] = (
                    accepted_by_source.get(source_name, 0)
                )
                source_duplicates = duplicate_by_source.get(source_name, 0)
                state["diagnostics"]["duplicates_removed"] += source_duplicates
                if source_duplicates:
                    state["rejected_reasons"]["duplicate"] = source_duplicates
            _last_refresh_at = _now()
            _last_refresh_error = "; ".join(source_failures)
        elif source_failures:
            _last_refresh_error = "; ".join(source_failures)
        prune_expired_articles()

    if successful_sources and not _last_cache_persist_error:
        refresh_completed_at = _now()
        try:
            today_articles = filter_articles("today", now=refresh_completed_at)
            digest_result = send_daily_news_digest(
                today_articles,
                refresh_completed_at.astimezone(
                    django_timezone.get_default_timezone()
                ).date(),
            )
            if digest_result not in {"sent", "unchanged", "no_articles", "recipient_not_configured"}:
                logger.warning("Automatic daily news digest was not sent (%s).", digest_result)
        except Exception as error:
            logger.error(
                "Automatic daily news digest failed without interrupting refresh (%s).",
                type(error).__name__,
            )
    result = {
        "attempted_at": started.isoformat(),
        "sources_attempted": len(futures),
        "sources_skipped_for_interval": len(active) - len(futures),
        "sources_succeeded": len(successful_sources),
        "sources_failed": len(source_failures),
        "diagnostics": refresh_diagnostics,
        "article_count": len(_articles),
        "errors": source_failures,
    }
    with _state_lock:
        _last_refresh_diagnostics = dict(refresh_diagnostics)
    _persist_source_state()
    return result


def record_scheduler_heartbeat(timestamp=None):
    global _last_scheduler_heartbeat_at
    heartbeat_at = timestamp or _now()
    _last_scheduler_heartbeat_at = heartbeat_at
    path = _scheduler_heartbeat_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(heartbeat_at.isoformat(), encoding="utf-8")


def _scheduler_heartbeat_path():
    return Path(settings.NEWS_CACHE_PATH).with_name("scheduler-heartbeat.txt")


def _get_scheduler_heartbeat():
    try:
        value = _scheduler_heartbeat_path().read_text(encoding="utf-8").strip()
        heartbeat_at = parse_datetime(value)
        if heartbeat_at is not None:
            return heartbeat_at
    except (OSError, ValueError):
        pass
    return _last_scheduler_heartbeat_at


def _reprocess_cached_articles(articles):
    eligible = []
    rejected = []
    for cached in articles:
        article = dict(cached)
        cached_incident = dict(cached.get("incident") or {})
        cached_evidence = cached.get("relevance_evidence")
        if not isinstance(cached_evidence, list):
            cached_evidence = []
        is_youtube_video = bool(article.get("video_id")) or "youtube" in str(
            article.get("feed_source", article.get("source", ""))
        ).lower()
        relevance_analyzer = (
            analyze_youtube_video_relevance
            if is_youtube_video
            else analyze_vertical_transportation_relevance
        )
        relevance_title = " ".join(
            value
            for value in (
                str(article.get("title") or ""),
                str(article.get("translated_title") or ""),
            )
            if value
        )
        relevance = relevance_analyzer(
            relevance_title,
            article.get("summary", ""),
            article.get("channel_name") or article.get("source", ""),
        )
        facebook_source = str(
            article.get("feed_source", article.get("source", ""))
        ).casefold().startswith("facebook -")
        classifier = classify_facebook_incident if facebook_source else classify_incident
        article["incident"] = classifier(
            article.get("title", ""),
            article.get("summary", ""),
            metadata=article.get("channel_name", ""),
        )
        source_name = str(
            article.get("feed_source", article.get("source", ""))
        )
        source_specific_incident = (
            source_name == "Elevator World - Global News"
            and cached.get("relevance_status") == "accepted"
            and cached_incident.get("classification_basis")
            == "elevatorworld_publisher_report"
            and cached_incident.get("primary_category")
            in {"fatal", "trapped_rescue", "injuries", "other_accident"}
            and any(
                isinstance(evidence, str)
                and evidence.startswith("approved_equipment:")
                for evidence in cached_evidence
            )
            and any(
                isinstance(evidence, str)
                and evidence.startswith("publisher_reported_incident:")
                for evidence in cached_evidence
            )
        )
        if source_specific_incident:
            article["incident"] = cached_incident
            article["relevance_status"] = "accepted"
            article["relevance_rejection_reason"] = ""
            article["relevance_evidence"] = cached_evidence
            eligible.append(article)
            continue
        if not relevance["relevant"]:
            outcome_fields = ("fatal", "trapped_rescue", "injuries", "other_accident")
            cached_incident_text = " ".join(
                str(cached_incident.get(field) or "")
                for field in (
                    "fatal_evidence",
                    "trapped_evidence",
                    "injury_evidence",
                    "other_accident_evidence",
                )
            )
            cached_text_relevance = relevance_analyzer(
                relevance_title,
                f"{article.get('summary', '')} {cached_incident_text}",
                article.get("channel_name") or article.get("source", ""),
            )
            cached_industry_project = (
                cached_incident.get("primary_category") == "industry_news"
                and _CACHED_INFRASTRUCTURE_PROJECT.search(
                    f"{relevance_title} {article.get('summary', '')}"
                )
                and any(
                    isinstance(evidence, str) and evidence.startswith("approved_equipment:")
                    for evidence in cached_evidence
                )
                and any(
                    isinstance(evidence, str)
                    and evidence.startswith("incident_or_industry_context:")
                    for evidence in cached_evidence
                )
            )
            preserve_cached_evidence = (
                cached.get("relevance_status") == "accepted"
                and relevance.get("reason") in {
                    "no_approved_equipment_evidence",
                    "no_incident_or_industry_context",
                }
                and cached_incident.get("primary_category") in {
                    "fatal", "trapped_rescue", "injuries", "other_accident", "industry_news",
                }
                and (
                    any(cached_incident.get(field) for field in outcome_fields)
                    or cached_incident.get("primary_category") == "industry_news"
                )
                and any(
                    isinstance(evidence, str) and evidence.startswith("approved_equipment:")
                    for evidence in cached_evidence
                )
                and any(
                    isinstance(evidence, str)
                    and evidence.startswith("incident_or_industry_context:")
                    for evidence in cached_evidence
                )
                and (cached_text_relevance["relevant"] or cached_industry_project)
            )
            if preserve_cached_evidence:
                article["incident"] = cached_incident
                article["relevance_status"] = "accepted"
                article["relevance_rejection_reason"] = ""
                article["relevance_evidence"] = cached_evidence
                eligible.append(article)
                continue
            article["relevance_status"] = "rejected"
            article["relevance_rejection_reason"] = relevance["reason"]
            article["relevance_evidence"] = []
            rejected.append(article)
            continue
        article["relevance_status"] = "accepted"
        article["relevance_rejection_reason"] = ""
        article["relevance_evidence"] = relevance["evidence"]
        eligible.append(article)
    return deduplicate_articles(eligible) + rejected


def get_articles():
    with _state_lock:
        return [
            dict(article)
            for article in _articles
            if article.get("relevance_status") != "rejected"
        ]


def prune_expired_articles(now=None, persist=True):
    global _articles, _last_retention_metrics
    reference = now or _now()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    local_now = reference.astimezone(django_timezone.get_default_timezone())
    cutoff = (local_now - relativedelta(months=2)).date()

    with _state_lock:
        retained = []
        removed = 0
        unknown = 0
        for article in _articles:
            published_day = None
            for field in ("published_on", "published_at", "source_seen_at"):
                value = str(article.get(field) or "").strip()
                if not value:
                    continue
                try:
                    if field == "published_on":
                        published_day = date.fromisoformat(value)
                    else:
                        parsed = datetime.fromisoformat(value)
                        if parsed.tzinfo is not None:
                            published_day = parsed.astimezone(
                                django_timezone.get_default_timezone()
                            ).date()
                        else:
                            continue
                    if published_day:
                        break
                except (TypeError, ValueError):
                    continue
            if published_day is None:
                unknown += 1
                retained.append(article)
                continue
            if published_day < cutoff:
                removed += 1
                continue
            retained.append(article)
        _articles = retained
    if persist:
        _persist_article_cache()
    retention_metrics = {
        "cutoff": cutoff.isoformat(),
        "removed": removed,
        "retained": len(retained),
        "unknown_dates_preserved": unknown,
    }
    _last_retention_metrics = dict(retention_metrics)
    return retained


def get_runtime_status():
    _initialize_source_state()
    now = _now()
    last_success_age = (now - _last_refresh_at).total_seconds() if _last_refresh_at else None
    heartbeat_at = _get_scheduler_heartbeat()
    heartbeat_age = (now - heartbeat_at).total_seconds() if heartbeat_at else None
    running_window = max(settings.NEWS_REFRESH_INTERVAL_SECONDS * 1.5, 60)
    publisher_records = {}
    cached_publisher_records = {}
    eligible_articles = get_articles()
    for article in eligible_articles:
        feed_source = str(article.get("feed_source", article.get("source", "")))
        social_source = feed_source.casefold().startswith(("facebook -", "instagram -"))
        domain = (urlsplit(article.get("url", "")).hostname or "").lower().rstrip(".")
        if not domain:
            continue
        if not social_source:
            cached_record = cached_publisher_records.setdefault(domain, {
                "domain": domain,
                "article_count": 0,
                "sources": set(),
            })
            cached_record["article_count"] += 1
            cached_record["sources"].add(feed_source)
        if not feed_source.startswith("GDELT "):
            continue
        record = publisher_records.setdefault(domain, {
            "domain": domain,
            "article_count": 0,
            "first_seen_at": "",
            "last_seen_at": "",
            "countries": set(),
            "languages": set(),
        })
        record["article_count"] += 1
        retrieved_at = article.get("retrieved_at", "")
        record["first_seen_at"] = min(record["first_seen_at"], retrieved_at) if record["first_seen_at"] else retrieved_at
        record["last_seen_at"] = max(record["last_seen_at"], retrieved_at)
        if article.get("country"):
            record["countries"].add(article["country"])
        if article.get("language"):
            record["languages"].add(article["language"])
    discovered_publishers = [
        {
            **record,
            "countries": sorted(record["countries"]),
            "languages": sorted(record["languages"]),
            "discovered_via": "GDELT full-text article result",
            "verification_status": "aggregator_observed; publisher feed not independently verified",
        }
        for record in publisher_records.values()
    ]
    discovered_publishers.sort(key=lambda item: (-item["article_count"], item["domain"]))
    cached_publishers = [
        {
            **record,
            "sources": sorted(record["sources"]),
        }
        for record in cached_publisher_records.values()
    ]
    cached_publishers.sort(key=lambda item: (-item["article_count"], item["domain"]))
    return {
        "scheduler": {
            "running": heartbeat_age is not None and heartbeat_age <= running_window,
            "heartbeat_valid_for_seconds": running_window,
            "refresh_interval_seconds": settings.NEWS_REFRESH_INTERVAL_SECONDS,
            "last_refresh_at": _last_refresh_at.isoformat() if _last_refresh_at else None,
            "last_refresh_started_at": _last_refresh_started_at.isoformat() if _last_refresh_started_at else None,
            "last_heartbeat_at": heartbeat_at.isoformat() if heartbeat_at else None,
            "cache_age_seconds": last_success_age,
            "last_refresh_error": _last_refresh_error,
            "cache_persist_error": _last_cache_persist_error,
            "source_status_persist_error": _last_source_status_persist_error,
        },
        "translation": {
            "provider": "Google Translate via deep-translator",
            "configured": True,
            "status": "no_credentials_required",
            "required_credentials": [],
            "metrics": get_translation_metrics(),
        },
        "youtube_quota": _youtube_quota_status(),
        "cache_eligible_article_count": len(eligible_articles),
        "retention": dict(_last_retention_metrics),
        "last_refresh_diagnostics": dict(_last_refresh_diagnostics),
        "discovered_publishers": discovered_publishers,
        "cached_publishers": cached_publishers,
        "sources": [_source_snapshot(source) for source in SOURCES],
    }


def filter_articles(date_filter="today", now=None, priority="all"):
    if date_filter not in {"today", "yesterday", "previous", "all"}:
        raise ValueError("date_filter must be today, yesterday, previous, or all.")
    if priority not in {"all", "fatal", "trapped_rescue", "injuries", "other_accident", "industry_news"}:
        raise ValueError("priority must be all, fatal, trapped_rescue, injuries, other_accident, or industry_news.")
    now = now or _now()
    local_now = now.astimezone(django_timezone.get_default_timezone())
    today = local_now.date()
    yesterday = today - timedelta(days=1)
    previous_window_start = (local_now - relativedelta(months=2)).date()
    results = []
    for article in get_articles():
        incident = article.get("incident") or {}
        categories = incident.get("categories") or []
        if not categories:
            if incident.get("primary_category"):
                categories = [incident["primary_category"]]
            else:
                categories = [
                    category
                    for category, present in (
                        ("fatal", incident.get("fatal")),
                        ("trapped_rescue", incident.get("trapped_rescue")),
                        ("injuries", incident.get("injuries")),
                        ("other_accident", incident.get("other_accident")),
                    )
                    if present
                ]
                if not categories:
                    old_classification = incident.get("classification")
                    categories = [old_classification] if old_classification in {
                        "fatal", "trapped_rescue", "injuries", "other_accident",
                    } else ["industry_news"]
        if priority != "all" and priority not in categories:
            continue
        published_day = None
        if article.get("published_at"):
            try:
                published = datetime.fromisoformat(article["published_at"])
                if published.tzinfo is not None:
                    published_day = published.astimezone(
                        django_timezone.get_default_timezone()
                    ).date()
            except (TypeError, ValueError):
                pass
        if published_day is None and article.get("published_on"):
            try:
                published_day = date.fromisoformat(article["published_on"])
            except (TypeError, ValueError):
                pass
        if published_day is None:
            continue
        if date_filter == "today" and published_day != today:
            continue
        if date_filter == "yesterday" and published_day != yesterday:
            continue
        if date_filter == "previous":
            if published_day >= today:
                continue

            if published_day < yesterday:
                if published_day < previous_window_start:
                    continue
            else:
                continue
        results.append(article)
    priority_order = {
        "fatal": 0,
        "injuries": 1,
        "trapped_rescue": 2,
        "other_accident": 3,
        "industry_news": 4,
        "unconfirmed": 4,
        "fatal_and_injuries": 0,
    }
    results.sort(
        key=lambda item: item.get("published_at")
        or (f"{item['published_on']}T00:00:00+00:00" if item.get("published_on") else ""),
        reverse=True,
    )
    results.sort(
        key=lambda item: priority_order.get(
            (item.get("incident") or {}).get("primary_category")
            or (item.get("incident") or {}).get("classification", "industry_news"),
            4,
        )
    )
    return results


def _persist_article_cache():
    global _last_cache_persist_error
    try:
        save_articles(
            settings.NEWS_CACHE_PATH,
            [dict(article) for article in _articles],
            _last_refresh_at.isoformat() if _last_refresh_at else None,
        )
        _last_cache_persist_error = ""
    except (OSError, TypeError, ValueError) as error:
        _last_cache_persist_error = str(error)[:500]
        logger.exception("Could not persist the news article cache.")


def _restore_article_cache():
    global _articles, _last_cache_persist_error, _last_refresh_at
    try:
        cache = load_cache(settings.NEWS_CACHE_PATH)
        _articles = cache["articles"]
        refresh_timestamp = cache.get("last_refresh_at")
        if refresh_timestamp:
            _last_refresh_at = datetime.fromisoformat(refresh_timestamp)
            if _last_refresh_at.tzinfo is None:
                raise ValueError("Persisted cache refresh timestamp is missing timezone information.")
        _articles = _reprocess_cached_articles(_articles)
        prune_expired_articles(persist=False)
        _persist_article_cache()
    except (OSError, ValueError) as error:
        _articles = []
        _last_refresh_at = None
        _last_cache_persist_error = str(error)[:500]
        logger.exception("Could not restore the persisted news article cache.")


_restore_article_cache()
