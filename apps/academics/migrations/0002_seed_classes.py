import uuid

from django.db import migrations

CLASSES = [
    ("Creche", "CRE", 1),
    ("Nursery 1", "NUR1", 2),
    ("Nursery 2", "NUR2", 3),
    ("Primary 1", "PRI1", 4),
    ("Primary 2", "PRI2", 5),
    ("Primary 3", "PRI3", 6),
    ("Primary 4", "PRI4", 7),
    ("Primary 5", "PRI5", 8),
    ("Primary 6", "PRI6", 9),
]


def seed(apps, schema_editor):
    SchoolClass = apps.get_model("academics", "SchoolClass")
    for name, code, order in CLASSES:
        SchoolClass.objects.get_or_create(
            code=code, defaults={"name": name, "level_order": order, "uuid": uuid.uuid4()}
        )


def unseed(apps, schema_editor):
    SchoolClass = apps.get_model("academics", "SchoolClass")
    SchoolClass.objects.filter(code__in=[c[1] for c in CLASSES], class_subjects__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("academics", "0001_initial")]
    operations = [migrations.RunPython(seed, unseed)]
