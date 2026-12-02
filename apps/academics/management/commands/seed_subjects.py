"""Create the school's subjects for every class, and set up their assessments (safe to run again).

    uv run python manage.py seed_subjects --dry-run     # show what would change, write nothing
    uv run python manage.py seed_subjects               # do it
    uv run python manage.py seed_subjects --term SECOND # set up assessments for another term

It only ever adds. Subjects that already exist (matched ignoring capital letters) are reused, nothing
is removed, switched-off subjects stay switched off, and existing assessments are never changed.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.academics.curriculum import CURRICULUM
from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.academics.services import SubjectAllocationService
from apps.accounts.services import AuditService
from apps.assessments.models import validate_academic_year
from apps.assessments.services import AssessmentSchemeService
from apps.core.calendar import current_session, current_term
from apps.core.terms import TERM_CHOICES


@dataclass
class Report:
    subjects_created: list[str] = field(default_factory=list)
    assignments_added: int = 0
    assessments_created: int = 0
    inactive: list[str] = field(default_factory=list)


class Command(BaseCommand):
    help = "Create the school's subjects for each class and set up their assessments. Idempotent; only adds."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show what would change and write nothing.")
        parser.add_argument(
            "--no-assessments", action="store_true", help="Create and assign subjects only; skip assessments."
        )
        parser.add_argument("--session", help="Session for the assessments, e.g. 2026/2027 (default: current).")
        parser.add_argument(
            "--term",
            choices=[code for code, _ in TERM_CHOICES],
            help="Term for the assessments (default: current).",
        )

    def handle(self, *args, dry_run=False, no_assessments=False, session=None, term=None, **options):
        if session:
            try:
                validate_academic_year(session)
            except ValidationError as exc:
                raise CommandError(f"--session: {exc.messages[0]}") from exc
        session, term = session or current_session(), term or current_term()

        # A dry run does the real work inside a transaction and rolls it back, so its numbers are exact.
        with transaction.atomic():
            report = self.seed(session, term, with_assessments=not no_assessments)
            if dry_run:
                transaction.set_rollback(True)
            else:
                AuditService.record(
                    None,
                    "curriculum.seeded",
                    f"{session} {term}",
                    subjects_created=len(report.subjects_created),
                    assignments_added=report.assignments_added,
                    assessments_created=report.assessments_created,
                )
        self.report(report, session, term, dry_run=dry_run, with_assessments=not no_assessments)

    def seed(self, session: str, term: str, *, with_assessments: bool) -> Report:
        report = Report()
        classes = {c.code: c for c in SchoolClass.objects.filter(code__in=CURRICULUM)}
        missing = sorted(set(CURRICULUM) - set(classes))
        if missing:
            raise CommandError(f"These classes don't exist yet: {', '.join(missing)}. Run `migrate` first.")

        # One subject per distinct name, found ignoring capitals so "Mathematics" is never duplicated.
        by_name = {s.name.casefold(): s for s in Subject.objects.all()}
        subjects: dict[str, Subject] = {}
        for names in CURRICULUM.values():
            for name in names:
                if name in subjects:
                    continue
                subject = by_name.get(name.casefold())
                if subject is None:
                    subject = Subject.objects.create(name=name)
                    by_name[name.casefold()] = subject
                    report.subjects_created.append(name)
                elif not subject.active:
                    report.inactive.append(subject.name)
                subjects[name] = subject

        service = SubjectAllocationService()
        wanted_pairs: set[tuple[int, int]] = set()  # exactly the class-subject pairs in the school's lists
        for code, names in CURRICULUM.items():
            wanted = [subjects[n] for n in names if subjects[n].active]
            report.assignments_added += len(service.assign_to_class(classes[code], wanted, with_assessments=False))
            wanted_pairs |= {(classes[code].id, s.id) for s in wanted}

        if with_assessments:
            # Includes pairs that already existed, so assessments are filled in for them too; other
            # assignments (e.g. leftover demo subjects) are left alone.
            pairs = [
                cs
                for cs in ClassSubject.objects.filter(
                    school_class_id__in={c for c, _ in wanted_pairs}, subject_id__in={s for _, s in wanted_pairs}
                )
                if (cs.school_class_id, cs.subject_id) in wanted_pairs
            ]
            report.assessments_created = AssessmentSchemeService().ensure_defaults(pairs, session, term)
        return report

    def report(self, report: Report, session: str, term: str, *, dry_run: bool, with_assessments: bool):
        prefix = "[dry run] Would have: " if dry_run else ""
        self.stdout.write(f"{prefix}subjects created: {len(report.subjects_created)}")
        self.stdout.write(f"{prefix}class assignments added: {report.assignments_added}")
        if with_assessments:
            self.stdout.write(
                f"{prefix}assessments created ({term.title()} Term {session}): {report.assessments_created}"
            )
        if report.subjects_created:
            self.stdout.write("  new: " + ", ".join(report.subjects_created))
        if report.inactive:
            self.stdout.write(
                self.style.WARNING(
                    "  switched off, so left out (turn on in Settings → Subjects): "
                    + ", ".join(sorted(set(report.inactive)))
                )
            )
        if dry_run:
            self.stdout.write(self.style.NOTICE("Dry run: nothing was saved."))
        elif not (report.subjects_created or report.assignments_added or report.assessments_created):
            self.stdout.write(self.style.SUCCESS("Already up to date. Nothing to do."))
        else:
            self.stdout.write(self.style.SUCCESS("Done."))
