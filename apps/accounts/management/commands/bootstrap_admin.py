from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User


ADMIN_EMAIL = "admin@lumilearn.test"


class Command(BaseCommand):
    help = "Create the initial LumiLearn administrator and require a password change."

    @transaction.atomic
    def handle(self, *args, **options):
        admin, created = User.objects.get_or_create(email=ADMIN_EMAIL, defaults={
            "name": "LumiLearn Administrator", "role": User.Role.TEACHER, "is_staff": True,
            "is_superuser": True, "is_active": True, "email_verified_at": timezone.now(),
            "must_change_password": True,
        })
        if created:
            admin.set_password("lumilearn")
            admin.save(update_fields=["password"])
            self.stdout.write(f"Initial administrator created: {ADMIN_EMAIL}")
        elif not admin.is_superuser:
            raise CommandError(f"{ADMIN_EMAIL} is already used by a non-administrator.")
        else:
            self.stdout.write(f"Administrator already exists: {ADMIN_EMAIL}")
