"""Create an Admin account that signs in by email, with a random password shown once."""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.services import StaffService


class Command(BaseCommand):
    help = "Create an Admin who signs in with email + password. The random password is printed once."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", required=True, help="Full name, e.g. 'Mrs Adebayo'")

    def handle(self, *args, **options):
        try:
            user, password = StaffService(actor=None).create(options["name"], options["email"], "ADMIN")
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        self.stdout.write(self.style.SUCCESS(f"Admin created: {user.email}"))
        self.stdout.write(f"Temporary password (shown once): {password}")
        self.stdout.write("They will be asked to choose their own password at first sign-in.")
