import re
from datetime import date
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from news.services.relevance import analyze_vertical_transportation_relevance


_TRACKING_PARAMETERS = {
    "fbclid", "gclid", "dclid", "mc_cid", "mc_eid", "ref", "source",
}
_STOP_WORDS = {
    "about", "after", "again", "amid", "and", "are", "around", "at", "before",
    "being", "between", "but", "by", "during", "for", "from", "has", "have",
    "into", "its", "near", "new", "not", "off", "one", "onto", "over", "said",
    "says", "that", "the", "their", "them", "there", "these", "this", "through",
    "under", "was", "were", "while", "with", "worker", "workers", "man", "woman",
    "people", "person", "passenger", "passengers", "lift", "lifts", "elevator",
    "elevators", "escalator", "escalators", "travelator", "travelators", "walkway",
    "walkways", "hoist", "fatal", "died", "dies", "death", "killed", "injured",
    "injury", "trapped", "rescued", "rescue", "accident", "incident", "report",
    "news", "video", "shorts",     "installation", "installed", "electrocuted", "building", "floor", "centre",
    "center", "hospital", "station", "school", "road", "area", "city", "town",
    "district", "state", "reportedly", "according",
    "maintenance", "operation", "project",
}


def _canonical_url(article):
    video_id = str(article.get("video_id") or "").strip()
    if video_id:
        return f"youtube-video:{video_id}"
    parsed = urlsplit(str(article.get("url") or ""))
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not host:
        return ""
    path = parsed.path.rstrip("/")
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() not in _TRACKING_PARAMETERS
        and not key.casefold().startswith("utm_")
    )
    return urlunsplit((parsed.scheme.lower(), host, path, urlencode(query), ""))


def _article_text(article):
    return " ".join(
        str(article.get(field) or "")
        for field in ("title", "summary", "channel_name")
    )


def _detail_tokens(article):
    return {
        token.casefold()
        for token in re.findall(r"[^\W_]{4,}", _article_text(article), flags=re.UNICODE)
        if token.casefold() not in _STOP_WORDS
    }


def _same_incident(left, right):
    if _canonical_url(left) and _canonical_url(left) == _canonical_url(right):
        return True

    left_date = left.get("published_on")
    right_date = right.get("published_on")
    try:
        date_distance = abs((date.fromisoformat(left_date) - date.fromisoformat(right_date)).days)
    except (TypeError, ValueError):
        return False
    if date_distance > 3:
        return False
    left_country = str(left.get("country") or "").strip().casefold()
    right_country = str(right.get("country") or "").strip().casefold()
    if left_country and right_country and left_country != right_country:
        return False

    left_location = str(left.get("location") or "").strip().casefold()
    right_location = str(right.get("location") or "").strip().casefold()
    if left_location and right_location and left_location != right_location:
        return False
    left_groups = set(analyze_vertical_transportation_relevance(
        left.get("title", ""), left.get("summary", "")
    )["equipment"])
    right_groups = set(analyze_vertical_transportation_relevance(
        right.get("title", ""), right.get("summary", "")
    )["equipment"])
    if not left_groups or not left_groups.intersection(right_groups):
        return False

    left_title = " ".join(re.findall(r"[^\W_]+", str(left.get("title") or "").casefold(), re.UNICODE))
    right_title = " ".join(re.findall(r"[^\W_]+", str(right.get("title") or "").casefold(), re.UNICODE))
    title_similarity = SequenceMatcher(None, left_title, right_title).ratio()
    shared_details = _detail_tokens(left).intersection(_detail_tokens(right))
    same_location = bool(left_location and left_location == right_location)
    if same_location and date_distance <= 3 and len(shared_details) >= 3:
        return True
    if date_distance == 0 and len(shared_details) >= 2 and title_similarity >= 0.45:
        return True
    return date_distance > 0 and title_similarity >= 0.9 and len(shared_details) >= 2


def _source_reference(article):
    fields = (
        "source", "feed_source", "title", "url", "published_on", "language",
        "country", "location", "summary", "image_url", "video_url", "video_type",
        "video_id", "channel_name",
    )
    return {key: article[key] for key in fields if article.get(key)}


def _coverage(article):
    references = article.get("related_sources")
    if isinstance(references, list) and references:
        return references
    return [_source_reference(article)]


def _representative_score(article):
    is_video_platform = bool(article.get("video_id")) or "youtube" in str(
        article.get("feed_source", "")
    ).casefold()
    return (
        not is_video_platform,
        bool(article.get("summary")),
        bool(article.get("image_url")),
        len((article.get("incident") or {}).get("fatal_evidence", []))
        + len((article.get("incident") or {}).get("trapped_evidence", []))
        + len((article.get("incident") or {}).get("injury_evidence", [])),
        len(str(article.get("title") or "")),
        str(article.get("retrieved_at") or ""),
    )


def deduplicate_articles(articles):
    groups = []
    for article in articles:
        match = next(
            (group for group in groups if _same_incident(group[0], article)),
            None,
        )
        if match is None:
            groups.append([article])
        else:
            match.append(article)

    consolidated = []
    for group in groups:
        representative = dict(max(group, key=_representative_score))
        coverage = {}
        for article in group:
            for reference in _coverage(article):
                key = _canonical_url(reference)
                if key:
                    coverage[key] = reference
        if len(coverage) > 1:
            representative["related_sources"] = list(coverage.values())
        else:
            representative.pop("related_sources", None)
        consolidated.append(representative)
    return consolidated
