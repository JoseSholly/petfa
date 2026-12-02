"""Fill a class's score sheets with random marks (for demos and testing).

    uv run python manage.py seed_scores PRI3                 # by class code
    uv run python manage.py seed_scores "Basic 3"            # or by name (capitals and spaces don't matter)
    uv run python manage.py seed_scores PRI3 --term SECOND   # another term (default: the current one)
    uv run python manage.py seed_scores PRI3 --overwrite     # replace marks that are already there
    uv run python manage.py seed_scores PRI3 --seed 7        # the same marks every run
    uv run python manage.py seed_scores PRI3 --dry-run       # show the numbers, write nothing

It only touches subjects of that class that already have an assessment for the session and term, and never
creates one (use `seed_subjects` or Settings → Subjects for that). By default it fills only the marks that are
missing, so entered scores are safe. Each pupil gets a steady "ability", so a strong pupil does well across
subjects, with some variation from mark to mark. Marks are whole numbers between 0 and the component's maximum.
"""

import random
import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.academics.models import SchoolClass
from apps.accounts.services import AuditService
from apps.assessments.models import AssessmentScheme, validate_academic_year
from apps.assessments.services import ScoreEntryService
from apps.core.calendar import current_session, current_term
from apps.core.terms import TERM_CHOICES


def _key(text: str) -> str:
    """'Basic 3', 'basic-3' and 'BASIC3' all match."""
    return re.sub(r"[\s_-]+", "", text).casefold()


def find_class(text: str) -> SchoolClass:
    classes = list(SchoolClass.objects.filter(active=True).order_by("level_order"))
    wanted = _key(text)
    for school_class in classes:
        if wanted in (_key(school_class.code), _key(school_class.name)):
            return school_class
    names = ", ".join(f"{c.code} ({c.name})" for c in classes)
    raise CommandError(f"No class matches {text!r}. Choose one of: {names}")


class Command(BaseCommand):
    help = "Write random scores for the pupils of a class, in every subject that has an assessment."

    def add_arguments(self, parser):
        parser.add_argument("school_class", help='The class code or name, e.g. PRI3 or "Basic 3".')
        parser.add_argument("--session", help="Session, e.g. 2026/2027 (default: the current session).")
        parser.add_argument(
            "--term", choices=[code for code, _ in TERM_CHOICES], help="Term (default: the current term)."
        )
        parser.add_argument("--overwrite", action="store_true", help="Replace marks that already exist.")
        parser.add_argument("--seed", type=int, help="Make the random marks repeatable.")
        parser.add_argument("--dry-run", action="store_true", help="Show what would be written and write nothing.")

    def handle(self, *args, school_class, session=None, term=None, overwrite=False, seed=None, dry_run=False, **opts):
        if session:
            try:
                validate_academic_year(session)
            except ValidationError as exc:
                raise CommandError(f"--session: {exc.messages[0]}") from exc
        session, term = session or current_session(), term or current_term()
        target = find_class(school_class)

        # A dry run does the real work inside a transaction and rolls it back, so its numbers are exact.
        with transaction.atomic():
            rows = self.seed(target, session, term, overwrite=overwrite, rng=random.Random(seed))
            if dry_run:
                transaction.set_rollback(True)
            else:
                AuditService.record(
                    None,
                    "scores.seeded",
                    f"{target.name} {term} {session}",
                    subjects=len(rows),
                    scores=sum(saved for _, saved, _ in rows),
                    overwrite=overwrite,
                )
        self.report(rows, target, session, term, dry_run=dry_run)

    def seed(self, school_class, session, term, *, overwrite, rng) -> list[tuple[str, int, int]]:
        """Returns one (subject, marks written, pupils) row per assessment."""
        schemes = list(
            AssessmentScheme.objects.filter(
                class_subject__school_class=school_class,
                class_subject__subject__active=True,
                academic_year=session,
                term=term,
            )
            .select_related("class_subject__subject", "class_subject__school_class")
            .order_by("class_subject__id")
        )
        if not schemes:
            raise CommandError(
                f"{school_class.name} has no assessments for {term.title()} Term {session}. Set them up first "
                "(Settings → Subjects, or `manage.py seed_subjects`), or choose another --term / --session."
            )

        abilities: dict[int, float] = {}  # one steady level per pupil, so their subjects hang together
        rows = []
        for scheme in schemes:
            service = ScoreEntryService(scheme)
            pupils = service.roster()
            if not pupils:
                raise CommandError(f"There are no pupils in {school_class.name} for {session}. Register some first.")
            existing = service.existing_scores()
            data = {}
            for pupil in pupils:
                ability = abilities.setdefault(pupil.id, min(0.97, max(0.2, rng.gauss(0.62, 0.15))))
                for component in service.components():
                    if not overwrite and (pupil.id, component.id) in existing:
                        continue
                    fraction = min(1.0, max(0.0, ability + rng.gauss(0, 0.1)))
                    data[(pupil, component)] = Decimal(round(fraction * component.max_mark))
            result = service.save(data)
            rows.append((scheme.class_subject.subject.name, result.saved, len(pupils)))
        return rows

    def report(self, rows, school_class, session, term, *, dry_run: bool):
        prefix = "[dry run] Would have written " if dry_run else "Wrote "
        self.stdout.write(f"{school_class.name}, {term.title()} Term {session}:")
        for subject, saved, pupils in rows:
            self.stdout.write(f"  {subject}: {saved} mark{'s' if saved != 1 else ''} for {pupils} pupils")
        total = sum(saved for _, saved, _ in rows)
        self.stdout.write(f"{prefix}{total} mark{'s' if total != 1 else ''} in {len(rows)} subject(s).")
        if dry_run:
            self.stdout.write(self.style.NOTICE("Dry run: nothing was saved."))
        elif not total:
            self.stdout.write(self.style.SUCCESS("Every mark was already there. Use --overwrite to replace them."))
        else:
            self.stdout.write(self.style.SUCCESS("Done."))
