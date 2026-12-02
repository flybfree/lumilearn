from django.apps import AppConfig
from django.db import transaction
from django.db.models.signals import post_delete


def delete_attachment(sender, instance, using, **kwargs):
    if instance.attachment:
        attachment = instance.attachment
        transaction.on_commit(lambda: attachment.storage.delete(attachment.name), using=using, robust=True)


class CoursesConfig(AppConfig):
    name = "apps.courses"

    def ready(self):
        from .models import ContentBlock

        post_delete.connect(delete_attachment, sender=ContentBlock, dispatch_uid="courses.delete_attachment")
