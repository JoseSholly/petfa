import datetime
from decimal import Decimal

import pytest

from apps.academics.models import ClassSubject, Subject
from apps.accounts.policy import AccessPolicy
from apps.assessments.services import AssessmentSchemeService, ScoreEntryService
from apps.core.templatetags.ui import ordinal
from apps.core.terms import FIRST, SECOND, THIRD
from apps.reports.models import ReportRemark
from apps.reports.services import RemarkService, RemarkSuggester, ReportCardService, rank
from apps.students.promotion import PromotionService
from apps.students.services import current_session

pytestmark = pytest.mark.django_db


def test_rank_ties_share_a_place():
    assert rank({"a": 90, "b": 80, "c": 80, "d": 70, "e": None}) == {"a": 1, "b": 2, "c": 2, "d": 4}
    assert rank({}) == {}


@pytest.mark.parametrize(
    "n, text",
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (111, "111th"),
        (None, ""),
    ],
)
def test_ordinal(n, text):
    assert ordinal(n) == text


def _scheme(school_class, subject, term, tests=(10, 10, 10)):
    subj, _ = Subject.objects.get_or_create(name=subject)
    cs, _ = ClassSubject.objects.get_or_create(school_class=school_class, subject=subj)
    return AssessmentSchemeService().create(cs, current_session(), term, list(tests))


def _score(scheme, pupil, *values):
    ScoreEntryService(scheme).save(
        {(pupil, c): Decimal(v) for c, v in zip(scheme.components.all(), values, strict=False) if v is not None}
    )


@pytest.fixture
def klass(primary3, make_students):
    """Three pupils, two subjects, first term. Totals: Ada 80/60, Bola 70/70, Chi (no results)."""
    ada, bola, chi = make_students(primary3, 3, prefix="P")
    maths, english = _scheme(primary3, "Mathematics", FIRST), _scheme(primary3, "English", FIRST)
    _score(maths, ada, 8, 7, 9, 56)  # 80
    _score(english, ada, 6, 6, 6, 42)  # 60
    _score(maths, bola, 7, 7, 7, 49)  # 70
    _score(english, bola, 7, 7, 7, 49)  # 70
    return {"ada": ada, "bola": bola, "chi": chi, "maths": maths, "english": english}


def test_term_report_figures(primary3, klass):
    report = ReportCardService(primary3, current_session(), FIRST).build()
    cards = {c.student.id: c for c in report.cards}
    ada, bola, chi = cards[klass["ada"].id], cards[klass["bola"].id], cards[klass["chi"].id]
    # Lines are in subject-name order: English, Mathematics.
    assert [line.subject.name for line in ada.lines] == ["English", "Mathematics"]
    eng, mat = ada.lines
    assert (mat.tests, mat.tests_max, mat.exam, mat.exam_max, mat.total) == (24, 30, 56, 70, 80)
    assert mat.position == 1 and eng.position == 2 and mat.class_average == Decimal("75.00")
    # Overall: Ada 70, Bola 70 -> both 1st of 2; Chi unranked.
    assert (ada.average, ada.position, bola.position, ada.out_of) == (70, 1, 1, 2)
    assert ada.total == 140 and ada.grade.grade == "A"  # 70 is an A on the 70–100 scale
    assert not chi.has_results and chi.position is None and chi.teacher_remark == ""
    assert ada.teacher_remark == RemarkSuggester.TEACHER["A"]


def test_third_term_card_shows_that_term_only_plus_session_summary(primary3, klass, user, monkeypatch):
    ada = klass["ada"]
    for term, total in ((SECOND, 90), (THIRD, 50)):
        s = _scheme(primary3, "Mathematics", term)
        _score(s, ada, 10, 10, 10, total - 30)
    report = ReportCardService(primary3, current_session(), THIRD).build()
    assert report.end_of_session
    card = report.card_for(ada)
    # Only Third Term schemes are on the card: Maths, 30 in tests + 20 in the exam.
    assert [line.subject.name for line in card.lines] == ["Mathematics"]
    maths = card.lines[0]
    assert (maths.tests, maths.exam, maths.total, maths.position) == (30, 20, 50, 1)
    assert card.average == 50 and card.total == 50
    # The session summary uses the same rule as promotion: mean of the term averages.
    expected = PromotionService.session_averages([ada.id], primary3, current_session())[ada.id]
    assert card.session_average == expected
    assert card.session_grade == report.grading.grade_for(expected)
    assert card.outcome == ""  # not yet confirmed
    start = int(current_session()[:4])
    monkeypatch.setattr("apps.students.promotion.today", lambda: datetime.date(start + 1, 6, 15))
    service = PromotionService(user)
    review = service.review(primary3, current_session())
    service.apply(review, {r.enrollment.id: "PROMOTE" for r in review.rows})
    card = ReportCardService(primary3, current_session(), THIRD).build().card_for(ada)
    assert card.outcome == "Promoted to Basic 4"
    assert card.session_average == expected


def test_first_and_second_term_cards_have_no_session_summary(primary3, klass):
    for term in (FIRST, SECOND):
        report = ReportCardService(primary3, current_session(), term).build()
        assert not report.end_of_session
        assert all(c.session_average is None and c.outcome == "" for c in report.cards)


def test_remarks_save_and_staff_cannot_write_head_remarks(primary3, klass, user):
    from .conftest import make_account

    teacher = make_account("ct@petfa.test")
    report = ReportCardService(primary3, current_session(), FIRST).build()
    ada = klass["ada"]
    RemarkService(teacher, AccessPolicy(teacher)).save_class(
        report, teacher={ada.id: "Lovely term"}, head={ada.id: "SHOULD NOT SAVE"}
    )
    remark = ReportRemark.objects.get(student=ada)
    assert remark.teacher_remark == "Lovely term" and remark.head_remark == ""
    RemarkService(user, AccessPolicy(user)).save_class(report, teacher={}, head={ada.id: "Well done"})
    remark.refresh_from_db()
    assert (remark.teacher_remark, remark.head_remark) == ("Lovely term", "Well done")
    card = ReportCardService(primary3, current_session(), FIRST).build().card_for(ada)
    assert card.teacher_remark == "Lovely term" and card.remarks_saved
    # Clearing a remark falls back to the suggestion.
    RemarkService(user, AccessPolicy(user)).save_class(report, teacher={ada.id: ""}, head={})
    card = ReportCardService(primary3, current_session(), FIRST).build().card_for(ada)
    assert card.teacher_remark == RemarkSuggester.teacher(card.grade)


@pytest.mark.parametrize("size", [1, 25])
def test_report_query_count_is_flat(primary3, klass, make_students, size, django_assert_max_num_queries):
    extra = make_students(primary3, size, prefix="Q")
    for pupil in extra:
        _score(klass["maths"], pupil, 5, 5, 5, 30)
    with django_assert_max_num_queries(10):
        ReportCardService(primary3, current_session(), THIRD).build()
