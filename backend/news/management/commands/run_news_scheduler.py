import os
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from news.services.scheduler import request_api_refresh, resolve_refresh_url

MAX_REFRESH_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 30


@contextmanager
def _scheduler_process_lock():
    lock_path = Path(settings.NEWS_CACHE_PATH).with_name("scheduler.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_acquired = False
    try:
        try:
            lock_path.touch(exist_ok=False)
            lock_acquired = True
        except FileExistsError:
            stale_pid = ""
            try:
                stale_pid = lock_path.read_text(encoding="ascii").strip()
            except (OSError, UnicodeDecodeError):
                stale_pid = ""
            process_alive = False
            if stale_pid.isdigit():
                try:
                    os.kill(int(stale_pid), 0)
                    process_alive = True
                except (OSError, ProcessLookupError):
                    process_alive = False
            if not process_alive:
                try:
                    lock_path.unlink()
                    lock_path.touch(exist_ok=False)
                    lock_acquired = True
                except (FileExistsError, OSError):
                    lock_acquired = False
            else:
                lock_acquired = False
        if not lock_acquired:
            raise RuntimeError(
                "Another NLETA news scheduler process is already running."
            )
        lock_path.write_text(str(os.getpid()), encoding="ascii")
        yield
    finally:
        if lock_acquired:
            try:
                lock_path.unlink()
            except FileNotFoundError:
                pass


class Command(BaseCommand):
    help = "Periodically asks the Django API to refresh approved news feeds."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run a single refresh request and exit.")

    def handle(self, *args, **options):
        try:
            api_url = resolve_refresh_url(os.environ.get("NEWS_API_REFRESH_URL"))
        except ValueError as error:
            raise CommandError(str(error)) from error
        if options["once"]:
            return self._run_once(api_url=api_url)
        try:
            with _scheduler_process_lock():
                self._run_loop(api_url)
        except RuntimeError as error:
            raise CommandError(str(error)) from error

    def _run_once(self, api_url):
        try:
            result = self._request_with_retries(api_url, heartbeat=False)
            self.stdout.write(
                f"Refresh completed: {result.get('sources_succeeded', 0)}/"
                f"{result.get('sources_attempted', 0)} sources; "
                f"{result.get('sources_skipped_for_interval', 0)} skipped by source cadence; "
                f"{result.get('article_count', 0)} cached eligible articles."
            )
        except HTTPError as error:
            raise CommandError(f"Refresh API returned HTTP {error.code}.") from None
        except (URLError, TimeoutError, ValueError, OSError) as error:
            raise CommandError(
                f"Refresh API request failed ({type(error).__name__})."
            ) from None

    def _run_loop(self, api_url):
        interval = settings.NEWS_REFRESH_INTERVAL_SECONDS
        hostname = urlsplit(api_url).hostname
        self.stdout.write(
            f"Scheduler started; refresh host {hostname}; interval {interval}s."
        )
        while True:
            cycle_started = time.monotonic()
            try:
                result = self._request_with_retries(api_url, heartbeat=True)
                self.stdout.write(
                    f"Refresh completed: {result.get('sources_succeeded', 0)}/"
                    f"{result.get('sources_attempted', 0)} sources; "
                    f"{result.get('sources_skipped_for_interval', 0)} skipped by source cadence; "
                    f"{result.get('article_count', 0)} cached eligible articles."
                )
            except HTTPError as error:
                self.stderr.write(f"Refresh API returned HTTP {error.code}.")
            except (URLError, TimeoutError, ValueError, OSError) as error:
                self.stderr.write(
                    f"Refresh API request failed ({type(error).__name__})."
                )

            time.sleep(max(0, interval - (time.monotonic() - cycle_started)))

    def _request_with_retries(self, api_url, heartbeat):
        for attempt in range(MAX_REFRESH_ATTEMPTS):
            try:
                return request_api_refresh(api_url, heartbeat=heartbeat)
            except HTTPError as error:
                retryable = error.code == 408 or error.code == 429 or 500 <= error.code < 600
                if not retryable or attempt == MAX_REFRESH_ATTEMPTS - 1:
                    raise
                retry_after = error.headers.get("Retry-After", "") if error.headers else ""
                delay = min(int(retry_after), MAX_RETRY_AFTER_SECONDS) if retry_after.isdigit() else 2 ** attempt
            except (URLError, TimeoutError, ValueError, OSError):
                if attempt == MAX_REFRESH_ATTEMPTS - 1:
                    raise
                delay = 2 ** attempt
            time.sleep(delay)
