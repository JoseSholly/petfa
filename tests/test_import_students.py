"""The import_students command: loading pupils from the Google Form CSV export."""

import csv
from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from apps.accounts.models import AuditEvent
from apps.students.management.commands.import_students import normalise_phone, parse_date, title_name
from apps.students.models import Enrollment, Student
from apps.students.services import current_session

pytestmark = pytest.mark.django_db

HEADERS = [
    "Timestamp",
    "First Name",
    "Last Name (Surname)",
    "Other name",
    "Gender",
    "Date of Birth (DOB)",
    "Class",
    "Parent/guardian full name",
    "Parent/guardian phone number",
    "Admission Session (year first admitted)",
    "School admission number (from paper records)",
    "Email Address",
    "Perent/Guardian Address",
]
# The sample row the school sent.
SAMPLE = [
    "11/30/2026 12:36:57",
    "Godstime",
    "Bondy",
    "Shekwosa",
    "Female",
    "4/8/2021",
    "Nursery 1",
    "Mr/Mrs Bondy",
    "NaN",
    "2025/2026",
    "NaN",
    "parent@example.com",
    "Paipe",
]


SHORT = {
    "first": "First Name",
    "last": "Last Name (Surname)",
    "other": "Other name",
    "gender": "Gender",
    "dob": "Date of Birth (DOB)",
    "klass": "Class",
    "guardian": "Parent/guardian full name",
    "phone": "Parent/guardian phone number",
    "session": "Admission Session (year first admitted)",
    "adm": "School admission number (from paper records)",
    "address": "Perent/Guardian Address",
}


def row(**changes) -> list[str]:
    """The sample row with some cells changed, e.g. row(first="Ada", phone="")."""
    values = dict(zip(HEADERS, SAMPLE, strict=True))
    values.update({SHORT[key]: value for key, value in changes.items()})
    return [values[h] for h in HEADERS]


def write_csv(tmp_path, rows, headers=HEADERS, bom=True):
    path = tmp_path / "responses.csv"
    with path.open("w", encoding="utf-8-sig" if bom else "utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


def run(path, *args) -> str:
    out = StringIO()
    call_command("import_students", str(path), *args, stdout=out)
    return out.getvalue()


# ----- Pure helpers -----


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("8031234567.0", "08031234567"),
        ("8.031234567E+09", "08031234567"),
        ("2348031234567.0", "+2348031234567"),
        ("08031234567", "08031234567"),
        ("8031234567", "08031234567"),
        ("0803 123 4567", "08031234567"),
        ("+234 803 123 4567", "+2348031234567"),
        ("08031234567, 08121234567", "08031234567"),
        ("08031234567 / 08121234567", "08031234567"),
        ("", ""),
        ("NaN", ""),
        ("nan", ""),
        ("8.03E+09", ""),
    ],
)
def test_normalise_phone(raw, expected):
    assert normalise_phone(raw)[0] == expected


def test_phone_warnings():
    assert normalise_phone("08031234567")[1] == ""
    assert "more than one" in normalise_phone("08031234567, 08121234567")[1]
    assert "cut short" in normalise_phone("8.03E+09")[1]
    assert normalise_phone("12345")[0] == "12345" and "unusual" in normalise_phone("12345")[1]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("godstime", "Godstime"),
        ("BONDY", "Bondy"),
        ("ada-obi", "Ada-Obi"),
        ("o'neil", "O'Neil"),
        ("mr/mrs bondy", "Mr/Mrs Bondy"),
        ("  ada   obi ", "Ada Obi"),
        ("NaN", ""),
    ],
)
def test_title_name(raw, expected):
    assert title_name(raw) == expected


def test_parse_date_orders():
    assert parse_date("4/8/2021") == (date(2021, 4, 8), "")
    assert parse_date("4/8/2021", "dmy") == (date(2021, 8, 4), "")
    assert parse_date("2021-04-08") == (date(2021, 4, 8), "")
    assert parse_date("NaN") == (None, "")
    assert parse_date("2/30/2021")[0] is None
    assert "future" in parse_date("1/1/2999")[1]


# ----- The command -----


def test_sample_row_imports(tmp_path):
    out = run(write_csv(tmp_path, [SAMPLE]))
    student = Student.objects.get()
    assert (student.first_name, student.last_name, student.other_names) == ("Godstime", "Bondy", "Shekwosa")
    assert student.gender == "F"
    assert student.date_of_birth == date(2021, 4, 8)
    assert student.school_class.name == "Nursery 1"
    assert student.guardian_name == "Mr/Mrs Bondy"
    assert student.guardian_phone == "" and student.admission_number == ""
    assert student.guardian_address == "Paipe"
    assert student.admission_year == 2025 and student.student_id == "PET/2025/0001"
    assert Enrollment.objects.get(student=student).academic_year == current_session()
    assert "Imported: 1" in out
    assert AuditEvent.objects.filter(action="students.imported").exists()


def test_names_are_title_cased_and_phone_formatted(tmp_path):
    run(
        write_csv(
            tmp_path,
            [
                row(
                    first="ADA",
                    last="obi",
                    other="",
                    guardian="mrs obi",
                    phone="8031234567.0",
                    adm="12.0",
                    session="2021",
                )
            ],
        )
    )
    student = Student.objects.get()
    assert (student.first_name, student.last_name, student.guardian_name) == ("Ada", "Obi", "Mrs Obi")
    assert student.guardian_phone == "08031234567"
    assert student.admission_number == "12"
    assert student.student_id == "PET/2021/0001"


def test_rows_without_name_or_class_are_reported_and_not_written(tmp_path):
    rows = [
        row(first="No", last="Class", klass=""),
        row(first="Bad", last="Class", klass="Basic 9"),
        row(first="No", last=""),
        row(first="Good", last="Pupil", klass="kg1"),
    ]
    out = run(write_csv(tmp_path, rows))
    assert list(Student.objects.values_list("first_name", "school_class__code")) == [("Good", "KG1")]
    assert "Row 2 (No Class): no class given" in out
    assert "Row 3 (Bad Class): class 'Basic 9' not found" in out
    assert "Row 4 (No): no surname" in out


def test_empty_optional_columns_are_fine(tmp_path):
    empty = row(other="", gender="", dob="", guardian="", phone="", session="", adm="", address="")
    run(write_csv(tmp_path, [empty]))
    student = Student.objects.get()
    assert student.date_of_birth is None and student.gender == "" and student.guardian_address == ""


def test_dry_run_saves_nothing(tmp_path):
    out = run(write_csv(tmp_path, [SAMPLE]), "--dry-run")
    assert Student.objects.count() == 0 and Enrollment.objects.count() == 0
    assert not AuditEvent.objects.filter(action="students.imported").exists()
    assert "Would have imported: 1" in out and "nothing was saved" in out


def test_running_twice_imports_once(tmp_path):
    path = write_csv(tmp_path, [SAMPLE, row(first="Ada", last="Obi", adm="PET-77")])
    run(path)
    out = run(path)
    assert Student.objects.count() == 2
    assert "Imported: 0" in out and out.count("already imported") == 2


def test_duplicate_admission_number_gets_the_next_free_number(tmp_path):
    rows = [
        row(first="Ada", adm="2"),
        row(first="Bola", adm="14"),
        row(first="Chidi", adm="2"),
        row(first="Dayo", adm="2.0"),
    ]
    path = write_csv(tmp_path, rows)
    out = run(path)
    numbers = dict(Student.objects.values_list("first_name", "admission_number"))
    assert numbers == {"Ada": "2", "Bola": "14", "Chidi": "15", "Dayo": "16"}
    assert "Row 4 (Chidi Bondy): admission number 2 also used on row 2; given 15" in out
    assert "Skipped" not in out

    # Running again changes nothing: the renumbered pupils are found by name and date of birth.
    out = run(path)
    assert Student.objects.count() == 4 and "Imported: 0" in out


def test_pupils_with_admission_numbers_are_imported_first(tmp_path):
    rows = [
        row(first="Ada", adm="", session="2026"),
        row(first="Bola", adm="5", session="2026"),
        row(first="Chidi", adm="", session="2026"),
        row(first="Dayo", adm="3", session="2026"),
    ]
    run(write_csv(tmp_path, rows))
    ids = dict(Student.objects.values_list("first_name", "student_id"))
    assert ids == {
        "Bola": "PET/2026/0001",
        "Dayo": "PET/2026/0002",
        "Ada": "PET/2026/0003",
        "Chidi": "PET/2026/0004",
    }


def test_admission_number_already_used_by_another_pupil_in_the_app(tmp_path):
    run(write_csv(tmp_path, [row(first="Ada", adm="7")]))
    out = run(write_csv(tmp_path, [row(first="Bola", adm="7")]))
    assert Student.objects.get(first_name="Bola").admission_number == "8"
    assert "admission number 7 already belongs to Ada Shekwosa Bondy; given 8" in out


def test_day_first_dates_need_the_flag(tmp_path):
    path = write_csv(tmp_path, [row(dob="25/12/2020")])
    with pytest.raises(CommandError, match="--date-order dmy"):
        run(path)
    run(path, "--date-order", "dmy")
    assert Student.objects.get().date_of_birth == date(2020, 12, 25)


def test_headers_with_spaces_and_without_ignored_columns(tmp_path):
    keep = [h for h in HEADERS if h not in ("Timestamp", "Email Address")]
    headers = [f" {h.upper()} " for h in keep]
    values = [v for h, v in zip(HEADERS, SAMPLE, strict=True) if h in keep]
    run(write_csv(tmp_path, [values], headers=headers, bom=False))
    assert Student.objects.get().guardian_address == "Paipe"


def test_missing_required_column(tmp_path):
    path = write_csv(tmp_path, [["Ada"]], headers=["First Name"])
    with pytest.raises(CommandError, match="Missing column"):
        run(path)


# ----- The new address field in the app -----


def test_student_form_saves_and_shows_guardian_address(auth_client, primary3):
    auth_client.post(
        reverse("students:create"),
        {
            "first_name": "Ada",
            "last_name": "Obi",
            "school_class": primary3.uuid,
            "guardian_address": "12 Market Road, Paipe",
            "active": "on",
        },
    )
    student = Student.objects.get(first_name="Ada")
    assert student.guardian_address == "12 Market Road, Paipe"
    assert "12 Market Road, Paipe" in auth_client.get(student.get_absolute_url()).content.decode()


def test_progress_lines_are_printed(tmp_path):
    rows = [row(first=f"Pupil{i}", adm=str(i)) for i in range(1, 46)]
    out = run(write_csv(tmp_path, rows))
    assert "Checked 20/45 rows" in out and "Checked 40/45 rows" in out
    assert "Saved 45/45 pupils" in out
    assert Student.objects.count() == 45 and Enrollment.objects.count() == 45


def test_query_count_does_not_grow_with_the_number_of_pupils(tmp_path, django_assert_max_num_queries):
    """Checks happen in memory and inserts are batched, so a remote database isn't hit once per row."""
    rows = [row(first=f"Pupil{i}", adm=str(i) if i % 3 else "") for i in range(1, 121)]
    path = write_csv(tmp_path, rows)
    with django_assert_max_num_queries(20):
        run(path)
    assert Student.objects.count() == 120
    ids = sorted(Student.objects.values_list("student_id", flat=True))
    assert ids[0] == "PET/2025/0001" and ids[-1] == "PET/2025/0120"
