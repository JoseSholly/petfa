from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse

from apps.academics.models import SchoolClass
from apps.core.models import BaseModel


class StudentQuerySet(models.QuerySet):
    def with_class(self):
        return self.select_related("school_class")

    def active(self):
        return self.filter(active=True)

    def search(self, q: str):
        q = (q or "").strip()
        if not q:
            return self
        condition = Q(student_id__icontains=q) | Q(admission_number__icontains=q)
        for term in q.split():
            condition |= Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(other_names__icontains=term)
        return self.filter(condition)


class Student(BaseModel):
    class Gender(models.TextChoices):
        MALE = "M", "Male"
        FEMALE = "F", "Female"

    student_id = models.CharField(
        "student ID",
        max_length=16,
        unique=True,
        editable=False,
        help_text="PETFA matric-style number, e.g. PET/2026/0001. Assigned automatically.",
    )
    admission_year = models.PositiveSmallIntegerField(
        help_text="Start year of the session the student was admitted in (2026 for 2026/2027).",
    )
    admission_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="Optional number from the school's own records.",
    )
    first_name = models.CharField(max_length=60)
    last_name = models.CharField(max_length=60)
    other_names = models.CharField(max_length=100, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, choices=Gender.choices, blank=True)
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="students")
    guardian_name = models.CharField("parent/guardian name", max_length=120, blank=True)
    guardian_phone = models.CharField("parent/guardian phone", max_length=20, blank=True)
    guardian_address = models.TextField("parent/guardian address", blank=True)
    active = models.BooleanField("currently enrolled", default=True)
    graduated_session = models.CharField(
        max_length=9,
        blank=True,
        help_text="Session in which the pupil completed Basic 6, e.g. 2026/2027.",
    )

    objects = StudentQuerySet.as_manager()

    class Meta:
        ordering = ["last_name", "first_name"]
        indexes = [models.Index(fields=["school_class", "active"])]
        constraints = [
            models.UniqueConstraint(
                fields=["admission_number"], condition=~Q(admission_number=""), name="unique_admission_number_when_set"
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.student_id})"

    @property
    def status(self) -> str:
        if self.graduated_session:
            return "graduated"
        return "active" if self.active else "inactive"

    @property
    def admission_session(self) -> str:
        return f"{self.admission_year}/{self.admission_year + 1}"

    @property
    def full_name(self) -> str:
        return " ".join(p for p in [self.first_name, self.other_names, self.last_name] if p)

    @property
    def initials(self) -> str:
        return f"{self.first_name[:1]}{self.last_name[:1]}".upper()

    def get_absolute_url(self):
        return reverse("students:detail", kwargs={"uuid": self.uuid})


class EnrollmentQuerySet(models.QuerySet):
    def for_session(self, academic_year: str):
        return self.filter(academic_year=academic_year)


class Enrollment(BaseModel):
    """The class a pupil belongs to in one session, and how that session ended for them.

    One row per pupil per session. Promotion closes the current row with an
    outcome and opens the next session's row, so the history shows every
    class a pupil sat in, including repeated ones.
    """

    class Outcome(models.TextChoices):
        PROMOTED = "PROMOTED", "Promoted"
        REPEATED = "REPEATED", "Repeated"
        GRADUATED = "GRADUATED", "Graduated"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="enrollments")
    academic_year = models.CharField(max_length=9)
    outcome = models.CharField(max_length=9, choices=Outcome.choices, blank=True)
    session_average = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    objects = EnrollmentQuerySet.as_manager()

    class Meta:
        ordering = ["-academic_year"]
        constraints = [
            models.UniqueConstraint(fields=["student", "academic_year"], name="one_enrollment_per_session"),
        ]
        indexes = [models.Index(fields=["school_class", "academic_year"])]

    def __str__(self):
        return f"{self.student} · {self.school_class} {self.academic_year}"

    @property
    def is_repeat(self) -> bool:
        """Set by the history service when the previous session was the same class."""
        return getattr(self, "_is_repeat", False)
