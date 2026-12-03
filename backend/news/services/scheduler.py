import json
import ipaddress
import os
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


def _is_loopback_host(hostname):
    normalized = hostname.rstrip(".").casefold()
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def resolve_refresh_url(api_url=None):
    api_url = api_url or os.environ.get("NEWS_API_REFRESH_URL", "").strip()
    if not api_url and settings.DEBUG:
        api_url = "http://127.0.0.1:8000/api/news/refresh/"
    if not api_url:
        raise ValueError("NEWS_API_REFRESH_URL must be configured for the scheduler.")

    parsed_url = urlsplit(api_url)
    if (
        parsed_url.scheme not in {"http", "https"}
        or not parsed_url.hostname
        or parsed_url.username
        or parsed_url.password
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.path != "/api/news/refresh/"
    ):
        raise ValueError("NEWS_API_REFRESH_URL must be an API refresh URL without embedded credentials or query values.")
    if settings.DEBUG:
        if parsed_url.scheme != "http" or not _is_loopback_host(parsed_url.hostname):
            raise ValueError(
                "Local scheduler refresh URLs must use HTTP and a loopback host."
            )
    else:
        if parsed_url.scheme != "https":
            raise ValueError("NEWS_API_REFRESH_URL must use HTTPS outside development.")
        if _is_loopback_host(parsed_url.hostname):
            raise ValueError(
                "Production scheduler refresh URLs must not use a loopback host."
            )
        if not settings.NEWS_SCHEDULER_TOKEN:
            raise ValueError("NEWS_SCHEDULER_TOKEN must be configured outside development.")
    return api_url


def request_api_refresh(api_url=None, timeout=900, heartbeat=True):
    api_url = resolve_refresh_url(api_url)
    headers = {"Content-Type": "application/json"}
    headers["X-Nleta-Scheduler"] = settings.NEWS_SCHEDULER_TOKEN or "1"
    if not heartbeat:
        headers["X-Nleta-Scheduler-Mode"] = "one-shot"
    request = Request(api_url, data=b"{}", headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
