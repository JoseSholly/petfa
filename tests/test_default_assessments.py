"""Assigning a subject to a class sets up its assessment from the school default."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.academics.services import SubjectAllocationService
from apps.assessments.models import AssessmentScheme
from apps.assessments.services import AssessmentSchemeService, ScoreEntryService
from apps.core.calendar import current_term
from apps.core.models import SchoolSettings
from apps.core.terms import FIRST, SECOND, THIRD
from apps.students.services import current_session

pytestmark = pytest.mark.django_db


def _structure(scheme):
    return [(c.kind, c.max_mark) for c in scheme.components.all()]


def _schemes(class_subject):
    return AssessmentScheme.objects.filter(class_subject=class_subject)


def test_assigning_a_subject_creates_the_current_term_assessment(primary3):
    SubjectAllocationService().assign_to_class(primary3, [Subject.objects.create(name="Art")])
    scheme = _schemes(ClassSubject.objects.get(school_class=primary3, subject__name="Art")).get()
    assert (scheme.academic_year, scheme.term) == (current_session(), current_term())
    assert _structure(scheme) == [("TEST", 30), ("TEST", 30), ("EXAM", 40)]  # the school default


def test_every_assignment_path_sets_one_up(primary2, primary3):
    service = SubjectAllocationService()
    created = service.create_subject("Music", "", [primary2])
    assert _schemes(ClassSubject.objects.get(subject=created)).count() == 1
    service.assign_many(created, [primary3])
    assert AssessmentScheme.objects.filter(class_subject__subject=created).count() == 2
    other = Subject.objects.create(name="Craft")
    service.assign(primary2, other)
    assert _schemes(ClassSubject.objects.get(subject=other)).count() == 1
    editing = Subject.objects.create(name="Dance")
    service.update_subject(editing, "Dance", "", True, [primary2, primary3])
    assert AssessmentScheme.objects.filter(class_subject__subject=editing).count() == 2


def test_it_follows_the_school_default(primary3):
    school = SchoolSettings.load()
    school.default_test_marks = [20, 20, 10]
    school.save()
    SubjectAllocationService().assign_to_class(primary3, [Subject.objects.create(name="Art")])
    scheme = AssessmentScheme.objects.get()
    assert _structure(scheme) == [("TEST", 20), ("TEST", 20), ("TEST", 10), ("EXAM", 50)]


def test_only_the_current_term_is_created_and_later_terms_open_on_demand(auth_client, primary3):
    SubjectAllocationService().assign_to_class(primary3, [Subject.objects.create(name="Art")])
    cs = ClassSubject.objects.get(subject__name="Art")
    assert list(_schemes(cs).values_list("term", flat=True)) == [current_term()]
    later = next(t for t in (FIRST, SECOND, THIRD) if t != current_term())
    response = auth_client.get(
        reverse("assessments:enter_scores"),
        {
            "school_class": primary3.uuid,
            "class_subject": cs.uuid,
            "academic_year": current_session(),
            "term": later,
        },
    )
    assert response.status_code == 302  # created from the default, then straight to the sheet
    assert _schemes(cs).count() == 2


def test_an_edited_or_scored_assessment_is_never_touched(primary3, user, make_students):
    cs = ClassSubject.objects.create(school_class=primary3, subject=Subject.objects.create(name="Art"))
    service = AssessmentSchemeService(user)
    assert service.ensure_defaults([cs]) == 1
    scheme = _schemes(cs).get()
    service.update(scheme, [10, 10, 10])  # an Admin changes it before any scores
    assert service.ensure_defaults([cs]) == 0
    assert [m for _, m in _structure(scheme)] == [10, 10, 10, 70]

    pupil = make_students(primary3, 1)[0]
    ScoreEntryService(scheme).save({(pupil, scheme.components.first()): Decimal(5)})
    assert service.ensure_defaults([cs]) == 0
    assert [m for _, m in _structure(scheme)] == [10, 10, 10, 70]
    with pytest.raises(Exception, match="no longer be changed"):
        service.update(scheme, [20, 20])  # locked once scored


def test_switched_off_subjects_get_none_until_switched_back_on(primary3):
    service = SubjectAllocationService()
    subject = Subject.objects.create(name="Art", active=False)
    service.assign_to_class(primary3, [subject])
    assert not AssessmentScheme.objects.exists()
    service.update_subject(subject, "Art", "", True, [primary3])  # reactivated
    assert AssessmentScheme.objects.count() == 1


def test_django_admin_assignment_also_sets_one_up(auth_client, primary3):
    subject = Subject.objects.create(name="Art")
    response = auth_client.post(
        reverse("admin:academics_classsubject_add"), {"school_class": primary3.pk, "subject": subject.pk}
    )
    assert response.status_code == 302
    assert AssessmentScheme.objects.filter(class_subject__subject=subject).count() == 1


def test_running_twice_creates_nothing_more(primary3):
    cs = ClassSubject.objects.create(school_class=primary3, subject=Subject.objects.create(name="Art"))
    service = AssessmentSchemeService()
    assert service.ensure_defaults([cs]) == 1
    assert service.ensure_defaults([cs]) == 0
    assert AssessmentScheme.objects.count() == 1 and AssessmentScheme.objects.get().components.count() == 3


@pytest.mark.parametrize("size", [5, 100])
def test_query_count_is_flat(django_assert_max_num_queries, size):
    classes = list(SchoolClass.objects.all())
    subjects = [Subject.objects.create(name=f"S{i}") for i in range(size // len(classes) + 1)]
    pairs = [ClassSubject(school_class=c, subject=s) for s in subjects for c in classes][:size]
    ClassSubject.objects.bulk_create(pairs)
    class_subjects = list(ClassSubject.objects.all())
    # A handful of queries, never one per class-subject. (SQLite caps a statement at ~999 parameters, so
    # Django splits a very large bulk insert into a few batches; that's why the ceiling isn't 8 for 100.)
    with django_assert_max_num_queries(14):
        assert AssessmentSchemeService().ensure_defaults(class_subjects) == len(class_subjects)
