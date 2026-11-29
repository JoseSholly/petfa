"""Report card pages: who can see them, remarks permissions, printing and fixed query counts."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.capabilities import Capability
from apps.accounts.services import CapabilityService
from apps.assessments.services import ScoreEntryService
from apps.core.terms import FIRST, THIRD
from apps.reports.models import ReportRemark
from apps.students.services import current_session

pytestmark = pytest.mark.django_db


def _qs(term=FIRST):
    return f"?session={current_session()}&term={term}"


def _score_all(world):
    for code in ("PRI2", "PRI3", "PRI4"):
        for subject in ("Mathematics", "English"):
            scheme = world["schemes"][(code, subject)]
            ScoreEntryService(scheme).save(
                {(p, c): Decimal(5) for p in world["pupils"][code] for c in scheme.components.all()}
            )


def test_class_teacher_sees_only_their_class(client, world):
    _score_all(world)
    client.force_login(world["ct"])
    p3, p2 = world["classes"]["PRI3"], world["classes"]["PRI2"]
    html = client.get(reverse("reports:class", args=[p3.uuid]) + _qs()).content.decode()
    assert world["pupils"]["PRI3"][0].full_name in html
    for name in ("reports:class", "reports:print", "reports:remarks"):
        assert client.get(reverse(name, args=[p2.uuid]) + _qs()).status_code == 404, name
    outsider = world["pupils"]["PRI2"][0]
    assert client.get(reverse("reports:student", args=[outsider.uuid]) + _qs()).status_code == 404
    index = client.get(reverse("reports:index")).content.decode()
    assert str(p3.uuid) in index and str(p2.uuid) not in index
    # Forging another class in the picker is refused.
    assert client.get(reverse("reports:index"), {"school_class": p2.uuid}).status_code == 404


def test_subject_teacher_gets_no_report_cards(client, world):
    client.force_login(world["mt"])
    p4 = world["classes"]["PRI4"]
    assert client.get(reverse("reports:class", args=[p4.uuid]) + _qs()).status_code == 404
    index = client.get(reverse("reports:index")).content.decode()
    assert "not class teacher of any class" in index and str(p4.uuid) not in index


def test_capability_off_is_403(client, world, user):
    CapabilityService(user).set(Capability.PRINT_REPORT_CARDS, False)
    client.force_login(world["ct"])
    assert client.get(reverse("reports:index")).status_code == 403
    assert client.get(reverse("reports:class", args=[world["classes"]["PRI3"].uuid])).status_code == 403


def test_staff_cannot_write_head_remarks(client, world, user):
    _score_all(world)
    client.force_login(world["ct"])
    p3 = world["classes"]["PRI3"]
    pupil, outsider = world["pupils"]["PRI3"][0], world["pupils"]["PRI2"][0]
    url = reverse("reports:remarks", args=[p3.uuid])
    html = client.get(url + _qs()).content.decode()
    assert f'name="teacher_{pupil.uuid.hex}"' in html and "head_" not in html.split("<form")[1]
    client.post(
        url,
        {
            "session": current_session(),
            "term": FIRST,
            f"teacher_{pupil.uuid.hex}": "Great work",
            f"head_{pupil.uuid.hex}": "FORGED",
            f"teacher_{outsider.uuid.hex}": "Not my pupil",
        },
    )
    remark = ReportRemark.objects.get(student=pupil)
    assert (remark.teacher_remark, remark.head_remark) == ("Great work", "")
    assert not ReportRemark.objects.filter(student=outsider).exists()
    # The Admin can write the head remark.
    client.force_login(user)
    client.post(url, {"session": current_session(), "term": FIRST, f"head_{pupil.uuid.hex}": "Well done"})
    remark.refresh_from_db()
    assert remark.head_remark == "Well done"


def test_remarks_need_write_capability(client, world, user):
    CapabilityService(user).set(Capability.WRITE_TEACHER_REMARKS, False)
    client.force_login(world["ct"])
    url = reverse("reports:remarks", args=[world["classes"]["PRI3"].uuid]) + _qs()
    assert client.get(url).status_code == 403


def test_print_has_one_card_per_pupil_and_no_outsiders(client, world):
    _score_all(world)
    client.force_login(world["ct"])
    html = client.get(reverse("reports:print", args=[world["classes"]["PRI3"].uuid]) + _qs()).content.decode()
    assert html.count('class="report-card"') == len(world["pupils"]["PRI3"])
    for p in world["pupils"]["PRI2"] + world["pupils"]["PRI4"]:
        assert p.first_name not in html and p.student_id not in html
    single = client.get(reverse("reports:student", args=[world["pupils"]["PRI3"][0].uuid]) + _qs()).content.decode()
    assert single.count('class="report-card"') == 1


def test_every_term_prints_one_card_per_pupil_and_third_term_adds_session_summary(client, world):
    _score_all(world)
    client.force_login(world["ct"])
    url = reverse("reports:print", args=[world["classes"]["PRI3"].uuid])
    pupils = len(world["pupils"]["PRI3"])
    first = client.get(url + _qs(FIRST)).content.decode()
    third = client.get(url + _qs(THIRD)).content.decode()
    for html in (first, third):
        assert html.count('class="report-card"') == pupils
        assert "1st term" not in html and "2nd term" not in html  # no cumulative columns
    assert "Session average" not in first
    assert third.count("Session average") == pupils and third.count("Promotion:") == pupils


def test_profile_link_only_when_allowed(client, world):
    _score_all(world)
    pupil = world["pupils"]["PRI4"][0]
    client.force_login(world["mt"])  # subject teacher: no report cards
    assert reverse("reports:student", args=[pupil.uuid]) not in client.get(pupil.get_absolute_url()).content.decode()
    mine = world["pupils"]["PRI3"][0]
    client.force_login(world["ct"])
    assert reverse("reports:student", args=[mine.uuid]) in client.get(mine.get_absolute_url()).content.decode()


@pytest.mark.parametrize("size", [1, 25])
def test_report_pages_have_flat_query_counts(client, world, make_students, size, django_assert_max_num_queries):
    p3 = world["classes"]["PRI3"]
    make_students(p3, size, prefix="Many")
    _score_all(world)
    client.force_login(world["ct"])
    for name in ("reports:class", "reports:print", "reports:remarks"):
        with django_assert_max_num_queries(18):
            assert client.get(reverse(name, args=[p3.uuid]) + _qs()).status_code == 200, name
