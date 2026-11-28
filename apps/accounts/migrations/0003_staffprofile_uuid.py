import uuid

from django.db import migrations, models


def fill(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    for profile in StaffProfile.objects.all():
        profile.uuid = uuid.uuid4()
        profile.save(update_fields=["uuid"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_roles_and_defaults")]
    operations = [
        migrations.AddField(model_name="staffprofile", name="uuid", field=models.UUIDField(null=True, editable=False)),
        migrations.RunPython(fill, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="staffprofile",
            name="uuid",
            field=models.UUIDField(default=uuid.uuid4, unique=True, editable=False),
        ),
    ]
