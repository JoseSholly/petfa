import re

from django.db import transaction
from django.db.models.functions import Length

from .models import Student

ADMISSION_PREFIX = "SCH-"
ADMISSION_RE = re.compile(rf"^{ADMISSION_PREFIX}(\d+)$")


class StudentService:
    """Registration, updates and lookups for student records."""

    EDITABLE_FIELDS = (
        "admission_number", "first_name", "last_name", "other_names", "date_of_birth",
        "gender", "school_class", "guardian_name", "guardian_phone", "active",
    )

    def __init__(self, user=None):
        self.user = user

    @staticmethod
    def next_admission_number() -> str:
        last = (
            Student.objects.filter(admission_number__regex=rf"^{ADMISSION_PREFIX}[0-9]+$")
            .annotate(n=Length("admission_number"))
            .order_by("-n", "-admission_number")
            .values_list("admission_number", flat=True)
            .first()
        )
        number = int(ADMISSION_RE.match(last).group(1)) + 1 if last else 1
        return f"{ADMISSION_PREFIX}{number:04d}"

    @staticmethod
    def admission_number_taken(value: str, exclude: Student | None = None) -> bool:
        qs = Student.objects.filter(admission_number__iexact=(value or "").strip())
        if exclude is not None:
            qs = qs.exclude(pk=exclude.pk)
        return qs.exists()

    @transaction.atomic
    def register(self, data: dict) -> Student:
        values = {k: data[k] for k in self.EDITABLE_FIELDS if k in data}
        if not values.get("admission_number"):
            values["admission_number"] = self.next_admission_number()
        values["admission_number"] = values["admission_number"].strip().upper()
        student = Student(**values)
        student.full_clean()
        student.save()
        return student

    @transaction.atomic
    def update(self, student: Student, data: dict) -> Student:
        for key in self.EDITABLE_FIELDS:
            if key in data:
                setattr(student, key, data[key])
        if not student.admission_number:
            student.admission_number = self.next_admission_number()
        student.admission_number = student.admission_number.strip().upper()
        student.full_clean()
        student.save()
        return student

    @staticmethod
    def search(q: str = "", school_class=None, status: str = "active"):
        qs = Student.objects.with_class().search(q)
        if school_class is not None:
            qs = qs.filter(school_class=school_class)
        if status == "active":
            qs = qs.filter(active=True)
        elif status == "inactive":
            qs = qs.filter(active=False)
        return qs.order_by("school_class__level_order", "last_name", "first_name")

    @staticmethod
    def quick_search(q: str, limit: int = 10) -> list[Student]:
        q = (q or "").strip()
        if len(q) < 2:
            return []
        return list(Student.objects.with_class().search(q).order_by("last_name", "first_name")[:limit])
