"""Build class history (enrollments) for existing pupils.

Past sessions come from the classes their scores were recorded in; the current
session uses the pupil's current class. Consecutive sessions in a higher class
are marked Promoted, in the same class Repeated.
"""

import uuid
from collections import Counter, defaultdict

from django.db import migrations
from django.utils import timezone


def session_for(date) -> str:
    start = date.year if date.month >= 9 else date.year - 1
    return f"{start}/{start + 1}"


def backfill(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    Enrollment = apps.get_model("students", "Enrollment")
    StudentScore = apps.get_model("assessments", "StudentScore")
    SchoolClass = apps.get_model("academics", "SchoolClass")

    levels = dict(SchoolClass.objects.values_list("id", "level_order"))
    current = session_for(timezone.localdate())

    seen = defaultdict(Counter)  # student_id -> Counter{(year, class_id): n}
    rows = StudentScore.objects.values_list(
        "student_id", "component__scheme__academic_year", "component__scheme__class_subject__school_class_id"
    )
    for student_id, year, class_id in rows:
        seen[student_id][(year, class_id)] += 1

    for student in Student.objects.all():
        by_year = {}
        for (year, class_id), _ in seen[student.id].most_common():
            by_year.setdefault(year, class_id)  # most-scored class wins for that year
        if student.active:
            by_year[current] = student.school_class_id
        years = sorted(by_year)
        for i, year in enumerate(years):
            outcome = ""
            if i + 1 < len(years):
                this, nxt = levels[by_year[year]], levels[by_year[years[i + 1]]]
                outcome = "PROMOTED" if nxt > this else "REPEATED" if nxt == this else ""
            Enrollment.objects.get_or_create(
                student=student,
                academic_year=year,
                defaults={"school_class_id": by_year[year], "outcome": outcome, "uuid": uuid.uuid4()},
            )


class Migration(migrations.Migration):
    dependencies = [
        ("students", "0003_student_graduated_session_enrollment"),
        ("assessments", "0001_initial"),
    ]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
