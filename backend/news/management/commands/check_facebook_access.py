import json

import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from news.services.facebook import FacebookGraphAPIError, request_graph_api


MAX_PROBE_PAGES = 3


def _error_result(error):
    return {
        "http_status": error.http_status,
        "graph_error_code": error.graph_code,
        "graph_error_type": error.graph_type,
        "attempts": error.attempts,
        "error": str(error),
    }


def _probe_connection(base_url, page_id, edge, access_token):
    fields = (
        "id,message,permalink_url,created_time,full_picture,from{id,name},"
        "attachments{media_type,media,url,target,subattachments}"
        if edge == "posts"
        else "id,description,permalink_url,created_time,picture,from{id,name}"
    )
    params = {"fields": fields, "limit": 10}
    after = ""
    seen_cursors = set()
    pages_fetched = 0
    api_requests_made = 0
    records_count = 0
    original_urls = []
    last_status = None

    while pages_fetched < MAX_PROBE_PAGES:
        if after:
            params["after"] = after
        response, payload = request_graph_api(
            f"{base_url}/{page_id}/{edge}",
            params,
            access_token,
        )
        api_requests_made += getattr(response, "facebook_attempts", 1)
        data = payload.get("data", [])
        if not isinstance(data, list):
            raise FacebookGraphAPIError(
                f"Facebook Page {edge} endpoint returned an invalid data array.",
                response.status_code,
            )
        records_count += len(data)
        original_urls.extend(
            str(record["permalink_url"])
            for record in data
            if isinstance(record, dict) and record.get("permalink_url")
        )
        last_status = response.status_code
        pages_fetched += 1
        after = (
            payload.get("paging", {}).get("cursors", {}).get("after", "")
            if isinstance(payload.get("paging"), dict)
            else ""
        )
        if not after:
            break
        if after in seen_cursors:
            return {
                "http_status": last_status,
                "records_returned": records_count,
                "original_urls": original_urls[:3],
                "pages_fetched": pages_fetched,
                "api_requests_made": api_requests_made,
                "pagination_complete": False,
                "error": "Graph API returned a repeated pagination cursor.",
            }
        seen_cursors.add(after)

    return {
        "http_status": last_status,
        "records_returned": records_count,
        "original_urls": original_urls[:3],
        "pages_fetched": pages_fetched,
        "api_requests_made": api_requests_made,
        "pagination_complete": not bool(after),
    }


class Command(BaseCommand):
    help = "Safely verify the configured Facebook Graph API identity, Pages, permissions, posts, videos and paging."

    def handle(self, *args, **options):
        token = settings.META_ACCESS_TOKEN
        version = settings.META_GRAPH_API_VERSION
        missing = [
            name for name, value in (
                ("META_ACCESS_TOKEN", token),
                ("META_GRAPH_API_VERSION", version),
            )
            if not value
        ]
        if missing:
            self.stdout.write(json.dumps({
                "configured": False,
                "missing_environment_variables": missing,
                "api_requests_made": 0,
            }, ensure_ascii=False))
            return

        base_url = f"https://graph.facebook.com/{version}"
        report = {
            "configured": True,
            "identity": None,
            "permissions": None,
            "managed_pages": [],
            "public_page_probes": [],
            "api_requests_made": 0,
        }
        try:
            identity_response, identity = request_graph_api(
                f"{base_url}/me",
                {"fields": "id,name"},
                token,
            )
            report["api_requests_made"] += 1
            report["api_requests_made"] += getattr(identity_response, "facebook_attempts", 1) - 1
            report["identity"] = {
                "http_status": identity_response.status_code,
                "id": identity.get("id"),
                "name": identity.get("name"),
            }
        except FacebookGraphAPIError as error:
            report["api_requests_made"] += error.attempts
            report["identity"] = _error_result(error)
            self._write(report)
            return
        except requests.RequestException as error:
            report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
            report["identity"] = {"error": str(error).replace(token, "[redacted]")}
            self._write(report)
            return

        try:
            permission_response, permission_payload = request_graph_api(
                f"{base_url}/me/permissions",
                {"fields": "permission,status"},
                token,
            )
            report["api_requests_made"] += 1
            report["api_requests_made"] += getattr(permission_response, "facebook_attempts", 1) - 1
            report["permissions"] = {
                "http_status": permission_response.status_code,
                "granted": sorted(
                    item.get("permission", "")
                    for item in permission_payload.get("data", [])
                    if isinstance(item, dict) and item.get("status") == "granted"
                ),
                "denied": sorted(
                    item.get("permission", "")
                    for item in permission_payload.get("data", [])
                    if isinstance(item, dict) and item.get("status") != "granted"
                ),
            }
        except FacebookGraphAPIError as error:
            report["api_requests_made"] += error.attempts
            report["permissions"] = _error_result(error)
        except requests.RequestException as error:
            report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
            report["permissions"] = {"error": str(error).replace(token, "[redacted]")}

        managed_pages = []
        cursor = ""
        seen_cursors = set()
        accounts_complete = True
        try:
            while True:
                params = {"fields": "id,name,tasks,access_token", "limit": 100}
                if cursor:
                    params["after"] = cursor
                accounts_response, accounts_payload = request_graph_api(
                    f"{base_url}/me/accounts",
                    params,
                    token,
                )
                report["api_requests_made"] += 1
                report["api_requests_made"] += getattr(accounts_response, "facebook_attempts", 1) - 1
                report["managed_pages_http_status"] = accounts_response.status_code
                for page in accounts_payload.get("data", []):
                    if isinstance(page, dict) and page.get("id"):
                        managed_pages.append(page)
                cursor = (
                    accounts_payload.get("paging", {}).get("cursors", {}).get("after", "")
                    if isinstance(accounts_payload.get("paging"), dict)
                    else ""
                )
                if not cursor:
                    break
                if cursor in seen_cursors:
                    accounts_complete = False
                    break
                seen_cursors.add(cursor)
        except FacebookGraphAPIError as error:
            report["api_requests_made"] += error.attempts
            report["managed_pages_error"] = _error_result(error)
            managed_pages = []
        except requests.RequestException as error:
            report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
            report["managed_pages_error"] = {"error": str(error).replace(token, "[redacted]")}
            managed_pages = []

        report["accounts_pagination_complete"] = accounts_complete
        for page in managed_pages:
            page_id = str(page["id"])
            page_token = str(page.get("access_token") or token)
            page_result = {
                "id": page_id,
                "name": str(page.get("name") or ""),
                "tasks": page.get("tasks", []),
                "matches_nleta_page": str(page.get("name") or "").strip().casefold()
                == "national lift escalator testing agency".casefold(),
            }
            for edge in ("posts", "videos"):
                try:
                    edge_result = _probe_connection(base_url, page_id, edge, page_token)
                    report["api_requests_made"] += edge_result["api_requests_made"]
                    page_result[edge] = edge_result
                except FacebookGraphAPIError as error:
                    report["api_requests_made"] += error.attempts
                    page_result[edge] = _error_result(error)
                except requests.RequestException as error:
                    report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
                    page_result[edge] = {"error": str(error).replace(token, "[redacted]")}
            report["managed_pages"].append(page_result)

        configured_public_ids = set(settings.META_FACEBOOK_PUBLIC_PAGE_IDS)
        managed_ids = {str(page["id"]) for page in managed_pages}
        for page_id in sorted(configured_public_ids - managed_ids):
            page_result = {"id": page_id, "access_scope": "configured public Page"}
            for edge in ("posts", "videos"):
                try:
                    edge_result = _probe_connection(base_url, page_id, edge, token)
                    report["api_requests_made"] += edge_result["api_requests_made"]
                    page_result[edge] = edge_result
                except FacebookGraphAPIError as error:
                    report["api_requests_made"] += error.attempts
                    page_result[edge] = _error_result(error)
                except requests.RequestException as error:
                    report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
                    page_result[edge] = {"error": str(error).replace(token, "[redacted]")}
            report["public_page_probes"].append(page_result)

        configured_page_id = settings.META_FACEBOOK_PAGE_ID.strip()
        configured_page = next(
            (page for page in report["managed_pages"] if page["id"] == configured_page_id),
            None,
        )
        if configured_page is None and configured_page_id:
            configured_page = {"id": configured_page_id}
            try:
                page_response, page_payload = request_graph_api(
                    f"{base_url}/{configured_page_id}",
                    {"fields": "id,name"},
                    token,
                )
                report["api_requests_made"] += getattr(page_response, "facebook_attempts", 1)
                configured_page.update({
                    "http_status": page_response.status_code,
                    "id": str(page_payload.get("id") or configured_page_id),
                    "name": str(page_payload.get("name") or ""),
                })
                configured_page["matches_nleta_page"] = (
                    configured_page["name"].strip().casefold()
                    == "national lift escalator testing agency".casefold()
                )
                for edge in ("posts", "videos"):
                    try:
                        edge_result = _probe_connection(
                            base_url,
                            configured_page_id,
                            edge,
                            token,
                        )
                        report["api_requests_made"] += edge_result["api_requests_made"]
                        configured_page[edge] = edge_result
                    except FacebookGraphAPIError as error:
                        report["api_requests_made"] += error.attempts
                        configured_page[edge] = _error_result(error)
                    except requests.RequestException as error:
                        report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
                        configured_page[edge] = {
                            "error": str(error).replace(token, "[redacted]")
                        }
            except FacebookGraphAPIError as error:
                report["api_requests_made"] += error.attempts
                configured_page.update(_error_result(error))
            except requests.RequestException as error:
                report["api_requests_made"] += getattr(error, "facebook_attempts", 1)
                configured_page["error"] = str(error).replace(token, "[redacted]")

        report["configured_page"] = configured_page
        report["managed_page_count"] = len(managed_pages)
        report["nleta_page_accessible"] = any(
            page["matches_nleta_page"] for page in report["managed_pages"]
        ) or bool(
            configured_page and configured_page.get("matches_nleta_page")
        )
        report["page_public_content_access_configured"] = (
            settings.META_FACEBOOK_PUBLIC_CONTENT_ACCESS
        )
        report["page_public_content_access_approved"] = None
        report["page_public_content_access_approval_status"] = (
            "unknown; a local environment flag and /me/permissions do not verify Meta App Review approval"
        )
        self._write(report)

    def _write(self, report):
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
