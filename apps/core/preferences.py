"""Remembers the last-used class, session and term so pickers come pre-filled."""

from .calendar import current_session, current_term

SESSION_KEY = "petfa_prefs"


def get_prefs(request) -> dict:
    prefs = {"academic_year": current_session(), "term": current_term(), "school_class": None}
    prefs.update({k: v for k, v in request.session.get(SESSION_KEY, {}).items() if v})
    return prefs


def remember(request, **values) -> None:
    stored = dict(request.session.get(SESSION_KEY, {}))
    stored.update({k: str(v) for k, v in values.items() if v})
    request.session[SESSION_KEY] = stored
