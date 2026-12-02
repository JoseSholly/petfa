"""The class page's Scores tab and Score analysis tile: numbers, scope and empty states."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, Subject
from apps.academics.services import ClassService
from apps.accounts.capabilities import Capability
from apps.accounts.services import AssignmentRow, CapabilityService, StaffService
from apps.assessments.services import AssessmentSchemeService, ClassScoreAnalysis, ScoreEntryService
from apps.core.calendar import current_session, current_term
from apps.core.terms import FIRST, SECOND

from .conftest import make_account

pytestmark = pytest.mark.django_db


def _subject(school_class, name, *, active=True, term=None):
    subject = Subject.objects.create(name=name, active=active)
    cs = ClassSubject.objects.create(school_class=school_class, subject=subject)
    scheme = AssessmentSchemeService().create(cs, current_session(), term or current_term(), [30, 30])
    return cs, scheme


def _mark(scheme, pupil, *marks):
    """Marks in order: test 1, test 2, exam (None leaves a cell empty)."""
    cells = dict(zip(scheme.components.all(), marks, strict=True))
    ScoreEntryService(scheme).save({(pupil, c): (None if v is None else Decimal(v)) for c, v in cells.items()})


@pytest.fixture
def scored_class(primary3, make_students):
    """Four pupils; Maths (A 80, B 60, C 35, D none) and English (A 90, B 30, C and D none).

    Term averages: A 85, B 45, C 35 (Maths only), D none."""
    a, b, c, d = make_students(primary3, 4)
    _, maths = _subject(primary3, "Mathematics")
    _, english = _subject(primary3, "English")
    _mark(maths, a, 30, 25, 25)
    _mark(maths, b, 20, 20, 20)
    _mark(maths, c, 10, 10, 15)
    _mark(english, a, 28, 28, 34)
    _mark(english, b, 10, 10, 10)
    return primary3, (a, b, c, d)


def analyse(school_class):
    loaded = ClassService.detail_queryset().get(pk=school_class.pk)
    return ClassScoreAnalysis().analyse(
        list(loaded.class_subjects.all()), loaded.active_students, current_session(), current_term()
    )


def test_subject_figures(scored_class):
    primary3, _ = scored_class
    maths, english = {s.name: s for s in analyse(primary3).subjects}["Mathematics"], None
    english = {s.name: s for s in analyse(primary3).subjects}["English"]
    assert (maths.pupils, maths.scored, maths.entered, maths.expected) == (4, 3, 9, 12)
    assert (maths.average, maths.highest, maths.lowest) == (Decimal("58.33"), Decimal("80"), Decimal("35"))
    assert maths.pass_rate == 67 and maths.grade.grade == "C"  # 2 of 3 reach the pass mark of 40
    assert (english.scored, english.entered, english.average, english.pass_rate) == (2, 6, Decimal("60.00"), 50)
    assert english.grade.grade == "B"


def test_class_figures_use_each_pupils_term_average(scored_class):
    primary3, (a, b, c, d) = scored_class
    result = analyse(primary3)
    assert (result.pupils, result.scored_pupils) == (4, 3)  # D has no marks at all
    assert result.average == Decimal("55.00") and result.grade.grade == "C"  # (85 + 45 + 35) / 3
    assert result.pass_rate == 67  # A and B of the three scored pupils
    assert (result.marks_entered, result.marks_expected) == (15, 24)
    assert result.entry_percent == round(100 * 15 / 24)
    assert {g.grade: g.count for g in result.distribution} == {"A": 1, "B": 0, "C": 0, "D": 1, "E": 0, "F": 1}
    assert [p.student for p in result.top] == [a, b, c]
    assert [p.student for p in result.watch] == [c]  # only C is below 40; B's 45 passes
    assert result.top[0].average == Decimal("85.00") and result.top[0].subjects == 2


def test_the_pass_mark_comes_from_school_settings(scored_class):
    from apps.core.models import SchoolSettings

    primary3, (a, b, c, d) = scored_class
    school = SchoolSettings.load()
    school.pass_mark = 50
    school.save()
    result = analyse(primary3)
    assert result.pass_rate == 33 and [p.student for p in result.watch] == [c, b]  # lowest first


def test_only_subjects_with_an_assessment_this_term_count(primary3, make_students):
    make_students(primary3, 2)
    _subject(primary3, "Art")
    _subject(primary3, "Dance", active=False)  # switched off
    _subject(primary3, "Music", term=SECOND if current_term() != SECOND else FIRST)  # another term
    ClassSubject.objects.create(school_class=primary3, subject=Subject.objects.create(name="Craft"))  # none at all
    assert [s.name for s in analyse(primary3).subjects] == ["Art"]


def test_a_class_with_no_marks_has_no_averages(primary3, make_students):
    make_students(primary3, 3)
    _subject(primary3, "Art")
    result = analyse(primary3)
    assert not result.has_scores and result.average is None and result.grade is None and result.pass_rate is None
    assert result.top == [] and result.watch == [] and result.subjects[0].average is None


# ----- The page -----


def test_admin_sees_the_tile_the_tab_and_the_numbers(auth_client, scored_class):
    primary3, _ = scored_class
    response = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid]))
    html = response.content.decode()
    assert response.context["can_analyse"] and response.context["show_pupil_lists"]
    assert "Score analysis" in html and "Grade C" in html and "class average · 67% pass" in html
    assert "62% of marks entered" in html or "63% of marks entered" in html  # 15 of 24
    assert ">Scores</button>" in html and "'scores'" in html  # the tab and its deep link
    assert "Score analysis by subject" in html and "Top performers" in html and "Needs attention" in html
    assert "Pupil0" in html  # the ranking links to pupils


def test_page_without_marks_shows_the_empty_state(auth_client, primary3, make_students):
    make_students(primary3, 2)
    _subject(primary3, "Art")
    html = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid])).content.decode()
    assert "No scores yet" in html  # the tile
    assert "No scores have been entered for this term yet." in html
    assert "Score analysis by subject" not in html


def test_without_the_view_results_capability_the_tile_and_tab_are_hidden(client, scored_class, user):
    primary3, _ = scored_class
    teacher = make_account("t@petfa.test")
    StaffService(user).set_assignments(teacher, current_session(), [AssignmentRow(primary3, True, [])])
    CapabilityService(user).set(Capability.VIEW_RESULTS, False)
    client.force_login(teacher)
    response = client.get(reverse("academics:class_detail", args=[primary3.uuid]))
    html = response.content.decode()
    assert response.status_code == 200 and response.context["analysis"] is None
    assert "Score analysis" not in html and ">Scores</button>" not in html


def test_a_subject_teacher_sees_only_their_subject_and_no_pupil_rankings(client, scored_class, user):
    primary3, _ = scored_class
    maths = Subject.objects.get(name="Mathematics")
    teacher = make_account("t@petfa.test")
    StaffService(user).set_assignments(teacher, current_session(), [AssignmentRow(primary3, False, [maths])])
    CapabilityService(user).set(Capability.VIEW_RESULTS, True)
    client.force_login(teacher)
    response = client.get(reverse("academics:class_detail", args=[primary3.uuid]))
    html = response.content.decode()
    assert [s.name for s in response.context["analysis"].subjects] == ["Mathematics"]
    assert response.context["analysis_partial"] and not response.context["show_pupil_lists"]
    assert "Your subjects only" in html
    assert "Top performers" not in html and "Needs attention" not in html  # other subjects' marks stay private


def test_the_class_teacher_sees_every_subject_and_the_rankings(client, scored_class, user):
    primary3, _ = scored_class
    teacher = make_account("t@petfa.test")
    StaffService(user).set_assignments(teacher, current_session(), [AssignmentRow(primary3, True, [])])
    CapabilityService(user).set(Capability.VIEW_RESULTS, True)
    client.force_login(teacher)
    response = client.get(reverse("academics:class_detail", args=[primary3.uuid]))
    assert len(response.context["analysis"].subjects) == 2
    assert not response.context["analysis_partial"] and response.context["show_pupil_lists"]
