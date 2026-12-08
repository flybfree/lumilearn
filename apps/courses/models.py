from uuid import uuid4

import nh3
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models


def sanitize_text(html):
    return nh3.clean(html, link_rel="noopener noreferrer")


def attachment_path(instance, filename):
    return f"attachments/{uuid4().hex}/{filename}"


class Course(models.Model):
    title = models.CharField(max_length=200)
    course_code = models.CharField("course ID", max_length=64, blank=True)
    term = models.CharField(max_length=64, blank=True)
    section_code = models.CharField("section ID", max_length=64, blank=True)
    is_published = models.BooleanField(default=False)
    students = models.ManyToManyField(
        settings.AUTH_USER_MODEL, through="Enrolment", related_name="enrolled_courses",
    )
    teachers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="teaching_courses")

    class Meta:
        ordering = ["title", "pk"]

    def __str__(self):
        return self.title


class LessonPlanDraft(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    days = models.JSONField()
    repeats = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class Enrolment(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["course", "student"], name="unique_course_student"),
        ]


class Section(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="sections")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="subsections")
    title = models.CharField(max_length=200)
    is_visible = models.BooleanField(default=True)
    position = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["position", "pk"]

    def clean(self):
        super().clean()
        if self.parent_id and (self.parent.course_id != self.course_id or self.parent.parent_id or self.parent_id == self.pk):
            raise ValidationError({"parent": "Choose a top-level section in this course."})


class ContentBlock(models.Model):
    class Type(models.TextChoices):
        TEXT = "text", "Text"
        VIDEO = "video", "YouTube video"
        FILE = "file", "File"
        QUIZ = "quiz", "Quiz"

    class QuizHeading(models.IntegerChoices):
        LEVEL_1 = 3, "Outline level 1 (largest)"
        LEVEL_2 = 4, "Outline level 2"
        LEVEL_3 = 5, "Outline level 3"
        LEVEL_4 = 6, "Outline level 4 (smallest)"

    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="blocks")
    block_type = models.CharField(max_length=5, choices=Type.choices)
    position = models.PositiveIntegerField(default=0, editable=False)
    is_visible = models.BooleanField(default=True)
    text = models.TextField(blank=True)
    video_id = models.CharField(
        max_length=11, blank=True,
        validators=[RegexValidator(r"\A[A-Za-z0-9_-]{11}\Z", "Enter a valid YouTube video ID.")],
    )
    start_seconds = models.PositiveIntegerField(default=0, blank=True)
    caption = models.CharField(max_length=250, blank=True)
    attachment = models.FileField(upload_to=attachment_path, blank=True)
    quiz = models.ForeignKey("quizzes.Quiz", null=True, blank=True, on_delete=models.RESTRICT)
    quiz_heading_level = models.PositiveSmallIntegerField(
        "quiz heading level", choices=QuizHeading.choices, default=QuizHeading.LEVEL_1,
    )

    class Meta:
        ordering = ["position", "pk"]

    def clean(self):
        super().clean()
        self.start_seconds = self.start_seconds or 0
        if self.block_type == self.Type.TEXT:
            self.text = sanitize_text(self.text)
            if not self.text.strip():
                raise ValidationError({"text": "Enter some text."})
        elif self.block_type == self.Type.VIDEO and not self.video_id:
            raise ValidationError({"video_id": "Enter a YouTube video ID."})
        elif self.block_type == self.Type.FILE:
            if not self.attachment:
                raise ValidationError({"attachment": "Choose a file."})
            if not self.attachment._committed and self.attachment.size > settings.COURSE_UPLOAD_MAX_BYTES:
                raise ValidationError({"attachment": "This file exceeds the upload limit."})
        elif self.block_type == self.Type.QUIZ:
            if not self.quiz_id:
                raise ValidationError({"quiz": "Choose a quiz."})
            if self.quiz.course_id != self.section.course_id:
                raise ValidationError({"quiz": "Choose a quiz from this course."})

    def save(self, *args, **kwargs):
        if self.block_type == self.Type.TEXT:
            self.text = sanitize_text(self.text)
        super().save(*args, **kwargs)

    @property
    def filename(self):
        return self.attachment.name.rsplit("/", 1)[-1]

    @property
    def renderer(self):
        return BLOCK_RENDERERS[self.block_type]

    @property
    def quiz_heading_tag(self):
        level = self.quiz_heading_level
        if level not in self.QuizHeading.values:
            level = self.QuizHeading.LEVEL_1
        return f"h{level}"


BLOCK_RENDERERS = {
    ContentBlock.Type.TEXT: "courses/blocks/text.html",
    ContentBlock.Type.VIDEO: "courses/blocks/video.html",
    ContentBlock.Type.FILE: "courses/blocks/file.html",
    ContentBlock.Type.QUIZ: "courses/blocks/quiz.html",
}
