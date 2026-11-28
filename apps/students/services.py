from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.terms import academic_year_for

from .ids import StudentId, next_sequence
from .models import Student


def current_admission_year() -> int:
    return int(academic_year_for(timezone.localdate())[:4])


class StudentService:
    """Registration, updates and lookups for student records."""

    EDITABLE_FIELDS = (
        "admission_number", "first_name", "last_name", "other_names", "date_of_birth",
        "gender", "school_class", "guardian_name", "guardian_phone", "active",
    )
    ID_RETRIES = 3

    def __init__(self, user=None):
        self.user = user

    # ----- Student IDs -----

    @staticmethod
    def next_student_id(year: int | None = None) -> str:
        """Preview the next PETFA ID for an admission year (default: current session)."""
        year = year or current_admission_year()
        issued = Student.objects.filter(student_id__startswith=StudentId.prefix_for(year)).values_list(
            "student_id", flat=True
        )
        return str(StudentId(year, next_sequence(issued, year)))

    # ----- Admission numbers (optional, typed in by staff) -----

    @staticmethod
    def normalise_admission_number(value: str) -> str:
        return (value or "").strip().upper()

    @classmethod
    def admission_number_taken(cls, value: str, exclude: Student | None = None) -> bool:
        value = cls.normalise_admission_number(value)
        if not value:
            return False
        qs = Student.objects.filter(admission_number__iexact=value)
        if exclude is not None:
            qs = qs.exclude(pk=exclude.pk)
        return qs.exists()

    # ----- Commands -----

    def register(self, data: dict) -> Student:
        values = {k: data[k] for k in self.EDITABLE_FIELDS if k in data}
        values["admission_number"] = self.normalise_admission_number(values.get("admission_number"))
        year = int(data.get("admission_year") or current_admission_year())
        # Two registrations at the same moment could pick the same number; retry on a clash.
        for attempt in range(self.ID_RETRIES):
            student = Student(**values, admission_year=year, student_id=self.next_student_id(year))
            student.full_clean()
            try:
                with transaction.atomic():
                    student.save()
                return student
            except IntegrityError:
                if attempt == self.ID_RETRIES - 1:
                    raise
        raise AssertionError("unreachable")

    @transaction.atomic
    def update(self, student: Student, data: dict) -> Student:
        for key in self.EDITABLE_FIELDS:
            if key in data:
                setattr(student, key, data[key])
        student.admission_number = self.normalise_admission_number(student.admission_number)
        student.full_clean()
        student.save()
        return student

    # ----- Queries -----

    @staticmethod
    def search(q: str = "", school_class=None, status: str = "active", admission_year: int | None = None):
        qs = Student.objects.with_class().search(q)
        if school_class is not None:
            qs = qs.filter(school_class=school_class)
        if admission_year:
            qs = qs.filter(admission_year=admission_year)
        if status == "active":
            qs = qs.filter(active=True)
        elif status == "inactive":
            qs = qs.filter(active=False)
        return qs.order_by("school_class__level_order", "last_name", "first_name")

    @staticmethod
    def admission_years() -> list[int]:
        return list(
            Student.objects.order_by("-admission_year").values_list("admission_year", flat=True).distinct()
        )

    @staticmethod
    def quick_search(q: str, limit: int = 10) -> list[Student]:
        q = (q or "").strip()
        if len(q) < 2:
            return []
        return list(Student.objects.with_class().search(q).order_by("last_name", "first_name")[:limit])
