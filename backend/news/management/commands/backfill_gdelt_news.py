import json
import os
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from news.services.discovery import build_gdelt_backfill_plan
from news.services.fetcher import get_articles, get_runtime_status, refresh_sources
from news.services.source_registry import SOURCES


class Command(BaseCommand):
    help = "Recover three months of targeted global, India and country-scoped VT articles through GDELT."

    def add_arguments(self, parser):
        parser.add_argument(
            "--start-date",
            type=date.fromisoformat,
            help="Inclusive ISO date; defaults to three calendar months before today in Asia/Kolkata.",
        )
        parser.add_argument(
            "--end-date",
            type=date.fromisoformat,
            help="Inclusive ISO date; defaults to today in Asia/Kolkata.",
        )
        parser.add_argument(
            "--max-queries",
            type=int,
            help="Optional bounded run for controlled recovery; the default runs the full plan.",
        )
        parser.add_argument(
            "--restart",
            action="store_true",
            help="Reset the progress marker and start again without clearing cached articles.",
        )

    def handle(self, *args, **options):
        today = timezone.localdate()
        max_queries = options["max_queries"]
        progress_path = Path(settings.NEWS_CACHE_PATH).with_name("gdelt-backfill-progress.json")
        previous_progress = self._read_progress(progress_path, options["restart"])
        resume_previous_period = (
            previous_progress
            and not previous_progress.get("completed")
            and not options["restart"]
            and options["start_date"] is None
            and options["end_date"] is None
        )
        start_date = options["start_date"] or (
            date.fromisoformat(previous_progress["start_date"])
            if resume_previous_period
            else today - relativedelta(months=3)
        )
        end_date = options["end_date"] or (
            date.fromisoformat(previous_progress["end_date"])
            if resume_previous_period
            else today
        )
        if end_date < start_date:
            raise CommandError("--end-date must not precede --start-date.")
        if max_queries is not None and max_queries < 1:
            raise CommandError("--max-queries must be positive.")

        source = next((candidate for candidate in SOURCES if candidate.method == "gdelt_doc"), None)
        if source is None or not source.feed_url:
            raise CommandError("No configured GDELT DOC source is available.")

        plan = build_gdelt_backfill_plan(start_date, end_date)
        progress = self._load_progress(
            start_date,
            end_date,
            len(plan),
            options["restart"],
            previous_progress,
        )
        next_index = progress["next_query_index"]
        if next_index >= len(plan):
            self.stdout.write(f"Backfill already complete for {start_date} through {end_date}.")
            return

        stop_at = min(len(plan), next_index + max_queries) if max_queries else len(plan)
        self.stdout.write(
            f"Running GDELT backfill {start_date} through {end_date}: "
            f"{len(plan)} targeted date-window searches; resuming at {next_index + 1}."
        )
        while next_index < stop_at:
            search = plan[next_index]
            existing_urls = {article["url"] for article in get_articles()}
            result = refresh_sources(
                force=True,
                source_names=(source.name,),
                gdelt_search_specs=(search,),
            )
            if result["sources_failed"] or result["sources_succeeded"] != 1:
                status = next(
                    (item for item in get_runtime_status()["sources"] if item["name"] == source.name),
                    {},
                )
                progress["last_error"] = status.get("error") or "GDELT search failed without a source error."
                self._save_progress(progress_path, progress)
                self.stderr.write(
                    f"Stopped at search {next_index + 1}/{len(plan)} "
                    f"({search['scope']}, {search['equipment_group']}, "
                    f"{search['incident_type']}, {search['start_date']}..{search['end_date']}): "
                    f"{progress['last_error']}"
                )
                raise CommandError("Backfill paused at the failed query; progress and cached articles were preserved.")

            recovered = [
                article for article in get_articles()
                if article["url"] not in existing_urls
            ]
            diagnostics = result["diagnostics"]
            progress["total_records_discovered"] += diagnostics["received_from_source"]
            progress["newly_recovered"] += len(recovered)
            rejection_counts = Counter(progress["rejection_counts"])
            rejection_counts.update({
                key: diagnostics.get(key, 0)
                for key in (
                    "rejected_unrelated",
                    "rejected_missing_title",
                    "rejected_invalid_record",
                    "rejected_missing_url",
                    "rejected_invalid_url",
                    "rejected_missing_date",
                    "rejected_outside_retention_window",
                    "duplicates_removed",
                )
            })
            progress["rejection_counts"] = dict(rejection_counts)
            for field, values in (
                ("by_country", (article.get("country") or "Unknown" for article in recovered)),
                ("by_source", (article.get("source") or source.name for article in recovered)),
                ("by_category", (
                    (article.get("incident") or {}).get("primary_category", "industry_news")
                    for article in recovered
                )),
            ):
                counts = Counter(progress[field])
                counts.update(values)
                progress[field] = dict(counts)
            progress["next_query_index"] = next_index + 1
            progress["last_error"] = ""
            self._save_progress(progress_path, progress)
            self.stdout.write(
                f"[{next_index + 1}/{len(plan)}] {search['scope']} "
                f"{search['equipment_group']} {search['incident_type']} "
                f"{search['start_date']}..{search['end_date']}: "
                f"{diagnostics['received_from_source']} records, "
                f"{len(recovered)} newly cached."
            )
            next_index += 1

        progress["completed"] = next_index == len(plan)
        self._save_progress(progress_path, progress)
        summary = {
            "queries_completed": next_index,
            "queries_total": len(plan),
            "total_records_discovered": progress["total_records_discovered"],
            "newly_recovered": progress["newly_recovered"],
            "rejection_counts": progress["rejection_counts"],
            "by_country": progress["by_country"],
            "by_source": progress["by_source"],
            "by_category": progress["by_category"],
            "complete": progress["completed"],
        }
        self.stdout.write(json.dumps(summary, ensure_ascii=False, sort_keys=True))

    @staticmethod
    def _read_progress(path, restart):
        if restart:
            return None
        try:
            progress = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as error:
            raise CommandError(f"Cannot read backfill progress at {path}: {error}") from error
        if not isinstance(progress, dict):
            raise CommandError(f"Invalid backfill progress format at {path}.")
        try:
            date.fromisoformat(progress["start_date"])
            date.fromisoformat(progress["end_date"])
            if not isinstance(progress["next_query_index"], int):
                raise TypeError("next_query_index must be an integer")
        except (KeyError, TypeError, ValueError) as error:
            raise CommandError(f"Invalid backfill progress fields at {path}: {error}") from error
        return progress

    @staticmethod
    def _load_progress(start_date, end_date, plan_size, restart, previous_progress):
        if (
            not restart
            and isinstance(previous_progress, dict)
            and previous_progress.get("start_date") == start_date.isoformat()
            and previous_progress.get("end_date") == end_date.isoformat()
            and previous_progress.get("plan_size") == plan_size
            and isinstance(previous_progress.get("next_query_index"), int)
        ):
            previous_progress.setdefault("total_records_discovered", 0)
            previous_progress.setdefault("newly_recovered", 0)
            previous_progress.setdefault("by_country", {})
            previous_progress.setdefault("by_source", {})
            previous_progress.setdefault("by_category", {})
            previous_progress.setdefault("rejection_counts", {})
            return previous_progress

        return {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "plan_size": plan_size,
            "next_query_index": 0,
            "total_records_discovered": 0,
            "newly_recovered": 0,
            "by_country": {},
            "by_source": {},
            "by_category": {},
            "rejection_counts": {},
            "completed": False,
            "last_error": "",
        }

    @staticmethod
    def _save_progress(path, progress):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as progress_file:
                temporary_path = progress_file.name
                json.dump(progress, progress_file, ensure_ascii=False, separators=(",", ":"))
                progress_file.flush()
                os.fsync(progress_file.fileno())
            os.replace(temporary_path, path)
        except OSError as error:
            raise CommandError(f"Cannot save backfill progress at {path}: {error}") from error
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)
