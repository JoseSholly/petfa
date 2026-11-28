"""Staff only see and change what their assignments cover (no BOLA/IDOR)."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject
from apps.accounts.capabilities import Capability
from apps.accounts.services import CapabilityService, StaffService
from apps.assessments.models import StudentScore
from apps.core.terms import FIRST
from apps.students.models import Student
from apps.students.services import current_session

pytestmark = pytest.mark.django_db


def _as(client, user):
    client.force_login(user)
    return client


# ----- Objects outside scope are 404 -----


def test_class_teacher_cannot_open_other_class_objects(client, world):
    c = _as(client, world["ct"])
    other_pupil = world["pupils"]["PRI2"][0]
    other_scheme = world["schemes"][("PRI2", "Mathematics")]
    for url in [
        reverse("students:detail", args=[other_pupil.uuid]),
        reverse("assessments:scores", args=[other_scheme.uuid]),
        reverse("assessments:results", args=[other_scheme.uuid]),
        reverse("academics:class_detail", args=[world["classes"]["PRI2"].uuid]),
    ]:
        assert c.get(url).status_code == 404, url
    # Own class works.
    assert c.get(reverse("students:detail", args=[world["pupils"]["PRI3"][0].uuid])).status_code == 200
    assert c.get(reverse("assessments:scores", args=[world["schemes"][("PRI3", "English")].uuid])).status_code == 200


def test_subject_teacher_only_gets_their_subject(client, world):
    c = _as(client, world["mt"])
    assert (
        c.get(reverse("assessments:scores", args=[world["schemes"][("PRI4", "Mathematics")].uuid])).status_code == 200
    )
    assert c.get(reverse("assessments:scores", args=[world["schemes"][("PRI4", "English")].uuid])).status_code == 404
    assert (
        c.get(reverse("assessments:scores", args=[world["schemes"][("PRI3", "Mathematics")].uuid])).status_code == 404
    )


def test_score_post_for_other_class_changes_nothing(client, world):
    c = _as(client, world["ct"])
    scheme = world["schemes"][("PRI2", "Mathematics")]
    pupil = world["pupils"]["PRI2"][0]
    comp = scheme.components.first()
    response = c.post(reverse("assessments:scores", args=[scheme.uuid]), {f"s_{pupil.uuid.hex}_{comp.uuid.hex}": "9"})
    assert response.status_code == 404 and not StudentScore.objects.exists()


def test_smuggled_pupil_in_own_sheet_is_ignored(client, world):
    """A Primary 2 pupil's UUID posted into a Primary 3 sheet is never read or saved."""
    c = _as(client, world["ct"])
    scheme = world["schemes"][("PRI3", "Mathematics")]
    comp = scheme.components.first()
    outsider = world["pupils"]["PRI2"][0]
    insider = world["pupils"]["PRI3"][0]
    c.post(
        reverse("assessments:scores", args=[scheme.uuid]),
        {
            f"s_{outsider.uuid.hex}_{comp.uuid.hex}": "9",
            f"s_{insider.uuid.hex}_{comp.uuid.hex}": "7",
        },
    )
    assert list(StudentScore.objects.values_list("student_id", "score")) == [(insider.id, Decimal("7.00"))]


# ----- Lists, search, dashboard and HTMX never show outsiders -----


def _outsider_tokens(world, *codes):
    tokens = []
    for code in codes:
        for p in world["pupils"][code]:
            tokens += [p.first_name, p.student_id, str(p.uuid)]
    return tokens


def test_no_outsider_data_on_staff_pages(client, world):
    c = _as(client, world["ct"])
    pages = [
        reverse("dashboard"),
        reverse("students:list"),
        reverse("students:list") + "?status=all",
        reverse("academics:class_list"),
        reverse("assessments:list"),
        reverse("results_index"),
        reverse("academics:class_detail", args=[world["classes"]["PRI3"].uuid]),
    ]
    html = "".join(c.get(u).content.decode() for u in pages)
    html += c.get(reverse("search"), {"q": "ey"}, HTTP_HX_REQUEST="true").content.decode()
    for token in _outsider_tokens(world, "PRI2", "PRI4"):
        assert token not in html, token
    assert world["pupils"]["PRI3"][0].first_name in html


def test_dropdowns_only_offer_assigned_classes_and_subjects(client, world):
    c = _as(client, world["mt"])
    html = c.get(reverse("assessments:enter_scores")).content.decode()
    assert str(world["classes"]["PRI4"].uuid) in html
    assert str(world["classes"]["PRI3"].uuid) not in html and str(world["classes"]["PRI2"].uuid) not in html
    options = c.get(
        reverse("assessments:hx_subjects"),
        {
            "school_class": world["classes"]["PRI4"].uuid,
            "academic_year": current_session(),
        },
    ).content.decode()
    assert "Mathematics" in options and "English" not in options
    # Asking for another class's subjects returns nothing.
    options = c.get(
        reverse("assessments:hx_subjects"),
        {
            "school_class": world["classes"]["PRI2"].uuid,
            "academic_year": current_session(),
        },
    ).content.decode()
    assert "Mathematics" not in options


def test_picker_rejects_class_outside_scope(client, world):
    c = _as(client, world["mt"])
    cs = ClassSubject.objects.get(school_class=world["classes"]["PRI2"], subject__name="Mathematics")
    response = c.get(
        reverse("assessments:enter_scores"),
        {
            "school_class": world["classes"]["PRI2"].uuid,
            "class_subject": cs.uuid,
            "academic_year": current_session(),
            "term": FIRST,
        },
    )
    assert response.status_code == 200  # form re-shown with errors, no redirect to the sheet


def test_profile_hides_results_outside_scope(client, world, user):
    """A subject teacher sees only their subject's results on a pupil's profile."""
    from apps.assessments.services import ScoreEntryService

    pupil = world["pupils"]["PRI4"][0]
    for subj in ("Mathematics", "English"):
        scheme = world["schemes"][("PRI4", subj)]
        ScoreEntryService(scheme, user).save({(pupil, scheme.components.first()): Decimal(5)})
    html = _as(client, world["mt"]).get(reverse("students:detail", args=[pupil.uuid])).content.decode()
    results = html.split('id="results-title"')[1]
    assert "Mathematics" in results and "English" not in results


# ----- Capabilities -----


def test_capability_defaults_and_toggles(client, world, user):
    c = _as(client, world["ct"])
    p3 = world["classes"]["PRI3"]
    data = {"first_name": "New", "last_name": "Pupil", "school_class": p3.uuid, "active": "on"}
    assert c.get(reverse("students:create")).status_code == 403  # off by default
    CapabilityService(user).set(Capability.REGISTER_STUDENTS, True)
    assert c.post(reverse("students:create"), data).status_code == 302
    assert Student.objects.filter(first_name="New", school_class=p3).exists()
    # Registering into a class they don't teach fails validation.
    response = c.post(
        reverse("students:create"), {**data, "first_name": "Sneaky", "school_class": world["classes"]["PRI2"].uuid}
    )
    assert response.status_code == 200 and not Student.objects.filter(first_name="Sneaky").exists()
    # Turning a capability off applies on the very next request.
    CapabilityService(user).set(Capability.ENTER_SCORES, False)
    assert c.get(reverse("assessments:scores", args=[world["schemes"][("PRI3", "English")].uuid])).status_code == 403


def test_edit_cannot_move_pupil_to_other_class(client, world, user):
    CapabilityService(user).set(Capability.EDIT_STUDENTS, True)
    c = _as(client, world["ct"])
    pupil = world["pupils"]["PRI3"][0]
    c.post(
        reverse("students:edit", args=[pupil.uuid]),
        {
            "first_name": pupil.first_name,
            "last_name": pupil.last_name,
            "school_class": world["classes"]["PRI2"].uuid,
            "active": "on",
        },
    )
    pupil.refresh_from_db()
    assert pupil.school_class.code == "PRI3"


def test_removing_assignment_applies_immediately(client, world, user):
    c = _as(client, world["ct"])
    url = reverse("students:detail", args=[world["pupils"]["PRI3"][0].uuid])
    assert c.get(url).status_code == 200
    StaffService(user).set_assignments(world["ct"], current_session(), [])
    assert c.get(url).status_code == 404


def test_permissions_page(client, user, world):
    c = _as(client, user)
    c.post(reverse("permissions"), {"enter_scores": "1", "view_students": "1"})
    state = CapabilityService.state()
    assert state[Capability.ENTER_SCORES] and state[Capability.VIEW_STUDENTS]
    assert not state[Capability.VIEW_RESULTS]
    assert _as(client, world["ct"]).post(reverse("permissions"), {"register_students": "1"}).status_code == 403
    assert not CapabilityService.state()[Capability.REGISTER_STUDENTS]


def test_staff_sidebar_hides_admin_sections(client, world):
    html = _as(client, world["ct"]).get(reverse("dashboard")).content.decode()
    assert reverse("settings") not in html and reverse("staff_list") not in html
    assert "My classes" in html
