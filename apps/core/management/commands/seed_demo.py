"""Load demo subjects, class allocations and 50 sample students per class (idempotent)."""

import random
from decimal import Decimal
from itertools import product

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.academics.services import SubjectAllocationService
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.assessments.services import AssessmentSchemeService
from apps.core.models import SchoolSettings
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
STUDENTS_PER_CLASS = 50

# Name pools for the generated pupils (first name, gender) and surnames.
FIRST_NAMES = [
    ("Adaeze", "F"),
    ("Amaka", "F"),
    ("Bisola", "F"),
    ("Chiamaka", "F"),
    ("Damilola", "F"),
    ("Efe", "F"),
    ("Fatima", "F"),
    ("Funmilayo", "F"),
    ("Halima", "F"),
    ("Ifeoma", "F"),
    ("Kemi", "F"),
    ("Ngozi", "F"),
    ("Nneka", "F"),
    ("Ruth", "F"),
    ("Temitope", "F"),
    ("Yetunde", "F"),
    ("Zainab", "F"),
    ("Blessing", "F"),
    ("Abubakar", "M"),
    ("Chidi", "M"),
    ("Daniel", "M"),
    ("Emeka", "M"),
    ("Femi", "M"),
    ("Ikenna", "M"),
    ("Kayode", "M"),
    ("Musa", "M"),
    ("Obinna", "M"),
    ("Segun", "M"),
    ("Tobi", "M"),
    ("Uche", "M"),
    ("Yusuf", "M"),
    ("Samuel", "M"),
    ("Chinedu", "M"),
    ("Bayo", "M"),
]
SURNAMES = [
    "Abiola",
    "Adebayo",
    "Afolabi",
    "Akande",
    "Aliyu",
    "Balogun",
    "Chukwu",
    "Danjuma",
    "Ekwueme",
    "Eze",
    "Fashola",
    "Garba",
    "Ibekwe",
    "Idowu",
    "Lawal",
    "Mohammed",
    "Nwankwo",
    "Obi",
    "Odukoya",
    "Ogunleye",
    "Okeke",
    "Olawale",
    "Onyeka",
    "Sanni",
    "Uzor",
    "Yakubu",
]


class Command(BaseCommand):
    help = f"Seed demo subjects, class allocations and {STUDENTS_PER_CLASS} sample students in every class."

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-scheme",
            action="store_true",
            help="Also create a Basic 3 Mathematics scheme for First Term 2026/2027 from the school default.",
        )
        parser.add_argument(
            "--with-staff",
            action="store_true",
            help="Also create two demo staff (a Basic 3 class teacher and a Basic 4 Maths teacher).",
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
        for first, last, gender in STUDENTS:  # named pupils used by the results demo
            if not Student.objects.filter(first_name=first, last_name=last).exists():
                self._register(service, primary3, first, last, gender)
                created += 1
        for school_class in classes:
            created += self._fill_class(service, school_class)

        if options["with_scheme"]:
            maths = ClassSubject.objects.get(school_class=primary3, subject__name="Mathematics")
            if not AssessmentScheme.objects.filter(class_subject=maths, academic_year="2026/2027", term=FIRST).exists():
                AssessmentSchemeService().create(maths, "2026/2027", FIRST, SchoolSettings.load().default_test_marks)

        if options["with_results"]:
            self._seed_results(primary3)

        if options["with_staff"]:
            self._seed_staff(primary3)

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(SUBJECTS)} subjects and {created} new students "
                f"({STUDENTS_PER_CLASS} per class across {len(classes)} classes)."
            )
        )

    @staticmethod
    def _register(service, school_class, first, last, gender):
        return service.register(
            {
                "first_name": first,
                "last_name": last,
                "gender": gender,
                "school_class": school_class,
                "guardian_name": f"Mr/Mrs {last}",
                "guardian_phone": "08030000000",
                "active": True,
            }
        )

    def _fill_class(self, service, school_class):
        """Top the class up to STUDENTS_PER_CLASS active pupils with generated, repeatable names."""
        existing = Student.objects.filter(school_class=school_class, active=True)
        missing = STUDENTS_PER_CLASS - existing.count()
        if missing <= 0:
            return 0
        taken = set(existing.values_list("first_name", "last_name"))
        names = list(product(FIRST_NAMES, SURNAMES))
        random.Random(school_class.code).shuffle(names)  # same names every run for a given class
        created = 0
        for (first, gender), last in names:
            if created == missing:
                break
            if (first, last) in taken:
                continue
            self._register(service, school_class, first, last, gender)
            taken.add((first, last))
            created += 1
        return created

    def _seed_results(self, primary3):
        """Sample scores: Basic 2 in 2025/2026 (three terms) and Basic 3 in 2026/2027 (first term).

        The demo pupils are treated as having been in Basic 2 last session, so last
        session's schemes belong to Basic 2 and they are scored there.
        """
        primary2 = SchoolClass.objects.get(code="PRI2")
        pupils = list(Student.objects.filter(school_class=primary3, active=True).order_by("student_id"))
        for pupil in pupils:  # last session they were in Basic 2 and moved up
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
                    AssessmentSchemeService()._build_components(scheme, SchoolSettings.load().default_test_marks)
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
                # The pupils sit in Basic 3 now, so write directly rather than via the class check.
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
