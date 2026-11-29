"""The school's current session and term.

An Admin can set both in Settings → General. Whatever is left blank is worked out from
the date (September–July sessions; Sep–Dec First, Jan–Apr Second, May–Aug Third Term).
Everything that needs "now" (dashboard, pickers, report cards, promotion) asks here.
"""

import datetime

from django.utils import timezone

from .terms import TERM_CHOICES, academic_year_for, term_for


def _settings():
    from .models import SchoolSettings

    return SchoolSettings.load()


def current_session(on: datetime.date | None = None) -> str:
    return _settings().current_session or academic_year_for(on or timezone.localdate())


def current_term(on: datetime.date | None = None) -> str:
    return _settings().current_term or term_for(on or timezone.localdate())


def current_term_label(on: datetime.date | None = None) -> str:
    return dict(TERM_CHOICES)[current_term(on)]


def is_set_by_school() -> bool:
    """True when an Admin has fixed the session or term instead of using the date."""
    school = _settings()
    return bool(school.current_session or school.current_term)
