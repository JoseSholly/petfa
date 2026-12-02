import datetime
from dataclasses import dataclass

from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.academics.models import SchoolClass, Subject
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.students.models import Student

from .calendar import current_session, current_term
from .charts import ChartGeometry, build_chart


def _day_start(day: datetime.date) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


@dataclass(frozen=True)
class DashboardStats:
    students: int
    classes: int
    subjects: int
    schemes: int


@dataclass(frozen=True)
class TermSnapshot:
    academic_year: str
    term: str
    schemes: int
    schemes_with_scores: int

    @property
    def awaiting_scores(self) -> int:
        return self.schemes - self.schemes_with_scores


@dataclass(frozen=True)
class ScoreSheetLink:
    subject_name: str
    scheme: AssessmentScheme | None  # None: not set up yet; the link sets it up from the school default
    url: str

    @property
    def has_scores(self) -> bool:
        return bool(self.scheme and self.scheme.score_count)


@dataclass(frozen=True)
class ScoreActivity:
    days: int
    total: int
    chart: ChartGeometry
    prior_total: int = 0  # scores entered in the ``days`` days before the window
    prior_chart: ChartGeometry | None = None  # the same, drawn on the window's scale

    @property
    def change_pct(self) -> int | None:
        """Change against the previous period, in whole percent. None when there is nothing to compare."""
        if not self.prior_total:
            return None
        return round(100 * (self.total - self.prior_total) / self.prior_total)


@dataclass(frozen=True)
class ClassProgress:
    """One class's assessments this term. ``subjects`` counts the active subjects the viewer covers."""

    school_class: SchoolClass
    students: int
    subjects: int
    scored: int  # set up, with at least one score
    awaiting: int  # set up, no scores yet
    staff: int | None = None  # assigned staff this session; None when the viewer doesn't see staffing

    @property
    def not_set_up(self) -> int:
        return max(self.subjects - self.scored - self.awaiting, 0)

    @property
    def scored_pct(self) -> int:
        return round(100 * self.scored / self.subjects) if self.subjects else 0

    @property
    def is_unstaffed(self) -> bool:
        return self.staff == 0

    @property
    def is_lagging(self) -> bool:
        """Fewer than half of its subjects have scores."""
        return self.subjects > 0 and self.scored * 2 < self.subjects


# Donut ring in the pipeline panel: r=46 in a 120×120 viewBox, so 2πr.
DONUT_CIRCUMFERENCE = 289.03


@dataclass(frozen=True)
class AssessmentPipeline:
    """Every offered subject this term: scored, set up and awaiting scores, or not set up."""

    scored: int
    awaiting: int
    not_set_up: int

    @property
    def total(self) -> int:
        return self.scored + self.awaiting + self.not_set_up

    def pct(self, n: int) -> int:
        return round(100 * n / self.total) if self.total else 0

    @property
    def scored_pct(self) -> int:
        return self.pct(self.scored)

    @property
    def stages(self) -> list[dict]:
        """Legend rows and donut segments: key, label, count, percent, dash length and offset."""
        rows, offset = [], 0.0
        for key, label, n in (
            ("scored", "Scores entered", self.scored),
            ("awaiting", "Set up, awaiting scores", self.awaiting),
            ("not_set_up", "Not set up", self.not_set_up),
        ):
            length = round(DONUT_CIRCUMFERENCE * n / self.total, 2) if self.total else 0
            rows.append(
                {
                    "key": key,
                    "label": label,
                    "count": n,
                    "pct": self.pct(n),
                    "dash": length,
                    "offset": -round(offset, 2),
                }
            )
            offset += length
        return rows


@dataclass(frozen=True)
class ActionItem:
    """One line in "Action required": a tone (error, warning, neutral), what's wrong, and where to fix it."""

    tone: str
    title: str
    detail: str
    url: str = ""
    cta: str = ""


class DashboardService:
    """Dashboard figures. Every number is computed from querysets scoped by ``AccessPolicy``,
    so staff only ever see figures for the classes and subjects they're assigned."""

    def __init__(self, policy):
        self.policy = policy
        self.session = current_session()

    def _students(self):
        return self.policy.students(Student.objects.filter(active=True), session=self.session)

    def _schemes(self):
        return self.policy.schemes(AssessmentScheme.objects.all())

    def stats(self) -> DashboardStats:
        classes = self.policy.school_classes(SchoolClass.objects.filter(active=True), session=self.session)
        if self.policy.is_admin:
            subjects = Subject.objects.filter(active=True).count()
        else:
            from apps.academics.models import ClassSubject

            subjects = (
                self.policy.class_subjects(ClassSubject.objects.filter(subject__active=True), self.session)
                .values("subject_id")
                .distinct()
                .count()
            )
        return DashboardStats(
            students=self._students().count(),
            classes=classes.count(),
            subjects=subjects,
            schemes=self._schemes().count(),
        )

    def term_snapshot(self, today: datetime.date | None = None) -> TermSnapshot:
        year, term = current_session(today), current_term(today)
        counts = (
            self._schemes()
            .filter(academic_year=year, term=term)
            .aggregate(
                schemes=Count("id", distinct=True),
                with_scores=Count("id", filter=Q(components__scores__isnull=False), distinct=True),
            )
        )
        return TermSnapshot(year, term, counts["schemes"], counts["with_scores"])

    def score_activity(self, days: int = 30, today: datetime.date | None = None) -> ScoreActivity:
        """Accumulated number of scores entered per day over the last ``days`` days, next to the
        ``days`` days before them, drawn on one scale (one query)."""
        today = today or timezone.localdate()
        start = today - datetime.timedelta(days=days - 1)
        prior_start = start - datetime.timedelta(days=days)
        scores = StudentScore.objects.filter(created_at__gte=_day_start(prior_start))
        scope = self.policy.score_q()
        if scope is not None:
            scores = scores.filter(scope)
        per_day = dict(
            scores.annotate(day=TruncDate("created_at"))
            .values_list("day")
            .annotate(n=Count("id"))
            .values_list("day", "n")
        )
        series, prior_series, running, prior_running = [], [], 0, 0
        for offset in range(days):
            day = start + datetime.timedelta(days=offset)
            running += per_day.get(day, 0)
            prior_running += per_day.get(prior_start + datetime.timedelta(days=offset), 0)
            label = f"{day.day} {day:%b}"
            series.append((label, running))
            prior_series.append((label, prior_running))
        peak = max(running, prior_running)
        return ScoreActivity(
            days=days,
            total=running,
            chart=build_chart(series, peak=peak),
            prior_total=prior_running,
            prior_chart=build_chart(prior_series, peak=peak),
        )

    def recent_students(self, limit: int = 5):
        return list(self._students().select_related("school_class").order_by("-created_at")[:limit])

    def student_count(self) -> int:
        return self._students().count()

    def new_students(self, days: int = 30, today: datetime.date | None = None) -> int:
        """Active students registered in the last ``days`` days."""
        start = (today or timezone.localdate()) - datetime.timedelta(days=days - 1)
        return self._students().filter(created_at__gte=_day_start(start)).count()

    def class_progress(self) -> list[ClassProgress]:
        """This term's assessments for each class the viewer covers (three queries; four for Admins).

        Subjects and assessments go through the policy, so a subject teacher's row only counts the
        subjects they teach. Staffing is an Admin figure."""
        from apps.academics.models import ClassSubject
        from apps.accounts.models import TeachingAssignment

        classes = list(
            self.policy.school_classes(SchoolClass.objects.filter(active=True), session=self.session)
            .annotate(n=Count("students", filter=Q(students__active=True)))
            .order_by("level_order")
        )
        offered = dict(
            self.policy.class_subjects(ClassSubject.objects.filter(subject__active=True), self.session)
            .order_by()
            .values_list("school_class_id")
            .annotate(n=Count("id"))
        )
        progress = {
            row["class_subject__school_class_id"]: row
            for row in self.policy.schemes(AssessmentScheme.objects.all(), session=self.session)
            .filter(academic_year=self.session, term=current_term(), class_subject__subject__active=True)
            .order_by()
            .values("class_subject__school_class_id")
            .annotate(
                set_up=Count("id", distinct=True),
                scored=Count("id", filter=Q(components__scores__isnull=False), distinct=True),
            )
        }
        staff = None
        if self.policy.is_admin:
            staff = dict(
                TeachingAssignment.objects.filter(academic_year=self.session, user__is_active=True)
                .order_by()
                .values_list("school_class_id")
                .annotate(n=Count("user_id", distinct=True))
            )
        rows = []
        for c in classes:
            p = progress.get(c.id, {})
            scored = p.get("scored", 0)
            rows.append(
                ClassProgress(
                    school_class=c,
                    students=c.n,
                    subjects=offered.get(c.id, 0),
                    scored=scored,
                    awaiting=p.get("set_up", 0) - scored,
                    staff=None if staff is None else staff.get(c.id, 0),
                )
            )
        return rows

    @staticmethod
    def pipeline(rows: list[ClassProgress]) -> AssessmentPipeline:
        return AssessmentPipeline(
            scored=sum(r.scored for r in rows),
            awaiting=sum(r.awaiting for r in rows),
            not_set_up=sum(r.not_set_up for r in rows),
        )

    def actions(self, rows: list[ClassProgress], pipeline: AssessmentPipeline) -> list[ActionItem]:
        """What needs doing this term, most urgent first. A link only appears when the viewer may act on it."""
        from django.urls import reverse

        from apps.accounts.capabilities import Capability

        items = []
        unstaffed = [r for r in rows if r.is_unstaffed]
        if unstaffed:
            n, pupils = len(unstaffed), sum(r.students for r in unstaffed)
            first = unstaffed[0].school_class
            items.append(
                ActionItem(
                    "error",
                    f"{n} {_plural(n, 'class has', 'classes have')} no staff assigned",
                    f"{', '.join(r.school_class.name for r in unstaffed)} · "
                    f"{pupils} {_plural(pupils, 'pupil', 'pupils')} in {self.session}.",
                    f"{first.get_absolute_url()}#staff",
                    f"Assign staff to {first.name}",
                )
            )
        if pipeline.awaiting:
            can_enter = self.policy.can(Capability.ENTER_SCORES)
            items.append(
                ActionItem(
                    "warning",
                    f"{pipeline.awaiting} {_plural(pipeline.awaiting, 'assessment is', 'assessments are')} "
                    "awaiting scores",
                    "Set up for this term, but no scores have been entered yet.",
                    reverse("assessments:enter_scores") if can_enter else "",
                    "Enter scores" if can_enter else "",
                )
            )
        missing = sorted((r for r in rows if r.not_set_up), key=lambda r: -r.not_set_up)
        if missing:
            worst, others = missing[0], len(missing) - 1
            can_set_up = self.policy.can(Capability.SETUP_ASSESSMENTS)
            items.append(
                ActionItem(
                    "neutral",
                    f"{pipeline.not_set_up} {_plural(pipeline.not_set_up, 'subject has', 'subjects have')} "
                    "no assessment yet",
                    f"{worst.school_class.name} has the most ({worst.not_set_up})"
                    + (f"; {others} other {_plural(others, 'class', 'classes')} also need some." if others else "."),
                    f"{worst.school_class.get_absolute_url()}#subjects" if can_set_up else "",
                    f"Set up {worst.school_class.name}" if can_set_up else "",
                )
            )
        return items

    def my_score_sheets(self):
        """Staff: this term's subjects they teach, grouped by class (three queries).

        Each entry is a ``ScoreSheetLink``: an existing score sheet, or a subject with no assessment
        yet whose link opens the score-sheet picker, which sets it up from the school default."""
        from urllib.parse import urlencode

        from django.urls import reverse

        from apps.academics.models import ClassSubject

        term = current_term()
        schemes = {
            s.class_subject_id: s
            for s in self._schemes().filter(academic_year=self.session, term=term).with_related().with_counts()
        }
        class_subjects = self.policy.class_subjects(
            ClassSubject.objects.filter(school_class__active=True, subject__active=True), self.session
        ).select_related("school_class", "subject")
        class_subjects = sorted(class_subjects, key=lambda cs: (cs.school_class.level_order, cs.subject.name))
        start = reverse("assessments:enter_scores")
        grouped: dict = {}
        for cs in class_subjects:
            scheme = schemes.get(cs.id)
            if scheme is not None:
                link = ScoreSheetLink(cs.subject.name, scheme, reverse("assessments:scores", args=[scheme.uuid]))
            else:
                query = urlencode(
                    {
                        "school_class": cs.school_class.uuid,
                        "class_subject": cs.uuid,
                        "academic_year": self.session,
                        "term": term,
                    }
                )
                link = ScoreSheetLink(cs.subject.name, None, f"{start}?{query}")
            grouped.setdefault(cs.school_class, []).append(link)
        return list(grouped.items())
