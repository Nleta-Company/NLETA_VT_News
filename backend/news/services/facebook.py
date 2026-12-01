import time
from datetime import datetime, time as datetime_time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from dateutil.relativedelta import relativedelta
from django.utils import timezone


PAGE_SIZE = 100
MAX_PAGES_PER_CONNECTION = 20
GRAPH_RETRY_CODES = {4, 17, 32, 80001, 80002}
GRAPH_RETRY_STATUSES = {429, 500, 502, 503, 504}


def _is_reel_record(record):
    return urlsplit(str(record.get("url") or "")).path.casefold().startswith("/reel/")


class FacebookGraphAPIError(ValueError):
    def __init__(self, message, http_status=None, graph_code=None, graph_type=None, attempts=1):
        super().__init__(message)
        self.http_status = http_status
        self.graph_code = graph_code
        self.graph_type = graph_type
        self.attempts = attempts


def _safe_graph_error(payload, access_token):
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return None
    message = str(error.get("message") or "Graph API returned an error.")
    if access_token:
        message = message.replace(access_token, "[redacted]")
    return {
        "message": message,
        "code": error.get("code"),
        "type": error.get("type"),
    }


def request_graph_api(url, params, access_token):
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=(5, 15),
                allow_redirects=False,
            )
        except requests.RequestException as error:
            if attempt < 2:
                time.sleep(2 ** attempt)
                continue
            error.facebook_attempts = attempt + 1
            raise
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        error = _safe_graph_error(payload, access_token)
        graph_code = error.get("code") if error else None
        if response.ok and error is None:
            response.facebook_attempts = attempt + 1
            return response, payload

        message = error["message"] if error else "Graph API returned a non-JSON error response."
        if graph_code == 190:
            message = "Facebook access token is expired or invalid (Graph API error 190)."
        elif graph_code in {10, 200}:
            message = f"Facebook permission denied (Graph API error {graph_code}): {message}"
        elif response.status_code in GRAPH_RETRY_STATUSES or graph_code in GRAPH_RETRY_CODES:
            if attempt < 2:
                try:
                    retry_after = int(response.headers.get("Retry-After", ""))
                except (TypeError, ValueError):
                    retry_after = 0
                time.sleep(min(max(retry_after, 2 ** attempt), 10))
                continue
            message = f"Facebook Graph API rate limit reached: {message}"

        raise FacebookGraphAPIError(
            f"{message} (HTTP {response.status_code}).",
            response.status_code,
            graph_code,
            error.get("type") if error else None,
            attempt + 1,
        )

    raise FacebookGraphAPIError("Facebook Graph API retry limit reached.")


def parse_facebook_records(records, content_kind="post"):
    parsed = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if content_kind == "video":
            message = str(record.get("description") or "")
            image_url = str(record.get("picture") or "")
            video_url = ""
        else:
            message = str(record.get("message") or "")
            attachments = record.get("attachments") or {}
            attachment_items = attachments.get("data") if isinstance(attachments, dict) else []
            attachment = attachment_items[0] if attachment_items else {}
            media = attachment.get("media") or {}
            image = media.get("image") if isinstance(media, dict) else {}
            image_url = str((image or {}).get("src") or record.get("full_picture") or "")
            video_url = str(media.get("source") or "") if isinstance(media, dict) else ""
            media_type = str(attachment.get("media_type") or "").lower()
            if "video" not in media_type:
                video_url = ""
        page = record.get("from") or {}
        parsed.append({
            "title": message.splitlines()[0][:240] if message else "",
            "url": requests.compat.urljoin(
                "https://www.facebook.com/",
                str(record.get("permalink_url") or ""),
            ),
            "published_at": str(record.get("created_time") or ""),
            "summary": message,
            "body": message,
            "image_url": image_url,
            "video_url": video_url,
            "publisher": str(page.get("name") or "") if isinstance(page, dict) else "",
            "publisher_domain": "facebook.com",
            "facebook_content_kind": content_kind,
        })
    return parsed


def _recent_since():
    local_now = timezone.localtime()
    cutoff_date = (local_now - relativedelta(months=2)).date()
    cutoff = datetime.combine(
        cutoff_date,
        datetime_time.min,
        tzinfo=ZoneInfo(timezone.get_default_timezone_name()),
    )
    return int(cutoff.timestamp())


def _fetch_connection(base_url, page_id, edge, access_token):
    if edge == "posts":
        fields = (
            "id,message,permalink_url,created_time,full_picture,from{id,name},"
            "attachments{media_type,media,url,target,subattachments}"
        )
    else:
        fields = "id,description,permalink_url,created_time,picture,from{id,name}"

    params = {
        "fields": fields,
        "limit": PAGE_SIZE,
        "since": _recent_since(),
    }
    after = ""
    seen_cursors = set()
    records = []
    pages_fetched = 0
    pagination_complete = True
    last_response = None

    while pages_fetched < MAX_PAGES_PER_CONNECTION:
        if after:
            params["after"] = after
        response, payload = request_graph_api(
            f"{base_url}/{page_id}/{edge}",
            params,
            access_token,
        )
        data = payload.get("data", [])
        if not isinstance(data, list):
            raise FacebookGraphAPIError("Facebook Graph API returned an invalid data array.", response.status_code)
        records.extend(parse_facebook_records(data, "video" if edge == "videos" else "post"))
        last_response = response
        pages_fetched += 1
        after = (
            payload.get("paging", {}).get("cursors", {}).get("after", "")
            if isinstance(payload.get("paging"), dict)
            else ""
        )
        if not after or after in seen_cursors:
            if after in seen_cursors:
                pagination_complete = False
            break
        seen_cursors.add(after)
    else:
        pagination_complete = False

    return records, pages_fetched, pagination_complete, last_response


def collect_facebook_page_items(base_url, page_ids, access_token):
    records = []
    pages_fetched = {"posts": 0, "videos": 0}
    pagination_complete = True
    last_response = None
    per_page_counts = {}
    connection_errors = []
    first_error = None

    for page_id in page_ids:
        per_page_counts[page_id] = {"posts": 0, "videos": 0}
        for edge in ("posts", "videos"):
            try:
                page_records, page_count, is_complete, response = _fetch_connection(
                    base_url,
                    page_id,
                    edge,
                    access_token,
                )
            except (FacebookGraphAPIError, requests.RequestException) as error:
                if first_error is None:
                    first_error = error
                connection_errors.append({
                    "page_id": page_id,
                    "connection": edge,
                    "http_status": getattr(error, "http_status", None),
                    "graph_error_code": getattr(error, "graph_code", None),
                    "error": str(error),
                })
                continue
            records.extend(page_records)
            pages_fetched[edge] += page_count
            pagination_complete = pagination_complete and is_complete
            per_page_counts[page_id][edge] = len(page_records)
            last_response = response

    if last_response is None and first_error is not None:
        raise first_error

    metadata = {
        "page_ids_queried": list(page_ids),
        "posts_discovered": sum(page["posts"] for page in per_page_counts.values()),
        "videos_discovered": sum(page["videos"] for page in per_page_counts.values()),
        "reels_discovered": sum(1 for record in records if _is_reel_record(record)),
        "pages_fetched": pages_fetched,
        "pagination_complete": pagination_complete,
        "connection_errors": connection_errors,
    }
    return records, metadata, last_response


def search_facebook_pages(base_url, query, access_token, limit=10, max_pages=3):
    pages = []
    seen_page_ids = set()
    seen_cursors = set()
    after = ""
    response = None
    pagination_complete = True
    pages_fetched = 0

    for _ in range(max_pages):
        params = {
            "type": "page",
            "q": query,
            "fields": "id,name,category",
            "limit": limit,
        }
        if after:
            params["after"] = after
        response, payload = request_graph_api(
            f"{base_url}/search",
            params,
            access_token,
        )
        pages_fetched += 1
        data = payload.get("data", [])
        if not isinstance(data, list):
            raise FacebookGraphAPIError(
                "Facebook Page Search returned an invalid data array.",
                response.status_code,
            )
        for page in data:
            if not isinstance(page, dict) or not page.get("id"):
                continue
            page_id = str(page["id"])
            if page_id in seen_page_ids:
                continue
            seen_page_ids.add(page_id)
            pages.append({
                "id": page_id,
                "name": str(page.get("name") or ""),
                "category": str(page.get("category") or ""),
            })
        paging = payload.get("paging", {})
        after = (
            paging.get("cursors", {}).get("after", "")
            if isinstance(paging, dict)
            else ""
        )
        if not after:
            break
        if after in seen_cursors:
            pagination_complete = False
            break
        seen_cursors.add(after)
    else:
        pagination_complete = not bool(after)

    return pages, {
        "pages_fetched": pages_fetched,
        "pagination_complete": pagination_complete,
    }, response


def collect_facebook_keyword_items(
    base_url,
    searches,
    access_token,
    excluded_page_ids=(),
    page_limit=5,
):
    excluded_page_ids = {str(page_id) for page_id in excluded_page_ids}
    discovered_pages = {}
    search_results = []
    search_errors = []
    first_error = None
    last_response = None
    search_pagination_complete = True

    for search in searches:
        query = str(search["query"])
        try:
            pages, pagination, response = search_facebook_pages(
                base_url,
                query,
                access_token,
            )
        except (FacebookGraphAPIError, requests.RequestException) as error:
            if first_error is None:
                first_error = error
            search_errors.append({
                "query": query,
                "http_status": getattr(error, "http_status", None),
                "graph_error_code": getattr(error, "graph_code", None),
                "error": str(error),
            })
            search_results.append({
                **search,
                "pages_returned": 0,
                "pagination_complete": False,
            })
            continue

        last_response = response
        search_pagination_complete = (
            search_pagination_complete and pagination["pagination_complete"]
        )
        search_results.append({
            **search,
            "pages_returned": len(pages),
            "pagination_complete": pagination["pagination_complete"],
        })
        for page in pages:
            if page["id"] in excluded_page_ids:
                continue
            discovered_pages.setdefault(page["id"], page)
            if len(discovered_pages) >= page_limit:
                break
        if len(discovered_pages) >= page_limit:
            break

    if last_response is None and first_error is not None:
        first_error.facebook_search_metadata = {
            "queries_attempted": search_results,
            "query_count": len(search_results),
            "pages_discovered": 0,
            "independent_publishers_discovered": 0,
            "publishers_discovered": [],
            "posts_discovered": 0,
            "videos_discovered": 0,
            "reels_discovered": 0,
            "pages_fetched": {"posts": 0, "videos": 0},
            "search_pagination_complete": False,
            "pagination_complete": False,
            "connection_errors": search_errors,
        }
        raise first_error

    records = []
    posts_discovered = 0
    videos_discovered = 0
    reels_discovered = 0
    pages_fetched = {"posts": 0, "videos": 0}
    pagination_complete = search_pagination_complete
    connection_errors = list(search_errors)
    publishers = []
    for page in discovered_pages.values():
        publishers.append({
            "id": page["id"],
            "name": page["name"],
            "category": page["category"],
        })
        try:
            page_records, page_metadata, response = collect_facebook_page_items(
                base_url,
                (page["id"],),
                access_token,
            )
        except (FacebookGraphAPIError, requests.RequestException) as error:
            connection_errors.append({
                "page_id": page["id"],
                "publisher": page["name"],
                "error": str(error),
                "http_status": getattr(error, "http_status", None),
                "graph_error_code": getattr(error, "graph_code", None),
            })
            continue
        for record in page_records:
            record["publisher"] = record.get("publisher") or page["name"]
            record["facebook_page_id"] = page["id"]
            record["facebook_page_category"] = page["category"]
        records.extend(page_records)
        posts_discovered += page_metadata["posts_discovered"]
        videos_discovered += page_metadata["videos_discovered"]
        reels_discovered += page_metadata["reels_discovered"]
        pages_fetched["posts"] += page_metadata["pages_fetched"]["posts"]
        pages_fetched["videos"] += page_metadata["pages_fetched"]["videos"]
        pagination_complete = (
            pagination_complete and page_metadata["pagination_complete"]
        )
        connection_errors.extend(page_metadata["connection_errors"])
        last_response = response or last_response

    return records, {
        "queries_attempted": search_results,
        "query_count": len(search_results),
        "pages_discovered": len(publishers),
        "independent_publishers_discovered": len(publishers),
        "publishers_discovered": publishers,
        "posts_discovered": posts_discovered,
        "videos_discovered": videos_discovered,
        "reels_discovered": reels_discovered,
        "pages_fetched": pages_fetched,
        "search_pagination_complete": search_pagination_complete,
        "pagination_complete": pagination_complete,
        "connection_errors": connection_errors,
    }, last_response
