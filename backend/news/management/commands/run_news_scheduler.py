import os
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError

from django.conf import settings
from django.core.management.base import BaseCommand

from news.services.scheduler import request_api_refresh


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
    help = "Periodically asks the local Django API to refresh approved news feeds."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run a single refresh request and exit.")

    def handle(self, *args, **options):
        if options["once"]:
            return self._run_once(api_url=os.environ.get(
                "NEWS_API_REFRESH_URL",
                "http://127.0.0.1:8000/api/news/refresh/",
            ))
        try:
            with _scheduler_process_lock():
                self._run_loop()
        except RuntimeError as error:
            self.stderr.write(str(error))
            return

    def _run_once(self, api_url):
        try:
            result = request_api_refresh(api_url, heartbeat=False)
            self.stdout.write(
                f"Refresh completed: {result.get('sources_succeeded', 0)}/"
                f"{result.get('sources_attempted', 0)} sources; "
                f"{result.get('sources_skipped_for_interval', 0)} skipped by source cadence; "
                f"{result.get('article_count', 0)} cached eligible articles."
            )
        except HTTPError as error:
            self.stderr.write(
                f"Refresh API returned HTTP {error.code}: "
                f"{error.read().decode('utf-8', 'replace')[:500]}"
            )
        except (URLError, TimeoutError, ValueError, OSError) as error:
            self.stderr.write(f"Refresh API unavailable: {error}")

    def _run_loop(self):
        api_url = os.environ.get("NEWS_API_REFRESH_URL", "http://127.0.0.1:8000/api/news/refresh/")
        interval = settings.NEWS_REFRESH_INTERVAL_SECONDS
        self.stdout.write(f"Scheduler started; API refresh target {api_url}; interval {interval}s.")
        while True:
            try:
                result = request_api_refresh(api_url, heartbeat=True)
                self.stdout.write(
                    f"Refresh completed: {result.get('sources_succeeded', 0)}/"
                    f"{result.get('sources_attempted', 0)} sources; "
                    f"{result.get('sources_skipped_for_interval', 0)} skipped by source cadence; "
                    f"{result.get('article_count', 0)} cached eligible articles."
                )
            except HTTPError as error:
                self.stderr.write(f"Refresh API returned HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:500]}")
            except (URLError, TimeoutError, ValueError, OSError) as error:
                self.stderr.write(f"Refresh API unavailable: {error}")

            time.sleep(interval)
