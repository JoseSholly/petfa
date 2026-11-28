"""Remembers the last-used class, session and term so pickers come pre-filled."""

from django.utils import timezone

from .terms import academic_year_for, term_for

SESSION_KEY = "petfa_prefs"


def get_prefs(request) -> dict:
    today = timezone.localdate()
    prefs = {"academic_year": academic_year_for(today), "term": term_for(today), "school_class": None}
    prefs.update({k: v for k, v in request.session.get(SESSION_KEY, {}).items() if v})
    return prefs


def remember(request, **values) -> None:
    stored = dict(request.session.get(SESSION_KEY, {}))
    stored.update({k: str(v) for k, v in values.items() if v})
    request.session[SESSION_KEY] = stored
