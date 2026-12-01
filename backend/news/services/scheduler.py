import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


def request_api_refresh(api_url=None, timeout=300, heartbeat=True):
    api_url = api_url or os.environ.get("NEWS_API_REFRESH_URL", "http://127.0.0.1:8000/api/news/refresh/")
    headers = {"Content-Type": "application/json"}
    headers["X-Nleta-Scheduler"] = settings.NEWS_SCHEDULER_TOKEN or "1"
    if not heartbeat:
        headers["X-Nleta-Scheduler-Mode"] = "one-shot"
    request = Request(api_url, data=b"{}", headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
