"""Load demo subjects, class allocations and a few sample students (idempotent)."""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.academics.services import SubjectAllocationService
from apps.assessments.models import AssessmentScheme
from apps.assessments.services import AssessmentSchemeService
from apps.core.terms import FIRST
from apps.students.models import Student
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
    ("Ada", "Okafor", "F"), ("David", "Bello", "M"), ("Grace", "Adeyemi", "F"),
    ("Tunde", "Bakare", "M"), ("Ngozi", "Eze", "F"), ("Ibrahim", "Musa", "M"),
]


class Command(BaseCommand):
    help = "Seed demo subjects, class allocations and sample Primary 3 students."

    def add_arguments(self, parser):
        parser.add_argument("--with-scheme", action="store_true",
                            help="Also create a 10/10/10/70 Mathematics scheme for Primary 3, First Term 2026/2027.")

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
                service.register({
                    "first_name": first, "last_name": last, "gender": gender, "school_class": primary3,
                    "guardian_name": f"Mr/Mrs {last}", "guardian_phone": "08030000000", "active": True,
                })
                created += 1

        if options["with_scheme"]:
            maths = ClassSubject.objects.get(school_class=primary3, subject__name="Mathematics")
            if not AssessmentScheme.objects.filter(class_subject=maths, academic_year="2026/2027", term=FIRST).exists():
                AssessmentSchemeService().create(maths, "2026/2027", FIRST, [10, 10, 10])

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {len(SUBJECTS)} subjects and {created} new students in Primary 3."
        ))
