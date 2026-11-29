"""Add KG 1 and KG 2 (between Creche and Nursery 1) and rename Primary 1-6 to Basic 1-6.

Codes stay the same (PRI1-PRI6), so pupils, schemes, scores, enrolments and student IDs
are untouched. Final order: Creche, KG 1, KG 2, Nursery 1, Nursery 2, Basic 1 ... Basic 6.
"""

import uuid

from django.db import migrations, transaction
from django.db.models import ProtectedError

NEW_ORDER = ["CRE", "KG1", "KG2", "NUR1", "NUR2", "PRI1", "PRI2", "PRI3", "PRI4", "PRI5", "PRI6"]
OLD_ORDER = ["CRE", "NUR1", "NUR2", "PRI1", "PRI2", "PRI3", "PRI4", "PRI5", "PRI6"]
KG = [("KG1", "KG 1"), ("KG2", "KG 2")]


def _apply_order(SchoolClass, codes):
    # level_order is unique: move everything out of the way first, then set the final numbers.
    for c in SchoolClass.objects.all():
        c.level_order += 100
        c.save(update_fields=["level_order"])
    for position, code in enumerate(codes, start=1):
        SchoolClass.objects.filter(code=code).update(level_order=position)


def forwards(apps, schema_editor):
    SchoolClass = apps.get_model("academics", "SchoolClass")
    for n in range(1, 7):
        SchoolClass.objects.filter(code=f"PRI{n}").update(name=f"Basic {n}")
    top = max(SchoolClass.objects.values_list("level_order", flat=True), default=0)
    for i, (code, name) in enumerate(KG, start=1):
        SchoolClass.objects.get_or_create(
            code=code, defaults={"name": name, "level_order": top + 200 + i, "uuid": uuid.uuid4()}
        )
    _apply_order(SchoolClass, NEW_ORDER)


def backwards(apps, schema_editor):
    SchoolClass = apps.get_model("academics", "SchoolClass")
    for n in range(1, 7):
        SchoolClass.objects.filter(code=f"PRI{n}").update(name=f"Primary {n}")
    for kg in SchoolClass.objects.filter(code__in=[c for c, _ in KG]):
        try:  # only remove KG classes nothing refers to (pupils, subjects, assignments use PROTECT)
            with transaction.atomic():
                kg.delete()
        except ProtectedError:
            pass
    remaining = [c for c in NEW_ORDER if c not in OLD_ORDER and SchoolClass.objects.filter(code=c).exists()]
    _apply_order(SchoolClass, OLD_ORDER + remaining)


class Migration(migrations.Migration):
    dependencies = [("academics", "0002_seed_classes")]
    operations = [migrations.RunPython(forwards, backwards)]
