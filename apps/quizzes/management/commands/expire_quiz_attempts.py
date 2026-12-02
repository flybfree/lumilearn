from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.quizzes.engine import expire_attempt
from apps.quizzes.models import Attempt


class Command(BaseCommand):
    help = "Grade and close quiz attempts whose deadlines have passed."

    def handle(self, *args, **options):
        due = Attempt.objects.filter(status=Attempt.Status.OPEN, deadline_at__lte=timezone.now())
        count = 0
        for pk in list(due.values_list("pk", flat=True)):
            attempt = expire_attempt(pk)
            if attempt and attempt.status == Attempt.Status.EXPIRED:
                count += 1
        self.stdout.write(f"Expired attempts: {count}")
