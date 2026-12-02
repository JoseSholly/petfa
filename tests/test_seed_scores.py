"""The seed_scores command: random marks for a class, only where an assessment exists."""

from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.academics.models import ClassSubject, Subject
from apps.accounts.models import AuditEvent
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.assessments.services import AssessmentSchemeService
from apps.core.calendar import current_session, current_term
from apps.core.terms import FIRST, SECOND, THIRD

pytestmark = pytest.mark.django_db


def run(*args) -> str:
    out = StringIO()
    call_command("seed_scores", *args, stdout=out)
    return out.getvalue()


def _subject(school_class, name, *, assessment=True, term=None):
    cs = ClassSubject.objects.create(school_class=school_class, subject=Subject.objects.create(name=name))
    if assessment:
        AssessmentSchemeService().create_default(cs, current_session(), term or current_term())
    return cs


def _scores(school_class=None):
    qs = StudentScore.objects.all()
    return qs.filter(component__scheme__class_subject__school_class=school_class) if school_class else qs


@pytest.fixture
def class_with_pupils(primary3, make_students):
    pupils = make_students(primary3, 4)
    _subject(primary3, "Mathematics")
    _subject(primary3, "English")
    return primary3, pupils


def test_fills_every_pupil_in_every_subject_with_an_assessment(class_with_pupils):
    primary3, pupils = class_with_pupils
    out = run("PRI3")
    # 4 pupils x (2 tests + exam) x 2 subjects
    assert _scores().count() == 4 * 3 * 2
    assert "Mathematics: 12 marks for 4 pupils" in out and "Wrote 24 marks in 2 subject(s)" in out
    assert AuditEvent.objects.filter(action="scores.seeded").count() == 1
    for score in _scores().select_related("component"):
        assert 0 <= score.score <= score.component.max_mark and score.score == score.score.to_integral_value()


def test_marks_look_like_a_pupil_not_noise(class_with_pupils):
    """A pupil's marks hang together across subjects (a steady ability), so totals differ between pupils."""
    run("PRI3", "--seed", "1")
    totals = {}
    for s in _scores().select_related("component"):
        totals[s.student_id] = totals.get(s.student_id, 0) + s.score / s.component.max_mark
    assert len(set(totals.values())) > 1


def test_class_can_be_named_by_code_or_name_in_any_case(class_with_pupils):
    for text in ("pri3", "Basic 3", "basic-3", "BASIC3"):
        StudentScore.objects.all().delete()
        run(text)
        assert _scores().count() == 24, text


def test_unknown_class_lists_the_choices():
    with pytest.raises(CommandError, match="No class matches 'Nope'.*PRI3"):
        run("Nope")


def test_subjects_without_an_assessment_are_left_alone(primary3, make_students):
    make_students(primary3, 2)
    with_one, without = _subject(primary3, "Art"), _subject(primary3, "Craft", assessment=False)
    run("PRI3")
    assert _scores().filter(component__scheme__class_subject=with_one).exists()
    assert not AssessmentScheme.objects.filter(class_subject=without).exists()  # never creates one
    assert not _scores().filter(component__scheme__class_subject=without).exists()


def test_switched_off_subjects_other_classes_and_other_terms_are_untouched(primary3, primary2, make_students):
    make_students(primary3, 2)
    make_students(primary2, 2)
    _subject(primary3, "Art")
    off = _subject(primary3, "Dance")
    off.subject.active = False
    off.subject.save()
    _subject(primary2, "Music")
    _subject(primary3, "Craft", term=THIRD if current_term() != THIRD else FIRST)  # a different term
    run("PRI3")
    names = set(_scores().values_list("component__scheme__class_subject__subject__name", flat=True))
    assert names == {"Art"}


def test_it_errors_when_the_class_has_no_assessments_or_no_pupils(primary3, primary2, make_students):
    make_students(primary3, 2)
    with pytest.raises(CommandError, match="has no assessments for"):
        run("PRI3")
    _subject(primary2, "Music")
    with pytest.raises(CommandError, match="no pupils in Basic 2"):
        run("PRI2")
    assert not _scores().exists()


def test_existing_marks_are_kept_unless_overwrite(class_with_pupils):
    primary3, pupils = class_with_pupils
    run("PRI3", "--seed", "1")
    first = {s.id: s.score for s in _scores()}
    out = run("PRI3", "--seed", "2")
    assert "Every mark was already there" in out
    assert {s.id: s.score for s in _scores()} == first

    # A gap is filled and nothing else changes.
    gone = _scores().first()
    gone_key = (gone.student_id, gone.component_id)
    gone.delete()
    out = run("PRI3", "--seed", "2")
    assert "Wrote 1 mark in 2 subject(s)" in out
    assert {s.id: s.score for s in _scores() if (s.student_id, s.component_id) != gone_key}.items() <= first.items()

    run("PRI3", "--seed", "3", "--overwrite")
    assert _scores().count() == 24
    assert {s.id: s.score for s in _scores()} != first


def test_a_seed_makes_the_marks_repeatable(class_with_pupils):
    run("PRI3", "--seed", "42")
    first = sorted((s.student_id, s.component_id, s.score) for s in _scores())
    StudentScore.objects.all().delete()
    run("PRI3", "--seed", "42")
    assert sorted((s.student_id, s.component_id, s.score) for s in _scores()) == first


def test_dry_run_reports_exact_numbers_but_writes_nothing(class_with_pupils):
    out = run("PRI3", "--dry-run")
    assert "Would have written 24 marks" in out and "Dry run: nothing was saved" in out
    assert not _scores().exists() and not AuditEvent.objects.filter(action="scores.seeded").exists()


def test_session_and_term_options(primary3, make_students):
    make_students(primary3, 2)
    next_term = SECOND if current_term() != SECOND else FIRST
    _subject(primary3, "Art", term=next_term)
    with pytest.raises(CommandError, match="has no assessments"):
        run("PRI3")  # nothing in the current term
    run("PRI3", "--term", next_term)
    assert _scores().count() == 2 * 3
    with pytest.raises(CommandError, match="--session"):
        run("PRI3", "--session", "2026-27")


def test_scores_are_stored_as_whole_numbers_within_the_maximum(class_with_pupils):
    run("PRI3", "--seed", "5")
    assert all(Decimal(s.score) % 1 == 0 for s in _scores())
