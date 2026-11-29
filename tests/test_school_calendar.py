"""The school's current session and term: set in Settings, or worked out from the date."""

import datetime

import pytest
from django.urls import reverse

from apps.accounts.models import AuditEvent
from apps.core import calendar
from apps.core.models import SchoolSettings
from apps.core.terms import academic_year_for, term_for
from apps.students.promotion import promotion_window

pytestmark = pytest.mark.django_db


def _set(session="", term=""):
    school = SchoolSettings.load()
    school.current_session, school.current_term = session, term
    school.save()


def test_blank_settings_follow_the_date():
    on = datetime.date(2027, 2, 10)
    assert calendar.current_session(on) == academic_year_for(on) == "2026/2027"
    assert calendar.current_term(on) == term_for(on) == "SECOND"
    assert not calendar.is_set_by_school()


def test_admin_setting_wins_over_the_date():
    _set("2025/2026", "THIRD")
    on = datetime.date(2027, 2, 10)
    assert calendar.current_session(on) == "2025/2026"
    assert calendar.current_term(on) == "THIRD"
    assert calendar.current_term_label() == "Third Term"
    assert calendar.is_set_by_school()


def test_sidebar_and_dashboard_show_the_school_setting(auth_client):
    _set("2026/2027", "THIRD")
    html = auth_client.get(reverse("dashboard")).content.decode()
    assert "Third Term" in html and "2026/2027" in html
    assert "Third Term · 2026/2027" in html  # the dashboard's Current term panel


def test_promotion_opens_when_the_school_says_it_is_third_term():
    session = calendar.current_session()
    _set(session, "FIRST")
    open_, reason = promotion_window(session)
    assert not open_ and "First Term" in reason
    _set(session, "THIRD")
    assert promotion_window(session) == (True, "")


def test_settings_page_saves_and_audits_the_calendar(auth_client):
    response = auth_client.post(
        reverse("settings"), {"pass_mark": "40", "current_session": "2026/2027", "current_term": "SECOND"}
    )
    assert response.status_code == 302
    school = SchoolSettings.load()
    assert (school.current_session, school.current_term) == ("2026/2027", "SECOND")
    event = AuditEvent.objects.get(action="settings.calendar_changed")
    assert event.detail == {"session": "2026/2027", "term": "SECOND"}
    # Back to "from the date".
    auth_client.post(reverse("settings"), {"pass_mark": "40", "current_session": "", "current_term": ""})
    assert not calendar.is_set_by_school()


def test_settings_rejects_an_unknown_term(auth_client):
    response = auth_client.post(reverse("settings"), {"pass_mark": "40", "current_term": "FOURTH"})
    assert response.status_code == 200
    assert SchoolSettings.load().current_term == ""
