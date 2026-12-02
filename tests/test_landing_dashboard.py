import datetime
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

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
    assert 'id="activity-chart"' in html and 'id="activity-points"' in html and "Assessments this term" in html


@pytest.mark.django_db
def test_activity_compares_with_the_previous_period(scheme, primary3, make_students, user):
    from apps.accounts.policy import AccessPolicy
    from apps.assessments.models import StudentScore

    a, b = make_students(primary3, 2)
    component = scheme.components.first()
    ScoreEntryService(scheme, user).save({(a, component): Decimal(5)})
    StudentScore.objects.update(created_at=timezone.now() - datetime.timedelta(days=40))
    service = DashboardService(AccessPolicy(user))

    activity = service.score_activity()
    assert (activity.total, activity.prior_total, activity.change_pct) == (0, 1, -100)
    assert activity.prior_chart.points[-1].value == 1

    ScoreEntryService(scheme, user).save({(b, component): Decimal(5)})
    activity = service.score_activity()
    assert (activity.total, activity.prior_total, activity.change_pct) == (1, 1, 0)
    # Both lines share one scale, so equal totals end at the same height.
    assert activity.chart.points[-1].y == activity.prior_chart.points[-1].y


@pytest.mark.django_db
def test_class_progress_pipeline_and_actions(world, user):
    from apps.accounts.policy import AccessPolicy
    from apps.assessments.models import AssessmentScheme

    p2, p3 = world["classes"]["PRI2"], world["classes"]["PRI3"]
    maths = world["schemes"][("PRI3", "Mathematics")]
    ScoreEntryService(maths, user).save({(world["pupils"]["PRI3"][0], maths.components.first()): Decimal(5)})
    AssessmentScheme.objects.filter(pk=world["schemes"][("PRI2", "English")].pk).delete()

    service = DashboardService(AccessPolicy(user))
    rows = {r.school_class: r for r in service.class_progress()}
    assert (rows[p3].subjects, rows[p3].scored, rows[p3].awaiting, rows[p3].not_set_up) == (2, 1, 1, 0)
    assert (rows[p2].scored, rows[p2].awaiting, rows[p2].not_set_up) == (0, 1, 1)
    assert rows[p3].staff == 1 and rows[p2].is_unstaffed and rows[p2].is_lagging and not rows[p3].is_lagging

    pipeline = service.pipeline(list(rows.values()))
    assert (pipeline.scored, pipeline.awaiting, pipeline.not_set_up) == (1, 4, 1)
    assert sum(s["count"] for s in pipeline.stages) == pipeline.total == 6

    actions = service.actions(list(rows.values()), pipeline)
    assert [a.tone for a in actions] == ["error", "warning", "neutral"]
    assert p2.name in actions[0].detail and actions[0].url.endswith("#staff")
    assert actions[2].url == f"{p2.get_absolute_url()}#subjects"


@pytest.mark.django_db
def test_staff_progress_only_covers_their_subjects(world):
    from apps.accounts.policy import AccessPolicy

    service = DashboardService(AccessPolicy(world["mt"]))  # teaches Maths in Basic 4 only
    rows = service.class_progress()
    assert [(r.school_class, r.subjects, r.staff) for r in rows] == [(world["classes"]["PRI4"], 1, None)]
    assert all(a.tone != "error" for a in service.actions(rows, service.pipeline(rows)))


@pytest.mark.django_db
def test_staffing_figures_are_for_admins_only(client, world, user):
    client.force_login(user)
    html = client.get(reverse("dashboard")).content.decode()
    assert "Staffing coverage" in html and "Progress by class" in html and "No staff" in html
    client.force_login(world["ct"])
    html = client.get(reverse("dashboard")).content.decode()
    assert "Staffing coverage" not in html and "My classes" in html and "Progress by class" in html
