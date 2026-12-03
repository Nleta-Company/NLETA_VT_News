import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
IS_RENDER = os.environ.get("RENDER", "").strip().lower() == "true" or bool(
    RENDER_EXTERNAL_HOSTNAME
)
DEBUG = os.environ.get(
    "DJANGO_DEBUG", "false" if IS_RENDER else "true"
).strip().lower() == "true"
if IS_RENDER and DEBUG:
    raise ImproperlyConfigured("DJANGO_DEBUG must be false on Render.")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be configured when DJANGO_DEBUG is false.")
    SECRET_KEY = "development-only-nleta-vt-news"

configured_hosts = os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",")
ALLOWED_HOSTS = [
    host.strip()
    for host in configured_hosts + ["127.0.0.1", "localhost", "testserver", RENDER_EXTERNAL_HOSTNAME]
    if host.strip()
]
ALLOWED_HOSTS = list(dict.fromkeys(ALLOWED_HOSTS))

INSTALLED_APPS = [
    "corsheaders",
    "rest_framework",
    "news",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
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

FRONTEND_ORIGIN = "https://nleta-vt-news.vercel.app"
configured_cors_origins = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
CORS_ALLOWED_ORIGINS = (
    list(dict.fromkeys([FRONTEND_ORIGIN, *configured_cors_origins]))
    if DEBUG
    else [FRONTEND_ORIGIN]
)
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([
    FRONTEND_ORIGIN,
    *[
        origin.strip()
        for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
        if origin.strip()
    ],
]))

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.environ.get(
    "SECURE_SSL_REDIRECT", "false" if DEBUG else "true"
).strip().lower() == "true"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = int(os.environ.get(
    "SECURE_HSTS_SECONDS", "0" if DEBUG else "31536000"
))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_THROTTLE_CLASSES": [],
}

NEWS_REFRESH_INTERVAL_SECONDS = int(
    os.environ.get("NEWS_REFRESH_INTERVAL_SECONDS", "120")
)
NEWS_REFRESH_COOLDOWN_SECONDS = int(os.environ.get("NEWS_REFRESH_COOLDOWN_SECONDS", "60"))
NEWS_SCHEDULER_TOKEN = os.environ.get("NEWS_SCHEDULER_TOKEN", "")
NEWS_CACHE_PATH = Path(os.environ.get(
    "NEWS_CACHE_PATH", str(BASE_DIR / ".cache" / "news-cache.json")
))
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
