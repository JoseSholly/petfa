from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction

from .ids import StudentId, next_sequence
from .models import Enrollment, Student


def current_session() -> str:
    """The school's current session (Settings → General, or worked out from the date)."""
    from apps.core.calendar import current_session as school_session

    return school_session()


def current_admission_year() -> int:
    return int(current_session()[:4])


class StudentService:
    """Registration, updates and lookups for student records."""

    EDITABLE_FIELDS = (
        "admission_number",
        "first_name",
        "last_name",
        "other_names",
        "date_of_birth",
        "gender",
        "school_class",
        "guardian_name",
        "guardian_phone",
        "guardian_address",
        "active",
    )
    ID_RETRIES = 3

    def __init__(self, user=None, policy=None):
        self.user = user
        self.policy = policy  # AccessPolicy; when given, every write is re-checked against it

    def _check_class_allowed(self, school_class) -> None:
        """Defence in depth: staff may only put pupils into a class they're assigned this session."""
        if self.policy is None or self.policy.is_admin:
            return
        from apps.academics.models import SchoolClass

        allowed = self.policy.school_classes(SchoolClass.objects.all(), session=current_session())
        if not allowed.filter(pk=school_class.pk).exists():
            raise PermissionDenied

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
        self._check_class_allowed(values["school_class"])
        # Two registrations at the same moment could pick the same number; retry on a clash.
        for attempt in range(self.ID_RETRIES):
            student = Student(**values, admission_year=year, student_id=self.next_student_id(year))
            student.full_clean()
            try:
                with transaction.atomic():
                    student.save()
                    Enrollment.objects.create(
                        student=student, school_class=student.school_class, academic_year=current_session()
                    )
                return student
            except IntegrityError:
                if attempt == self.ID_RETRIES - 1:
                    raise
        raise AssertionError("unreachable")

    @transaction.atomic
    def update(self, student: Student, data: dict) -> Student:
        if self.policy is not None and not self.policy.students(Student.objects.filter(pk=student.pk)).exists():
            raise PermissionDenied
        if "school_class" in data:
            self._check_class_allowed(data["school_class"])
        for key in self.EDITABLE_FIELDS:
            if key in data:
                setattr(student, key, data[key])
        student.admission_number = self.normalise_admission_number(student.admission_number)
        student.full_clean()
        student.save()
        self._sync_current_enrollment(student)
        return student

    @staticmethod
    def _sync_current_enrollment(student: Student) -> None:
        """Keep this session's class record in line with a class change made by editing the pupil.

        A session whose promotion decision is already recorded is left untouched.
        """
        if not student.active:
            return
        enrollment, created = Enrollment.objects.get_or_create(
            student=student,
            academic_year=current_session(),
            defaults={"school_class": student.school_class},
        )
        if not created and not enrollment.outcome and enrollment.school_class_id != student.school_class_id:
            enrollment.school_class = student.school_class
            enrollment.save(update_fields=["school_class", "updated_at"])

    @staticmethod
    def class_history(student: Student, policy=None) -> list[Enrollment]:
        """Every session's class for a pupil, oldest first, with repeats flagged.

        With a staff policy, only the sessions/classes they were assigned are returned."""
        qs = student.enrollments.select_related("school_class").order_by("academic_year")
        scope = policy.enrollment_q() if policy is not None else None
        if scope is not None:
            qs = qs.filter(scope)
        history = list(qs)
        for previous, enrollment in zip([None, *history[:-1]], history, strict=True):
            enrollment._is_repeat = bool(previous and previous.school_class_id == enrollment.school_class_id)
        return history

    # ----- Queries -----

    @staticmethod
    def search(q: str = "", school_class=None, status: str = "active", admission_year=None, policy=None):
        qs = Student.objects.with_class().search(q)
        if policy is not None:
            qs = policy.students(qs)
        if school_class is not None:
            qs = qs.filter(school_class=school_class)
        if admission_year:
            qs = qs.filter(admission_year=admission_year)
        if status == "active":
            qs = qs.filter(active=True)
        elif status == "inactive":
            qs = qs.filter(active=False, graduated_session="")
        elif status == "graduated":
            qs = qs.exclude(graduated_session="")
        return qs.order_by("school_class__level_order", "last_name", "first_name")

    @staticmethod
    def admission_years(policy=None) -> list[int]:
        qs = Student.objects.all()
        if policy is not None:
            qs = policy.students(qs)
        return sorted(set(qs.values_list("admission_year", flat=True)), reverse=True)

    @staticmethod
    def quick_search(q: str, limit: int = 10, policy=None) -> list[Student]:
        q = (q or "").strip()
        if len(q) < 2:
            return []
        qs = Student.objects.with_class().search(q)
        if policy is not None:
            qs = policy.students(qs)
        return list(qs.order_by("last_name", "first_name")[:limit])
