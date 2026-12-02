from collections.abc import Mapping
import hmac
import threading
import time

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from news.serializers import ArticleSerializer, SourceStatusSerializer
from news.services.fetcher import (
    filter_articles,
    get_runtime_status,
    record_scheduler_heartbeat,
    refresh_sources,
)
from news.services.source_registry import SOURCES

_refresh_lock = threading.Lock()
_last_refresh_request = 0.0


@api_view(["GET"])
def news_health(request):
    runtime = get_runtime_status()
    return Response({
        "status": "ok",
        "scheduler_running": runtime["scheduler"]["running"],
        "cache_eligible_article_count": runtime["cache_eligible_article_count"],
        "source_count": len(runtime["sources"]),
    })


@api_view(["GET"])
def news_list(request):
    date_filter = request.query_params.get("date", "all")
    priority = request.query_params.get("priority", "all")
    if "incident" in request.query_params:
        return Response({"detail": "Use the priority parameter to filter incident categories."}, status=status.HTTP_400_BAD_REQUEST)
    if date_filter not in {"today", "yesterday", "previous", "all"}:
        return Response(
            {"detail": "date must be one of: today, yesterday, previous, all."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if priority not in {"all", "fatal", "trapped_rescue", "injuries", "other_accident", "industry_news"}:
        return Response(
            {"detail": "priority must be one of: all, fatal, trapped_rescue, injuries, other_accident, industry_news."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        limit = int(request.query_params.get("limit", "1000"))
    except ValueError:
        return Response({"detail": "limit must be an integer between 1 and 1000."}, status=status.HTTP_400_BAD_REQUEST)
    if not 1 <= limit <= 1000:
        return Response({"detail": "limit must be an integer between 1 and 1000."}, status=status.HTTP_400_BAD_REQUEST)

    filtered = filter_articles(date_filter, priority=priority)
    page = filtered[:limit]
    eligible_by_source = {}
    returned_by_source = {}
    for article in filtered:
        source_name = article.get("feed_source") or article.get("source") or "Unknown"
        eligible_by_source[source_name] = eligible_by_source.get(source_name, 0) + 1
    for article in page:
        source_name = article.get("feed_source") or article.get("source") or "Unknown"
        returned_by_source[source_name] = returned_by_source.get(source_name, 0) + 1
    serialized = ArticleSerializer(page, many=True)
    runtime = get_runtime_status()["scheduler"]
    return Response({
        "count": len(filtered),
        "limit": limit,
        "truncated": len(filtered) > limit,
        "results": serialized.data,
        "eligible_by_source": eligible_by_source,
        "returned_by_source": returned_by_source,
        "filters": {"date": date_filter, "priority": priority},
        "freshness": {
            "last_refresh_at": runtime["last_refresh_at"],
            "cache_age_seconds": runtime["cache_age_seconds"],
            "scheduler_running": runtime["running"],
            "last_refresh_error": runtime["last_refresh_error"],
            "cache_persist_error": runtime["cache_persist_error"],
        },
    })


@api_view(["GET"])
def news_status(request):
    runtime = get_runtime_status()
    runtime["sources"] = SourceStatusSerializer(runtime["sources"], many=True).data
    return Response(runtime)


@api_view(["POST"])
def news_refresh(request):
    global _last_refresh_request
    scheduler_header = request.headers.get("X-Nleta-Scheduler", "")
    remote_addr = request.META.get("REMOTE_ADDR", "")
    is_loopback = remote_addr in {"127.0.0.1", "::1"}
    scheduler_token = settings.NEWS_SCHEDULER_TOKEN
    is_scheduler = bool(scheduler_token) and hmac.compare_digest(
        scheduler_header, scheduler_token
    )
    is_scheduler = is_scheduler or (
        settings.DEBUG and is_loopback and not scheduler_token and scheduler_header == "1"
    )
    is_local_development = settings.DEBUG and is_loopback
    one_shot = request.headers.get("X-Nleta-Scheduler-Mode") == "one-shot"

    if not is_scheduler and not is_local_development:
        return Response(
            {"detail": "Refresh is restricted to the local development host or authenticated scheduler."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if not isinstance(request.data, Mapping):
        return Response(
            {"detail": "Refresh request body must be a JSON object."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    source_names = request.data.get("source_names")
    if source_names is not None:
        if (
            not isinstance(source_names, list)
            or any(not isinstance(name, str) or not name.strip() for name in source_names)
        ):
            return Response(
                {"detail": "source_names must be a list of configured source names."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        configured_names = {source.name for source in SOURCES}
        unknown_names = sorted(set(source_names) - configured_names)
        if unknown_names:
            return Response(
                {"detail": "source_names includes unconfigured sources.", "unknown_sources": unknown_names},
                status=status.HTTP_400_BAD_REQUEST,
            )

    if is_scheduler and not one_shot:
        record_scheduler_heartbeat()

    with _refresh_lock:
        now_monotonic = time.monotonic()
        elapsed = now_monotonic - _last_refresh_request
        cooldown = settings.NEWS_REFRESH_COOLDOWN_SECONDS
        if _last_refresh_request and elapsed < cooldown:
            return Response(
                {"detail": "Refresh is cooling down.", "retry_after_seconds": int(cooldown - elapsed) + 1},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(int(cooldown - elapsed) + 1)},
            )
        _last_refresh_request = now_monotonic

    result = refresh_sources(source_names=source_names)
    result["scheduler_running"] = get_runtime_status()["scheduler"]["running"]
    return Response(result, status=status.HTTP_200_OK)
