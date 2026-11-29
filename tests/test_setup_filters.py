"""Set up assessment only offers unassessed subjects; class page and report filters."""

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, Subject
from apps.assessments.forms import SchemeForm
from apps.assessments.models import AssessmentScheme
from apps.core.terms import FIRST, SECOND

pytestmark = pytest.mark.django_db


@pytest.fixture
def english(primary3):
    return ClassSubject.objects.create(school_class=primary3, subject=Subject.objects.create(name="English"))


def _offered(form) -> set[str]:
    return {label for value, label in form.subject_options if value}


def test_setup_form_hides_subjects_already_assessed_for_that_term(scheme, english, primary3):
    data = {"school_class": primary3.uuid, "academic_year": scheme.academic_year}
    assert _offered(SchemeForm(data={**data, "term": FIRST})) == {"English"}  # Maths is set up for First Term
    assert _offered(SchemeForm(data={**data, "term": SECOND})) == {"English", "Mathematics"}


def test_setting_up_a_duplicate_is_rejected_with_a_clear_message(auth_client, scheme, primary3):
    response = auth_client.post(
        reverse("assessments:create"),
        {
            "school_class": primary3.uuid,
            "class_subject": scheme.class_subject.uuid,
            "academic_year": scheme.academic_year,
            "term": FIRST,
            "test_count": "2",
            "test_1": "30",
            "test_2": "30",
        },
    )
    assert response.status_code == 200
    assert "already has an assessment for First Term" in response.content.decode()
    assert AssessmentScheme.objects.filter(class_subject=scheme.class_subject).count() == 1


def test_subject_refresh_hides_assessed_subjects_only_when_asked(auth_client, scheme, english, primary3):
    params = {"school_class": primary3.uuid, "academic_year": scheme.academic_year, "term": FIRST}
    url = reverse("assessments:hx_subjects")
    setup = auth_client.get(url, {**params, "unassessed": "1"}).content.decode()
    assert "English" in setup and "Mathematics" not in setup
    picker = auth_client.get(url, params).content.decode()  # Enter scores: every subject
    assert "English" in picker and "Mathematics" in picker
    english_scheme = AssessmentScheme(class_subject=english, academic_year=scheme.academic_year, term=FIRST)
    english_scheme.save()
    done = auth_client.get(url, {**params, "unassessed": "1"}).content.decode()
    assert "Every subject already has an assessment for this term" in done


def test_class_page_has_a_student_filter(auth_client, primary3, make_students):
    make_students(primary3, 3)
    html = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid])).content.decode()
    assert 'id="class-student-filter"' in html and html.count("data-name=") == 3


def test_report_cards_filter_by_session_and_term(client, world):
    from apps.students.services import current_session

    client.force_login(world["ct"])  # class teacher of Basic 3 this session only
    p3 = world["classes"]["PRI3"]
    html = client.get(reverse("reports:class", args=[p3.uuid]) + f"?session={current_session()}&term={FIRST}")
    page = html.content.decode()
    assert 'name="session"' in page and 'name="term"' in page
    assert html.context["sessions"] == [current_session()]  # only sessions they can open
