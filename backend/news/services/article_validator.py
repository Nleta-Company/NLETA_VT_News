import re
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from dateutil import parser as date_parser
from django.utils import timezone as django_timezone

from news.services.source_registry import SOURCES

TRACKING_KEYS = {"fbclid", "gclid", "dclid", "mc_cid", "mc_eid"}
GENERIC_PATHS = {"", "/", "/news", "/news/", "/india", "/india/", "/latest", "/latest-news"}


def parse_published_at(value):
    if not value:
        return None
    try:
        parsed = date_parser.parse(str(value))
    except (ValueError, TypeError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def parse_published_on(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def publication_is_future(raw: dict, retrieved_at: datetime) -> bool:
    published_on = parse_published_on(raw.get("published_on"))
    if published_on is not None:
        reference = retrieved_at
        if reference.tzinfo is None:
            reference = django_timezone.make_aware(reference)
        if published_on > reference.astimezone(django_timezone.get_default_timezone()).date():
            return True

    published_at = parse_published_at(raw.get("published_at"))
    if published_at is None:
        return False
    reference = retrieved_at
    if reference.tzinfo is None:
        reference = django_timezone.make_aware(reference)
    # Allow up to 6-hour clock skew: some Indian publishers (e.g. Dainik Bhaskar)
    # label IST timestamps as UTC in their sitemaps, making articles appear ~5.5 h
    # ahead of wall-clock UTC.  A 6-hour window admits those without accepting
    # genuinely future-dated content (e.g. scheduled embargoed articles > 6 h out).
    return published_at > reference + timedelta(hours=6)


def normalize_article_url(url: str, source_domain: str, base_url: str = "") -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    absolute = urljoin(base_url, url.strip())
    parsed = urlsplit(absolute)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower().rstrip(".")
    expected = source_domain.lower().rstrip(".")
    if not expected or not (host == expected or host.endswith(f".{expected}")):
        return None
    if parsed.username or parsed.password:
        return None
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path.lower() in GENERIC_PATHS or path.lower().startswith(("/category/", "/tag/", "/search/")):
        return None
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_KEYS and not key.lower().startswith("utm_")
    ]
    normalized = urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path or "/", urlencode(query), ""))
    return normalized


def normalize_media_url(url):
    if not isinstance(url, str) or not url.strip():
        return ""
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, ""))


def validate_article(raw: dict, source, retrieved_at: datetime) -> dict | None:
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    if publication_is_future(raw, retrieved_at):
        return None
    published_on_value = raw.get("published_on")
    if published_on_value:
        published_date = parse_published_on(published_on_value)
        if published_date is None:
            return None
        published_on = published_date.isoformat()
        published_at_value = None
        if raw.get("published_at"):
            parsed_at = parse_published_at(raw.get("published_at"))
            if parsed_at:
                published_at_value = parsed_at.isoformat()
    else:
        published_at = parse_published_at(raw.get("published_at"))
        if published_at is None:
            return None
        published_at_value = published_at.isoformat()
        published_on = published_at.astimezone(django_timezone.get_default_timezone()).date().isoformat()
    source_seen_at = parse_published_at(raw.get("source_seen_at"))
    source_domain = raw.get("publisher_domain") or source.domain
    url = normalize_article_url(raw.get("url", ""), source_domain, source.feed_url or f"https://{source_domain}/")
    if url is None:
        return None
    summary = raw.get("summary")
    article = {
        "source": raw.get("publisher") or source.name,
        "feed_source": source.name,
        "title": title.strip(),
        "url": url,
        "published_at": published_at_value,
        "published_on": published_on,
        "source_seen_at": source_seen_at.isoformat() if source_seen_at else None,
        "date_basis": str(raw.get("date_basis") or "publisher_reported"),
        "summary": summary.strip() if isinstance(summary, str) and summary.strip() else "",
        "body": str(raw.get("body") or "").strip(),
        "retrieved_at": retrieved_at.isoformat(),
        "image_url": normalize_media_url(raw.get("image_url") or raw.get("thumbnail") or raw.get("image") or ""),
        "video_url": normalize_media_url(raw.get("video_url") or raw.get("video") or ""),
        "video_type": raw.get("video_type") or "",
        "video_id": str(raw.get("video_id") or "").strip(),
        "channel_name": str(raw.get("channel_name") or "").strip(),
        "language": str(raw.get("language") or "").strip(),
        "country": str(raw.get("country") or "").strip(),
        "location": str(raw.get("location") or "").strip(),
        "discovery_provider": str(raw.get("discovery_provider") or "").strip(),
        "incident": raw.get("incident") or {},
    }
    return article


def source_for_name(name):
    return next((source for source in SOURCES if source.name == name), None)
