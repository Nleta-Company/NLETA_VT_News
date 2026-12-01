import json
import re
import time
from datetime import date, datetime, timezone
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from bs4.element import Tag
from dateutil.relativedelta import relativedelta
from django.utils import timezone as django_timezone

from news.services.incident_classifier import classify_incident
from news.services.relevance import analyze_vertical_transportation_relevance


ELEVATORWORLD_MAX_ARCHIVE_PAGES = 20
ELEVATORWORLD_MAX_WORDPRESS_API_PAGES = 20
ELEVATORWORLD_MAX_ARTICLE_PAGES = 40
ELEVATORWORLD_REQUEST_DELAY_SECONDS = 1.0
ELEVATORWORLD_ARCHIVE_REQUEST_TIMEOUT = (5, 15)
ELEVATORWORLD_ARTICLE_REQUEST_TIMEOUT = (5, 12)
ELEVATORWORLD_WORDPRESS_API_URL = (
    "https://elevatorworld.com/wp-json/wp/v2/posts"
)

_ACCIDENT_EVENT = re.compile(
    r"\b(?:accident|incident|malfunction(?:ed|s)?|breakdown|failure|failed|"
    r"near[-\s]?miss(?:es)?|stoppage|stopped suddenly|sudden stop|"
    r"out of service|down for repairs|out of order|service outage|service disruption|"
    r"trapped|entrapped|stranded|stuck|rescued|rescue|evacuated|"
    r"injur(?:y|ies|ed)|hospitali[sz]ed|wounded|fracture|broken leg|"
    r"died|death|dead|killed|fatal(?:ity|ities)?|deceased|"
    r"(?:fell|falls|falling)\s+(?:from|into|through|onto|off|down|after)|"
    r"fall from|plunged|dropped|collapsed|collapse|"
    r"cable snapped|snapped cable|caught in|crushed|electrocut(?:ed|ion))\b",
    re.IGNORECASE,
)
_PRELIMINARY_REPORT = re.compile(
    r"\b(?:preliminary|developing|unverified|unconfirmed|alleged(?:ly)?|"
    r"reportedly|early reports?|initial reports?|authorities? investigating|"
    r"under investigation|investigation is ongoing|not yet confirmed)\b",
    re.IGNORECASE,
)
_AUTHORITY_CONFIRMATION = re.compile(
    r"\b(?:(?:police|officials?|authorities|investigators?)\s+confirmed|"
    r"officially confirmed|confirmed by (?:police|officials?|authorities))\b",
    re.IGNORECASE,
)
_FATAL_REPORT = re.compile(
    r"\b(?:death|died|dead|killed|fatal(?:ity|ies)?|deceased|decapitat(?:ed|ion))\b",
    re.IGNORECASE,
)
_INJURY_REPORT = re.compile(
    r"\b(?:injur(?:y|ies|ed)|hospitali[sz]ed|wounded|fracture|broken leg|"
    r"burns?|crushed|electrocut(?:ed|ion))\b",
    re.IGNORECASE,
)
_TRAPPED_REPORT = re.compile(
    r"\b(?:trapped|entrapped|stranded|stuck|rescued|rescue|evacuated|freed)\b",
    re.IGNORECASE,
)
_OTHER_ACCIDENT_REPORT = re.compile(
    r"\b(?:accident|incident|malfunction(?:ed|s)?|breakdown|failure|failed|"
    r"near[-\s]?miss(?:es)?|stoppage|stopped suddenly|sudden stop|"
    r"out of service|down for repairs|out of order|service outage|service disruption|"
    r"(?:fell|falls|falling)\s+(?:from|into|through|onto|off|down|after)|"
    r"fall from|plunged|dropped|collapsed|collapse|"
    r"cable snapped|snapped cable|caught in)\b",
    re.IGNORECASE,
)
_SERVICE_OUTAGE_REPORT = re.compile(
    r"\b(?:out of service|down for repairs|out of order|"
    r"service outage|service disruption|closed for repairs)\b",
    re.IGNORECASE,
)
_NON_EVENT_HYPOTHETICAL = re.compile(
    r"\b(?:could|would|might|may)\s+(?:cause|lead to|result in)\b|"
    r"\b(?:risk|possibility|potential)\s+of\s+(?:an?\s+)?"
    r"(?:accident|injury|death|failure)\b",
    re.IGNORECASE,
)
_NON_INCIDENT_STATUS_FEATURE = re.compile(
    r"\b(?:real[-\s]?time\s+)?status updates?\b.{0,160}"
    r"\b(?:in case|if|when)\b.{0,80}\b(?:malfunction|out of service|outage)\b|"
    r"\b(?:in case|if|when)\b.{0,80}\b(?:malfunction|out of service|outage)\b"
    r".{0,160}\b(?:app|status updates?|automatically notified|track the status)\b",
    re.IGNORECASE,
)
_NON_INCIDENT_POLICY = re.compile(
    r"\b(?:rule|policy|regulation|guidance|law|requirement)\b.{0,160}"
    r"\b(?:when|if|in case)\b.{0,100}\b"
    r"(?:out of service|breakdown|malfunction|failure)\b|"
    r"\b(?:when|if|in case)\b.{0,100}"
    r"\b(?:out of service|breakdown|malfunction|failure)\b.{0,160}"
    r"\b(?:rule|policy|regulation|guidance|law|requirement)\b",
    re.IGNORECASE,
)
_NON_INCIDENT_RESCUE_DEVICE = re.compile(
    r"\b(?:automatic|automated)\s+(?:elevator\s+)?rescue\s+"
    r"(?:device|system|operation)\b",
    re.IGNORECASE,
)
_PUBLISHER_DOMAIN = "elevatorworld.com"


def _article_nodes(value):
    if isinstance(value, dict):
        yield value
        for nested in value.values():
            yield from _article_nodes(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _article_nodes(nested)


def _json_ld_articles(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        for item in _article_nodes(data):
            types = item.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(
                "article" in str(item_type).casefold()
                for item_type in types
            ):
                yield item


def _absolute_media_url(value, base_url):
    if not isinstance(value, str) or not value.strip():
        return ""
    candidate = urljoin(base_url, value.strip().split()[0].split(",")[0])
    parsed = urlsplit(candidate)
    return candidate if parsed.scheme in {"http", "https"} and parsed.hostname else ""


def _tag_attribute(tag: Tag, name: str) -> str:
    value = tag.get(name)
    return value.strip() if isinstance(value, str) else ""


def _srcset_urls(value, base_url):
    if not isinstance(value, str):
        return []
    urls = []
    for candidate in value.split(","):
        url = _absolute_media_url(candidate.strip(), base_url)
        if url:
            urls.append(url)
    return urls


def parse_elevatorworld_article(content, article_url):
    soup = BeautifulSoup(content, "html.parser")
    meta = {}
    for element in soup.select("meta[property], meta[name], meta[itemprop]"):
        key = (
            _tag_attribute(element, "property")
            or _tag_attribute(element, "name")
            or _tag_attribute(element, "itemprop")
            or ""
        ).casefold()
        value = _tag_attribute(element, "content")
        if key and value:
            meta.setdefault(key, value)

    canonical_tag = soup.select_one('link[rel="canonical"][href]')
    canonical_url = (
        urljoin(article_url, _tag_attribute(canonical_tag, "href"))
        if canonical_tag else ""
    )
    json_ld = next(_json_ld_articles(soup), {})
    title = (
        json_ld.get("headline")
        or meta.get("og:title")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
    )
    published_at = (
        meta.get("article:published_time")
        or json_ld.get("datePublished")
        or ""
    )
    if not published_at:
        time_tag = soup.select_one(
            'time[datetime][itemprop="datePublished"], '
            'time[datetime].published, time[datetime]'
        )
        if time_tag:
            published_at = _tag_attribute(time_tag, "datetime")

    body = soup.select_one(
        '[itemprop="articleBody"], .article-body, .articleBody, '
        ".artText, .article_content, .story_details"
    )
    if body is None:
        body = soup.select_one("article")
    body_text = " ".join(body.stripped_strings)[:12000] if body else ""
    description = (
        json_ld.get("description")
        or meta.get("og:description")
        or meta.get("description")
        or meta.get("twitter:description")
        or ""
    )
    if isinstance(description, dict):
        description = description.get("description", "")

    images = []
    for candidate in (
        meta.get("og:image"),
        meta.get("twitter:image"),
        json_ld.get("image"),
    ):
        if isinstance(candidate, list):
            images.extend(_absolute_media_url(item, article_url) for item in candidate)
        elif isinstance(candidate, dict):
            images.append(
                _absolute_media_url(candidate.get("url") or candidate.get("contentUrl"), article_url)
            )
        else:
            images.append(_absolute_media_url(candidate, article_url))
    for image in (body or soup).select(
        "img[src], img[srcset], img[data-src], img[data-lazy-src], source[srcset]"
    ):
        for attribute in ("src", "data-src", "data-lazy-src"):
            images.append(_absolute_media_url(_tag_attribute(image, attribute), article_url))
        images.extend(_srcset_urls(_tag_attribute(image, "srcset"), article_url))
    images = list(dict.fromkeys(image for image in images if image))

    video_url = (
        meta.get("og:video")
        or meta.get("og:video:url")
        or json_ld.get("embedUrl")
        or json_ld.get("contentUrl")
        or ""
    )
    if isinstance(video_url, dict):
        video_url = video_url.get("url") or video_url.get("contentUrl") or ""
    if not video_url:
        video = (body or soup).select_one(
            "iframe[src], video[src], video source[src], video source[data-src]"
        )
        if video:
            video_url = (
                _tag_attribute(video, "src")
                or _tag_attribute(video, "data-src")
            )
    language = ""
    html_tag = soup.find("html")
    if html_tag:
        language = _tag_attribute(html_tag, "lang")

    return {
        "title": str(title or "").strip(),
        "canonical_url": canonical_url,
        "published_at": str(published_at or "").strip(),
        "summary": " ".join(str(description or "").split())[:600],
        "article_context": body_text,
        "image_urls": images,
        "image_url": images[0] if images else "",
        "video_url": _absolute_media_url(str(video_url), article_url),
        "language": language,
        "article_page_status": "article_page_parsed",
    }


def elevatorworld_date_window(raw, now=None):
    now = now or django_timezone.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_today = now.astimezone(django_timezone.get_default_timezone()).date()
    cutoff = local_today - relativedelta(months=2)

    published_at_value = raw.get("published_at")
    published_day = None
    if published_at_value:
        try:
            published_at = datetime.fromisoformat(
                str(published_at_value).replace("Z", "+00:00")
            )
        except (TypeError, ValueError, OverflowError):
            published_at = None
        if published_at is not None:
            if published_at.tzinfo is None:
                return {
                    "valid": False,
                    "reason": "invalid_publication_timestamp_timezone",
                    "cutoff": cutoff.isoformat(),
                    "window_end": local_today.isoformat(),
                }
            published_day = published_at.astimezone(
                django_timezone.get_default_timezone()
            ).date()

    if published_day is None:
        published_on_value = raw.get("published_on")
        if not published_on_value:
            reason = "missing_publication_date"
        else:
            try:
                published_day = date.fromisoformat(str(published_on_value))
                reason = ""
            except (TypeError, ValueError):
                reason = "invalid_publication_date"
        if not published_day:
            return {
                "valid": False,
                "reason": reason,
                "cutoff": cutoff.isoformat(),
                "window_end": local_today.isoformat(),
            }

    reason = (
        "outside_two_month_window"
        if published_day < cutoff
        else "future_publication_date"
        if published_day > local_today
        else ""
    )
    return {
        "valid": not reason,
        "reason": reason or "within_two_month_window",
        "published_on": published_day.isoformat(),
        "cutoff": cutoff.isoformat(),
        "window_end": local_today.isoformat(),
    }


def analyze_elevatorworld_accident(title, summary="", article_context=""):
    context = " ".join(str(value or "") for value in (summary, article_context))
    corpus = f"{title or ''}. {context}".strip()
    relevance = analyze_vertical_transportation_relevance(title or "", context)
    if not relevance["relevant"]:
        outage = _SERVICE_OUTAGE_REPORT.search(corpus)
        equipment = relevance.get("equipment") or []
        if outage and equipment:
            relevance = {
                "relevant": True,
                "reason": "current_vertical_transportation_service_outage",
                "evidence": [
                    *(f"approved_equipment:{item}" for item in equipment),
                    f"incident_or_industry_context:{outage.group(0)}",
                ],
            }
        else:
            return {
                "relevant": False,
                "reason": relevance["reason"],
                "evidence": [],
                "incident": None,
                "verification_status": "",
            }

    confirmed_outcome = any(
        pattern.search(corpus)
        for pattern in (_FATAL_REPORT, _INJURY_REPORT, _TRAPPED_REPORT)
    )
    non_incident_service_content = (
        (
            _NON_INCIDENT_STATUS_FEATURE.search(corpus)
            and not confirmed_outcome
        )
        or (
            _NON_INCIDENT_POLICY.search(corpus)
            and not confirmed_outcome
        )
        or (
            _NON_INCIDENT_RESCUE_DEVICE.search(corpus)
            and not confirmed_outcome
        )
    )
    if (
        not _ACCIDENT_EVENT.search(corpus)
        or _NON_EVENT_HYPOTHETICAL.search(corpus)
        or non_incident_service_content
    ):
        return {
            "relevant": False,
            "reason": "not_an_accident_report",
            "evidence": relevance["evidence"],
            "incident": None,
            "verification_status": "",
        }

    incident = classify_incident(title or "", context)
    categories = list(incident.get("categories") or [])
    for category, pattern in (
        ("fatal", _FATAL_REPORT),
        ("injuries", _INJURY_REPORT),
        ("trapped_rescue", _TRAPPED_REPORT),
    ):
        if pattern.search(corpus) and category not in categories:
            categories.append(category)
    if not any(
        category in categories
        for category in ("fatal", "injuries", "trapped_rescue", "other_accident")
    ):
        categories.append("other_accident")
    if not _OTHER_ACCIDENT_REPORT.search(corpus) and "other_accident" in categories:
        categories.remove("other_accident")
    if not categories:
        categories.append("other_accident")
    primary = next(
        category
        for category in ("fatal", "injuries", "trapped_rescue", "other_accident")
        if category in categories
    )
    incident.update({
        "fatal": "fatal" in categories,
        "injuries": "injuries" in categories,
        "trapped_rescue": "trapped_rescue" in categories,
        "other_accident": "other_accident" in categories,
        "classification": (
            "fatal_and_injuries"
            if "fatal" in categories and "injuries" in categories
            else primary
        ),
        "primary_category": primary,
        "categories": categories,
        "classification_basis": "elevatorworld_publisher_report",
    })
    verification_status = (
        "preliminary"
        if _PRELIMINARY_REPORT.search(corpus)
        else "authority_confirmed"
        if _AUTHORITY_CONFIRMATION.search(corpus)
        else "publisher_reported_unverified"
    )
    evidence = list(relevance["evidence"])
    event = _ACCIDENT_EVENT.search(corpus)
    if event:
        evidence.append(f"publisher_reported_incident:{event.group(0)}")
    incident["verification_status"] = verification_status
    return {
        "relevant": True,
        "reason": "publisher_reported_vertical_transportation_accident",
        "evidence": evidence,
        "incident": incident,
        "verification_status": verification_status,
    }


def parse_elevatorworld_archive_page(content, base_url):
    soup = BeautifulSoup(content, "html.parser")
    cards = soup.select("article")
    records = []
    dated_cards = []
    for card in cards:
        anchor = card.select_one("a.content[href], a[href]")
        if not anchor:
            continue
        title_element = card.select_one("h1, h2, h3, h4, .title")
        details = card.select_one("p.details, .date, time")
        time_tag = card.select_one("time[datetime]")
        published_raw = ""
        published_on = ""
        published_at = ""
        if time_tag and _tag_attribute(time_tag, "datetime"):
            published_at = _tag_attribute(time_tag, "datetime")
            published_raw = published_at
        elif details:
            details_text = details.get_text(" ", strip=True)
            match = re.search(r"([A-Za-z]+\s+\d{1,2},\s+\d{4})", details_text)
            if match:
                published_raw = match.group(1)
                try:
                    published_on = datetime.strptime(
                        match.group(1), "%B %d, %Y"
                    ).date().isoformat()
                except ValueError:
                    published_on = ""
        summary_element = card.select_one(
            ".summary, .excerpt, p:not(.details):not(.category)"
        )
        summary = summary_element.get_text(" ", strip=True) if summary_element else ""
        images = []
        for image in card.select(
            "img[src], img[srcset], img[data-src], img[data-lazy-src], source[srcset]"
        ):
            for attribute in ("src", "data-src", "data-lazy-src"):
                media = _absolute_media_url(_tag_attribute(image, attribute), base_url)
                if media:
                    images.append(media)
            images.extend(_srcset_urls(_tag_attribute(image, "srcset"), base_url))
        record = {
            "title": title_element.get_text(" ", strip=True) if title_element else "",
            "url": urljoin(base_url, _tag_attribute(anchor, "href")),
            "published_at": published_at,
            "published_on": published_on,
            "publication_date_raw": published_raw,
            "summary": summary,
            "publisher": "Elevator World",
            "publisher_domain": "elevatorworld.com",
            "image_urls": list(dict.fromkeys(images)),
            "image_url": images[0] if images else "",
        }
        records.append(record)
        if published_at:
            try:
                parsed = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    dated_cards.append(parsed.date())
            except ValueError:
                pass
        elif published_on:
            dated_cards.append(date.fromisoformat(published_on))
    next_tag = soup.select_one('a[rel~="next"][href], link[rel~="next"][href]')
    next_url = urljoin(base_url, _tag_attribute(next_tag, "href")) if next_tag else ""
    ordered = len(dated_cards) == len(records) and all(
        previous >= current
        for previous, current in zip(dated_cards, dated_cards[1:])
    )
    return records, {
        "cards_found": len(cards),
        "links_discovered": len(records),
        "next_url": next_url,
        "newest_first_order_verified_on_page": ordered,
        "oldest_listing_date": min(dated_cards).isoformat() if dated_cards else "",
    }


def _same_publisher(url, domain=_PUBLISHER_DOMAIN):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme in {"http", "https"} and (
        host == domain or host.endswith(f".{domain}")
    )


def _request_with_bounded_retry(
    request_get,
    url,
    headers,
    timeout,
    params=None,
):
    for attempt in range(2):
        try:
            request_options = {
                "headers": headers,
                "timeout": timeout,
                "allow_redirects": True,
            }
            if params is not None:
                request_options["params"] = params
            response = request_get(
                url,
                **request_options,
            )
        except requests.RequestException:
            if attempt == 0:
                time.sleep(1)
                continue
            raise
        if response.status_code >= 500 and attempt == 0:
            time.sleep(1)
            continue
        return response
    raise RuntimeError("Elevator World request retry loop ended unexpectedly.")


def _collect_elevatorworld_edition(
    source,
    headers,
    robots_policy,
    *,
    archive_prefix,
    wp_categories=None,
    request_get=None,
    sleep=None,
    now=None,
):
    import requests

    request_get = request_get or requests.get
    sleep = sleep or time.sleep
    now = now or django_timezone.now()
    current_url = source.feed_url
    page_urls = set()
    candidate_by_url = {}
    page_evidence = []
    errors = []
    pages_fetched = 0
    links_discovered = 0
    duplicate_links = 0
    last_response = None
    primary_response = None
    pagination_complete = False
    stop_reason = "no_next_page_link"
    archive_complete = False
    first_request = True

    for _ in range(ELEVATORWORLD_MAX_ARCHIVE_PAGES):
        if current_url in page_urls:
            stop_reason = "repeated_archive_page_url"
            break
        if not _same_publisher(current_url):
            stop_reason = "next_page_outside_publisher_domain"
            errors.append({
                "url": current_url,
                "reason": "next_page_outside_publisher_domain",
            })
            break
        if not current_url.startswith(archive_prefix):
            stop_reason = "next_page_outside_news_archive"
            errors.append({
                "url": current_url,
                "reason": "next_page_outside_news_archive",
            })
            break
        _, robots_outcome = robots_policy(current_url)
        if robots_outcome != "robots_allowed":
            stop_reason = "robots_policy_denied_archive_page"
            errors.append({
                "url": current_url,
                "reason": robots_outcome,
            })
            break
        if not first_request:
            sleep(ELEVATORWORLD_REQUEST_DELAY_SECONDS)
        first_request = False
        request_started_at = django_timezone.now()
        try:
            response = _request_with_bounded_retry(
                request_get,
                current_url,
                headers,
                ELEVATORWORLD_ARCHIVE_REQUEST_TIMEOUT,
            )
        except requests.RequestException as error:
            stop_reason = f"archive_request_failed:{type(error).__name__}"
            errors.append({
                "url": current_url,
                "reason": stop_reason,
                "error": str(error)[:300],
                "request_started_at": request_started_at.isoformat(),
            })
            break
        response_observed_at = django_timezone.now()
        page_urls.add(current_url)
        last_response = response
        if primary_response is None:
            primary_response = response
        evidence = {
            "requested_url": current_url,
            "final_url": getattr(response, "url", current_url),
            "request_started_at": request_started_at.isoformat(),
            "response_observed_at": response_observed_at.isoformat(),
            "http_status": response.status_code,
            "content_type": response.headers.get("Content-Type", ""),
            "response_bytes": len(response.content),
            "redirects": [
                {"http_status": item.status_code, "url": item.url}
                for item in (getattr(response, "history", []) or [])
            ],
        }
        page_evidence.append(evidence)
        if not _same_publisher(getattr(response, "url", current_url)):
            stop_reason = "archive_redirected_outside_publisher_domain"
            errors.append({
                "url": current_url,
                "reason": stop_reason,
                "final_url": getattr(response, "url", ""),
                "http_status": response.status_code,
            })
            break
        if not response.ok:
            stop_reason = f"archive_http_{response.status_code}"
            errors.append({
                "url": current_url,
                "reason": stop_reason,
                "http_status": response.status_code,
                "response_observed_at": response_observed_at.isoformat(),
            })
            break
        if "html" not in response.headers.get("Content-Type", "").casefold():
            stop_reason = "unexpected_archive_content_type"
            errors.append({
                "url": current_url,
                "reason": stop_reason,
                "content_type": response.headers.get("Content-Type", ""),
            })
            break
        page_records, page_metadata = parse_elevatorworld_archive_page(
            response.content,
            response.url,
        )
        pages_fetched += 1
        links_discovered += page_metadata["links_discovered"]
        for record in page_records:
            article_url = record["url"]
            if article_url in candidate_by_url:
                duplicate_links += 1
                continue
            candidate_by_url[article_url] = record

        next_url = page_metadata["next_url"]
        if not next_url:
            pagination_complete = True
            stop_reason = "no_next_page_link"
            break
        current_url = next_url

    else:
        stop_reason = "maximum_archive_pages_reached"
    archive_complete = pagination_complete

    if last_response is None:
        raise ValueError(
            "Elevator World archive could not be fetched: "
            + (errors[0]["reason"] if errors else "no response")
        )

    wordpress_api = {
        "endpoint": ELEVATORWORLD_WORDPRESS_API_URL,
        "pages_fetched": 0,
        "posts_discovered": 0,
        "complete": False,
        "stop_reason": "not_started",
        "page_requests": [],
        "errors": [],
    }
    _, api_robots_outcome = robots_policy(ELEVATORWORLD_WORDPRESS_API_URL)
    if api_robots_outcome != "robots_allowed":
        wordpress_api["stop_reason"] = api_robots_outcome
    else:
        window = elevatorworld_date_window({}, now=now)
        before = date.fromisoformat(window["window_end"]) + relativedelta(days=1)
        params = {
            "per_page": 100,
            "page": 1,
            "after": f'{window["cutoff"]}T00:00:00',
            "before": f"{before.isoformat()}T00:00:00",
            "_fields": "id,date,link,title,excerpt",
        }
        if wp_categories is not None:
            params["categories"] = wp_categories
        for page_number in range(1, ELEVATORWORLD_MAX_WORDPRESS_API_PAGES + 1):
            if page_number > 1:
                sleep(ELEVATORWORLD_REQUEST_DELAY_SECONDS)
            params["page"] = page_number
            request_started_at = django_timezone.now()
            try:
                response = _request_with_bounded_retry(
                    request_get,
                    ELEVATORWORLD_WORDPRESS_API_URL,
                    {**headers, "Accept": "application/json"},
                    ELEVATORWORLD_ARCHIVE_REQUEST_TIMEOUT,
                    params=params,
                )
            except requests.RequestException as error:
                wordpress_api["stop_reason"] = (
                    f"wordpress_api_request_failed:{type(error).__name__}"
                )
                wordpress_api["errors"].append({
                    "reason": wordpress_api["stop_reason"],
                    "error": str(error)[:300],
                    "request_started_at": request_started_at.isoformat(),
                    "page": page_number,
                })
                break

            observed_at = django_timezone.now()
            page_evidence = {
                "requested_url": ELEVATORWORLD_WORDPRESS_API_URL,
                "request_params": dict(params),
                "final_url": getattr(response, "url", ELEVATORWORLD_WORDPRESS_API_URL),
                "request_started_at": request_started_at.isoformat(),
                "response_observed_at": observed_at.isoformat(),
                "http_status": response.status_code,
                "content_type": response.headers.get("Content-Type", ""),
                "response_bytes": len(response.content),
                "redirects": [
                    {"http_status": item.status_code, "url": item.url}
                    for item in (getattr(response, "history", []) or [])
                ],
            }
            wordpress_api["page_requests"].append(page_evidence)
            if not _same_publisher(page_evidence["final_url"]):
                wordpress_api["stop_reason"] = (
                    "wordpress_api_redirected_outside_publisher_domain"
                )
                wordpress_api["errors"].append({
                    **page_evidence,
                    "reason": wordpress_api["stop_reason"],
                })
                break
            if not response.ok:
                wordpress_api["stop_reason"] = (
                    f"wordpress_api_http_{response.status_code}"
                )
                wordpress_api["errors"].append({
                    **page_evidence,
                    "reason": wordpress_api["stop_reason"],
                })
                break
            if "json" not in page_evidence["content_type"].casefold():
                wordpress_api["stop_reason"] = "wordpress_api_unexpected_content_type"
                wordpress_api["errors"].append({
                    **page_evidence,
                    "reason": wordpress_api["stop_reason"],
                })
                break
            try:
                posts = response.json()
            except (ValueError, json.JSONDecodeError) as error:
                wordpress_api["stop_reason"] = "wordpress_api_invalid_json"
                wordpress_api["errors"].append({
                    **page_evidence,
                    "reason": wordpress_api["stop_reason"],
                    "error": str(error)[:300],
                })
                break
            if not isinstance(posts, list):
                wordpress_api["stop_reason"] = "wordpress_api_unexpected_payload"
                wordpress_api["errors"].append({
                    **page_evidence,
                    "reason": wordpress_api["stop_reason"],
                })
                break

            wordpress_api["pages_fetched"] += 1
            wordpress_api["posts_discovered"] += len(posts)
            for post in posts:
                if not isinstance(post, dict):
                    continue
                article_url = post.get("link", "")
                if not isinstance(article_url, str) or not _same_publisher(article_url):
                    continue
                title_html = post.get("title", {})
                excerpt_html = post.get("excerpt", {})
                title = (
                    title_html.get("rendered", "")
                    if isinstance(title_html, dict)
                    else ""
                )
                excerpt = (
                    excerpt_html.get("rendered", "")
                    if isinstance(excerpt_html, dict)
                    else ""
                )
                published_at = post.get("date", "")
                try:
                    published_on = date.fromisoformat(
                        str(published_at)[:10]
                    ).isoformat()
                except (TypeError, ValueError):
                    published_on = ""
                record = {
                    "title": BeautifulSoup(
                        str(title), "html.parser"
                    ).get_text(" ", strip=True),
                    "url": article_url,
                    "published_on": published_on,
                    "publication_date_raw": str(published_at or ""),
                    "summary": BeautifulSoup(
                        str(excerpt or ""), "html.parser"
                    ).get_text(" ", strip=True)[:1200],
                    "publisher": "Elevator World",
                    "publisher_domain": _PUBLISHER_DOMAIN,
                    "image_urls": [],
                    "image_url": "",
                    "discovery_method": "wordpress_rest_api",
                }
                if not record["title"] or not published_on:
                    continue
                existing = candidate_by_url.get(article_url)
                if existing:
                    duplicate_links += 1
                    if not existing.get("summary") and record["summary"]:
                        existing["summary"] = record["summary"]
                    continue
                candidate_by_url[article_url] = record

            total_pages_value = response.headers.get("X-WP-TotalPages", "")
            try:
                total_pages = int(total_pages_value)
            except (TypeError, ValueError):
                total_pages = page_number if len(posts) < params["per_page"] else None
            if total_pages is not None and page_number >= total_pages:
                wordpress_api["complete"] = True
                wordpress_api["stop_reason"] = "wordpress_api_pagination_complete"
                break
            if not posts:
                wordpress_api["complete"] = True
                wordpress_api["stop_reason"] = "wordpress_api_empty_page"
                break
        else:
            wordpress_api["stop_reason"] = "wordpress_api_page_limit_reached"

    if wordpress_api["complete"]:
        stop_reason = "wordpress_api_pagination_complete"
    pagination_complete = pagination_complete or wordpress_api["complete"]

    article_page_evidence = []
    fetched_article_pages = 0

    def article_fetch_priority(record):
        relevance = analyze_elevatorworld_accident(
            record.get("title", ""),
            record.get("summary", ""),
            record.get("article_context", ""),
        )
        try:
            published_day = date.fromisoformat(
                str(record.get("published_at") or record.get("published_on") or "")[:10]
            )
        except ValueError:
            published_day = date.min
        return (not relevance["relevant"], -published_day.toordinal())

    records_to_fetch = sorted(
        candidate_by_url.values(),
        key=article_fetch_priority,
    )
    for record in records_to_fetch:
        date_result = elevatorworld_date_window(record, now=now)
        if date_result["reason"] == "outside_two_month_window" or date_result["reason"] == "future_publication_date":
            continue
        if fetched_article_pages >= ELEVATORWORLD_MAX_ARTICLE_PAGES:
            article_page_evidence.append({
                "url": record["url"],
                "outcome": "article_page_limit_reached",
            })
            continue
        _, robots_outcome = robots_policy(record["url"])
        if robots_outcome != "robots_allowed":
            article_page_evidence.append({
                "url": record["url"],
                "outcome": robots_outcome,
            })
            continue
        sleep(ELEVATORWORLD_REQUEST_DELAY_SECONDS)
        request_started_at = django_timezone.now()
        fetched_article_pages += 1
        try:
            response = _request_with_bounded_retry(
                request_get,
                record["url"],
                headers,
                ELEVATORWORLD_ARTICLE_REQUEST_TIMEOUT,
            )
        except requests.RequestException as error:
            article_page_evidence.append({
                "url": record["url"],
                "outcome": f"article_request_failed:{type(error).__name__}",
                "error": str(error)[:300],
                "request_started_at": request_started_at.isoformat(),
            })
            continue
        observed_at = django_timezone.now()
        final_url = getattr(response, "url", record["url"])
        detail_evidence = {
            "url": record["url"],
            "final_url": final_url,
            "request_started_at": request_started_at.isoformat(),
            "response_observed_at": observed_at.isoformat(),
            "http_status": response.status_code,
            "content_type": response.headers.get("Content-Type", ""),
            "response_bytes": len(response.content),
        }
        if not _same_publisher(final_url):
            detail_evidence["outcome"] = "article_redirected_outside_publisher_domain"
        elif not response.ok:
            detail_evidence["outcome"] = f"article_http_{response.status_code}"
        elif "html" not in response.headers.get("Content-Type", "").casefold():
            detail_evidence["outcome"] = "non_html_article_response"
        else:
            detail = parse_elevatorworld_article(response.content, final_url)
            if detail.get("canonical_url") and _same_publisher(detail["canonical_url"]):
                record["canonical_url"] = detail["canonical_url"]
            if detail.get("title"):
                record["article_page_title"] = detail["title"]
                if not record.get("title"):
                    record["title"] = detail["title"]
            if detail.get("published_at"):
                record["published_at"] = detail["published_at"]
                record["publication_date_raw"] = detail["published_at"]
                record.pop("published_on", None)
            if detail.get("summary"):
                record["summary"] = detail["summary"]
            record["article_context"] = detail.get("article_context", "")
            record["image_urls"] = list(dict.fromkeys(
                [*(record.get("image_urls") or []), *(detail.get("image_urls") or [])]
            ))
            if record["image_urls"]:
                record["image_url"] = record["image_urls"][0]
            if detail.get("video_url"):
                record["video_url"] = detail["video_url"]
            if detail.get("language"):
                record["language"] = detail["language"]
            detail_evidence["outcome"] = detail.get("article_page_status")
        article_page_evidence.append(detail_evidence)

    pagination = {
        "pages_fetched": pages_fetched,
        "pages_discovered": len(page_urls),
        "archive_links_discovered": links_discovered,
        "links_discovered": (
            links_discovered + wordpress_api["posts_discovered"]
        ),
        "unique_article_urls": len(candidate_by_url),
        "duplicate_links": duplicate_links,
        "complete": pagination_complete,
        "stop_reason": stop_reason,
        "page_requests": page_evidence,
        "errors": errors,
        "archive_complete": archive_complete,
        "wordpress_api": wordpress_api,
    }
    return list(candidate_by_url.values()), primary_response or last_response, {
        "pagination": pagination,
        "article_pages_fetched": fetched_article_pages,
        "article_page_extractions": article_page_evidence,
    }


def collect_elevatorworld_global(
    source,
    headers,
    robots_policy,
    request_get=None,
    sleep=None,
    now=None,
):
    return _collect_elevatorworld_edition(
        source,
        headers,
        robots_policy,
        archive_prefix="https://elevatorworld.com/news/",
        wp_categories=None,
        request_get=request_get,
        sleep=sleep,
        now=now,
    )


def collect_elevatorworld_india(
    source,
    headers,
    robots_policy,
    request_get=None,
    sleep=None,
    now=None,
):
    return _collect_elevatorworld_edition(
        source,
        headers,
        robots_policy,
        archive_prefix="https://elevatorworld.com/india/",
        wp_categories=6194,
        request_get=request_get,
        sleep=sleep,
        now=now,
    )
