"""Assigning a subject to a class sets up its assessment from the school default."""

from decimal import Decimal
from urllib.parse import quote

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


def test_class_page_labels_each_subject_with_its_assessment_status(auth_client, primary3, user):
    service = SubjectAllocationService()
    service.assign_to_class(primary3, [Subject.objects.create(name="Art")])  # gets this term's assessment
    bare = Subject.objects.create(name="Craft")
    ClassSubject.objects.create(school_class=primary3, subject=bare)  # added without one
    off = Subject.objects.create(name="Dance")
    ClassSubject.objects.create(school_class=primary3, subject=off)
    off.active = False
    off.save()

    html = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid])).content.decode()
    row = lambda name: html[html.index(f">{name}</th>") :].split("</tr>")[0]  # noqa: E731
    assert "Assessment set up" in row("Art")
    assert "No assessment" in row("Craft")
    assert "Switched off" in row("Dance")


def test_class_page_shows_scores_entered_for_this_term(auth_client, primary3, maths, user, make_students):
    scheme = AssessmentSchemeService().create_default(maths, current_session(), current_term())
    t1, *_ = scheme.components.all()
    ScoreEntryService(scheme, user).save({(make_students(primary3, 1)[0], t1): Decimal("10")})
    html = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid])).content.decode()
    row = html[html.index(">Mathematics</th>") :].split("</tr>")[0]
    assert "Scores entered" in row and "Can't be removed" in row


# ----- The class page: summary figures and one-click set-up -----


def _bare_subject(school_class, name="Craft"):
    return ClassSubject.objects.create(school_class=school_class, subject=Subject.objects.create(name=name))


def test_class_page_summary_figures(auth_client, primary3, make_students):
    SubjectAllocationService().assign_to_class(primary3, [Subject.objects.create(name="Art")])  # set up
    _bare_subject(primary3)  # no assessment
    pupils = make_students(primary3, 3)
    for pupil, gender in zip(pupils, ["F", "F", "M"], strict=True):
        pupil.gender = gender
        pupil.save()
    ctx = auth_client.get(reverse("academics:class_detail", args=[primary3.uuid])).context
    assert (ctx["student_count"], ctx["female_count"], ctx["male_count"]) == (3, 2, 1)
    assert (ctx["active_subject_count"], ctx["configured_count"], ctx["pending_count"]) == (2, 1, 1)
    assert ctx["readiness_percent"] == 50 and ctx["initial_tab"] == "overview"


def test_set_up_assessment_from_the_class_page(auth_client, primary3):
    cs = _bare_subject(primary3)
    url = reverse("academics:class_subject_assessment", args=[cs.uuid])
    page = reverse("academics:class_detail", args=[primary3.uuid])
    assert url in auth_client.get(page).content.decode()  # the "No assessment" label is a button

    response = auth_client.post(url)
    assert response.status_code == 302 and response["Location"] == f"{page}#subjects"
    scheme = AssessmentScheme.objects.get(class_subject=cs)
    assert (scheme.academic_year, scheme.term) == (current_session(), current_term())
    assert [(c.kind, c.max_mark) for c in scheme.components.all()] == [("TEST", 30), ("TEST", 30), ("EXAM", 40)]
    assert url not in auth_client.get(page).content.decode()  # now "Assessment set up"
    auth_client.post(url)  # a second click changes nothing
    assert AssessmentScheme.objects.filter(class_subject=cs).count() == 1


def test_a_switched_off_subject_cannot_be_set_up(auth_client, primary3):
    cs = _bare_subject(primary3)
    cs.subject.active = False
    cs.subject.save()
    auth_client.post(reverse("academics:class_subject_assessment", args=[cs.uuid]))
    assert not AssessmentScheme.objects.filter(class_subject=cs).exists()


def test_staff_can_only_set_up_their_own_subjects(client, primary3, primary2):
    from apps.accounts.capabilities import Capability
    from apps.accounts.services import AssignmentRow, CapabilityService, StaffService

    from .conftest import make_account

    admin, teacher = make_account("a@petfa.test", "ADMIN"), make_account("t@petfa.test")
    mine, theirs, other_class = (
        _bare_subject(primary3, "Mine"),
        _bare_subject(primary3, "Theirs"),
        _bare_subject(primary2, "Elsewhere"),
    )
    StaffService(admin).set_assignments(teacher, current_session(), [AssignmentRow(primary3, False, [mine.subject])])
    CapabilityService(admin).set(Capability.SETUP_ASSESSMENTS, True)  # off for Staff by default
    client.force_login(teacher)
    for cs, status in ((mine, 302), (theirs, 404), (other_class, 404)):
        assert client.post(reverse("academics:class_subject_assessment", args=[cs.uuid])).status_code == status
    assert list(AssessmentScheme.objects.values_list("class_subject_id", flat=True)) == [mine.pk]


def test_a_failed_add_staff_reopens_the_staff_tab(auth_client, world):
    p4 = world["classes"]["PRI4"]
    response = auth_client.post(
        reverse("academics:class_staff_add", args=[p4.uuid]), {"staff": world["ct"].profile.uuid}
    )
    assert response.status_code == 200 and response.context["initial_tab"] == "staff"
    assert 'x-init="$nextTick(() => $el.showModal())"' in response.content.decode()


def test_a_default_assessment_can_be_adjusted_from_the_class_page_until_scores_exist(
    auth_client, primary3, user, make_students
):
    page = reverse("academics:class_detail", args=[primary3.uuid])
    SubjectAllocationService().assign_to_class(primary3, [Subject.objects.create(name="Art")])
    scheme = AssessmentScheme.objects.get()
    edit = reverse("assessments:edit", args=[scheme.uuid])
    html = auth_client.get(page).content.decode()
    url = f"{edit}?next={quote(page, safe='')}%23subjects"
    assert f'href="{url}"' in html  # "Assessment set up" is a link to the editor

    assert "Back to class" in auth_client.get(url).content.decode()
    response = auth_client.post(url, {"test_count": 2, "test_1": 20, "test_2": 20})
    assert response.status_code == 302 and response["Location"] == f"{page}#subjects"  # back to the class page
    assert [(c.kind, c.max_mark) for c in scheme.components.all()] == [("TEST", 20), ("TEST", 20), ("EXAM", 60)]

    # An unsafe return address is ignored.
    assert "evil.example" not in auth_client.get(f"{edit}?next=https://evil.example/").content.decode()

    # Once scores exist the label stays plain: the editor would only show a locked view.
    t1, *_ = scheme.components.all()
    ScoreEntryService(scheme, user).save({(make_students(primary3, 1)[0], t1): Decimal("5")})
    html = auth_client.get(page).content.decode()
    assert f'href="{edit}' not in html and "Scores entered" in html
