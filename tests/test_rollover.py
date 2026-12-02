"""Starting a new session: advance the calendar, carry staff forward, set up First Term assessments."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.academics.models import ClassSubject, Subject
from apps.accounts.models import AuditEvent, TeachingAssignment
from apps.accounts.services import AssignmentRow, StaffService
from apps.assessments.models import AssessmentScheme
from apps.core import calendar
from apps.core.models import SchoolSettings
from apps.core.rollover import SessionRolloverService, session_alert
from apps.core.terms import FIRST, SECOND, THIRD
from apps.students.promotion import Decision, PromotionService

from .conftest import make_account

pytestmark = pytest.mark.django_db

OLD, NEW = "2026/2027", "2027/2028"


def _pin(session=OLD, term=THIRD):
    school = SchoolSettings.load()
    school.current_session, school.current_term = session, term
    school.save()


@pytest.fixture(autouse=True)
def pinned():
    """Most tests run at the end of 2026/2027, when a school would start the next session."""
    _pin()


def _promote_all(user, school_class):
    service = PromotionService(user)
    review = service.review(school_class, OLD)
    service.apply(review, {r.enrollment.id: Decision.PROMOTE for r in review.rows})


@pytest.fixture
def subjects(primary3, primary2):
    maths, art = Subject.objects.create(name="Mathematics"), Subject.objects.create(name="Art")
    for c in (primary3, primary2):
        ClassSubject.objects.create(school_class=c, subject=maths)
    ClassSubject.objects.create(school_class=primary2, subject=art)
    return maths, art


def _assign(admin, teacher, session, rows):
    StaffService(admin).set_assignments(teacher, session, rows)


def _start(user, **kwargs):
    return SessionRolloverService(user).apply(OLD, **kwargs)


# ----- The calendar and the promotion gate -----


def test_start_moves_the_calendar_to_first_term_and_audits(user):
    result = SessionRolloverService(user).apply(OLD)
    assert result.session == NEW
    assert (calendar.current_session(), calendar.current_term()) == (NEW, FIRST)
    event = AuditEvent.objects.get(action="settings.session_started")
    assert event.target == NEW and event.detail["previous"] == OLD and event.actor == user


def test_unconfirmed_promotion_blocks_the_start(user, primary3, make_students):
    make_students(primary3, 2)
    preview = SessionRolloverService(user).preview()
    assert [p.school_class.code for p in preview.unconfirmed] == ["PRI3"]
    assert preview.undecided_pupils == 2 and preview.blocked
    with pytest.raises(ValidationError, match="Promotion isn't confirmed for Basic 3"):
        SessionRolloverService(user).apply(OLD)
    assert calendar.current_session() == OLD and not AuditEvent.objects.filter(action="settings.session_started")


def test_confirmed_promotion_clears_the_gate(user, primary3, make_students):
    make_students(primary3, 2)
    _promote_all(user, primary3)
    preview = SessionRolloverService(user).preview()
    assert not preview.unconfirmed and not preview.blocked
    SessionRolloverService(user).apply(OLD)
    assert calendar.current_session() == NEW


def test_a_new_session_cannot_start_before_third_term(user):
    _pin(OLD, SECOND)
    preview = SessionRolloverService(user).preview()
    assert not preview.in_third_term and preview.blocked
    with pytest.raises(ValidationError, match="only start in Third Term"):
        SessionRolloverService(user).apply(OLD)
    assert calendar.current_session() == OLD and not AuditEvent.objects.filter(action="settings.session_started")


def test_a_repeat_click_cannot_start_the_session_twice(user):
    SessionRolloverService(user).apply(OLD)
    with pytest.raises(ValidationError, match=f"now in {NEW}"):
        SessionRolloverService(user).apply(OLD)
    assert calendar.current_session() == NEW  # not 2028/2029
    assert AuditEvent.objects.filter(action="settings.session_started").count() == 1


def test_an_unpinned_calendar_is_pinned_when_started(user):
    _pin("", THIRD)  # session from the date, term set
    from_session = SessionRolloverService(user).preview().from_session
    SessionRolloverService(user).apply(from_session)
    school = SchoolSettings.objects.get(pk=1)
    assert school.current_session and school.current_session > from_session and school.current_term == FIRST


# ----- Staff assignments -----


def test_assignments_carry_forward(user, primary3, primary2, subjects):
    maths, art = subjects
    head_of_class, specialist = make_account("hc@petfa.test", name="Head Class"), make_account("sp@petfa.test")
    _assign(user, head_of_class, OLD, [AssignmentRow(primary3, True, [])])
    _assign(user, specialist, OLD, [AssignmentRow(primary2, False, [maths, art])])

    result = _start(user)
    assert (result.assignments_copied, result.assignments_skipped) == (2, 0)
    mine = TeachingAssignment.objects.get(user=head_of_class, academic_year=NEW)
    assert mine.school_class == primary3 and mine.is_class_teacher
    theirs = TeachingAssignment.objects.get(user=specialist, academic_year=NEW)
    assert set(theirs.subjects.all()) == {maths, art} and not theirs.is_class_teacher
    assert TeachingAssignment.objects.filter(academic_year=OLD).count() == 2  # last session untouched


def test_existing_assignments_in_the_new_session_are_never_overwritten(user, primary3, subjects):
    maths, _ = subjects
    teacher = make_account("t@petfa.test")
    _assign(user, teacher, OLD, [AssignmentRow(primary3, True, [])])
    _assign(user, teacher, NEW, [AssignmentRow(primary3, False, [maths])])  # already planned differently

    preview = SessionRolloverService(user).preview()
    assert preview.assignments.already_set == 1 and not preview.assignments.create
    _start(user)
    kept = TeachingAssignment.objects.get(user=teacher, academic_year=NEW)
    assert not kept.is_class_teacher and list(kept.subjects.all()) == [maths]


def test_switched_off_staff_and_offered_subjects_are_handled(user, primary2, subjects):
    maths, art = subjects
    gone, partial, orphan = (make_account(f"{n}@petfa.test", name=n.title()) for n in ("gone", "partial", "orphan"))
    for teacher, picked in ((gone, [maths]), (partial, [maths, art]), (orphan, [art])):
        _assign(user, teacher, OLD, [AssignmentRow(primary2, False, picked)])
    gone.is_active = False
    gone.save()
    ClassSubject.objects.filter(school_class=primary2, subject=art).delete()  # Art is no longer offered

    preview = SessionRolloverService(user).preview()
    assert len(preview.assignments.skipped) == 2
    assert any("Gone" in line and "switched off" in line for line in preview.assignments.skipped)
    assert any("Orphan" in line and "none of their subjects" in line for line in preview.assignments.skipped)

    result = _start(user)
    assert (result.assignments_copied, result.assignments_skipped) == (1, 2)
    assert list(TeachingAssignment.objects.get(user=partial, academic_year=NEW).subjects.all()) == [maths]
    assert not TeachingAssignment.objects.filter(user__in=[gone, orphan], academic_year=NEW).exists()


def test_copy_staff_can_be_switched_off(user, primary3):
    teacher = make_account("t@petfa.test")
    _assign(user, teacher, OLD, [AssignmentRow(primary3, True, [])])
    result = _start(user, copy_staff=False)
    assert result.assignments_copied == 0 and not TeachingAssignment.objects.filter(academic_year=NEW).exists()


# ----- First Term assessments -----


def test_first_term_assessments_are_set_up_from_the_default(user, subjects):
    preview = SessionRolloverService(user).preview()
    assert preview.assessments_to_create == 3  # Maths in two classes, Art in one
    result = _start(user)
    assert result.assessments_created == 3
    schemes = AssessmentScheme.objects.filter(academic_year=NEW)
    assert {s.term for s in schemes} == {FIRST} and schemes.count() == 3
    assert [(c.kind, c.max_mark) for c in schemes[0].components.all()] == [("TEST", 30), ("TEST", 30), ("EXAM", 40)]


def test_existing_and_switched_off_subjects_are_skipped(user, subjects):
    maths, art = subjects
    art.active = False
    art.save()
    existing = ClassSubject.objects.filter(subject=maths).first()
    from apps.assessments.services import AssessmentSchemeService

    kept = AssessmentSchemeService().create(existing, NEW, FIRST, [20, 20, 10])
    result = _start(user)
    assert result.assessments_created == 1  # the other Maths; Art is off and one Maths already exists
    assert [(c.kind, c.max_mark) for c in AssessmentScheme.objects.get(pk=kept.pk).components.all()] == [
        ("TEST", 20),
        ("TEST", 20),
        ("TEST", 10),
        ("EXAM", 50),
    ]


def test_assessments_can_be_switched_off(user, subjects):
    result = _start(user, set_up_assessments=False)
    assert result.assessments_created == 0 and not AssessmentScheme.objects.filter(academic_year=NEW).exists()


def test_starting_twice_in_a_row_is_safe_for_the_copies(user, subjects):
    """A second run (e.g. after setting the calendar back by hand) fills gaps and never duplicates."""
    _start(user)
    _pin(OLD, THIRD)
    again = _start(user)
    assert again.assessments_created == 0 and AssessmentScheme.objects.filter(academic_year=NEW).count() == 3


# ----- The page -----


def test_page_shows_blockers_and_the_plan(auth_client, primary3, make_students, subjects):
    make_students(primary3, 3)
    html = auth_client.get(reverse("new_session")).content.decode()
    assert f"Start {NEW}" in html and "Promotion isn't finished" in html and "0 of 3 decided" in html
    assert "Clear the checks" in html and "Test 1 /30" in html and "disabled" in html


def test_page_posts_start_and_redirects(auth_client, primary3, subjects):
    response = auth_client.post(
        reverse("new_session"), {"from_session": OLD, "copy_staff": "on", "set_up_assessments": "on"}
    )
    assert response.status_code == 302
    assert calendar.current_session() == NEW
    follow = auth_client.get(reverse("new_session"))
    assert "Started 2027/2028." in follow.content.decode() and "3 assessments set up" in follow.content.decode()


def test_page_refuses_unconfirmed_promotion(auth_client, primary3, make_students):
    make_students(primary3, 1)
    response = auth_client.post(reverse("new_session"), {"from_session": OLD})
    assert response.status_code == 200 and "Promotion isn&#x27;t confirmed" in response.content.decode()
    assert calendar.current_session() == OLD


def test_page_is_admin_only(client):
    teacher = make_account("t@petfa.test")
    client.force_login(teacher)
    assert client.get(reverse("new_session")).status_code == 403
    assert client.post(reverse("new_session"), {"from_session": OLD}).status_code == 403
    assert calendar.current_session() == OLD


# ----- The banner -----


def _request(rf, user, url_name=""):
    from types import SimpleNamespace

    from django.utils.functional import SimpleLazyObject

    from apps.accounts.policy import AccessPolicy

    request = rf.get("/")
    request.user = user
    request.access = SimpleLazyObject(lambda: AccessPolicy(user))
    request.resolver_match = SimpleNamespace(url_name=url_name)
    return request


def test_banner_when_the_pin_is_behind_the_date(rf, user):
    _pin("2020/2021", FIRST)
    alert = session_alert(_request(rf, user))
    assert "2020/2021" in alert["message"] and alert["cta"] == "Start 2021/2022"


def test_banner_when_every_class_is_promoted(rf, user, primary3, make_students):
    make_students(primary3, 2)
    assert session_alert(_request(rf, user)) is None  # promotion not done yet
    _promote_all(user, primary3)
    alert = session_alert(_request(rf, user))
    assert alert and "Every class is promoted" in alert["message"] and alert["cta"] == f"Start {NEW}"


def test_no_banner_for_staff_before_third_term_or_on_the_page(rf, user, primary3, make_students):
    make_students(primary3, 1)
    _promote_all(user, primary3)
    teacher = make_account("t@petfa.test")
    assert session_alert(_request(rf, teacher)) is None  # Admins only
    assert session_alert(_request(rf, user, "new_session")) is None
    _pin(OLD, SECOND)
    assert session_alert(_request(rf, user)) is None  # not Third Term: don't nag


def test_banner_renders_for_admin_only(client, user, primary3, make_students):
    make_students(primary3, 1)
    _promote_all(user, primary3)
    client.force_login(user)
    assert "Every class is promoted" in client.get(reverse("dashboard")).content.decode()
    client.force_login(make_account("t@petfa.test"))
    assert "Every class is promoted" not in client.get(reverse("dashboard")).content.decode()
