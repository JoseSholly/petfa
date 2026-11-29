"""End-of-session promotion: suggest Promote/Repeat from results, staff confirm, then move pupils.

Rules agreed with the school:
- Basic 1-6 pupils are suggested for promotion when their session average reaches the
  pass mark in School settings (default 40); below it they are suggested to repeat.
- Creche, KG and Nursery pupils are always suggested to move up.
- Pupils with no results get no suggestion: staff must choose.
- Promoting from the last class (Basic 6) graduates the pupil.
Nothing moves until staff confirm the whole class.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.core.calendar import current_session, current_term
from apps.core.models import SchoolSettings
from apps.core.terms import TERM_CHOICES, THIRD

from .models import Enrollment, Student

TWO_PLACES = Decimal("0.01")
EARLY_YEARS_PREFIXES = ("CRE", "KG", "NUR")


class Decision:
    PROMOTE = "PROMOTE"
    REPEAT = "REPEAT"
    CHOICES = (PROMOTE, REPEAT)


def today():
    """Today's date in the school's time zone (a function so tests can fix the date)."""
    return timezone.localdate()


def promotion_window(academic_year: str, on=None) -> tuple[bool, str]:
    """Whether a session's promotion can be confirmed on a given day, and why not.

    Past sessions can always be promoted (catching up). The current session opens in
    Third Term, once all results are in. Future sessions are closed.
    """
    on = on or today()
    current, term_now = current_session(on), current_term(on)  # the school's setting, else the date
    if academic_year < current:
        return True, ""
    if academic_year > current:
        return False, f"The {academic_year} session hasn't started yet."
    if term_now == THIRD:
        return True, ""
    term = dict(TERM_CHOICES)[term_now]
    return False, (
        f"Promotion for {academic_year} opens in Third Term, once all results are in. "
        f"It is currently {term}, so this is a preview."
    )


def next_session(academic_year: str) -> str:
    start = int(academic_year[:4]) + 1
    return f"{start}/{start + 1}"


def _mean(values) -> Decimal | None:
    values = list(values)
    if not values:
        return None
    return (sum(values) / len(values)).quantize(TWO_PLACES, ROUND_HALF_UP)


@dataclass(frozen=True)
class PromotionRow:
    enrollment: Enrollment
    average: Decimal | None
    suggestion: str | None
    reason: str

    @property
    def student(self) -> Student:
        return self.enrollment.student

    @property
    def decided(self) -> bool:
        return bool(self.enrollment.outcome)


@dataclass(frozen=True)
class PromotionReview:
    school_class: SchoolClass
    academic_year: str
    next_year: str
    next_class: SchoolClass | None  # None: this is the final class, promotion = graduation
    pass_mark: Decimal
    early_years: bool
    rows: list[PromotionRow]
    can_apply: bool = True
    closed_reason: str = ""
    can_undo: bool = False
    undo_reason: str = ""

    @property
    def decided(self) -> bool:
        return bool(self.rows) and all(r.decided for r in self.rows)

    @property
    def pending(self) -> list[PromotionRow]:
        return [r for r in self.rows if not r.decided]

    @property
    def confirmed(self) -> list[PromotionRow]:
        return [r for r in self.rows if r.decided]


@dataclass(frozen=True)
class PromotionResult:
    promoted: int
    repeated: int
    graduated: int


@dataclass(frozen=True)
class ClassProgress:
    school_class: SchoolClass
    pupils: int
    decided: int

    @property
    def done(self) -> bool:
        return self.pupils > 0 and self.decided == self.pupils


class PromotionService:
    def __init__(self, user=None, settings: SchoolSettings | None = None):
        self.user = user
        self.settings = settings or SchoolSettings.load()

    # ----- Rules -----

    @staticmethod
    def next_class(school_class: SchoolClass) -> SchoolClass | None:
        return (
            SchoolClass.objects.filter(active=True, level_order__gt=school_class.level_order)
            .order_by("level_order")
            .first()
        )

    @staticmethod
    def is_early_years(school_class: SchoolClass) -> bool:
        return school_class.code.upper().startswith(EARLY_YEARS_PREFIXES)

    def suggest(self, school_class: SchoolClass, average: Decimal | None) -> tuple[str | None, str]:
        if self.is_early_years(school_class):
            return Decision.PROMOTE, "Early years: moves up"
        if average is None:
            return None, "No results recorded: please choose"
        mark = f"{self.settings.pass_mark.normalize():f}"
        if average >= self.settings.pass_mark:
            return Decision.PROMOTE, f"Meets the pass mark ({mark})"
        return Decision.REPEAT, f"Below the pass mark ({mark})"

    # ----- Queries -----

    @staticmethod
    def session_averages(student_ids, school_class: SchoolClass, academic_year: str) -> dict[int, Decimal]:
        """Session average per pupil for one class and session, computed like the profile page:
        subject total per assessment -> term average -> mean of term averages. One query."""
        from apps.assessments.models import StudentScore

        subject_totals: dict[tuple[int, int, str], Decimal] = defaultdict(Decimal)
        rows = StudentScore.objects.filter(
            student_id__in=student_ids,
            component__scheme__academic_year=academic_year,
            component__scheme__class_subject__school_class=school_class,
        ).values_list("student_id", "component__scheme_id", "component__scheme__term", "score")
        for student_id, scheme_id, term, score in rows:
            subject_totals[(student_id, scheme_id, term)] += score
        term_totals: dict[tuple[int, str], list[Decimal]] = defaultdict(list)
        for (student_id, _scheme_id, term), total in subject_totals.items():
            term_totals[(student_id, term)].append(total)
        per_student: dict[int, list[Decimal]] = defaultdict(list)
        for (student_id, _term), totals in term_totals.items():
            per_student[student_id].append(sum(totals) / len(totals))
        return {sid: _mean(avgs) for sid, avgs in per_student.items()}

    @staticmethod
    def sessions() -> list[str]:
        return list(Enrollment.objects.order_by("-academic_year").values_list("academic_year", flat=True).distinct())

    @staticmethod
    def progress(academic_year: str) -> list[ClassProgress]:
        """Pupils and decisions per class for one session (one query)."""
        classes = (
            SchoolClass.objects.filter(active=True)
            .annotate(
                pupils=Count(
                    "enrollments",
                    filter=Q(enrollments__academic_year=academic_year)
                    & (Q(enrollments__student__active=True) | ~Q(enrollments__outcome="")),
                ),
                decided=Count(
                    "enrollments", filter=Q(enrollments__academic_year=academic_year) & ~Q(enrollments__outcome="")
                ),
            )
            .order_by("level_order")
        )
        return [ClassProgress(c, c.pupils, c.decided) for c in classes]

    def review(self, school_class: SchoolClass, academic_year: str) -> PromotionReview:
        enrollments = list(
            Enrollment.objects.filter(school_class=school_class, academic_year=academic_year)
            .filter(Q(student__active=True) | ~Q(outcome=""))
            .select_related("student")
            .order_by("student__last_name", "student__first_name")
        )
        averages = self.session_averages([e.student_id for e in enrollments], school_class, academic_year)
        rows = []
        for e in enrollments:
            average = e.session_average if e.outcome else averages.get(e.student_id)
            suggestion, reason = self.suggest(school_class, average)
            rows.append(PromotionRow(e, average, suggestion, reason))
        can_apply, closed_reason = promotion_window(academic_year)
        can_undo, undo_reason = self._undo_window(academic_year, [r.enrollment for r in rows if r.decided])
        return PromotionReview(
            school_class=school_class,
            academic_year=academic_year,
            next_year=next_session(academic_year),
            next_class=self.next_class(school_class),
            pass_mark=self.settings.pass_mark,
            early_years=self.is_early_years(school_class),
            rows=rows,
            can_apply=can_apply,
            closed_reason=closed_reason,
            can_undo=can_undo,
            undo_reason=undo_reason,
        )

    @staticmethod
    def _undo_window(academic_year: str, decided: list[Enrollment]) -> tuple[bool, str]:
        """A confirmed class can be undone until the next session starts, provided no
        results have been recorded for those pupils in the next session."""
        from apps.assessments.models import StudentScore

        if not decided:
            return False, ""
        if current_session(today()) > academic_year:
            return False, f"Undo closed when the {next_session(academic_year)} session started."
        if StudentScore.objects.filter(
            student_id__in=[e.student_id for e in decided],
            component__scheme__academic_year=next_session(academic_year),
        ).exists():
            return (
                False,
                "Undo is unavailable: results have already been entered for these pupils in "
                f"{next_session(academic_year)}.",
            )
        return True, ""

    # ----- Command -----

    @transaction.atomic
    def apply(self, review: PromotionReview, decisions: dict[int, str]) -> PromotionResult:
        """Apply staff decisions ({enrollment id: PROMOTE|REPEAT}) for every undecided pupil."""
        if not review.can_apply:
            raise ValidationError(review.closed_reason)
        pending = review.pending
        missing = [r.student.full_name for r in pending if decisions.get(r.enrollment.id) not in Decision.CHOICES]
        if missing:
            raise ValidationError([f"Choose Promote or Repeat for {name}." for name in missing])
        if not pending:
            raise ValidationError("Promotion for this class and session has already been confirmed.")

        # Lock the rows so two people confirming at once cannot both apply.
        locked = set(
            Enrollment.objects.select_for_update()
            .filter(id__in=[r.enrollment.id for r in pending], outcome="")
            .values_list("id", flat=True)
        )
        if len(locked) != len(pending):
            raise ValidationError("Someone else has just confirmed this class. Reload the page to see the result.")

        now = timezone.now()
        next_year, next_class = review.next_year, review.next_class
        existing_next = {
            e.student_id: e
            for e in Enrollment.objects.filter(student_id__in=[r.student.id for r in pending], academic_year=next_year)
        }
        averages = {r.enrollment.id: r.average for r in pending}
        to_update, new_enrollments, moved_next, students = [], [], [], []
        promoted = repeated = graduated = 0

        for row in pending:
            enrollment, student = row.enrollment, row.student
            decision = decisions[enrollment.id]
            if decision == Decision.PROMOTE and next_class is None:
                enrollment.outcome = Enrollment.Outcome.GRADUATED
                student.active = False
                student.graduated_session = review.academic_year
                graduated += 1
                target = None
            elif decision == Decision.PROMOTE:
                enrollment.outcome = Enrollment.Outcome.PROMOTED
                student.school_class = next_class
                promoted += 1
                target = next_class
            else:
                enrollment.outcome = Enrollment.Outcome.REPEATED
                repeated += 1
                target = review.school_class
            enrollment.session_average = averages[enrollment.id]
            enrollment.decided_by = self.user
            enrollment.decided_at = now
            to_update.append(enrollment)
            students.append(student)
            if target is not None:
                if student.id in existing_next:
                    nxt = existing_next[student.id]
                    nxt.school_class = target
                    moved_next.append(nxt)
                else:
                    new_enrollments.append(Enrollment(student=student, school_class=target, academic_year=next_year))

        Enrollment.objects.bulk_update(
            to_update, ["outcome", "session_average", "decided_by", "decided_at", "updated_at"]
        )
        if moved_next:
            Enrollment.objects.bulk_update(moved_next, ["school_class", "updated_at"])
        Enrollment.objects.bulk_create(new_enrollments)
        Student.objects.bulk_update(students, ["school_class", "active", "graduated_session", "updated_at"])
        return PromotionResult(promoted, repeated, graduated)

    @transaction.atomic
    def undo(self, review: PromotionReview) -> int:
        """Reverse a confirmed class: clear the outcomes, remove the next-session class
        records and put every pupil back in this class (graduates become active again)."""
        if not review.can_undo:
            raise ValidationError(review.undo_reason or "There is nothing to undo for this class.")
        ids = [r.enrollment.id for r in review.confirmed]
        enrollments = list(
            Enrollment.objects.select_for_update().filter(id__in=ids).exclude(outcome="").select_related("student")
        )
        if len(enrollments) != len(ids):
            raise ValidationError("This class has just been changed by someone else. Reload the page.")

        student_ids = [e.student_id for e in enrollments]
        Enrollment.objects.filter(student_id__in=student_ids, academic_year=review.next_year).delete()
        students = []
        for e in enrollments:
            student = e.student
            if e.outcome == Enrollment.Outcome.GRADUATED:
                student.active = True
                student.graduated_session = ""
            student.school_class = review.school_class
            students.append(student)
            e.outcome, e.session_average, e.decided_by, e.decided_at = "", None, None, None
        Enrollment.objects.bulk_update(
            enrollments, ["outcome", "session_average", "decided_by", "decided_at", "updated_at"]
        )
        Student.objects.bulk_update(students, ["school_class", "active", "graduated_session", "updated_at"])
        return len(enrollments)
