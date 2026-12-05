"""
Settings shared by every environment of the PETFA school records system. Environment-specific
values live in dev.py and prod.py; secrets and hosts come from environment variables or a
.env file (read by python-decouple).
"""

from pathlib import Path

from decouple import Csv, config

# Project root (the folder containing manage.py).
BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = config("SECRET_KEY")


def env_list(name: str, default: str = "") -> list[str]:
    """Comma-separated env var -> list, ignoring blank entries."""
    return [value for value in config(name, default=default, cast=Csv()) if value]


INSTALLED_APPS = [
    "jazzmin",  # must come before django.contrib.admin
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "widget_tweaks",
    "apps.core",
    "apps.accounts",
    "apps.academics",
    "apps.students",
    "apps.assessments",
    "apps.reports",
    "apps.payments",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "apps.core.middleware.SchoolSettingsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "apps.accounts.middleware.AccessPolicyMiddleware",
    "apps.accounts.middleware.AccessRuleMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.middleware.ForcePasswordChangeMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.school",
                "apps.accounts.context_processors.access",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# DATABASES is set in dev.py (SQLite) and prod.py (DATABASE_URL).

# Argon2 for new and changed passwords. The others stay so existing hashes still verify;
# Django re-hashes them with Argon2 the next time each person signs in.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Authentication
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "apps.accounts.backends.AdminRoleBackend",
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_AGE = 60 * 60 * 8  # one school day

# Security hardening
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"petfa.security": {"handlers": ["console"], "level": "WARNING"}},
}

# School branding shown in the UI
SCHOOL_NAME = config("SCHOOL_NAME", default="PETFA")


# ---------------------------------------------------------------------------
# Django admin (Jazzmin theme). Only the Admin role can open it; see apps/accounts/admin.py.
JAZZMIN_SETTINGS = {
    "site_title": "PETFA admin",
    "site_header": "PETFA",
    "site_brand": "PETFA admin",
    "welcome_sign": "PETFA administration. Admins only.",
    "copyright": "PETFA",
    "search_model": ["students.Student", "auth.User"],
    "user_avatar": None,
    "topmenu_links": [
        {"name": "Open PETFA", "url": "dashboard", "new_window": False},
        {"name": "Staff & assignments", "url": "staff_list"},
        {"model": "students.Student"},
    ],
    "usermenu_links": [{"name": "My account", "url": "my_account", "icon": "fas fa-user"}],
    "show_sidebar": True,
    "navigation_expanded": True,
    "hide_models": ["auth.group"],
    "order_with_respect_to": ["students", "academics", "assessments", "accounts", "core", "auth"],
    "icons": {
        "auth.user": "fas fa-user-shield",
        "students.student": "fas fa-user-graduate",
        "students.enrollment": "fas fa-layer-group",
        "academics.schoolclass": "fas fa-school",
        "academics.subject": "fas fa-book",
        "academics.classsubject": "fas fa-link",
        "assessments.assessmentscheme": "fas fa-clipboard-list",
        "assessments.studentscore": "fas fa-pen",
        "accounts.teachingassignment": "fas fa-chalkboard-teacher",
        "accounts.auditevent": "fas fa-history",
        "core.schoolsettings": "fas fa-sliders-h",
    },
    "default_icon_parents": "fas fa-folder",
    "default_icon_children": "fas fa-circle",
    "related_modal_active": False,
    "changeform_format": "horizontal_tabs",
    "show_ui_builder": False,
}
JAZZMIN_UI_TWEAKS = {
    "theme": "default",
    "navbar": "navbar-white navbar-light",
    "sidebar": "sidebar-light-primary",
    "brand_colour": "navbar-white",
    "accent": "accent-dark",
    "button_classes": {
        "primary": "btn-dark",
        "secondary": "btn-outline-secondary",
        "info": "btn-outline-dark",
        "warning": "btn-warning",
        "danger": "btn-danger",
        "success": "btn-success",
    },
}
