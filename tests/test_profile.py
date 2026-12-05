from decimal import Decimal

import pytest

from apps.academics.models import ClassSubject, Subject
from apps.assessments.models import StudentScore
from apps.assessments.services import AssessmentSchemeService, StudentResultService

pytestmark = pytest.mark.django_db


def _scheme(school_class, subject_name, year, term, tests=(10, 10, 10)):
    subject, _ = Subject.objects.get_or_create(name=subject_name)
    cs, _ = ClassSubject.objects.get_or_create(school_class=school_class, subject=subject)
    return AssessmentSchemeService().create(cs, year, term, list(tests))


def _score(student, scheme, values):
    """values aligned with components; None = not entered. Written directly (history may be in another class)."""
    for component, value in zip(scheme.components.all(), values, strict=True):
        if value is not None:
            StudentScore.objects.create(student=student, component=component, score=Decimal(value))


@pytest.fixture
def history(primary2, primary3, make_students):
    """A pupil with last session in Basic 2 (two terms) and this session in Basic 3 (one term)."""
    pupil = make_students(primary3, 1)[0]
    _score(pupil, _scheme(primary2, "Mathematics", "2025/2026", "FIRST"), [8, 7, 9, 56])  # 80 A
    _score(pupil, _scheme(primary2, "English", "2025/2026", "FIRST"), [6, 6, 6, 42])  # 60 C
    _score(pupil, _scheme(primary2, "Mathematics", "2025/2026", "SECOND"), [9, 9, 9, 63])  # 90 A
    _score(pupil, _scheme(primary3, "Mathematics", "2026/2027", "FIRST"), [5, 5, None, None])  # 10, in progress
    return pupil


def test_results_grouped_by_session_then_term(history):
    sessions = StudentResultService(history).by_session()
    assert [s.academic_year for s in sessions] == ["2026/2027", "2025/2026"]  # newest first

    last = sessions[1]
    assert [t.term for t in last.terms] == ["FIRST", "SECOND"]
    first_term = last.terms[0]
    assert first_term.school_class.name == "Basic 2"
    assert [(r.subject.name, r.total, r.grade.grade) for r in first_term.subjects] == [
        ("English", 60, "B"),
        ("Mathematics", 80, "A"),
    ]
    maths = first_term.subjects[1]
    assert (maths.tests, maths.tests_max, maths.exam, maths.exam_max) == (24, 30, 56, 70)
    assert first_term.average == Decimal("70.00") and first_term.grade.grade == "A"
    assert last.average == Decimal("80.00")  # mean of term averages 70 and 90

    current = sessions[0].terms[0]
    assert current.incomplete_count == 1 and current.subjects[0].exam is None


def test_filters_by_session_and_term(history):
    service = StudentResultService(history)
    assert service.sessions() == ["2026/2027", "2025/2026"]
    only_last = service.by_session(academic_year="2025/2026")
    assert [s.academic_year for s in only_last] == ["2025/2026"]
    second_terms = service.by_session(term="SECOND")
    assert [(s.academic_year, [t.term for t in s.terms]) for s in second_terms] == [("2025/2026", ["SECOND"])]
    assert service.by_session(academic_year="2026/2027", term="THIRD") == []


def _results_section(client, url, params=None) -> str:
    """The rendered results, after the filter form (excludes profile details and filter options)."""
    html = client.get(url, params or {}).content.decode()
    return html.split('id="results-title"')[1].split("</form>", 1)[1].split("</main>", 1)[0]


def test_profile_page_shows_id_and_filters(auth_client, history):
    url = history.get_absolute_url()
    assert history.student_id in auth_client.get(url).content.decode()
    results = _results_section(auth_client, url)
    assert "2025/2026 session" in results and "2026/2027 session" in results and "Second Term" in results

    results = _results_section(auth_client, url, {"session": "2025/2026", "term": "SECOND"})
    assert "2025/2026 session" in results and "Second Term" in results
    assert "2026/2027 session" not in results and "First Term" not in results

    results = _results_section(auth_client, url, {"session": "2026/2027", "term": "THIRD"})
    assert "No results for the selected session and term" in results

    # An unknown session is ignored rather than causing an error.
    assert auth_client.get(url, {"session": "1900/1901"}).status_code == 200


@pytest.mark.parametrize("extra_subjects", [0, 8])
def test_profile_query_count_is_flat(auth_client, history, primary2, django_assert_max_num_queries, extra_subjects):
    for i in range(extra_subjects):
        for term in ("FIRST", "SECOND", "THIRD"):
            _score(history, _scheme(primary2, f"Subject {i}", "2025/2026", term), [5, 5, 5, 35])
    with django_assert_max_num_queries(13):  # +1: school settings (current term); +4: the school fees panel
        assert auth_client.get(history.get_absolute_url()).status_code == 200
