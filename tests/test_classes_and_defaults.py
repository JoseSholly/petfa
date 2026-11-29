"""KG classes and Basic names, and the school-wide default assessment structure."""

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.accounts.models import AuditEvent
from apps.assessments.forms import SchemeForm
from apps.assessments.models import AssessmentScheme
from apps.assessments.services import AssessmentSchemeService
from apps.core.models import SchoolSettings
from apps.core.terms import FIRST, SECOND
from apps.students.promotion import PromotionService
from apps.students.services import current_session

from .conftest import make_account

pytestmark = pytest.mark.django_db


# ----- Classes -----


def test_eleven_classes_in_school_order():
    names = list(SchoolClass.objects.order_by("level_order").values_list("name", flat=True))
    assert names == [
        "Creche",
        "KG 1",
        "KG 2",
        "Nursery 1",
        "Nursery 2",
        *[f"Basic {n}" for n in range(1, 7)],
    ]
    assert SchoolClass.objects.get(code="PRI3").name == "Basic 3"  # codes are unchanged


def test_promotion_chain_runs_through_kg_and_graduates_from_basic_6():
    service = PromotionService(None)
    chain = [c.code for c in SchoolClass.objects.order_by("level_order")]
    for current, following in zip(chain, chain[1:], strict=False):
        assert service.next_class(SchoolClass.objects.get(code=current)).code == following
    assert service.next_class(SchoolClass.objects.get(code="PRI6")) is None


def test_kg_is_early_years_and_always_suggested_to_move_up():
    service = PromotionService(None)
    for code in ("CRE", "KG1", "KG2", "NUR1", "NUR2"):
        assert service.is_early_years(SchoolClass.objects.get(code=code)), code
    assert not service.is_early_years(SchoolClass.objects.get(code="PRI1"))
    suggestion, _reason = service.suggest(SchoolClass.objects.get(code="KG1"), None)
    assert suggestion == "PROMOTE"


# ----- School default assessment -----


def test_default_is_two_tests_of_30_and_exam_40():
    school = SchoolSettings.load()
    assert school.default_test_marks == [30, 30]
    assert school.default_exam_mark == 40
    assert school.default_structure_label == "Test 1 /30 · Test 2 /30 · Exam /40"


def _post_settings(client, **marks):
    data = {"pass_mark": "40", "default-test_count": str(len(marks))}
    data.update({f"default-{k}": str(v) for k, v in marks.items()})
    return client.post(reverse("settings"), data)


def test_settings_saves_the_default_and_audits_the_change(auth_client):
    response = _post_settings(auth_client, test_1=20, test_2=20, test_3=10)
    assert response.status_code == 302
    assert SchoolSettings.load().default_test_marks == [20, 20, 10]
    event = AuditEvent.objects.get(action="settings.assessment_default_changed")
    assert event.detail == {"previous": [30, 30], "new": [20, 20, 10]}


@pytest.mark.parametrize("marks", [{"test_1": 60, "test_2": 40}, {"test_1": 0}])
def test_settings_rejects_a_default_that_leaves_no_exam_or_has_empty_tests(auth_client, marks):
    response = _post_settings(auth_client, **marks)
    assert response.status_code == 200
    assert SchoolSettings.load().default_test_marks == [30, 30]
    assert response.context["default_form"].errors


def test_settings_is_admin_only(client, user):
    client.force_login(make_account("t@petfa.test"))
    assert _post_settings(client, test_1=10).status_code == 403
    assert SchoolSettings.load().default_test_marks == [30, 30]


def test_setup_form_starts_from_the_default():
    school = SchoolSettings.load()
    school.default_test_marks = [15, 15, 20]
    school.save()
    form = SchemeForm()
    assert form.fields["test_count"].initial == 3
    assert [form.fields[f"test_{i}"].initial for i in (1, 2, 3, 4)] == [15, 15, 20, None]


def _picker(client, cs, term=FIRST):
    return client.get(
        reverse("assessments:enter_scores"),
        {
            "school_class": cs.school_class.uuid,
            "class_subject": cs.uuid,
            "academic_year": current_session(),
            "term": term,
        },
    )


def test_opening_a_score_sheet_sets_it_up_from_the_default(auth_client, maths):
    response = _picker(auth_client, maths)
    scheme = AssessmentScheme.objects.get(class_subject=maths, academic_year=current_session(), term=FIRST)
    assert response.url == reverse("assessments:scores", args=[scheme.uuid])
    assert [(c.kind, c.max_mark) for c in scheme.components.all()] == [("TEST", 30), ("TEST", 30), ("EXAM", 40)]
    # A second visit opens the same sheet; nothing is duplicated.
    assert _picker(auth_client, maths).url == response.url
    assert AssessmentScheme.objects.filter(class_subject=maths).count() == 1


def test_teacher_without_setup_permission_gets_a_default_sheet_inside_their_assignment(client, world):
    teacher = world["mt"]  # Basic 4 Maths teacher; staff can't set up assessments by default
    p4_maths = ClassSubject.objects.get(school_class=world["classes"]["PRI4"], subject__name="Mathematics")
    AssessmentScheme.objects.filter(class_subject=p4_maths).delete()
    client.force_login(teacher)
    response = _picker(client, p4_maths, term=SECOND)
    scheme = AssessmentScheme.objects.get(class_subject=p4_maths, term=SECOND)
    assert response.url == reverse("assessments:scores", args=[scheme.uuid])

    # Outside their assignment nothing is created.
    p2_maths = ClassSubject.objects.get(school_class=world["classes"]["PRI2"], subject__name="Mathematics")
    before = AssessmentScheme.objects.count()
    assert _picker(client, p2_maths, term=SECOND).status_code == 200  # form re-shown with errors
    assert AssessmentScheme.objects.count() == before


def test_changing_the_default_leaves_existing_schemes_alone(auth_client, scheme):
    before = [c.max_mark for c in scheme.components.all()]
    _post_settings(auth_client, test_1=50)
    assert [c.max_mark for c in scheme.components.all()] == before


def test_create_default_returns_an_existing_scheme(primary3, user):
    cs = ClassSubject.objects.create(school_class=primary3, subject=Subject.objects.create(name="Art"))
    service = AssessmentSchemeService(user)
    first = service.create_default(cs, current_session(), FIRST)
    assert service.create_default(cs, current_session(), FIRST) == first


def test_staff_dashboard_lists_subjects_not_started_yet(client, world):
    client.force_login(world["ct"])  # Basic 3 class teacher; Maths and English have First Term schemes
    english = ClassSubject.objects.get(school_class=world["classes"]["PRI3"], subject__name="English")
    AssessmentScheme.objects.filter(class_subject=english).delete()
    html = client.get(reverse("dashboard")).content.decode()
    assert "not started, opens a new score sheet" in html
    assert f"class_subject={english.uuid}" in html
