from dataclasses import dataclass

from django.db.models import Count, Q

from apps.academics.models import SchoolClass, Subject
from apps.assessments.models import AssessmentScheme
from apps.students.models import Student


@dataclass(frozen=True)
class DashboardStats:
    students: int
    classes: int
    subjects: int
    schemes: int


class DashboardService:
    def stats(self) -> DashboardStats:
        return DashboardStats(
            students=Student.objects.filter(active=True).count(),
            classes=SchoolClass.objects.filter(active=True).count(),
            subjects=Subject.objects.filter(active=True).count(),
            schemes=AssessmentScheme.objects.count(),
        )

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
