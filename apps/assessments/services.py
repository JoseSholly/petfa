"""Assessment business logic: scheme configuration, score entry and results."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.academics.models import ClassSubject
from apps.core.terms import TERM_CHOICES
from apps.students.models import Student

from .calculations import AssessmentCalculator, GradeResult, GradingScale
from .models import AssessmentComponent, AssessmentScheme, StudentScore

TWO_PLACES = Decimal("0.01")


class AssessmentSchemeService:
    """Creates and restructures assessment schemes (tests + examination)."""

    def __init__(self, user=None, calculator: AssessmentCalculator | None = None, policy=None):
        self.user = user
        self.calculator = calculator or AssessmentCalculator()
        self.policy = policy  # when given, writes are re-checked against the user's assignments

    def _validate(self, test_maxes: list[int]):
        errors = self.calculator.validate_test_maxes(test_maxes)
        if errors:
            raise ValidationError(errors)

    def _build_components(self, scheme: AssessmentScheme, test_maxes: list[int]):
        components = [
            AssessmentComponent(
                scheme=scheme, name=f"Test {i}", kind=AssessmentComponent.Kind.TEST, max_mark=m, order=i
            )
            for i, m in enumerate(test_maxes, start=1)
        ]
        components.append(
            AssessmentComponent(
                scheme=scheme,
                name="Examination",
                kind=AssessmentComponent.Kind.EXAM,
                max_mark=self.calculator.exam_max(test_maxes),
                order=len(test_maxes) + 1,
            )
        )
        AssessmentComponent.objects.bulk_create(components)

    @transaction.atomic
    def create(self, class_subject: ClassSubject, academic_year: str, term: str, test_maxes: list[int]):
        if (
            self.policy is not None
            and not self.policy.class_subjects(ClassSubject.objects.filter(pk=class_subject.pk), academic_year).exists()
        ):
            raise PermissionDenied
        self._validate(test_maxes)
        if AssessmentScheme.objects.filter(
            class_subject=class_subject, academic_year=academic_year, term=term
        ).exists():
            raise ValidationError(
                f"{class_subject} already has an assessment scheme for this term. Edit that one instead."
            )
        scheme = AssessmentScheme(
            class_subject=class_subject,
            academic_year=academic_year,
            term=term,
            total_max=self.calculator.total,
            created_by=self.user,
        )
        scheme.full_clean()
        scheme.save()
        self._build_components(scheme, test_maxes)
        return scheme

    def create_default(self, class_subject: ClassSubject, academic_year: str, term: str) -> AssessmentScheme:
        """Set up a scheme from the school default (Settings → General), or return the existing one.

        Used when a score sheet is opened for a subject that has no assessment yet. Staff only reach
        this inside their own assignments (``policy`` is re-checked in ``create``)."""
        from apps.core.models import SchoolSettings

        existing = AssessmentScheme.objects.filter(
            class_subject=class_subject, academic_year=academic_year, term=term
        ).first()
        if existing:
            return existing
        try:
            with transaction.atomic():
                return self.create(class_subject, academic_year, term, SchoolSettings.load().default_test_marks)
        except (IntegrityError, ValidationError):
            # Someone else created it a moment ago: use theirs. Anything else is a real error.
            existing = AssessmentScheme.objects.filter(
                class_subject=class_subject, academic_year=academic_year, term=term
            ).first()
            if existing is None:
                raise
            return existing

    @transaction.atomic
    def ensure_defaults(self, class_subjects, academic_year: str | None = None, term: str | None = None) -> int:
        """Give every class-subject that has no assessment one from the school default; return how many.

        Runs when a subject is assigned to a class, so an assessment is ready without anyone setting it up.
        It covers the current session and term unless told otherwise (later terms are set up from the
        default of the day, when their score sheet is first opened).

        - Switched-off subjects are skipped.
        - An existing scheme is never touched, so one that was edited or already has scores is left alone.
        - It uses a fixed number of queries however many class-subjects are given, and it's safe to run twice.
        - It is a system action: access checks belong to the callers (assigning subjects is Admin-only).
        """
        from apps.core.calendar import current_session, current_term
        from apps.core.models import SchoolSettings

        ids = {cs.pk for cs in class_subjects if cs.pk}
        if not ids:
            return 0
        academic_year = academic_year or current_session()
        term = term or current_term()
        active = set(ClassSubject.objects.filter(pk__in=ids, subject__active=True).values_list("pk", flat=True))
        have = set(
            AssessmentScheme.objects.filter(
                class_subject_id__in=active, academic_year=academic_year, term=term
            ).values_list("class_subject_id", flat=True)
        )
        missing = sorted(active - have)
        if not missing:
            return 0

        test_maxes = SchoolSettings.load().default_test_marks
        self._validate(test_maxes)
        AssessmentScheme.objects.bulk_create(
            [
                AssessmentScheme(
                    class_subject_id=pk, academic_year=academic_year, term=term, total_max=self.calculator.total
                )
                for pk in missing
            ],
            ignore_conflicts=True,  # a concurrent run may have just created some; they're skipped
        )
        # Components for the schemes that don't have any yet (also repairs a half-finished earlier run).
        bare = list(
            AssessmentScheme.objects.filter(
                class_subject_id__in=missing, academic_year=academic_year, term=term, components__isnull=True
            )
        )
        exam_max = self.calculator.exam_max(test_maxes)
        components = []
        for scheme in bare:
            components += [
                AssessmentComponent(
                    scheme=scheme, name=f"Test {i}", kind=AssessmentComponent.Kind.TEST, max_mark=m, order=i
                )
                for i, m in enumerate(test_maxes, start=1)
            ]
            components.append(
                AssessmentComponent(
                    scheme=scheme,
                    name="Examination",
                    kind=AssessmentComponent.Kind.EXAM,
                    max_mark=exam_max,
                    order=len(test_maxes) + 1,
                )
            )
        AssessmentComponent.objects.bulk_create(components)
        return len(bare)

    @transaction.atomic
    def update(self, scheme: AssessmentScheme, test_maxes: list[int]):
        if self.policy is not None and not self.policy.schemes(AssessmentScheme.objects.filter(pk=scheme.pk)).exists():
            raise PermissionDenied
        # Lock the row so a concurrent score save cannot slip in between check and rebuild.
        scheme = AssessmentScheme.objects.select_for_update().get(pk=scheme.pk)
        if scheme.is_locked:
            raise ValidationError(
                "Scores have already been entered for this scheme, so its structure can no longer be changed."
            )
        self._validate(test_maxes)
        scheme.components.all().delete()
        self._build_components(scheme, test_maxes)
        scheme.save(update_fields=["updated_at"])
        return scheme


@dataclass(frozen=True)
class SaveResult:
    saved: int
    cleared: int
    students: int


class ScoreEntryService:
    """Loads and saves a whole class's scores for one scheme in bulk."""

    def __init__(self, scheme: AssessmentScheme, user=None, policy=None):
        self.scheme = scheme
        self.user = user
        self.policy = policy
        self._components = None
        self._roster = None

    def components(self) -> list[AssessmentComponent]:
        if self._components is None:
            self._components = list(self.scheme.components.all())
        return self._components

    def roster(self) -> list[Student]:
        """Pupils who were in the scheme's class in the scheme's session (from class history),
        so a sheet stays correct after promotion. Graduated pupils remain on their last sheets."""
        if self._roster is None:
            self._roster = list(
                Student.objects.filter(
                    enrollments__school_class_id=self.scheme.class_subject.school_class_id,
                    enrollments__academic_year=self.scheme.academic_year,
                )
                .filter(Q(active=True) | ~Q(graduated_session=""))
                .order_by("last_name", "first_name")
            )
        return self._roster

    def _existing(self) -> dict[tuple[int, int], StudentScore]:
        scores = StudentScore.objects.filter(component__scheme=self.scheme).only(
            "id", "student_id", "component_id", "score"
        )
        return {(s.student_id, s.component_id): s for s in scores}

    def existing_scores(self) -> dict[tuple[int, int], Decimal]:
        return {key: s.score for key, s in self._existing().items()}

    @transaction.atomic
    def save(self, data: dict[tuple[Student, AssessmentComponent], Decimal | None]) -> SaveResult:
        """Validate every cell first; write nothing if any cell is invalid.

        A ``None`` value clears an existing score.
        """
        if (
            self.policy is not None
            and not self.policy.schemes(AssessmentScheme.objects.filter(pk=self.scheme.pk)).exists()
        ):
            raise PermissionDenied
        roster_ids = {s.id for s in self.roster()}
        component_ids = {c.id for c in self.components()}
        errors = []
        for (student, component), value in data.items():
            if student.id not in roster_ids:
                errors.append(
                    f"{student.full_name} is not in {self.scheme.school_class} for {self.scheme.academic_year}."
                )
            if component.id not in component_ids:
                errors.append(f"{component.name} does not belong to this assessment.")
            if value is not None and not (0 <= value <= component.max_mark):
                errors.append(f"{student.full_name}: {component.name} must be between 0 and {component.max_mark}.")
        if errors:
            raise ValidationError(errors)

        existing = self._existing()
        to_upsert, to_delete = [], []
        touched_students = set()
        for (student, component), value in data.items():
            key = (student.id, component.id)
            current = existing.get(key)
            if value is None:
                if current is not None:
                    to_delete.append(current.id)
                    touched_students.add(student.id)
                continue
            value = Decimal(value).quantize(TWO_PLACES)
            if current is not None and current.score == value:
                continue
            to_upsert.append(StudentScore(student=student, component=component, score=value, entered_by=self.user))
            touched_students.add(student.id)

        if to_delete:
            StudentScore.objects.filter(id__in=to_delete).delete()
        if to_upsert:
            try:
                StudentScore.objects.bulk_create(
                    to_upsert,
                    update_conflicts=True,
                    unique_fields=["student", "component"],
                    update_fields=["score", "entered_by", "updated_at"],
                )
            except IntegrityError as exc:  # defensive: DB check constraints
                raise ValidationError("Some scores could not be saved. Please check the values.") from exc
        return SaveResult(saved=len(to_upsert), cleared=len(to_delete), students=len(touched_students))


@dataclass(frozen=True)
class StudentResult:
    student: Student
    scores: list[Decimal | None]
    total: Decimal
    grade: GradeResult | None
    complete: bool
    has_scores: bool


@dataclass(frozen=True)
class GradeCount:
    grade: str
    remark: str
    count: int
    percent: int


@dataclass(frozen=True)
class ResultSummary:
    students: int
    scored: int
    complete: int
    average: Decimal | None
    highest: Decimal | None
    lowest: Decimal | None
    distribution: list[GradeCount] = field(default_factory=list)


class ResultService:
    """Computes totals, grades and class statistics for one scheme.

    Uses a fixed number of queries (components, roster, scores) whatever the class size.
    """

    def __init__(self, scheme: AssessmentScheme, grading: GradingScale | None = None):
        self.scheme = scheme
        self.grading = grading or GradingScale.default()
        self.entry = ScoreEntryService(scheme)
        self._rows = None

    def components(self) -> list[AssessmentComponent]:
        return self.entry.components()

    def rows(self) -> list[StudentResult]:
        if self._rows is not None:
            return self._rows
        components = self.components()
        scores = self.entry.existing_scores()
        rows = []
        for student in self.entry.roster():
            cells = [scores.get((student.id, c.id)) for c in components]
            has_scores = any(v is not None for v in cells)
            total = AssessmentCalculator.total_score(cells)
            rows.append(
                StudentResult(
                    student=student,
                    scores=cells,
                    total=total,
                    grade=self.grading.grade_for(total) if has_scores else None,
                    complete=has_scores and all(v is not None for v in cells),
                    has_scores=has_scores,
                )
            )
        self._rows = rows
        return rows

    def summary(self) -> ResultSummary:
        rows = self.rows()
        scored = [r for r in rows if r.has_scores]
        totals = [r.total for r in scored]
        counts = Counter(r.grade.grade for r in scored)
        distribution = [
            GradeCount(
                grade=grade,
                remark=remark,
                count=counts.get(grade, 0),
                percent=round(100 * counts.get(grade, 0) / len(scored)) if scored else 0,
            )
            for _, grade, remark in self.grading.ranges()
        ]
        average = (sum(totals) / len(totals)).quantize(TWO_PLACES, ROUND_HALF_UP) if totals else None
        return ResultSummary(
            students=len(rows),
            scored=len(scored),
            complete=sum(1 for r in rows if r.complete),
            average=average,
            highest=max(totals) if totals else None,
            lowest=min(totals) if totals else None,
            distribution=distribution,
        )


TERM_ORDER = {code: index for index, (code, _) in enumerate(TERM_CHOICES)}
TERM_LABELS = dict(TERM_CHOICES)


@dataclass(frozen=True)
class SubjectResult:
    scheme: AssessmentScheme
    tests: Decimal
    tests_max: int
    exam: Decimal | None
    exam_max: int
    total: Decimal
    grade: GradeResult
    complete: bool

    @property
    def subject(self):
        return self.scheme.class_subject.subject


@dataclass(frozen=True)
class TermResult:
    academic_year: str
    term: str
    school_class: object
    subjects: list[SubjectResult]
    average: Decimal
    grade: GradeResult

    @property
    def term_label(self) -> str:
        return TERM_LABELS[self.term]

    @property
    def incomplete_count(self) -> int:
        return sum(1 for s in self.subjects if not s.complete)


@dataclass(frozen=True)
class SessionResult:
    academic_year: str
    terms: list[TermResult]
    average: Decimal
    grade: GradeResult


def _average(values) -> Decimal:
    values = list(values)
    return (sum(values) / len(values)).quantize(TWO_PLACES, ROUND_HALF_UP) if values else Decimal("0")


class StudentResultService:
    """A student's results grouped by session and term, with optional filters.

    Uses a fixed number of queries (scores, component maxima, available sessions),
    however many subjects, terms or sessions the student has.
    """

    def __init__(self, student: Student, grading: GradingScale | None = None, scope=None):
        self.student = student
        self.grading = grading or GradingScale.default()
        self.scope = scope  # Q on StudentScore limiting to what the viewer may see (None = everything)

    def _scores(self):
        qs = StudentScore.objects.filter(student=self.student)
        return qs if self.scope is None else qs.filter(self.scope)

    def sessions(self) -> list[str]:
        """Sessions in which this student has any score, newest first."""
        return list(
            self._scores()
            .order_by("-component__scheme__academic_year")
            .values_list("component__scheme__academic_year", flat=True)
            .distinct()
        )

    def by_session(self, academic_year: str | None = None, term: str | None = None) -> list[SessionResult]:
        scores = self._scores().select_related(
            "component__scheme__class_subject__subject",
            "component__scheme__class_subject__school_class",
        )
        if academic_year:
            scores = scores.filter(component__scheme__academic_year=academic_year)
        if term:
            scores = scores.filter(component__scheme__term=term)
        scores = list(scores)
        if not scores:
            return []

        by_scheme: dict[int, list[StudentScore]] = defaultdict(list)
        schemes: dict[int, AssessmentScheme] = {}
        for score in scores:
            by_scheme[score.component.scheme_id].append(score)
            schemes[score.component.scheme_id] = score.component.scheme

        # Maximum marks and component counts per scheme, so incomplete subjects can be flagged.
        maxima: dict[int, dict] = defaultdict(lambda: {"tests": 0, "exam": 0, "count": 0})
        for scheme_id, kind, max_mark in AssessmentComponent.objects.filter(scheme_id__in=schemes).values_list(
            "scheme_id", "kind", "max_mark"
        ):
            maxima[scheme_id]["exam" if kind == AssessmentComponent.Kind.EXAM else "tests"] += max_mark
            maxima[scheme_id]["count"] += 1

        terms: dict[tuple[str, str], list[SubjectResult]] = defaultdict(list)
        for scheme_id, items in by_scheme.items():
            scheme = schemes[scheme_id]
            tests = [s.score for s in items if s.component.kind == AssessmentComponent.Kind.TEST]
            exam = next((s.score for s in items if s.component.kind == AssessmentComponent.Kind.EXAM), None)
            total = AssessmentCalculator.total_score(s.score for s in items)
            terms[(scheme.academic_year, scheme.term)].append(
                SubjectResult(
                    scheme=scheme,
                    tests=AssessmentCalculator.total_score(tests),
                    tests_max=maxima[scheme_id]["tests"],
                    exam=exam,
                    exam_max=maxima[scheme_id]["exam"],
                    total=total,
                    grade=self.grading.grade_for(total),
                    complete=len(items) == maxima[scheme_id]["count"],
                )
            )

        sessions: dict[str, list[TermResult]] = defaultdict(list)
        for (year, term_code), subjects in terms.items():
            subjects.sort(key=lambda r: r.subject.name)
            average = _average(r.total for r in subjects)
            sessions[year].append(
                TermResult(
                    academic_year=year,
                    term=term_code,
                    school_class=subjects[0].scheme.class_subject.school_class,
                    subjects=subjects,
                    average=average,
                    grade=self.grading.grade_for(average),
                )
            )

        results = []
        for year in sorted(sessions, reverse=True):
            term_results = sorted(sessions[year], key=lambda t: TERM_ORDER[t.term])
            average = _average(t.average for t in term_results)
            results.append(SessionResult(year, term_results, average, self.grading.grade_for(average)))
        return results


# ----- Score analysis for a class page -----


@dataclass(frozen=True)
class SubjectAnalysis:
    """How one subject's assessment is going for a class this term."""

    name: str
    scheme_uuid: object
    pupils: int  # pupils in the class
    scored: int  # pupils with at least one mark (the same rule as the Results page)
    entered: int  # marks recorded
    expected: int  # marks that make the sheet complete
    average: Decimal | None
    highest: Decimal | None
    lowest: Decimal | None
    pass_rate: int | None  # percent of scored pupils at or above the pass mark
    grade: GradeResult | None

    @property
    def entry_percent(self) -> int:
        return round(100 * self.entered / self.expected) if self.expected else 0


@dataclass(frozen=True)
class PupilAverage:
    student: Student
    average: Decimal
    grade: GradeResult
    subjects: int  # subjects the average is over


@dataclass(frozen=True)
class ClassAnalysis:
    subjects: list[SubjectAnalysis]
    pupils: int
    scored_pupils: int
    average: Decimal | None
    grade: GradeResult | None
    pass_rate: int | None
    pass_mark: Decimal
    marks_entered: int
    marks_expected: int
    distribution: list[GradeCount]
    top: list[PupilAverage]
    watch: list[PupilAverage]  # below the pass mark, lowest first

    @property
    def has_scores(self) -> bool:
        return self.marks_entered > 0

    @property
    def entry_percent(self) -> int:
        return round(100 * self.marks_entered / self.marks_expected) if self.marks_expected else 0


class ClassScoreAnalysis:
    """Averages, pass rates and grades for one class and term, from a single query of scores.

    It works on the class-subjects the page already loaded (each needs ``component_count`` and
    ``scheme_uuid``, and only subjects with an assessment count), so it adds one query however big the
    class is. Marks are out of 100 (the school's scheme total), and a pupil's term average is the mean of
    their subject totals, the same as report cards and promotion.
    """

    LIST_SIZE = 5

    def __init__(self, grading: GradingScale | None = None, pass_mark: Decimal | None = None):
        from apps.core.models import SchoolSettings

        self.grading = grading or GradingScale.default()
        self.pass_mark = Decimal(pass_mark if pass_mark is not None else SchoolSettings.load().pass_mark)

    def analyse(self, class_subjects, students, academic_year: str, term: str) -> ClassAnalysis:
        subjects = [cs for cs in class_subjects if cs.subject.active and getattr(cs, "has_assessment", False)]
        pupils = list(students)
        by_id = {s.id: s for s in pupils}
        sums: dict[tuple[int, int], Decimal] = defaultdict(Decimal)  # (pupil, class-subject) -> total
        cells: Counter = Counter()  # (pupil, class-subject) -> marks recorded
        if subjects and pupils:
            rows = StudentScore.objects.filter(
                component__scheme__class_subject_id__in=[cs.id for cs in subjects],
                component__scheme__academic_year=academic_year,
                component__scheme__term=term,
                student_id__in=by_id,
            ).values_list("student_id", "component__scheme__class_subject_id", "score")
            for student_id, cs_id, score in rows:
                sums[(student_id, cs_id)] += score
                cells[(student_id, cs_id)] += 1

        totals_by_subject: dict[int, list[Decimal]] = defaultdict(list)
        entered_by_subject: Counter = Counter()
        per_pupil: dict[int, list[Decimal]] = defaultdict(list)
        for (sid, csid), total in sums.items():
            totals_by_subject[csid].append(total)
            per_pupil[sid].append(total)
            entered_by_subject[csid] += cells[(sid, csid)]

        analysed, entered_total, expected_total = [], 0, 0
        for cs in subjects:
            values = totals_by_subject.get(cs.id, [])
            entered = entered_by_subject.get(cs.id, 0)
            expected = len(pupils) * cs.component_count
            entered_total, expected_total = entered_total + entered, expected_total + expected
            average = _average(values) if values else None
            passed = sum(1 for v in values if v >= self.pass_mark)
            analysed.append(
                SubjectAnalysis(
                    name=cs.subject.name,
                    scheme_uuid=cs.scheme_uuid,
                    pupils=len(pupils),
                    scored=len(values),
                    entered=entered,
                    expected=expected,
                    average=average,
                    highest=max(values) if values else None,
                    lowest=min(values) if values else None,
                    pass_rate=round(100 * passed / len(values)) if values else None,
                    grade=self.grading.grade_for(average) if average is not None else None,
                )
            )

        pupil_averages = []
        for sid, totals in per_pupil.items():
            average = _average(totals)
            pupil_averages.append(PupilAverage(by_id[sid], average, self.grading.grade_for(average), len(totals)))
        ranked = sorted(pupil_averages, key=lambda p: (-p.average, p.student.last_name, p.student.first_name))
        class_average = _average(p.average for p in pupil_averages) if pupil_averages else None
        counts = Counter(p.grade.grade for p in pupil_averages)
        total = len(pupil_averages)
        return ClassAnalysis(
            subjects=analysed,
            pupils=len(pupils),
            scored_pupils=total,
            average=class_average,
            grade=self.grading.grade_for(class_average) if class_average is not None else None,
            pass_rate=(
                round(100 * sum(1 for p in pupil_averages if p.average >= self.pass_mark) / total) if total else None
            ),
            pass_mark=self.pass_mark,
            marks_entered=entered_total,
            marks_expected=expected_total,
            distribution=[
                GradeCount(
                    grade, remark, counts.get(grade, 0), round(100 * counts.get(grade, 0) / total) if total else 0
                )
                for _, grade, remark in self.grading.ranges()
            ],
            top=ranked[: self.LIST_SIZE],
            watch=[p for p in reversed(ranked) if p.average < self.pass_mark][: self.LIST_SIZE],
        )
