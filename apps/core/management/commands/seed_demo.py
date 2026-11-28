"""Load demo subjects, class allocations and a few sample students (idempotent)."""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.academics.services import SubjectAllocationService
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.assessments.services import AssessmentSchemeService
from apps.core.terms import FIRST
from apps.students.models import Enrollment, Student
from apps.students.services import StudentService

SUBJECTS = [
    ("Mathematics", "MTH"),
    ("English Language", "ENG"),
    ("Basic Science", "BSC"),
    ("Social Studies", "SOS"),
    ("Civic Education", "CVE"),
    ("Computer Studies", "CMP"),
    ("Physical & Health Education", "PHE"),
]
EARLY_YEARS_SUBJECTS = {"Mathematics", "English Language", "Basic Science", "Physical & Health Education"}

STUDENTS = [
    ("Ada", "Okafor", "F"),
    ("David", "Bello", "M"),
    ("Grace", "Adeyemi", "F"),
    ("Tunde", "Bakare", "M"),
    ("Ngozi", "Eze", "F"),
    ("Ibrahim", "Musa", "M"),
]


class Command(BaseCommand):
    help = "Seed demo subjects, class allocations and sample Primary 3 students."

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-scheme",
            action="store_true",
            help="Also create a 10/10/10/70 Mathematics scheme for Primary 3, First Term 2026/2027.",
        )
        parser.add_argument(
            "--with-staff",
            action="store_true",
            help="Also create two demo staff (a Primary 3 class teacher and a Primary 4 Maths teacher).",
        )
        parser.add_argument(
            "--with-results",
            action="store_true",
            help="Also create sample scores across two sessions and several terms (for the profile page).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        allocation = SubjectAllocationService()
        classes = list(SchoolClass.objects.all())
        for name, code in SUBJECTS:
            subject, _ = Subject.objects.get_or_create(name=name, defaults={"code": code})
            targets = [c for c in classes if c.code.startswith("PRI") or name in EARLY_YEARS_SUBJECTS]
            allocation.assign_many(subject, targets)

        primary3 = SchoolClass.objects.get(code="PRI3")
        service = StudentService()
        created = 0
        for first, last, gender in STUDENTS:
            if not Student.objects.filter(first_name=first, last_name=last).exists():
                service.register(
                    {
                        "first_name": first,
                        "last_name": last,
                        "gender": gender,
                        "school_class": primary3,
                        "guardian_name": f"Mr/Mrs {last}",
                        "guardian_phone": "08030000000",
                        "active": True,
                    }
                )
                created += 1

        if options["with_scheme"]:
            maths = ClassSubject.objects.get(school_class=primary3, subject__name="Mathematics")
            if not AssessmentScheme.objects.filter(class_subject=maths, academic_year="2026/2027", term=FIRST).exists():
                AssessmentSchemeService().create(maths, "2026/2027", FIRST, [10, 10, 10])

        if options["with_results"]:
            self._seed_results(primary3)

        if options["with_staff"]:
            self._seed_staff(primary3)

        self.stdout.write(
            self.style.SUCCESS(f"Seeded {len(SUBJECTS)} subjects and {created} new students in Primary 3.")
        )

    def _seed_results(self, primary3):
        """Sample scores: Primary 2 in 2025/2026 (three terms) and Primary 3 in 2026/2027 (first term).

        The demo pupils are treated as having been in Primary 2 last session, so last
        session's schemes belong to Primary 2 and they are scored there.
        """
        primary2 = SchoolClass.objects.get(code="PRI2")
        pupils = list(Student.objects.filter(school_class=primary3, first_name__in=[s[0] for s in STUDENTS]))
        for pupil in pupils:  # last session they were in Primary 2 and moved up
            Enrollment.objects.get_or_create(
                student=pupil,
                academic_year="2025/2026",
                defaults={"school_class": primary2, "outcome": Enrollment.Outcome.PROMOTED},
            )
        plan = [(primary2, "2025/2026", term) for term in ("FIRST", "SECOND", "THIRD")] + [
            (primary3, "2026/2027", FIRST)
        ]
        subjects = ["Mathematics", "English Language", "Basic Science"]
        for school_class, year, term in plan:
            for subject_name in subjects:
                cs = ClassSubject.objects.get(school_class=school_class, subject__name=subject_name)
                scheme, _ = AssessmentScheme.objects.get_or_create(
                    class_subject=cs,
                    academic_year=year,
                    term=term,
                )
                if not scheme.components.exists():
                    AssessmentSchemeService()._build_components(scheme, [10, 10, 10])
                components = list(scheme.components.all())
                rows = []
                for i, pupil in enumerate(pupils):
                    seed = (i * 7 + len(subject_name) * 3 + len(term) + int(year[:4])) % 10
                    for c in components:
                        fraction = Decimal(50 + seed * 5) / 100  # 50%..95% of each component
                        rows.append(
                            StudentScore(
                                student=pupil, component=c, score=(fraction * c.max_mark).quantize(Decimal("1"))
                            )
                        )
                # The pupils sit in Primary 3 now, so write directly rather than via the class check.
                StudentScore.objects.bulk_create(rows, ignore_conflicts=True)

    def _seed_staff(self, primary3):
        """Demo staff accounts with random passwords, printed once."""
        from django.contrib.auth.models import User

        from apps.accounts.services import AssignmentRow, StaffService
        from apps.students.services import current_session

        service = StaffService(actor=None)
        primary4 = SchoolClass.objects.get(code="PRI4")
        maths = Subject.objects.get(name="Mathematics")
        demo = [
            ("Grace Eze", "grace.eze@petfa.test", [AssignmentRow(primary3, True, [])]),
            ("Musa Bello", "musa.bello@petfa.test", [AssignmentRow(primary4, False, [maths])]),
        ]
        for name, email, rows in demo:
            if User.objects.filter(username=email).exists():
                continue
            user, password = service.create(name, email, "STAFF")
            service.set_assignments(user, current_session(), rows)
            self.stdout.write(f"Staff: {email}  temporary password: {password}")
