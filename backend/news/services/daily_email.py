import hashlib
import json
import logging
import os
import smtplib
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from html import escape
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.utils import timezone
from django.utils.dateparse import parse_datetime


logger = logging.getLogger(__name__)
_digest_thread_lock = threading.Lock()
CATEGORY_SECTIONS = (
    ("fatal", "Fatal"),
    ("injuries", "Injuries"),
    ("trapped_rescue", "Trapped"),
    ("other_accident", "Other"),
    ("industry_news", "Industry News"),
)


def _article_categories(article):
    incident = article.get("incident") or {}
    categories = incident.get("categories") or []
    if not categories and incident.get("primary_category"):
        categories = [incident["primary_category"]]
    if not categories:
        categories = [
            category
            for category, present in (
                ("fatal", incident.get("fatal")),
                ("trapped_rescue", incident.get("trapped_rescue")),
                ("injuries", incident.get("injuries")),
                ("other_accident", incident.get("other_accident")),
            )
            if present
        ]
    if not categories and incident.get("classification") in {
        "fatal", "trapped_rescue", "injuries", "other_accident",
    }:
        categories = [incident["classification"]]
    normalized = set()
    for category in categories:
        category = str(category).casefold()
        if category in {"fatal", "injuries", "trapped_rescue", "other_accident", "industry_news"}:
            normalized.add(category)
        elif category in {"unconfirmed", "industry"}:
            normalized.add("industry_news")
    return normalized or {"industry_news"}


def _publication_label(article):
    published_at = article.get("published_at")
    if published_at:
        if isinstance(published_at, datetime):
            published = published_at
        else:
            published = parse_datetime(str(published_at))
        if published is not None:
            if timezone.is_naive(published):
                published = timezone.make_aware(published, timezone.get_default_timezone())
            return timezone.localtime(published).strftime("%d %b %Y, %I:%M %p IST")
    published_on = article.get("published_on")
    return str(published_on) if published_on else ""


def _escape(value):
    return escape(str(value), quote=True)


def _article_html(article, category_label):
    title = _escape(article.get("title") or "")
    publisher = _escape(article.get("source") or article.get("feed_source") or "")
    url = _escape(article.get("url") or "")
    summary = _escape(article.get("summary") or "")
    published = _escape(_publication_label(article))
    metadata = []
    if publisher:
        metadata.append(
            '<td valign="top" style="padding:0 20px 8px 0">'
            '<p style="margin:0 0 4px;color:#7a858d;font-size:11px;'
            'font-weight:bold;letter-spacing:.6px">PUBLISHER</p>'
            f'<p style="margin:0;color:#303943;font-size:14px">{publisher}</p></td>'
        )
    if published:
        metadata.append(
            '<td valign="top" style="padding:0 0 8px">'
            '<p style="margin:0 0 4px;color:#7a858d;font-size:11px;'
            'font-weight:bold;letter-spacing:.6px">PUBLISHED</p>'
            f'<p style="margin:0;color:#303943;font-size:14px">{published}</p></td>'
        )
    metadata_row = (
        '<table role="presentation" border="0" cellpadding="0" cellspacing="0" '
        f'style="margin:14px 0 4px"><tr>{"".join(metadata)}</tr></table>'
        if metadata
        else ""
    )
    summary_html = ""
    if summary:
        summary_html = (
            f'<p style="margin:12px 0 0;color:#4b5560;font-size:14px;'
            f'line-height:1.65">{summary}</p>'
        )
    link_html = ""
    if url:
        link_html = (
            '<table role="presentation" border="0" cellpadding="0" cellspacing="0" '
            'style="margin-top:16px"><tr><td bgcolor="#a84430" '
            'style="border-radius:6px">'
            f'<a href="{url}" style="display:inline-block;padding:10px 15px;'
            'color:#ffffff;font-size:13px;font-weight:bold;text-decoration:none">'
            'Read original article</a></td></tr></table>'
        )
    return (
        '<table role="presentation" width="100%" border="0" cellpadding="0" '
        'cellspacing="0" style="width:100%;border:1px solid #e4e8ed;'
        'border-radius:10px;background:#ffffff">'
        '<tr><td style="padding:18px 20px">'
        '<p style="margin:0 0 10px">'
        f'<span style="display:inline-block;padding:4px 9px;border-radius:20px;'
        f'background:#fff1ed;color:#a84430;font-size:11px;font-weight:bold">'
        f'{_escape(category_label)}</span></p>'
        f'<h3 style="margin:0;color:#17212b;font-family:Arial,'
        f'\'Noto Sans Gujarati\',sans-serif;font-size:18px;line-height:1.55">'
        f'{title}</h3>'
        f'{metadata_row}{summary_html}{link_html}'
        '</td></tr></table>'
    )


def build_daily_news_email(recipient_email, articles, today):
    date_label = today.strftime("%A, %d %B %Y")
    text_sections = [
        "NLETA VT NEWS",
        f"Today's verified vertical transportation news — {date_label}",
        f"Total articles: {len(articles)}",
        "",
    ]
    html_sections = []

    for category, label in CATEGORY_SECTIONS:
        category_articles = [
            article for article in articles if category in _article_categories(article)
        ]
        if not category_articles:
            text_sections.extend((label.upper(), "-" * len(label), "No articles in this category today.", ""))
            html_sections.append(
                '<tr><td style="padding:20px 24px 8px">'
                f'<h2 style="margin:0 0 10px;color:#a84430;font-size:18px">'
                f'{_escape(label)}</h2>'
                '<table role="presentation" width="100%" border="0" cellpadding="0" '
                'cellspacing="0" style="width:100%;border:1px solid #e4e8ed;'
                'border-radius:8px;background:#f8fafc"><tr><td style="padding:14px 16px">'
                '<p style="margin:0;color:#66717c;font-size:14px">'
                'No articles in this category today.</p></td></tr></table></td></tr>'
            )
            continue
        text_sections.extend((label.upper(), "-" * len(label)))
        html_sections.append(
            '<tr><td style="padding:22px 24px 10px">'
            '<table role="presentation" border="0" cellpadding="0" cellspacing="0">'
            '<tr><td style="border-left:4px solid #a84430;padding-left:10px">'
            '<p style="margin:0 0 3px;color:#7a858d;font-size:10px;'
            'font-weight:bold;letter-spacing:1px">NEWS CATEGORY</p>'
            f'<h2 style="margin:0;color:#a84430;font-size:19px">'
            f'{_escape(label)}</h2></td></tr></table></td></tr>'
        )
        html_sections.extend(
            '<tr><td style="padding:0 24px 14px">'
            f'{_article_html(article, label)}</td></tr>'
            for article in category_articles
        )
        for article in category_articles:
            text_sections.append(article.get("title") or "")
            text_sections.append(f"Category: {label}")
            publisher = article.get("source") or article.get("feed_source")
            published = _publication_label(article)
            if publisher:
                text_sections.append(f"Publisher: {publisher}")
            if published:
                text_sections.append(f"Published: {published}")
            if article.get("summary"):
                text_sections.append(article["summary"])
            if article.get("url"):
                text_sections.append(f"Original article: {article['url']}")
            text_sections.append("")

    text_body = "\n".join(text_sections)
    html_body = (
        '<!doctype html><html lang="en"><body style="margin:0;padding:0;'
        'background:#f1f4f7;font-family:Arial,\'Noto Sans Gujarati\',sans-serif;color:#17212b">'
        '<table role="presentation" width="100%" border="0" cellpadding="0" cellspacing="0" '
        'style="width:100%;background:#f1f4f7"><tr><td align="center" '
        'style="padding:24px 12px">'
        '<table role="presentation" width="100%" border="0" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:700px;border:1px solid #e4e8ed;'
        'border-radius:14px;background:#ffffff">'
        '<tr><td bgcolor="#fff8f5" style="padding:24px 28px;border-bottom:1px solid #f0e5df">'
        '<p style="margin:0 0 8px;color:#a84430;font-size:12px;font-weight:bold;'
        'letter-spacing:2px">NLETA VT NEWS</p>'
        f'<h1 style="margin:0;color:#17212b;font-size:24px;line-height:1.35">'
        f'Daily News — {_escape(date_label)}</h1>'
        '<p style="margin:12px 0 0;color:#56616d;font-size:14px">'
        f'Total articles: <strong style="color:#17212b">{len(articles)}</strong></p>'
        '</td></tr>'
        f'{"".join(html_sections)}'
        '<tr><td style="padding:18px 24px;border-top:1px solid #e4e8ed">'
        '<p style="margin:0;color:#7a858d;font-size:12px;line-height:1.5">'
        'Stories link to their original publishers.</p></td></tr>'
        '</table></td></tr></table></body></html>'
    )
    message = EmailMultiAlternatives(
        subject=f"NLETA VT News — {today.isoformat()}",
        body=text_body,
        from_email=None,
        to=[recipient_email],
    )
    message.attach_alternative(html_body, "text/html")
    return message


def _digest_fingerprint(articles, today, recipient_email):
    content = [
        {
            "url": article.get("url") or "",
            "title": article.get("title") or "",
            "publisher": article.get("source") or article.get("feed_source") or "",
            "published_at": article.get("published_at") or "",
            "published_on": article.get("published_on") or "",
            "summary": article.get("summary") or "",
            "categories": sorted(_article_categories(article)),
        }
        for article in articles
    ]
    content.sort(key=lambda item: (item["url"], item["title"]))
    encoded = json.dumps(
        {"date": today.isoformat(), "recipient": recipient_email, "articles": content},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@contextmanager
def _exclusive_digest_lock(state_path):
    lock_path = state_path.with_name(f"{state_path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _digest_thread_lock:
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                while True:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _save_digest_state(state_path, fingerprint):
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=state_path.parent,
            prefix=f".{state_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as state_file:
            temporary_path = state_file.name
            json.dump({"fingerprint": fingerprint}, state_file, separators=(",", ":"))
            state_file.flush()
            os.fsync(state_file.fileno())
        os.replace(temporary_path, state_path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def send_daily_news_digest(articles, today, recipient_email=None, state_path=None):
    recipient_email = settings.NEWS_DIGEST_RECIPIENT if recipient_email is None else recipient_email
    if not recipient_email:
        return "recipient_not_configured"
    try:
        validate_email(recipient_email)
    except ValidationError:
        logger.error("Daily news digest recipient is not a valid email address.")
        return "invalid_recipient"
    if not articles:
        return "no_articles"

    if state_path is None:
        cache_path = Path(settings.NEWS_CACHE_PATH)
        state_path = cache_path.with_name(f"{cache_path.stem}.daily-digest-state.json")
    else:
        state_path = Path(state_path)

    fingerprint = _digest_fingerprint(articles, today, recipient_email)
    try:
        with _exclusive_digest_lock(state_path):
            try:
                with state_path.open(encoding="utf-8") as state_file:
                    previous_state = json.load(state_file)
            except FileNotFoundError:
                previous_state = {}
            except (OSError, ValueError, TypeError):
                logger.error("Daily news digest state could not be read; refusing to send an untracked email.")
                return "state_error"

            if previous_state.get("fingerprint") == fingerprint:
                return "unchanged"
            try:
                sent_count = build_daily_news_email(recipient_email, articles, today).send(
                    fail_silently=False
                )
            except (OSError, smtplib.SMTPException) as error:
                logger.error(
                    "Daily news digest delivery failed (%s).",
                    type(error).__name__,
                )
                return "delivery_failed"
            if sent_count != 1:
                logger.error("Daily news digest backend did not confirm a single sent message.")
                return "delivery_failed"
            try:
                _save_digest_state(state_path, fingerprint)
            except OSError as error:
                logger.error("Daily news digest state could not be saved (%s).", type(error).__name__)
                return "state_error"
    except OSError as error:
        logger.error("Daily news digest locking failed (%s).", type(error).__name__)
        return "state_error"
    return "sent"
