import dj_database_url
from decouple import config

from .common import *
from .common import BASE_DIR, env_list

DEBUG = False

ALLOWED_HOSTS = ["127.0.0.1", "localhost", *env_list("ALLOWED_HOSTS")]

# External Postgres, e.g. postgres://user:pass@host:5432/petfa?sslmode=require
DATABASES = {
    "default": dj_database_url.parse(config("DATABASE_URL"), conn_max_age=600, conn_health_checks=True),
}

# WhiteNoise serves the collected static files from the app itself.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# HTTPS is terminated by the host's proxy (Railway), which sets X-Forwarded-Proto.
# Set SECURE_SSL_REDIRECT=False only when running the image over plain HTTP, e.g. a local test.
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=True, cast=bool)
if SECURE_SSL_REDIRECT:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

# HSTS preload is a long-lived promise to browsers; not appropriate for a *.up.railway.app domain.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        "file": {
            "level": "INFO",
            "class": "logging.FileHandler",
            "filename": BASE_DIR / "debug.log",
        },
    },
    "loggers": {
        "django": {"handlers": ["console", "file"], "level": "INFO"},
        "petfa.security": {"handlers": ["console", "file"], "level": "WARNING"},
    },
}
