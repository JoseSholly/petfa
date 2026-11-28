import datetime
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.assessments.services import ScoreEntryService
from apps.core.charts import build_chart
from apps.core.services import DashboardService


def test_chart_geometry():
    chart = build_chart([("1 Apr", 0), ("2 Apr", 5), ("3 Apr", 10)], width=100, height=50, pad_top=10)
    assert chart.peak == 10
    assert [(p.x, p.y) for p in chart.points] == [(0, 50), (50, 30), (100, 10)]
    assert chart.line_path == "M0,50 L50.0,30.0 L100.0,10.0".replace("M0,50", "M0.0,50.0")
    assert chart.area_path.endswith("L100,50 L0,50 Z")
    assert len(chart.bars) == 3 and chart.bars[0][3] == 0  # zero value -> zero-height bar


def test_chart_handles_all_zero_series():
    chart = build_chart([("a", 0), ("b", 0)], width=10, height=10)
    assert all(p.y == 10 for p in chart.points) and chart.peak == 0


@pytest.mark.django_db
def test_landing_is_public_and_signed_in_staff_skip_it(client, user):
    response = client.get(reverse("landing"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Every score, every pupil" in html and 'action="/accounts/login/"' in html
    client.force_login(user)
    assert client.get(reverse("landing")).url == reverse("dashboard")


@pytest.mark.django_db
def test_landing_username_prefills_login(client):
    html = client.get(reverse("login"), {"email": "mrs.bello@petfa.test"}).content.decode()
    assert 'value="mrs.bello@petfa.test"' in html


@pytest.mark.django_db
def test_term_snapshot_and_activity(scheme, primary3, make_students, user):
    today = datetime.date(2026, 11, 28)  # First Term 2026/2027, matching the scheme fixture
    from apps.accounts.policy import AccessPolicy

    service = DashboardService(AccessPolicy(user))
    assert service.term_snapshot(today).schemes == 1
    assert service.term_snapshot(today).awaiting_scores == 1

    students = make_students(primary3, 3)
    ScoreEntryService(scheme, user).save({(s, scheme.components.first()): Decimal(5) for s in students})
    snapshot = service.term_snapshot(today)
    assert (snapshot.schemes_with_scores, snapshot.awaiting_scores) == (1, 0)

    activity = service.score_activity(days=7)
    assert activity.total == 3 and len(activity.chart.points) == 7
    assert activity.chart.points[-1].value == 3


@pytest.mark.django_db
def test_dashboard_renders_chart(auth_client):
    html = auth_client.get(reverse("dashboard")).content.decode()
    assert 'id="activity-chart"' in html and 'id="activity-points"' in html and "Current term" in html
