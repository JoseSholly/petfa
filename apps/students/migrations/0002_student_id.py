"""Add PETFA student IDs (PET/YYYY/NNNN) and make the admission number optional.

Existing students get an ID based on the session they were created in, numbered
in registration order within each year.
"""

from collections import defaultdict

from django.db import migrations, models
from django.db.models import Q
from django.utils import timezone


def session_start_year(dt) -> int:
    date = timezone.localdate(dt) if timezone.is_aware(dt) else dt.date()
    return date.year if date.month >= 9 else date.year - 1


def backfill_student_ids(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    counters = defaultdict(int)
    for student in Student.objects.order_by("created_at", "id"):
        year = session_start_year(student.created_at)
        counters[year] += 1
        student.admission_year = year
        student.student_id = f"PET/{year}/{counters[year]:04d}"
        student.save(update_fields=["admission_year", "student_id"])


class Migration(migrations.Migration):
    dependencies = [("students", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="student",
            name="admission_year",
            field=models.PositiveSmallIntegerField(null=True),
        ),
        migrations.AddField(
            model_name="student",
            name="student_id",
            field=models.CharField(max_length=16, null=True, editable=False),
        ),
        migrations.RunPython(backfill_student_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="student",
            name="admission_year",
            field=models.PositiveSmallIntegerField(
                help_text="Start year of the session the student was admitted in (2026 for 2026/2027).",
            ),
        ),
        migrations.AlterField(
            model_name="student",
            name="student_id",
            field=models.CharField(
                "student ID",
                max_length=16,
                unique=True,
                editable=False,
                help_text="PETFA matric-style number, e.g. PET/2026/0001. Assigned automatically.",
            ),
        ),
        migrations.AlterField(
            model_name="student",
            name="admission_number",
            field=models.CharField(
                blank=True, max_length=20, help_text="Optional number from the school's own records."
            ),
        ),
        migrations.AddConstraint(
            model_name="student",
            constraint=models.UniqueConstraint(
                condition=~Q(admission_number=""), fields=("admission_number",), name="unique_admission_number_when_set"
            ),
        ),
    ]
