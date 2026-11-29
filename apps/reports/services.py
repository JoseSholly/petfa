"""Report cards: one card per pupil per term, with class positions and remarks.

Every term's card shows that term's results only. The Third Term card also carries the
session average (the same figure promotion uses) and the promotion outcome.

A whole class is computed at once because positions need every pupil. The number of
queries is fixed, whatever the class size.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q

from apps.academics.models import SchoolClass
from apps.accounts.services import AuditService
from apps.assessments.calculations import GradeResult, GradingScale
from apps.assessments.models import AssessmentComponent, AssessmentScheme, StudentScore
from apps.core.models import SchoolSettings
from apps.core.terms import TERM_CHOICES, THIRD
from apps.students.models import Enrollment, Student

from .models import ReportRemark

TWO = Decimal("0.01")
TERM_LABELS = dict(TERM_CHOICES)


def _mean(values) -> Decimal | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return (sum(values) / len(values)).quantize(TWO, ROUND_HALF_UP)


def rank(values: dict) -> dict:
    """Competition ranking, highest first: ties share a place and the next place is skipped.

    {a: 90, b: 80, c: 80, d: 70} -> {a: 1, b: 2, c: 2, d: 4}. ``None`` values are not ranked.
    """
    scored = {k: v for k, v in values.items() if v is not None}
    ordered = sorted(scored.values(), reverse=True)
    return {k: 1 + sum(1 for other in ordered if other > v) for k, v in scored.items()}


class RemarkSuggester:
    """Default remarks for a grade; staff can overwrite them."""

    TEACHER = {
        "A": "An excellent term. Keep up the hard work.",
        "B": "A very good term. Keep it up.",
        "C": "A good term. More effort will bring even better results.",
        "D": "A fair pass. Needs more effort and regular revision.",
        "E": "Below expectations. Needs close support and more practice at home.",
        "F": "Needs improvement. Let's work together to support learning at school and at home.",
    }
    HEAD = {
        "A": "Excellent result. Well done.",
        "B": "Very good performance.",
        "C": "Good result. Aim higher next term.",
        "D": "A pass. Work harder next term.",
        "E": "Fair. More effort is needed.",
        "F": "Needs serious improvement. Please see the class teacher.",
    }

    @classmethod
    def teacher(cls, grade: GradeResult | None) -> str:
        return cls.TEACHER.get(grade.grade, "") if grade else ""

    @classmethod
    def head(cls, grade: GradeResult | None) -> str:
        return cls.HEAD.get(grade.grade, "") if grade else ""


@dataclass
class SubjectLine:
    subject: object
    tests: Decimal | None = None
    tests_max: int = 0
    exam: Decimal | None = None
    exam_max: int = 0
    total: Decimal | None = None
    grade: GradeResult | None = None
    class_average: Decimal | None = None
    position: int | None = None
    complete: bool = False


@dataclass
class ReportCard:
    student: Student
    lines: list[SubjectLine]
    average: Decimal | None
    total: Decimal | None
    grade: GradeResult | None
    position: int | None
    out_of: int
    teacher_remark: str
    head_remark: str
    remarks_saved: bool
    # Third Term only: the session average and the promotion outcome.
    session_average: Decimal | None = None
    session_grade: GradeResult | None = None
    outcome: str = ""  # "Promoted to Basic 4", "Repeating Basic 3", "Graduated" once confirmed

    @property
    def has_results(self) -> bool:
        return self.average is not None


@dataclass
class ClassReport:
    school_class: SchoolClass
    academic_year: str
    term: str
    end_of_session: bool  # Third Term: cards also show the session average and promotion outcome
    cards: list[ReportCard]
    settings: SchoolSettings
    grading: GradingScale

    @property
    def term_label(self) -> str:
        return TERM_LABELS[self.term]

    @property
    def terms(self) -> list[tuple[str, str]]:
        return list(TERM_CHOICES)

    def card_for(self, student) -> ReportCard | None:
        return next((c for c in self.cards if c.student.pk == student.pk), None)


class ReportCardService:
    def __init__(self, school_class: SchoolClass, academic_year: str, term: str, grading: GradingScale | None = None):
        self.school_class = school_class
        self.academic_year = academic_year
        self.term = term
        self.end_of_session = term == THIRD
        self.grading = grading or GradingScale.default()

    # ----- Queries (fixed number) -----

    def roster(self) -> list[Student]:
        """Same rule as score sheets: pupils enrolled in this class for this session."""
        return list(
            Student.objects.filter(
                enrollments__school_class=self.school_class, enrollments__academic_year=self.academic_year
            )
            .filter(Q(active=True) | ~Q(graduated_session=""))
            .order_by("last_name", "first_name")
        )

    def build(self) -> ClassReport:
        pupils = self.roster()
        ids = [p.id for p in pupils]
        schemes = list(
            AssessmentScheme.objects.filter(
                class_subject__school_class=self.school_class, academic_year=self.academic_year, term=self.term
            ).select_related("class_subject__subject")
        )
        maxima: dict[int, dict] = defaultdict(lambda: {"TEST": 0, "EXAM": 0, "count": 0})
        for scheme_id, kind, max_mark in AssessmentComponent.objects.filter(scheme__in=schemes).values_list(
            "scheme_id", "kind", "max_mark"
        ):
            maxima[scheme_id][kind] += max_mark
            maxima[scheme_id]["count"] += 1

        # cell[(student, scheme)] = {"TEST": sum, "EXAM": score|None, "n": components scored}
        cell: dict[tuple[int, int], dict] = {}
        for student_id, scheme_id, kind, score in StudentScore.objects.filter(
            student_id__in=ids, component__scheme__in=schemes
        ).values_list("student_id", "component__scheme_id", "component__kind", "score"):
            c = cell.setdefault((student_id, scheme_id), {"TEST": Decimal(0), "EXAM": None, "n": 0, "any_test": False})
            if kind == AssessmentComponent.Kind.EXAM:
                c["EXAM"] = score
            else:
                c["TEST"] += score
                c["any_test"] = True
            c["n"] += 1

        remarks = {
            r.student_id: r
            for r in ReportRemark.objects.filter(student_id__in=ids, academic_year=self.academic_year, term=self.term)
        }
        outcomes, session_averages = self._session_summary(ids) if self.end_of_session else ({}, {})

        subjects = sorted({s.class_subject.subject for s in schemes}, key=lambda s: s.name)
        scheme_for = {s.class_subject.subject_id: s for s in schemes}  # one scheme per subject this term

        def total_of(student_id, scheme):
            c = cell.get((student_id, scheme.id))
            if c is None:
                return None
            return c["TEST"] + (c["EXAM"] or 0)

        # Per pupil, per subject lines (before class-wide figures).
        lines: dict[int, list[SubjectLine]] = {}
        for p in pupils:
            row = []
            for subject in subjects:
                line = SubjectLine(subject=subject)
                scheme = scheme_for.get(subject.id)
                if scheme is not None:
                    c = cell.get((p.id, scheme.id))
                    line.tests_max, line.exam_max = maxima[scheme.id]["TEST"], maxima[scheme.id]["EXAM"]
                    if c is not None:
                        line.tests = c["TEST"] if c["any_test"] else None
                        line.exam = c["EXAM"]
                        line.total = total_of(p.id, scheme)
                        line.complete = c["n"] == maxima[scheme.id]["count"]
                line.grade = self.grading.grade_for(line.total) if line.total is not None else None
                row.append(line)
            lines[p.id] = row

        # Class-wide subject averages and positions.
        for i, _subject in enumerate(subjects):
            values = {pid: lines[pid][i].total for pid in lines}
            positions = rank(values)
            average = _mean(values.values())
            for pid, row in lines.items():
                row[i].class_average = average
                row[i].position = positions.get(pid)

        # Overall average per pupil for this term.
        averages = {p.id: _mean(line.total for line in lines[p.id]) for p in pupils}
        overall = rank(averages)
        out_of = len(overall)

        cards = []
        for p in pupils:
            avg = averages[p.id]
            session_avg = session_averages.get(p.id)
            grade = self.grading.grade_for(avg) if avg is not None else None
            saved = remarks.get(p.id)
            totals = [line.total for line in lines[p.id] if line.total is not None]
            cards.append(
                ReportCard(
                    student=p,
                    lines=lines[p.id],
                    average=avg,
                    total=sum(totals) if totals else None,
                    grade=grade,
                    position=overall.get(p.id),
                    out_of=out_of,
                    teacher_remark=(saved.teacher_remark if saved and saved.teacher_remark else "")
                    or RemarkSuggester.teacher(grade),
                    head_remark=(saved.head_remark if saved and saved.head_remark else "")
                    or RemarkSuggester.head(grade),
                    remarks_saved=bool(saved and (saved.teacher_remark or saved.head_remark)),
                    session_average=session_avg,
                    session_grade=self.grading.grade_for(session_avg) if session_avg is not None else None,
                    outcome=outcomes.get(p.id, ""),
                )
            )
        return ClassReport(
            school_class=self.school_class,
            academic_year=self.academic_year,
            term=self.term,
            end_of_session=self.end_of_session,
            cards=cards,
            settings=SchoolSettings.load(),
            grading=self.grading,
        )

    def _session_summary(self, ids) -> tuple[dict[int, str], dict[int, Decimal]]:
        """Promotion outcome labels and session averages for the Third Term card.

        Session averages come from PromotionService.session_averages, so a report card and the
        promotion screen always show the same figure; once promotion is confirmed, the average
        stored on the enrolment wins. A fixed number of queries."""
        from apps.students.promotion import PromotionService

        averages = PromotionService.session_averages(ids, self.school_class, self.academic_year)
        stored = dict(
            Enrollment.objects.filter(student_id__in=ids, academic_year=self.academic_year)
            .exclude(session_average=None)
            .exclude(outcome="")
            .values_list("student_id", "session_average")
        )
        averages.update(stored)
        return self._outcomes(ids), averages

    def _outcomes(self, ids) -> dict[int, str]:
        """Promotion outcome for this session, once confirmed (two queries)."""
        start = int(self.academic_year[:4]) + 1
        next_year = f"{start}/{start + 1}"
        decided = dict(
            Enrollment.objects.filter(student_id__in=ids, academic_year=self.academic_year)
            .exclude(outcome="")
            .values_list("student_id", "outcome")
        )
        next_class = dict(
            Enrollment.objects.filter(student_id__in=decided, academic_year=next_year).values_list(
                "student_id", "school_class__name"
            )
        )
        labels = {}
        for sid, outcome in decided.items():
            if outcome == Enrollment.Outcome.PROMOTED:
                labels[sid] = f"Promoted to {next_class.get(sid, 'the next class')}"
            elif outcome == Enrollment.Outcome.REPEATED:
                labels[sid] = f"Repeating {self.school_class.name}"
            elif outcome == Enrollment.Outcome.GRADUATED:
                labels[sid] = "Graduated"
        return labels


class RemarkService:
    """Saves a class's remarks in one go. Staff may only change teacher remarks."""

    def __init__(self, user, policy):
        self.user = user
        self.policy = policy

    @transaction.atomic
    def save_class(self, report: ClassReport, teacher: dict[int, str], head: dict[int, str]) -> int:
        allowed = {c.student.id for c in report.cards}
        is_admin = self.policy.is_admin
        existing = {
            r.student_id: r
            for r in ReportRemark.objects.select_for_update().filter(
                student_id__in=allowed, academic_year=report.academic_year, term=report.term
            )
        }
        changed = 0
        for sid in allowed:
            row = existing.get(sid) or ReportRemark(
                student_id=sid, academic_year=report.academic_year, term=report.term
            )
            before = (row.teacher_remark, row.head_remark)
            if sid in teacher:
                row.teacher_remark = teacher[sid].strip()[:1000]
                row.teacher_updated_by = self.user
            if is_admin and sid in head:  # head teacher remarks are Admin-only
                row.head_remark = head[sid].strip()[:1000]
                row.head_updated_by = self.user
            if (
                (row.teacher_remark, row.head_remark) != before
                or row.pk is None
                and (row.teacher_remark or row.head_remark)
            ):
                row.save()
                changed += 1
        AuditService.record(
            self.user,
            "reports.remarks_saved",
            f"{report.school_class} {report.term_label} {report.academic_year}",
            changed=changed,
        )
        return changed
