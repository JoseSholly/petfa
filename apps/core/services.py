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
class ScoreActivity:
    days: int
    total: int
    chart: ChartGeometry


class DashboardService:
    def stats(self) -> DashboardStats:
        return DashboardStats(
            students=Student.objects.filter(active=True).count(),
            classes=SchoolClass.objects.filter(active=True).count(),
            subjects=Subject.objects.filter(active=True).count(),
            schemes=AssessmentScheme.objects.count(),
        )

    def term_snapshot(self, today: datetime.date | None = None) -> TermSnapshot:
        today = today or timezone.localdate()
        year, term = academic_year_for(today), term_for(today)
        counts = AssessmentScheme.objects.filter(academic_year=year, term=term).aggregate(
            schemes=Count("id", distinct=True),
            with_scores=Count("id", filter=Q(components__scores__isnull=False), distinct=True),
        )
        return TermSnapshot(year, term, counts["schemes"], counts["with_scores"])

    def score_activity(self, days: int = 30, today: datetime.date | None = None) -> ScoreActivity:
        """Accumulated number of scores entered per day over the last ``days`` days (one query)."""
        today = today or timezone.localdate()
        start = today - datetime.timedelta(days=days - 1)
        start_dt = timezone.make_aware(datetime.datetime.combine(start, datetime.time.min))
        per_day = dict(
            StudentScore.objects.filter(created_at__gte=start_dt)
            .annotate(day=TruncDate("created_at"))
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
        return list(Student.objects.with_class().order_by("-created_at")[:limit])

    def students_per_class(self):
        classes = list(
            SchoolClass.objects.filter(active=True)
            .annotate(n=Count("students", filter=Q(students__active=True)))
            .order_by("level_order")
        )
        peak = max((c.n for c in classes), default=0) or 1
        return [(c, c.n, round(100 * c.n / peak)) for c in classes]
