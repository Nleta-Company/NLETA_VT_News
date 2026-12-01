import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "development-only-nleta-vt-news")
DEBUG = os.environ.get("DJANGO_DEBUG", "true").lower() == "true"
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",")]

INSTALLED_APPS = [
    "corsheaders",
    "rest_framework",
    "news",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = []
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Django's API does not use a database. The dummy backend makes accidental DB use fail.
DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origin.strip()
]

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_THROTTLE_CLASSES": [],
}

NEWS_REFRESH_INTERVAL_SECONDS = 120
NEWS_REFRESH_COOLDOWN_SECONDS = int(os.environ.get("NEWS_REFRESH_COOLDOWN_SECONDS", "60"))
NEWS_SCHEDULER_TOKEN = os.environ.get("NEWS_SCHEDULER_TOKEN", "")
NEWS_CACHE_PATH = Path(os.environ.get("NEWS_CACHE_PATH", BASE_DIR / ".cache" / "news-cache.json"))
META_GRAPH_API_VERSION = os.environ.get("META_GRAPH_API_VERSION", "").strip()
META_ACCESS_TOKEN = os.environ.get("META_ACCESS_TOKEN", "").strip()
META_FACEBOOK_PAGE_ID = os.environ.get("META_FACEBOOK_PAGE_ID", "").strip()
META_INSTAGRAM_USER_ID = os.environ.get("META_INSTAGRAM_USER_ID", "").strip()
META_INSTAGRAM_PUBLIC_CONTENT_ACCESS = os.environ.get(
    "META_INSTAGRAM_PUBLIC_CONTENT_ACCESS", ""
).strip().lower() == "true"
META_INSTAGRAM_HASHTAGS = tuple(dict.fromkeys(
    tag.strip().lstrip("#").lower()
    for tag in os.environ.get(
        "META_INSTAGRAM_HASHTAGS",
        "elevator,escalator,travelator,movingwalkway,constructionhoist",
    ).split(",")
    if tag.strip()
))[:30]
META_FACEBOOK_PUBLIC_CONTENT_ACCESS = os.environ.get(
    "META_FACEBOOK_PUBLIC_CONTENT_ACCESS", ""
).strip().lower() == "true"
META_FACEBOOK_PUBLIC_PAGE_IDS = tuple(
    page_id.strip()
    for page_id in os.environ.get("META_FACEBOOK_PUBLIC_PAGE_IDS", "").split(",")
    if page_id.strip()
)
YOUTUBE_DATA_API_KEY = os.environ.get("YOUTUBE_DATA_API_KEY", "").strip()
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend",
).strip()
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost").strip()
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "25"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "").strip().lower() == "true"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "webmaster@localhost").strip()
NEWS_DIGEST_RECIPIENT = os.environ.get("NEWS_DIGEST_RECIPIENT", "").strip()
