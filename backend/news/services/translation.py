from functools import lru_cache
import hashlib
import json
import os
import tempfile
from pathlib import Path
import threading
import time

import requests
from deep_translator import GoogleTranslator
from deep_translator.exceptions import RequestError, TooManyRequests, TranslationNotFound


TRANSLATION_PROVIDER = "Google Translate via deep-translator"
TRANSLATION_REQUEST_INTERVAL_SECONDS = 1.0
TRANSLATION_RATE_LIMIT_COOLDOWN_SECONDS = 300
TRANSLATION_MAX_RETRIES = 2
TRANSLATION_CACHE_PATH = Path(
    os.environ.get(
        "NEWS_TRANSLATION_CACHE_PATH",
        str(Path(__file__).resolve().parents[2] / ".cache" / "translation-cache.json"),
    )
)
_translation_lock = threading.Lock()
_next_translation_request_at = 0.0
_translation_cooldown_until = 0.0
_last_translation_provider = TRANSLATION_PROVIDER
_translation_metrics = {
    "attempted": 0,
    "succeeded": 0,
    "failed": 0,
    "cached": 0,
    "skipped": 0,
}


def _translation_cache_key(text, source="auto", target="en"):
    payload = f"{source}\0{target}\0{str(text).strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_disk_cache():
    try:
        data = json.loads(TRANSLATION_CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save_disk_cache(cache):
    try:
        TRANSLATION_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=TRANSLATION_CACHE_PATH.parent,
            prefix=f".{TRANSLATION_CACHE_PATH.name}.",
            suffix=".tmp",
            delete=False,
        ) as cache_file:
            temporary_path = cache_file.name
            json.dump(cache, cache_file, ensure_ascii=False, separators=(",", ":"))
            cache_file.flush()
            os.fsync(cache_file.fileno())
        os.replace(temporary_path, TRANSLATION_CACHE_PATH)
    except (OSError, TypeError, ValueError):
        return


class _GoogleTranslationProvider:
    name = "Google Translate via deep-translator"

    def translate(self, text):
        return GoogleTranslator(source="auto", target="en").translate(text)


_translation_provider = _GoogleTranslationProvider()


class _MyMemoryTranslationProvider:
    name = "MyMemory public API"

    def health_check(self):
        response = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": "lift", "langpair": "en|hi"},
            timeout=(5, 10),
        )
        response.raise_for_status()
        payload = response.json()
        return bool(payload.get("responseStatus") == 200)

    def translate(self, text, source_language=""):
        language_map = {
            "hindi": "hi", "gujarati": "gu", "bengali": "bn", "marathi": "mr",
            "tamil": "ta", "telugu": "te", "malayalam": "ml", "kannada": "kn",
            "assamese": "as", "odia": "or", "punjabi": "pa", "urdu": "ur",
            "nepali": "ne", "english": "en", "en": "en",
        }
        source_code = language_map.get(
            str(source_language or "").strip().casefold().split("-", 1)[0].split("_", 1)[0],
            "",
        )
        langpair = f"{source_code}|en" if source_code else "hi|en"
        response = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": text, "langpair": langpair},
            timeout=(5, 15),
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("responseStatus") != 200:
            raise TranslationProviderError(
                str(payload.get("responseDetails") or "MyMemory translation failed.")
            )
        translated = str(
            payload.get("responseData", {}).get("translatedText") or ""
        ).strip()
        if not translated:
            raise TranslationProviderError("MyMemory returned an empty translation.")
        return translated


_fallback_providers = (_MyMemoryTranslationProvider(),)


@lru_cache(maxsize=4096)
def _translate_text(text, source_language=""):
    global _next_translation_request_at, _translation_cooldown_until
    global _last_translation_provider
    with _translation_lock:
        now = time.monotonic()
        if now < _translation_cooldown_until:
            for fallback in _fallback_providers:
                try:
                    translated = fallback.translate(text, source_language)
                    _last_translation_provider = fallback.name
                    _translation_metrics["cached"] += 1
                    disk_cache = _load_disk_cache()
                    disk_cache[_translation_cache_key(text, source_language or "auto", "en")] = translated
                    _save_disk_cache(disk_cache)
                    return translated
                except (
                    RequestError,
                    TranslationProviderError,
                    requests.RequestException,
                ):
                    continue
            _translation_metrics["failed"] += 1
            return ""

        wait_seconds = _next_translation_request_at - now
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _next_translation_request_at = (
            time.monotonic() + TRANSLATION_REQUEST_INTERVAL_SECONDS
        )

        cache_key = _translation_cache_key(text, source_language or "auto", "en")
        disk_cache = _load_disk_cache()
        cached = disk_cache.get(cache_key)
        if isinstance(cached, str) and cached.strip():
            _translation_metrics["cached"] += 1
            return cached.strip()

        translated = None
        last_error = None
        for retry in range(TRANSLATION_MAX_RETRIES + 1):
            _translation_metrics["attempted"] += 1
            try:
                translated = _translation_provider.translate(text)
                break
            except TooManyRequests as error:
                last_error = error
                _translation_cooldown_until = (
                    time.monotonic() + TRANSLATION_RATE_LIMIT_COOLDOWN_SECONDS
                )
                _translation_metrics["failed"] += 1
                for fallback in _fallback_providers:
                    try:
                        translated = fallback.translate(text, source_language)
                        _last_translation_provider = fallback.name
                        _translation_metrics["succeeded"] += 1
                        break
                    except (
                        RequestError,
                        TranslationProviderError,
                        requests.RequestException,
                    ) as fallback_error:
                        last_error = fallback_error
                        continue
                if translated:
                    break
                raise TranslationProviderError(
                    "Google Translate is rate-limited; MyMemory fallback is unavailable."
                ) from error
            except (
                RequestError,
                TranslationNotFound,
                requests.RequestException,
            ) as error:
                last_error = error
                _translation_metrics["failed"] += 1
                for fallback in _fallback_providers:
                    try:
                        translated = fallback.translate(text, source_language)
                        _last_translation_provider = fallback.name
                        _translation_metrics["succeeded"] += 1
                        break
                    except (
                        RequestError,
                        TranslationProviderError,
                        requests.RequestException,
                    ) as fallback_error:
                        last_error = fallback_error
                        continue
                if translated:
                    break
                if retry < TRANSLATION_MAX_RETRIES:
                    time.sleep(2 ** retry)
                    continue
                raise TranslationProviderError(
                    f"Google Translate request failed ({type(error).__name__})."
                ) from error
        if translated is None:
            raise TranslationProviderError(
                f"Google Translate request failed ({type(last_error).__name__})."
            )
    if not isinstance(translated, str):
        _translation_metrics["failed"] += 1
        raise TranslationProviderError("Google Translate returned an invalid translation.")
    translated = translated.strip()
    if translated:
        _translation_metrics["succeeded"] += 1
        disk_cache = _load_disk_cache()
        disk_cache[_translation_cache_key(text, source_language or "auto", "en")] = translated
        _save_disk_cache(disk_cache)
    return translated


class TranslationProviderError(ValueError):
    pass


def _is_english(language):
    normalized = str(language or "").strip().casefold().replace("_", "-")
    return normalized.startswith("english") or normalized.split("-", 1)[0] == "en"


def needs_translation(article):
    language = str(article.get("language") or "").strip()
    title = str(article.get("title") or "").strip()
    if _is_english(language) or not title:
        return False
    return bool(language) or any(
        character.isalpha() and not character.isascii()
        for character in title
    )


def translate_article(article):
    global _last_translation_provider
    if not needs_translation(article):
        _translation_metrics["skipped"] += 1
        return None

    original_title = str(article.get("title") or "").strip()
    original_summary = str(article.get("summary") or "").strip()
    original_language = str(article.get("language") or "")
    translated_title = _translate_text(original_title, original_language)
    result = {
        "translation_source_language": str(article.get("language") or "").strip(),
        "translation_target_language": "en",
        "translation_provider": _last_translation_provider,
    }
    if translated_title and translated_title.casefold() != original_title.casefold():
        result["translated_title"] = translated_title
    if original_summary:
        try:
            translated_summary = _translate_text(original_summary, original_language)
        except TranslationProviderError:
            raise
        if translated_summary and translated_summary.casefold() != original_summary.casefold():
            result["translated_summary"] = translated_summary
    if not result.get("translated_title") and not result.get("translated_summary"):
        return None
    return result


def get_translation_metrics():
    cache_info = _translate_text.cache_info()
    return {
        **dict(_translation_metrics),
        "cache_hits": cache_info.hits,
        "cache_misses": cache_info.misses,
        "cache_size": cache_info.currsize,
    }
