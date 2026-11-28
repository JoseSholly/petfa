from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.assessments.services import AssessmentSchemeService, ScoreEntryService
from apps.core.terms import FIRST
from apps.students.models import Enrollment, Student
from apps.students.promotion import Decision, PromotionService, next_session
from apps.students.services import StudentService, current_session

pytestmark = pytest.mark.django_db


def _scheme_for(school_class, subject_name="Mathematics", term=FIRST):
    subject, _ = Subject.objects.get_or_create(name=subject_name)
    cs, _ = ClassSubject.objects.get_or_create(school_class=school_class, subject=subject)
    return AssessmentSchemeService().create(cs, current_session(), term, [10, 10, 10])


def _score(scheme, student, total, user=None):
    """Spread a total across the 3 tests + exam."""
    t1, t2, t3, exam = scheme.components.all()
    tests = min(total, 30)
    data = {(student, t1): Decimal(tests // 3), (student, t2): Decimal(tests // 3),
            (student, t3): Decimal(tests - 2 * (tests // 3)), (student, exam): Decimal(total - tests)}
    ScoreEntryService(scheme, user).save(data)


@pytest.fixture
def p3_pupils(primary3, make_students):
    pupils = make_students(primary3, 3)
    scheme = _scheme_for(primary3)
    _score(scheme, pupils[0], 75)   # pass
    _score(scheme, pupils[1], 30)   # below 40
    return pupils                   # pupils[2]: no results


def _decisions(review, overrides=None):
    overrides = overrides or {}
    return {
        r.enrollment.id: overrides.get(r.student.id, r.suggestion or Decision.PROMOTE) for r in review.pending
    }


def test_registration_opens_class_history(primary3, make_students):
    pupil = make_students(primary3, 1)[0]
    assert list(pupil.enrollments.values_list("academic_year", "school_class__code")) == [(current_session(), "PRI3")]


def test_editing_class_keeps_current_session_in_step(primary3, primary2, make_students):
    pupil = make_students(primary3, 1)[0]
    StudentService().update(pupil, {"school_class": primary2})
    assert pupil.enrollments.get(academic_year=current_session()).school_class == primary2


def test_suggestions(p3_pupils, primary3):
    review = PromotionService().review(primary3, current_session())
    by_id = {r.student.id: r for r in review.rows}
    assert by_id[p3_pupils[0].id].suggestion == Decision.PROMOTE and by_id[p3_pupils[0].id].average == 75
    assert by_id[p3_pupils[1].id].suggestion == Decision.REPEAT
    assert by_id[p3_pupils[2].id].suggestion is None  # no results: staff must decide
    assert review.next_class.code == "PRI4" and review.next_year == next_session(current_session())


def test_pass_mark_comes_from_settings(p3_pupils, primary3):
    from apps.core.models import SchoolSettings
    settings = SchoolSettings.load()
    settings.pass_mark = 80
    settings.save()
    review = PromotionService().review(primary3, current_session())
    assert {r.student.id: r.suggestion for r in review.rows}[p3_pupils[0].id] == Decision.REPEAT


def test_early_years_always_suggested_to_move_up(make_students):
    nursery = SchoolClass.objects.get(code="NUR1")
    make_students(nursery, 2)
    review = PromotionService().review(nursery, current_session())
    assert {r.suggestion for r in review.rows} == {Decision.PROMOTE}


def test_every_pupil_needs_a_decision(p3_pupils, primary3):
    service = PromotionService()
    review = service.review(primary3, current_session())
    partial = {r.enrollment.id: Decision.PROMOTE for r in review.rows[:2]}
    with pytest.raises(ValidationError, match="Choose Promote or Repeat"):
        service.apply(review, partial)
    assert not Enrollment.objects.exclude(outcome="").exists()


def test_apply_promotes_and_keeps_back(p3_pupils, primary3, user):
    service = PromotionService(user)
    review = service.review(primary3, current_session())
    result = service.apply(review, _decisions(review, {p3_pupils[2].id: Decision.PROMOTE}))
    assert (result.promoted, result.repeated, result.graduated) == (2, 1, 0)

    passed, failed = Student.objects.get(pk=p3_pupils[0].pk), Student.objects.get(pk=p3_pupils[1].pk)
    nxt = next_session(current_session())
    assert passed.school_class.code == "PRI4" and failed.school_class.code == "PRI3"
    assert passed.enrollments.get(academic_year=nxt).school_class.code == "PRI4"
    closed = failed.enrollments.get(academic_year=current_session())
    assert closed.outcome == "REPEATED" and closed.session_average == 30 and closed.decided_by == user

    history = StudentService.class_history(failed)
    assert [e.school_class.code for e in history] == ["PRI3", "PRI3"] and history[1].is_repeat

    with pytest.raises(ValidationError, match="already been confirmed"):
        service.apply(service.review(primary3, current_session()), {})


def test_primary_six_graduates(make_students):
    primary6 = SchoolClass.objects.get(code="PRI6")
    pupil = make_students(primary6, 1)[0]
    service = PromotionService()
    review = service.review(primary6, current_session())
    assert review.next_class is None
    assert service.apply(review, {review.rows[0].enrollment.id: Decision.PROMOTE}).graduated == 1
    pupil.refresh_from_db()
    assert (pupil.active, pupil.graduated_session, pupil.status) == (False, current_session(), "graduated")
    assert not pupil.enrollments.filter(academic_year=next_session(current_session())).exists()


def test_score_sheets_follow_class_history_after_promotion(p3_pupils, primary3, primary2):
    old_scheme = _scheme_for(primary3, "English")
    service = PromotionService()
    review = service.review(primary3, current_session())
    service.apply(review, _decisions(review))
    roster = {s.id for s in ScoreEntryService(old_scheme).roster()}
    assert roster == {p.id for p in p3_pupils}  # still on the sheet for the session they sat in Primary 3


def test_promotion_pages(auth_client, p3_pupils, primary3, django_assert_max_num_queries):
    index = auth_client.get(reverse("students:promotion")).content.decode()
    assert "Primary 3" in index and "Review" in index
    url = reverse("students:promotion_class", args=[primary3.uuid]) + f"?session={current_session()}"
    with django_assert_max_num_queries(10):
        page = auth_client.get(url).content.decode()
    assert "No results recorded" in page
    review = PromotionService().review(primary3, current_session())
    data = {f"d_{r.enrollment.uuid}": (r.suggestion or Decision.REPEAT) for r in review.rows}
    data["session"] = current_session()
    response = auth_client.post(url, data, follow=True)
    assert b"1 promoted to Primary 4" in response.content and b"2 repeating Primary 3" in response.content


def test_promotion_review_query_count_is_flat(auth_client, primary3, make_students, django_assert_max_num_queries):
    scheme = _scheme_for(primary3)
    for pupil in make_students(primary3, 25):
        _score(scheme, pupil, 60)
    url = reverse("students:promotion_class", args=[primary3.uuid])
    with django_assert_max_num_queries(10):
        assert auth_client.get(url).status_code == 200


def test_profile_shows_class_history(auth_client, p3_pupils, primary3):
    service = PromotionService()
    review = service.review(primary3, current_session())
    service.apply(review, _decisions(review))
    html = auth_client.get(p3_pupils[1].get_absolute_url()).content.decode()
    assert "Class history" in html and "Repeating" in html and "Kept back to repeat" in html


def test_backfill_builds_history_from_scores(primary2, primary3, make_students):
    import importlib

    from django.apps import apps as django_apps

    from apps.assessments.models import StudentScore

    migration = importlib.import_module("apps.students.migrations.0004_backfill_enrollments")
    pupil = make_students(primary3, 1)[0]
    last_year = f"{int(current_session()[:4]) - 1}/{current_session()[:4]}"
    subject = Subject.objects.create(name="History")
    cs = ClassSubject.objects.create(school_class=primary2, subject=subject)
    old = AssessmentSchemeService().create(cs, last_year, FIRST, [10])
    StudentScore.objects.create(student=pupil, component=old.components.first(), score=Decimal(5))
    Enrollment.objects.all().delete()

    migration.backfill(django_apps, None)
    rows = list(pupil.enrollments.order_by("academic_year").values_list("academic_year", "school_class__code", "outcome"))
    assert rows == [(last_year, "PRI2", "PROMOTED"), (current_session(), "PRI3", "")]
