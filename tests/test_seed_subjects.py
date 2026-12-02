"""The seed_subjects command: the school's subject lists, idempotent and additive."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.academics.curriculum import CURRICULUM
from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.accounts.models import AuditEvent
from apps.assessments.models import AssessmentComponent, AssessmentScheme
from apps.assessments.services import AssessmentSchemeService
from apps.core.calendar import current_session, current_term
from apps.core.terms import FIRST, SECOND, THIRD

pytestmark = pytest.mark.django_db


def seed(*args) -> str:
    out = StringIO()
    call_command("seed_subjects", *args, stdout=out)
    return out.getvalue()


def counts() -> dict:
    return {
        "subjects": Subject.objects.count(),
        "assignments": ClassSubject.objects.count(),
        "schemes": AssessmentScheme.objects.count(),
        "components": AssessmentComponent.objects.count(),
    }


def names_in(code: str) -> list[str]:
    return sorted(
        ClassSubject.objects.filter(school_class__code=code).values_list("subject__name", flat=True), key=str.casefold
    )


# ----- The lists -----


def test_every_class_gets_exactly_the_schools_list():
    seed()
    for code, names in CURRICULUM.items():
        assert names_in(code) == sorted(names, key=str.casefold), code


@pytest.mark.parametrize(
    "code, size",
    [("CRE", 7), ("KG1", 7), ("KG2", 7), ("NUR1", 10), ("NUR2", 10)]
    + [(f"PRI{n}", 10) for n in (1, 2, 3)]
    + [(f"PRI{n}", 12) for n in (4, 5, 6)],
)
def test_list_sizes(code, size):
    seed()
    assert ClassSubject.objects.filter(school_class__code=code).count() == size


def test_totals_and_the_differences_between_classes():
    out = seed()
    assert counts()["subjects"] == 19 and counts()["assignments"] == 107
    assert "subjects created: 19" in out and "class assignments added: 107" in out
    assert "Health Habit" in names_in("KG2") and "Health Education" not in names_in("KG2")
    assert "Health Education" in names_in("CRE") and "Health Education" in names_in("KG1")
    assert "Basic Science" in names_in("PRI3") and "Basic Science and Technology" not in names_in("PRI3")
    assert "Basic Science and Technology" in names_in("PRI4") and "Basic Science" not in names_in("PRI4")
    assert "Basic Digital Literacy" in names_in("PRI6") and "Basic Digital Literacy" not in names_in("PRI3")
    assert "Nigerian History" in names_in("PRI1") and "Nigerian History" not in names_in("NUR1")


# ----- Idempotent and additive -----


def test_running_again_changes_nothing():
    seed()
    before = counts()
    out = seed()
    assert counts() == before
    assert "Already up to date" in out and "subjects created: 0" in out and "assessments created" in out


def test_existing_subjects_are_reused_whatever_their_capitals():
    Subject.objects.create(name="mathematics", code="MTH")
    seed()
    maths = Subject.objects.filter(name__iexact="mathematics")
    assert maths.count() == 1 and maths.get().code == "MTH"  # reused, and its code is not overwritten
    assert ClassSubject.objects.filter(subject=maths.get()).count() == len(CURRICULUM)


def test_it_never_removes_anything():
    demo = Subject.objects.create(name="Computer Studies")
    leftover = ClassSubject.objects.create(school_class=SchoolClass.objects.get(code="PRI1"), subject=demo)
    seed()
    assert Subject.objects.filter(pk=demo.pk).exists() and ClassSubject.objects.filter(pk=leftover.pk).exists()
    # and a leftover assignment that isn't in the lists gets no assessment from this command
    assert not AssessmentScheme.objects.filter(class_subject=leftover).exists()


def test_switched_off_subjects_stay_off_and_are_reported():
    Subject.objects.create(name="Drawing", active=False)
    out = seed()
    drawing = Subject.objects.get(name="Drawing")
    assert not drawing.active and not ClassSubject.objects.filter(subject=drawing).exists()
    assert "switched off" in out and "Drawing" in out
    assert not AssessmentScheme.objects.filter(class_subject__subject=drawing).exists()


def test_changed_and_scored_assessments_are_left_alone(user):
    seed()
    scheme = AssessmentScheme.objects.filter(class_subject__subject__name="Mathematics").first()
    AssessmentSchemeService(user).update(scheme, [10, 10, 10])
    seed()
    assert [c.max_mark for c in scheme.components.all()] == [10, 10, 10, 70]


# ----- Assessments -----


def test_assessments_use_the_school_default_for_the_current_term():
    seed()
    assert AssessmentScheme.objects.count() == 107
    assert set(AssessmentScheme.objects.values_list("academic_year", "term")) == {(current_session(), current_term())}
    scheme = AssessmentScheme.objects.first()
    assert [(c.kind, c.max_mark) for c in scheme.components.all()] == [("TEST", 30), ("TEST", 30), ("EXAM", 40)]


def test_no_assessments_option():
    out = seed("--no-assessments")
    assert counts()["assignments"] == 107 and counts()["schemes"] == 0
    assert "assessments created" not in out


def test_session_and_term_options_choose_which_term():
    other = next(t for t in (FIRST, SECOND, THIRD) if t != current_term())
    seed("--session", "2030/2031", "--term", other)
    assert set(AssessmentScheme.objects.values_list("academic_year", "term")) == {("2030/2031", other)}
    seed()  # the current term is still set up afterwards, separately
    assert AssessmentScheme.objects.count() == 214


def test_a_bad_session_is_refused():
    with pytest.raises(CommandError, match="--session"):
        seed("--session", "2026-27")
    assert counts()["subjects"] == 0


# ----- Dry run and audit -----


def test_dry_run_reports_the_real_numbers_and_writes_nothing():
    dry = seed("--dry-run")
    assert counts() == {"subjects": 0, "assignments": 0, "schemes": 0, "components": 0}
    assert not AuditEvent.objects.filter(action="curriculum.seeded").exists()
    assert "Dry run: nothing was saved." in dry and "subjects created: 19" in dry
    real = seed()
    for line in ("subjects created: 19", "class assignments added: 107"):
        assert line in real


def test_a_real_run_is_recorded_in_the_audit_log():
    seed()
    event = AuditEvent.objects.get(action="curriculum.seeded")
    assert event.detail == {"subjects_created": 19, "assignments_added": 107, "assessments_created": 107}


def test_missing_classes_stop_it_before_changing_anything():
    SchoolClass.objects.filter(code="KG1").delete()
    with pytest.raises(CommandError, match="KG1"):
        seed()
    assert counts()["subjects"] == 0
