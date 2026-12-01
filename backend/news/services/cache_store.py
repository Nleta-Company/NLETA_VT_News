import json
import os
import tempfile
from pathlib import Path


def load_cache(path):
    cache_path = Path(path)
    try:
        with cache_path.open(encoding="utf-8") as cache_file:
            data = json.load(cache_file)
    except FileNotFoundError:
        return {"articles": [], "last_refresh_at": None}
    if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
        raise ValueError(f"Invalid news cache format at {cache_path}")
    return {
        "articles": [
            article
            for article in data["articles"]
            if isinstance(article, dict) and article.get("title") and article.get("url")
        ],
        "last_refresh_at": data.get("last_refresh_at"),
    }


def load_articles(path):
    return load_cache(path)["articles"]


def save_articles(path, articles, last_refresh_at=None):
    cache_path = Path(path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=cache_path.parent,
            prefix=f".{cache_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as cache_file:
            temporary_path = cache_file.name
            json.dump(
                {"articles": articles, "last_refresh_at": last_refresh_at},
                cache_file,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            cache_file.flush()
            os.fsync(cache_file.fileno())
        os.replace(temporary_path, cache_path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
