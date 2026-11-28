from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.academics.models import ClassSubject, Subject
from apps.academics.services import SubjectAllocationService
from apps.assessments.models import StudentScore
from apps.assessments.services import AssessmentSchemeService, ResultService, ScoreEntryService
from apps.core.terms import FIRST, SECOND
from apps.students.services import StudentService

pytestmark = pytest.mark.django_db


def test_scheme_builds_tests_and_exam(scheme):
    comps = list(scheme.components.all())
    assert [(c.name, c.max_mark) for c in comps] == [
        ("Test 1", 10), ("Test 2", 10), ("Test 3", 10), ("Examination", 70)
    ]
    assert sum(c.max_mark for c in comps) == 100


def test_scheme_rejects_bad_totals(maths):
    with pytest.raises(ValidationError):
        AssessmentSchemeService().create(maths, "2026/2027", FIRST, [60, 40])
    with pytest.raises(ValidationError):
        AssessmentSchemeService().create(maths, "2026/2027", FIRST, [70, 40])


def test_duplicate_scheme_rejected(scheme, maths):
    with pytest.raises(ValidationError):
        AssessmentSchemeService().create(maths, "2026/2027", FIRST, [20, 20])
    # A different term is fine.
    assert AssessmentSchemeService().create(maths, "2026/2027", SECOND, [20, 20])


def test_bad_academic_year_rejected(maths):
    with pytest.raises(ValidationError):
        AssessmentSchemeService().create(maths, "2026/2028", FIRST, [10])


def test_scheme_can_be_restructured_until_scores_exist(scheme, primary3, make_students, user):
    AssessmentSchemeService(user).update(scheme, [20, 20])
    assert [c.max_mark for c in scheme.components.all()] == [20, 20, 60]

    student = make_students(primary3, 1)[0]
    service = ScoreEntryService(scheme, user)
    exam = scheme.components.get(kind="EXAM")
    service.save({(student, exam): Decimal("40")})
    with pytest.raises(ValidationError, match="already been entered"):
        AssessmentSchemeService(user).update(scheme, [10, 10, 10])


def test_save_scores_and_results(scheme, primary3, make_students, user):
    ada, david = make_students(primary3, 2)
    t1, t2, t3, exam = scheme.components.all()
    service = ScoreEntryService(scheme, user)
    result = service.save({
        (ada, t1): Decimal(8), (ada, t2): Decimal(7), (ada, t3): Decimal(9), (ada, exam): Decimal(56),
        (david, t1): Decimal("6.5"), (david, t2): None, (david, t3): None, (david, exam): None,
    })
    assert result.saved == 5 and result.students == 2

    rows = {r.student.id: r for r in ResultService(scheme).rows()}
    assert rows[ada.id].total == 80 and rows[ada.id].grade.grade == "A" and rows[ada.id].complete
    assert rows[david.id].total == Decimal("6.5") and not rows[david.id].complete

    summary = ResultService(scheme).summary()
    assert summary.scored == 2 and summary.highest == 80
    assert summary.average == Decimal("43.25")

    # Clearing a cell deletes the score; unchanged values are not rewritten.
    result = ScoreEntryService(scheme, user).save({(david, t1): None, (ada, t1): Decimal(8)})
    assert result.cleared == 1 and result.saved == 0
    assert not StudentScore.objects.filter(student=david).exists()


def test_save_updates_existing_score(scheme, primary3, make_students, user):
    student = make_students(primary3, 1)[0]
    t1 = scheme.components.first()
    ScoreEntryService(scheme, user).save({(student, t1): Decimal(5)})
    ScoreEntryService(scheme, user).save({(student, t1): Decimal(9)})
    assert StudentScore.objects.get(student=student, component=t1).score == 9
    assert StudentScore.objects.count() == 1


@pytest.mark.parametrize("value", [Decimal("10.5"), Decimal("-1")])
def test_out_of_range_scores_rejected_and_nothing_saved(scheme, primary3, make_students, user, value):
    a, b = make_students(primary3, 2)
    t1 = scheme.components.first()
    with pytest.raises(ValidationError):
        ScoreEntryService(scheme, user).save({(a, t1): Decimal(5), (b, t1): value})
    assert StudentScore.objects.count() == 0


def test_student_from_another_class_rejected(scheme, primary2, make_students, user):
    outsider = make_students(primary2, 1)[0]
    with pytest.raises(ValidationError, match="not in"):
        ScoreEntryService(scheme, user).save({(outsider, scheme.components.first()): Decimal(5)})


def test_admission_numbers_auto_increment(primary3):
    service = StudentService()
    a = service.register({"first_name": "A", "last_name": "B", "school_class": primary3})
    b = service.register({"first_name": "C", "last_name": "D", "school_class": primary3})
    assert (a.admission_number, b.admission_number) == ("SCH-0001", "SCH-0002")
    service.register({"first_name": "E", "last_name": "F", "school_class": primary3, "admission_number": "sch-0099"})
    assert service.next_admission_number() == "SCH-0100"


def test_subject_allocation(primary3, primary2):
    service = SubjectAllocationService()
    subject = service.create_subject("Basic Science", "bsc", [primary3])
    assert subject.code == "BSC"
    with pytest.raises(ValidationError):
        service.assign(primary3, subject)
    assert len(service.assign_many(subject, [primary3, primary2])) == 1  # duplicate skipped
    assert ClassSubject.objects.filter(subject=subject).count() == 2


def test_cannot_unassign_subject_with_schemes(scheme, maths):
    with pytest.raises(ValidationError):
        SubjectAllocationService().unassign(maths)
    other = ClassSubject.objects.create(school_class=maths.school_class, subject=Subject.objects.create(name="Art"))
    SubjectAllocationService().unassign(other)
    assert not ClassSubject.objects.filter(pk=other.pk).exists()
