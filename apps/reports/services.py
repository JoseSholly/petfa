"""Report cards: per-pupil term (or cumulative Third Term) results with class positions and remarks.

A whole class is computed at once because positions need every pupil. The number of
queries is fixed, whatever the class size.
"""

from collections import defaultdict
from dataclasses import dataclass, field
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
TERMS = [code for code, _ in TERM_CHOICES]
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
    term_totals: dict = field(default_factory=dict)  # cumulative: {"FIRST": Decimal|None, ...}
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
    outcome: str = ""  # cumulative only: "Promoted to Primary 4", "Repeating Primary 3", "Graduated"

    @property
    def has_results(self) -> bool:
        return self.average is not None


@dataclass
class ClassReport:
    school_class: SchoolClass
    academic_year: str
    term: str
    cumulative: bool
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
        self.cumulative = term == THIRD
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
        terms = TERMS if self.cumulative else [self.term]

        schemes = list(
            AssessmentScheme.objects.filter(
                class_subject__school_class=self.school_class, academic_year=self.academic_year, term__in=terms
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
        outcomes = self._outcomes(ids) if self.cumulative else {}

        subjects = sorted({s.class_subject.subject for s in schemes}, key=lambda s: s.name)
        schemes_for = defaultdict(dict)  # subject_id -> {term: scheme}
        for s in schemes:
            schemes_for[s.class_subject.subject_id][s.term] = s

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
                by_term = schemes_for[subject.id]
                if self.cumulative:
                    for t in TERMS:
                        line.term_totals[t] = total_of(p.id, by_term[t]) if t in by_term else None
                    line.total = _mean(line.term_totals.values())  # subject session average
                    line.complete = all(
                        (cell.get((p.id, by_term[t].id)) or {}).get("n") == maxima[by_term[t].id]["count"]
                        for t in by_term
                    )
                else:
                    scheme = by_term.get(self.term)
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

        # Overall average per pupil: term average, or mean of term averages (cumulative).
        averages = {}
        for p in pupils:
            if self.cumulative:
                term_avgs = []
                for t in TERMS:
                    term_avgs.append(_mean(line.term_totals.get(t) for line in lines[p.id]))
                averages[p.id] = _mean(term_avgs)
            else:
                averages[p.id] = _mean(line.total for line in lines[p.id])
        overall = rank(averages)
        out_of = len(overall)

        cards = []
        for p in pupils:
            avg = averages[p.id]
            grade = self.grading.grade_for(avg) if avg is not None else None
            saved = remarks.get(p.id)
            totals = [line.total for line in lines[p.id] if line.total is not None]
            cards.append(
                ReportCard(
                    student=p,
                    lines=lines[p.id],
                    average=avg,
                    total=None if self.cumulative or not totals else sum(totals),
                    grade=grade,
                    position=overall.get(p.id),
                    out_of=out_of,
                    teacher_remark=(saved.teacher_remark if saved and saved.teacher_remark else "")
                    or RemarkSuggester.teacher(grade),
                    head_remark=(saved.head_remark if saved and saved.head_remark else "")
                    or RemarkSuggester.head(grade),
                    remarks_saved=bool(saved and (saved.teacher_remark or saved.head_remark)),
                    outcome=outcomes.get(p.id, ""),
                )
            )
        return ClassReport(
            school_class=self.school_class,
            academic_year=self.academic_year,
            term=self.term,
            cumulative=self.cumulative,
            cards=cards,
            settings=SchoolSettings.load(),
            grading=self.grading,
        )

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
