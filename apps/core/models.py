import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class BaseModel(models.Model):
    """Abstract base for all domain models.

    The integer ``id`` primary key is used internally (foreign keys, joins,
    service-layer lookups). The ``uuid`` is the only identifier exposed to the
    browser: URLs, form values, query parameters and HTMX requests.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


DEFAULT_TEST_MARKS = [30, 30]  # 2 tests x 30; the exam takes the remaining 40


def default_test_marks() -> list[int]:
    return list(DEFAULT_TEST_MARKS)


class SchoolSettings(models.Model):
    """School-wide settings. A single row (pk=1); use ``SchoolSettings.load()``."""

    pass_mark = models.DecimalField(
        "promotion pass mark",
        max_digits=5,
        decimal_places=2,
        default=Decimal("40"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Minimum session average for a Basic 1-6 pupil to be suggested for promotion.",
    )
    # Structure used for new assessments: each test's maximum mark. The exam gets the rest of 100.
    default_test_marks = models.JSONField(
        "default test marks",
        default=default_test_marks,
        help_text="Maximum mark of each test in a new assessment. The examination takes the rest of 100.",
    )
    # Shown on report cards
    school_address = models.CharField(max_length=200, blank=True)
    school_motto = models.CharField(max_length=120, blank=True)
    head_teacher_name = models.CharField("head teacher's name", max_length=120, blank=True)
    next_term_begins = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = "school settings"

    def __str__(self):
        return "School settings"

    def clean(self):
        from django.core.exceptions import ValidationError

        from apps.assessments.calculations import AssessmentCalculator

        marks = self.default_test_marks
        if not isinstance(marks, list) or not all(isinstance(m, int) and not isinstance(m, bool) for m in marks):
            raise ValidationError({"default_test_marks": "Enter whole-number marks for each test."})
        errors = AssessmentCalculator().validate_test_maxes(marks)
        if errors:
            raise ValidationError({"default_test_marks": errors})

    @property
    def default_exam_mark(self) -> int:
        from apps.assessments.calculations import AssessmentCalculator

        return AssessmentCalculator().exam_max(self.default_test_marks)

    @property
    def default_structure_label(self) -> str:
        """e.g. "Test 1 /30 · Test 2 /30 · Exam /40"."""
        tests = [f"Test {i} /{m}" for i, m in enumerate(self.default_test_marks, start=1)]
        return " · ".join([*tests, f"Exam /{self.default_exam_mark}"])

    @classmethod
    def load(cls) -> "SchoolSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
