"""Import pupils from the Google Form export ("Form Responses 1") as a CSV file.

    uv run python manage.py import_students responses.csv --dry-run   # show what would happen, save nothing
    uv run python manage.py import_students responses.csv             # do it
    uv run python manage.py import_students responses.csv --date-order dmy

Each imported pupil gets a PETFA ID for their admission year and an enrollment in the current session.
Rows without a first name, surname or a recognised class are listed and skipped; every other column may
be empty. A pupil whose admission number is already used by a different pupil (in the app or earlier in
the file) is still imported, with the next number after the highest one in use; the report lists each
change. Safe to run again: pupils already in the app (same admission number and name, or same name and
date of birth) are skipped. The Timestamp and Email Address columns are ignored.
"""

import csv
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.accounts.services import AuditService
from apps.students.ids import StudentId, next_sequence
from apps.students.models import Enrollment, Student
from apps.students.services import StudentService, current_admission_year, current_session

# CSV header (compared trimmed and ignoring case) -> our key. Timestamp and Email Address are not read.
COLUMNS = {
    "first name": "first_name",
    "last name (surname)": "last_name",
    "other name": "other_names",
    "gender": "gender",
    "date of birth (dob)": "date_of_birth",
    "class": "school_class",
    "parent/guardian full name": "guardian_name",
    "parent/guardian phone number": "guardian_phone",
    "admission session (year first admitted)": "admission_year",
    "school admission number (from paper records)": "admission_number",
    "perent/guardian address": "guardian_address",
    "parent/guardian address": "guardian_address",
}
REQUIRED_COLUMNS = {"first_name", "last_name", "school_class"}

EMPTY_VALUES = {"", "nan", "none", "null", "n/a"}
GENDERS = {"male": "M", "m": "M", "boy": "M", "female": "F", "f": "F", "girl": "F"}
NUMERIC_RE = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")
SCIENTIFIC_RE = re.compile(r"^[+-]?(\d+)(?:\.(\d+))?[eE][+-]?\d+$")
PHONE_SPLIT_RE = re.compile(r"\s*(?:/|,|;|\bor\b|&)\s*", re.IGNORECASE)
NAME_PART_RE = re.compile(r"([ \-'/])")
DATE_RE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$")
ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
YEAR_RE = re.compile(r"(19|20)\d{2}")
MAX_PHONE = Student._meta.get_field("guardian_phone").max_length
PROGRESS_EVERY = 20  # print a progress line every this many rows
SAVE_BATCH = 50  # pupils per insert


def clean(value) -> str:
    """Trim a cell; blank, NaN and None all mean empty."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    return "" if value.casefold() in EMPTY_VALUES else value


def title_name(value: str) -> str:
    """'godstime' -> 'Godstime', 'ADA-OBI' -> 'Ada-Obi', 'mr/mrs bondy' -> 'Mr/Mrs Bondy'."""
    parts = NAME_PART_RE.split(clean(value))
    return "".join(p[:1].upper() + p[1:].lower() if not NAME_PART_RE.fullmatch(p) else p for p in parts)


def _expand_number(value: str) -> tuple[str, str]:
    """A number written as a float ('8031234567.0', '8.031234567E+09') as plain digits, without rounding."""
    sci = SCIENTIFIC_RE.match(value)
    try:
        number = Decimal(value)
    except InvalidOperation:
        return "", "phone number could not be read"
    if number != number.to_integral_value():
        return "", "phone number could not be read"
    digits = str(abs(int(number)))
    if sci:
        significant = len((sci.group(1) + (sci.group(2) or "")).lstrip("0"))
        if significant < 10:  # e.g. 8.03E+09: the spreadsheet already dropped the other digits
            return "", "phone number was cut short in the spreadsheet (scientific notation)"
    return digits, ""


def normalise_phone(raw) -> tuple[str, str]:
    """Return (phone, warning). Restores the leading 0 lost when a number was stored as a float."""
    value = clean(raw)
    if not value:
        return "", ""
    warning = ""
    parts = [p for p in PHONE_SPLIT_RE.split(value) if p.strip()]
    if len(parts) > 1:
        value, warning = parts[0].strip(), "more than one phone number; kept the first"

    if NUMERIC_RE.match(value) and ("." in value or "e" in value.lower()):
        digits, problem = _expand_number(value)
        if problem:
            return "", problem
        plus = False
    else:
        plus = value.startswith("+")
        digits = re.sub(r"\D", "", value)
    if not digits:
        return "", "phone number has no digits"

    if len(digits) == 10 and digits[0] in "789":
        phone = "0" + digits
    elif len(digits) == 13 and digits.startswith("234"):
        phone = "+" + digits
    elif len(digits) == 14 and digits.startswith("2340"):
        phone = "+234" + digits[4:]
    else:
        phone = ("+" if plus else "") + digits

    if not (re.fullmatch(r"0\d{10}", phone) or re.fullmatch(r"\+234\d{10}", phone)):
        if len(phone) > MAX_PHONE:
            return "", f"phone number {phone} is too long; left empty"
        warning = warning or f"unusual phone number {phone}"
    return phone, warning


def _date_parts(value: str) -> tuple[int, int, int] | None:
    """(first, second, year) for 'a/b/yyyy'; None for ISO dates and anything else."""
    match = DATE_RE.match(value)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def parse_date(raw, order: str = "mdy") -> tuple[date | None, str]:
    value = clean(raw)
    if not value:
        return None, ""
    value = value.split(" ")[0]  # drop any time part
    if iso := ISO_DATE_RE.match(value):
        year, month, day = (int(g) for g in iso.groups())
    elif parts := _date_parts(value):
        first, second, year = parts
        month, day = (first, second) if order == "mdy" else (second, first)
    else:
        return None, f"date of birth '{value}' not understood"
    try:
        parsed = date(year, month, day)
    except ValueError:
        return None, f"date of birth '{value}' is not a real date"
    if parsed > timezone.localdate():
        return None, f"date of birth '{value}' is in the future"
    return parsed, ""


def parse_year(raw) -> int | None:
    match = YEAR_RE.search(clean(raw))
    return int(match.group(0)) if match else None


def parse_admission_number(raw) -> str:
    value = clean(raw)
    if re.fullmatch(r"\d+\.0+", value):
        value = value.split(".")[0]
    return StudentService.normalise_admission_number(value)


def class_key(value: str) -> str:
    return re.sub(r"\s+", "", clean(value)).casefold()


@dataclass
class Report:
    imported: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Command(BaseCommand):
    help = "Import pupils from the Google Form CSV export. Use --dry-run first."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="Path to the CSV file.")
        parser.add_argument("--dry-run", action="store_true", help="Show what would happen and save nothing.")
        parser.add_argument(
            "--date-order",
            choices=["mdy", "dmy"],
            default=None,
            help="How dates are written: mdy (7/10/2021 = 10 July, the Google Forms default) or dmy.",
        )

    def handle(self, *args, csv_path, dry_run=False, date_order=None, **options):
        rows = self.read(Path(csv_path))
        date_order = date_order or self.check_date_order(rows)
        classes = {}
        for school_class in SchoolClass.objects.all():
            classes[class_key(school_class.name)] = school_class
            classes[class_key(school_class.code)] = school_class

        with transaction.atomic():
            report = self.run(rows, classes, date_order)
            if dry_run:
                transaction.set_rollback(True)
            elif report.imported:
                AuditService.record(
                    None,
                    "students.imported",
                    Path(csv_path).name,
                    imported=len(report.imported),
                    skipped=len(report.skipped),
                )
        self.report(report, dry_run=dry_run)

    # ----- Reading -----

    def read(self, path: Path) -> list[tuple[int, dict]]:
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            try:
                headers = next(reader)
            except StopIteration as exc:
                raise CommandError("The file is empty.") from exc
            keys = [COLUMNS.get(clean(h).casefold()) for h in headers]
            missing = REQUIRED_COLUMNS - set(keys)
            if missing:
                raise CommandError(f"Missing column(s): {', '.join(sorted(missing))}. Found: {', '.join(headers)}")
            rows = []
            for number, cells in enumerate(reader, start=2):  # row 1 is the header
                if not any(clean(c) for c in cells):
                    continue
                rows.append((number, {k: c for k, c in zip(keys, cells, strict=False) if k}))
        return rows

    def check_date_order(self, rows) -> str:
        """Google Forms exports month-first; stop if a date can only be day-first."""
        for number, row in rows:
            parts = _date_parts(clean(row.get("date_of_birth")).split(" ")[0])
            if parts and parts[0] > 12 and parts[1] <= 12:
                raise CommandError(
                    f"Row {number}: date of birth '{clean(row.get('date_of_birth'))}' only makes sense as "
                    "day/month/year. Run again with --date-order dmy."
                )
        return "mdy"

    # ----- Importing -----

    def run(self, rows, classes, date_order: str) -> Report:
        """Check every row in memory, then save the new pupils in a few batched inserts.

        Everything the checks need (existing names, admission numbers and student IDs) is loaded in one
        query first, so the import makes a handful of round trips instead of ~15 per pupil. That matters
        against a remote database, where each round trip can take a few hundred milliseconds.
        """
        report = Report()
        session = current_session()
        default_year = current_admission_year()

        self.progress("Loading pupils already in the app...")
        existing = Student.objects.values_list(
            "student_id", "admission_number", "first_name", "last_name", "other_names", "date_of_birth"
        )
        known_pupils: set[tuple[str, str, date | None]] = set()  # (first, last, date of birth), case-folded
        number_owner: dict[str, tuple[str, str, str]] = {}  # admission number -> (first, last, full name)
        issued_ids: list[str] = []
        for student_id, adm, first, last, other, dob in existing:
            issued_ids.append(student_id)
            known_pupils.add((first.casefold(), last.casefold(), dob))
            if adm:
                full = " ".join(p for p in [first, other, last] if p)
                number_owner[adm.upper()] = (first.casefold(), last.casefold(), full)
        next_seq: dict[int, int] = {}  # admission year -> next free sequence for its student IDs

        seen_numbers: dict[str, int] = {}  # admission number -> first row in the file that used it
        # Renumbered pupils go after the highest number in the app or the file, so they clash with nothing.
        used = list(number_owner) + [parse_admission_number(r.get("admission_number")) for _, r in rows]
        next_number = max((int(n) for n in used if n.isdigit()), default=0) + 1

        # Pupils with an admission number (they have paperwork) go first, in file order, so they take
        # the earlier student IDs; pupils without one follow.
        rows = sorted(rows, key=lambda item: not parse_admission_number(item[1].get("admission_number")))

        to_save: list[tuple[Student, str]] = []  # (pupil, report label)
        for position, (number, row) in enumerate(rows, start=1):
            if position % PROGRESS_EVERY == 0:
                self.progress(f"Checked {position}/{len(rows)} rows...")
            first, last = title_name(row.get("first_name")), title_name(row.get("last_name"))
            label = f"Row {number} ({' '.join(p for p in [first, last] if p) or 'no name'})"
            notes: list[str] = []

            class_name = clean(row.get("school_class"))
            school_class = classes.get(class_key(class_name))
            problems = []
            if not first:
                problems.append("no first name")
            if not last:
                problems.append("no surname")
            if not class_name:
                problems.append("no class given")
            elif school_class is None:
                problems.append(f"class '{class_name}' not found")
            if problems:
                report.skipped.append(f"{label}: {', '.join(problems)}")
                continue

            gender_raw = clean(row.get("gender"))
            gender = GENDERS.get(gender_raw.casefold(), "")
            if gender_raw and not gender:
                notes.append(f"gender '{gender_raw}' not understood; left empty")

            dob, problem = parse_date(row.get("date_of_birth"), date_order)
            if problem:
                notes.append(problem + "; left empty")

            phone, problem = normalise_phone(row.get("guardian_phone"))
            if problem:
                notes.append(problem)

            year_raw = clean(row.get("admission_year"))
            year = parse_year(year_raw)
            if year_raw and year is None:
                notes.append(f"admission session '{year_raw}' not understood; used {default_year}/{default_year + 1}")
            year = year or default_year

            pupil_key = (first.casefold(), last.casefold(), dob)
            admission_number = parse_admission_number(row.get("admission_number"))
            owner = number_owner.get(admission_number) if admission_number else None
            if owner is not None and owner[:2] == pupil_key[:2]:
                report.skipped.append(f"{label}: already imported (admission number {admission_number})")
                continue
            if pupil_key in known_pupils:
                report.skipped.append(f"{label}: already imported (same name and date of birth)")
                continue
            if owner is not None:
                # Another pupil already has this number: give this one the next free number instead.
                if admission_number in seen_numbers:
                    clash = f"also used on row {seen_numbers[admission_number]}"
                else:
                    clash = f"already belongs to {owner[2]}"
                new_number = str(next_number)
                next_number += 1
                notes.append(f"admission number {admission_number} {clash}; given {new_number}")
                admission_number = new_number

            if year not in next_seq:
                next_seq[year] = next_sequence(issued_ids, year)
            student = Student(
                student_id=str(StudentId(year, next_seq[year])),
                admission_year=year,
                admission_number=admission_number,
                first_name=first,
                last_name=last,
                other_names=title_name(row.get("other_names")),
                gender=gender,
                date_of_birth=dob,
                school_class=school_class,
                guardian_name=title_name(row.get("guardian_name")),
                guardian_phone=phone,
                guardian_address=clean(row.get("guardian_address")),
            )
            try:
                # Field checks only (lengths, choices). Uniqueness was checked above, in memory, and the
                # class came from the database, so nothing here needs a query.
                student.full_clean(exclude=["school_class"], validate_unique=False, validate_constraints=False)
            except ValidationError as exc:
                details = "; ".join(f"{k}: {' '.join(v)}" for k, v in exc.message_dict.items())
                report.skipped.append(f"{label}: {details}")
                continue

            next_seq[year] += 1
            known_pupils.add(pupil_key)
            if admission_number:
                seen_numbers.setdefault(admission_number, number)
                number_owner[admission_number] = (*pupil_key[:2], student.full_name)
            to_save.append((student, label))
            report.imported.append(f"{label} → {student.student_id}, {school_class.name}")
            if notes:
                report.warnings.append(f"{label}: {'; '.join(notes)}")

        self.save(to_save, session)
        return report

    def save(self, to_save: list[tuple[Student, str]], session: str) -> None:
        """Insert the pupils and their current-session enrollments in batches, reporting progress."""
        total = len(to_save)
        for start in range(0, total, SAVE_BATCH):
            batch = [student for student, _ in to_save[start : start + SAVE_BATCH]]
            try:
                created = Student.objects.bulk_create(batch)
            except IntegrityError as exc:
                raise CommandError(
                    "A pupil was added or changed in the app while importing (student ID or admission number "
                    "now taken). Nothing was saved; run the import again."
                ) from exc
            Enrollment.objects.bulk_create(
                Enrollment(student=s, school_class=s.school_class, academic_year=session) for s in created
            )
            self.progress(f"Saved {min(start + SAVE_BATCH, total)}/{total} pupils...")

    def progress(self, message: str) -> None:
        self.stdout.write(message)
        self.stdout.flush()

    # ----- Output -----

    def report(self, report: Report, *, dry_run: bool):
        prefix = "[dry run] Would have imported" if dry_run else "Imported"
        self.stdout.write(f"{prefix}: {len(report.imported)}")
        for line in report.imported:
            self.stdout.write(f"  {line}")
        if report.warnings:
            self.stdout.write(self.style.WARNING(f"Imported with warnings: {len(report.warnings)}"))
            for line in report.warnings:
                self.stdout.write(f"  {line}")
        if report.skipped:
            self.stdout.write(self.style.ERROR(f"Skipped (not saved): {len(report.skipped)}"))
            for line in report.skipped:
                self.stdout.write(f"  {line}")
        if dry_run:
            self.stdout.write(self.style.NOTICE("Dry run: nothing was saved."))
        else:
            self.stdout.write(self.style.SUCCESS("Done."))
