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
        parser.add_argument(
            "--with-payments",
            action="store_true",
            help="Also set this term's school fees and record a mix of full, part and no payments.",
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

        if options["with_payments"]:
            self._seed_payments()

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

    def _seed_payments(self):
        """Fees for this term (and last term, for pupils with history), and a realistic mix of payments."""
        import datetime

        from django.utils import timezone

        from apps.core.calendar import current_session, current_term
        from apps.payments.models import Payment, TermFee
        from apps.payments.services import RECEIPT_PREFIX, _receipt_numbers_for, previous_term

        rng = random.Random(7)
        today = timezone.localdate()
        session, term = current_session(), current_term()
        prev_session, prev_term = previous_term(session, term)
        classes = list(SchoolClass.objects.filter(active=True).order_by("level_order"))
        for target_session, target_term in ((prev_session, prev_term), (session, term)):
            for i, school_class in enumerate(classes):
                TermFee.objects.get_or_create(
                    school_class=school_class,
                    academic_year=target_session,
                    term=target_term,
                    defaults={"amount": Decimal(10000 + 1000 * (i // 2) * 2)},
                )
        if Payment.objects.filter(academic_year=session, term=term).exists():
            return
        fees = {(f.school_class_id, f.academic_year, f.term): f.amount for f in TermFee.objects.all()}
        next_numbers = {}
        payments = []

        def add(enrollment, target_session, target_term, amount, days_ago):
            year = int(target_session[:4])
            number = next_numbers.setdefault(year, _receipt_numbers_for(year))
            next_numbers[year] = number + 1
            payments.append(
                Payment(
                    student=enrollment.student,
                    school_class=enrollment.school_class,
                    academic_year=target_session,
                    term=target_term,
                    amount=amount,
                    paid_on=today - datetime.timedelta(days=days_ago),
                    method=rng.choices(list(Payment.Method.values), weights=[7, 2, 1])[0],
                    receipt_number=f"{RECEIPT_PREFIX}/{year}/{number:05d}",
                )
            )

        enrollments = Enrollment.objects.filter(academic_year=session, student__active=True).select_related(
            "student", "school_class"
        )
        for enrollment in enrollments:
            fee = fees.get((enrollment.school_class_id, session, term))
            if not fee:
                continue
            roll = rng.random() + enrollment.school_class.level_order * 0.01
            if roll < 0.25:
                continue  # not paid yet
            if roll < 0.6:  # part-paid, in one or two instalments
                first = Decimal(rng.choice([2000, 3000, 4000, 5000]))
                add(enrollment, session, term, first, rng.randint(20, 70))
                if rng.random() < 0.4:
                    add(enrollment, session, term, Decimal(1000), rng.randint(0, 19))
                continue
            if rng.random() < 0.5:  # paid in full, at once or in two halves
                add(enrollment, session, term, fee, rng.randint(0, 80))
            else:
                add(enrollment, session, term, fee / 2, rng.randint(40, 80))
                add(enrollment, session, term, fee / 2, rng.randint(0, 39))
        # Last term: some pupils with a class record then still owe part of it (arrears).
        for enrollment in Enrollment.objects.filter(academic_year=prev_session).select_related(
            "student", "school_class"
        ):
            fee = fees.get((enrollment.school_class_id, prev_session, prev_term))
            if fee:
                add(enrollment, prev_session, prev_term, fee if rng.random() < 0.5 else fee - 3000, 120)
        Payment.objects.bulk_create(payments)
        self.stdout.write(f"Recorded {len(payments)} demo payments.")
