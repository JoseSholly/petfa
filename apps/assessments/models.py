import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count, Q
from django.urls import reverse

from apps.academics.models import ClassSubject
from apps.core.models import BaseModel
from apps.core.terms import TERM_CHOICES
from apps.students.models import Student

ACADEMIC_YEAR_RE = re.compile(r"^(\d{4})/(\d{4})$")


def validate_academic_year(value: str):
    match = ACADEMIC_YEAR_RE.match(value or "")
    if not match or int(match.group(2)) != int(match.group(1)) + 1:
        raise ValidationError("Use the format 2026/2027 (consecutive years).")


class AssessmentSchemeQuerySet(models.QuerySet):
    def with_related(self):
        return self.select_related("class_subject__school_class", "class_subject__subject")

    def sessions(self, include: str | None = None) -> list[str]:
        """Distinct academic sessions that have schemes, newest first (plus ``include``)."""
        years = set(self.order_by().values_list("academic_year", flat=True).distinct())
        if include:
            years.add(include)
        return sorted(years, reverse=True)

    def with_counts(self):
        return self.annotate(
            component_count=Count("components", distinct=True),
            score_count=Count("components__scores", distinct=True),
        )


class AssessmentScheme(BaseModel):
    """How marks are distributed for one class, subject, session and term."""

    class_subject = models.ForeignKey(ClassSubject, on_delete=models.PROTECT, related_name="schemes")
    academic_year = models.CharField(max_length=9, validators=[validate_academic_year])
    term = models.CharField(max_length=6, choices=TERM_CHOICES)
    total_max = models.PositiveSmallIntegerField(default=100)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    objects = AssessmentSchemeQuerySet.as_manager()

    class Meta:
        ordering = ["-academic_year", "term", "class_subject__school_class__level_order", "class_subject__subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["class_subject", "academic_year", "term"], name="unique_scheme_per_term"
            ),
        ]

    def __str__(self):
        return f"{self.class_subject} · {self.get_term_display()} {self.academic_year}"

    @property
    def school_class(self):
        return self.class_subject.school_class

    @property
    def subject(self):
        return self.class_subject.subject

    @property
    def is_locked(self) -> bool:
        """A scheme cannot be restructured once any score has been recorded."""
        if hasattr(self, "score_count"):
            return self.score_count > 0
        return StudentScore.objects.filter(component__scheme=self).exists()

    def get_absolute_url(self):
        return reverse("assessments:results", kwargs={"uuid": self.uuid})


class AssessmentComponent(BaseModel):
    class Kind(models.TextChoices):
        TEST = "TEST", "Test"
        EXAM = "EXAM", "Examination"

    scheme = models.ForeignKey(AssessmentScheme, on_delete=models.CASCADE, related_name="components")
    name = models.CharField(max_length=50)
    kind = models.CharField(max_length=4, choices=Kind.choices)
    max_mark = models.PositiveSmallIntegerField()
    order = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(fields=["scheme", "order"], name="unique_component_order"),
            models.UniqueConstraint(
                fields=["scheme"], condition=Q(kind="EXAM"), name="one_exam_per_scheme"
            ),
            models.CheckConstraint(condition=Q(max_mark__gt=0), name="component_max_mark_positive"),
        ]

    def __str__(self):
        return f"{self.name} (/{self.max_mark})"

    @property
    def short_name(self) -> str:
        if self.kind == self.Kind.EXAM:
            return "Exam"
        return self.name.replace("Test ", "T")


class StudentScore(BaseModel):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="scores")
    component = models.ForeignKey(AssessmentComponent, on_delete=models.CASCADE, related_name="scores")
    score = models.DecimalField(max_digits=5, decimal_places=2)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "component"], name="unique_student_component_score"),
            models.CheckConstraint(condition=Q(score__gte=0), name="score_not_negative"),
        ]

    def __str__(self):
        return f"{self.student} · {self.component}: {self.score}"

    def clean(self):
        errors = {}
        if self.score is not None and self.component_id and self.score > self.component.max_mark:
            errors["score"] = f"Score cannot exceed {self.component.max_mark}."
        if self.student_id and self.component_id:
            scheme = self.component.scheme
            if not self.student.enrollments.filter(
                school_class_id=scheme.class_subject.school_class_id, academic_year=scheme.academic_year
            ).exists():
                errors["student"] = "Student was not in this class for this assessment's session."
        if errors:
            raise ValidationError(errors)
