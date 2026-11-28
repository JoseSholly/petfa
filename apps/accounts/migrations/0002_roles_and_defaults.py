"""Create the Admin and Staff roles, give Staff the default capabilities,
and move existing users onto email sign-in."""

from django.contrib.auth.management import create_permissions
from django.db import migrations

from apps.accounts.capabilities import Capability


def setup(apps, schema_editor):
    app_config = apps.get_app_config("accounts")
    app_config.models_module = True
    create_permissions(app_config, apps=apps, verbosity=0)
    app_config.models_module = None

    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    User = apps.get_model("auth", "User")
    StaffProfile = apps.get_model("accounts", "StaffProfile")

    admin_group, _ = Group.objects.get_or_create(name="Admin")
    staff_group, _ = Group.objects.get_or_create(name="Staff")
    defaults = [cap.codename for cap in Capability if cap.default]
    staff_group.permissions.add(*Permission.objects.filter(content_type__app_label="accounts", codename__in=defaults))

    taken = set(User.objects.values_list("username", flat=True))
    for user in User.objects.all():
        if user.is_superuser or user.is_staff:
            user.groups.add(admin_group)
        else:
            user.groups.add(staff_group)
        email = (user.email or "").strip().lower()
        if email and user.username != email and email not in taken:
            taken.discard(user.username)
            user.username = email
            taken.add(email)
            user.save(update_fields=["username"])
        StaffProfile.objects.get_or_create(
            user=user,
            defaults={
                "full_name": f"{user.first_name} {user.last_name}".strip() or user.username,
                "must_change_password": False,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = [migrations.RunPython(setup, migrations.RunPython.noop)]
