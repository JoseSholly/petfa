import datetime
from dataclasses import dataclass

from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.academics.models import SchoolClass, Subject
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.students.models import Student

from .charts import ChartGeometry, build_chart
from .terms import academic_year_for, term_for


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


class DashboardService:
    """Dashboard figures. Every number is computed from querysets scoped by ``AccessPolicy``,
    so staff only ever see figures for the classes and subjects they're assigned."""

    def __init__(self, policy):
        self.policy = policy
        self.session = academic_year_for(timezone.localdate())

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
        today = today or timezone.localdate()
        year, term = academic_year_for(today), term_for(today)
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
        """Accumulated number of scores entered per day over the last ``days`` days (one query)."""
        today = today or timezone.localdate()
        start = today - datetime.timedelta(days=days - 1)
        start_dt = timezone.make_aware(datetime.datetime.combine(start, datetime.time.min))
        scores = StudentScore.objects.filter(created_at__gte=start_dt)
        scope = self.policy.score_q()
        if scope is not None:
            scores = scores.filter(scope)
        per_day = dict(
            scores.annotate(day=TruncDate("created_at"))
            .values_list("day")
            .annotate(n=Count("id"))
            .values_list("day", "n")
        )
        series, running = [], 0
        for offset in range(days):
            day = start + datetime.timedelta(days=offset)
            running += per_day.get(day, 0)
            series.append((f"{day.day} {day:%b}", running))
        return ScoreActivity(days=days, total=running, chart=build_chart(series))

    def recent_students(self, limit: int = 5):
        return list(self._students().select_related("school_class").order_by("-created_at")[:limit])

    def students_per_class(self):
        classes = list(
            self.policy.school_classes(SchoolClass.objects.filter(active=True), session=self.session)
            .annotate(n=Count("students", filter=Q(students__active=True)))
            .order_by("level_order")
        )
        peak = max((c.n for c in classes), default=0) or 1
        return [(c, c.n, round(100 * c.n / peak)) for c in classes]

    def my_score_sheets(self):
        """Staff: this term's subjects they teach, grouped by class (three queries).

        Each entry is a ``ScoreSheetLink``: an existing score sheet, or a subject with no assessment
        yet whose link opens the score-sheet picker, which sets it up from the school default."""
        from urllib.parse import urlencode

        from django.urls import reverse

        from apps.academics.models import ClassSubject

        term = term_for(timezone.localdate())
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
