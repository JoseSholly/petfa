import importlib

import pytest
from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.students.ids import StudentId, next_sequence
from apps.students.models import Student
from apps.students.services import StudentService, current_admission_year


def test_student_id_format_and_parse():
    assert str(StudentId(2026, 1)) == "PET/2026/0001"
    assert str(StudentId(2026, 12345)) == "PET/2026/12345"  # grows past 9999 rather than failing
    assert StudentId.parse("pet/2025/0042") == StudentId(2025, 42)
    assert StudentId.parse("SCH-0001") is None


def test_next_sequence_ignores_other_years_and_bad_values():
    assert next_sequence(["PET/2026/0001", "PET/2026/0007", "PET/2025/0099", "junk"], 2026) == 8
    assert next_sequence([], 2026) == 1


@pytest.mark.django_db
def test_ids_are_sequential_per_admission_year_and_restart_each_year(primary3):
    service = StudentService()
    current = current_admission_year()
    a = service.register({"first_name": "A", "last_name": "One", "school_class": primary3})
    b = service.register({"first_name": "B", "last_name": "Two", "school_class": primary3})
    old = service.register(
        {"first_name": "C", "last_name": "Old", "school_class": primary3, "admission_year": current - 1}
    )
    assert (a.student_id, b.student_id) == (f"PET/{current}/0001", f"PET/{current}/0002")
    assert old.student_id == f"PET/{current - 1}/0001" and old.admission_session == f"{current - 1}/{current}"
    assert service.next_student_id() == f"PET/{current}/0003"


@pytest.mark.django_db
def test_student_id_never_changes_on_update(primary3, primary2):
    service = StudentService()
    student = service.register({"first_name": "A", "last_name": "B", "school_class": primary3})
    original = student.student_id
    service.update(student, {"school_class": primary2, "first_name": "Ann"})
    student.refresh_from_db()
    assert student.student_id == original and student.school_class == primary2


@pytest.mark.django_db
def test_admission_number_optional_but_unique_when_set(primary3):
    service = StudentService()
    service.register({"first_name": "A", "last_name": "B", "school_class": primary3})
    service.register({"first_name": "C", "last_name": "D", "school_class": primary3})  # two blanks are fine
    service.register({"first_name": "E", "last_name": "F", "school_class": primary3, "admission_number": " adm-1 "})
    assert Student.objects.filter(admission_number="ADM-1").exists()
    assert StudentService.admission_number_taken("adm-1")
    assert not StudentService.admission_number_taken("")
    with pytest.raises(ValidationError):
        service.register({"first_name": "G", "last_name": "H", "school_class": primary3, "admission_number": "ADM-1"})


@pytest.mark.django_db
def test_migration_backfills_ids_in_registration_order(primary3):
    migration = importlib.import_module("apps.students.migrations.0002_student_id")
    service = StudentService()
    students = [service.register({"first_name": f"S{i}", "last_name": "X", "school_class": primary3}) for i in range(3)]
    for i, s in enumerate(students):  # scramble, then let the migration renumber
        Student.objects.filter(pk=s.pk).update(student_id=f"TMP{i}", admission_year=1999)
    migration.backfill_student_ids(django_apps, None)
    ids = list(Student.objects.order_by("created_at", "id").values_list("student_id", flat=True))
    year = migration.session_start_year(students[0].created_at)
    assert ids == [f"PET/{year}/0001", f"PET/{year}/0002", f"PET/{year}/0003"]


@pytest.mark.django_db
def test_registration_form_and_next_id_preview(auth_client, primary3):
    current = current_admission_year()
    page = auth_client.get(reverse("students:create")).content.decode()
    assert f"PET/{current}/0001" in page
    preview = auth_client.get(reverse("students:next_id"), {"admission_year": current - 2}).content.decode()
    assert preview == f"PET/{current - 2}/0001"
    auth_client.post(
        reverse("students:create"),
        {
            "first_name": "Old",
            "last_name": "Pupil",
            "school_class": primary3.uuid,
            "admission_year": current - 2,
            "active": "on",
        },
    )
    assert Student.objects.get(first_name="Old").student_id == f"PET/{current - 2}/0001"


@pytest.mark.django_db
def test_search_and_filter_by_student_id_and_admission_session(auth_client, primary3):
    service = StudentService()
    current = current_admission_year()
    new = service.register({"first_name": "Newbie", "last_name": "A", "school_class": primary3})
    service.register(
        {"first_name": "Veteran", "last_name": "B", "school_class": primary3, "admission_year": current - 3}
    )
    html = auth_client.get(reverse("students:list"), {"admission_year": current - 3}).content.decode()
    assert "Veteran" in html and "Newbie" not in html
    hx = auth_client.get(reverse("search"), {"q": new.student_id}, HTTP_HX_REQUEST="true").content.decode()
    assert "Newbie" in hx and "Veteran" not in hx
