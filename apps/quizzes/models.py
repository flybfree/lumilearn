from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.courses.models import sanitize_text


class QuestionCategory(models.Model):
    course = models.ForeignKey("courses.Course", null=True, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    import_filename = models.CharField(max_length=255, blank=True, default="", editable=False)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name_plural = "question categories"
        constraints = [
            models.UniqueConstraint(fields=["course", "name"], condition=models.Q(parent__isnull=True),
                                    name="unique_course_root_category"),
            models.UniqueConstraint(fields=["course", "parent", "name"], name="unique_course_nested_category"),
            models.UniqueConstraint(fields=["course", "import_filename"], condition=~models.Q(import_filename=""),
                                    name="unique_imported_bank_filename"),
        ]

    def clean(self):
        super().clean()
        if self.parent_id and self.parent.course_id != self.course_id:
            raise ValidationError({"parent": "Choose a parent category from this course."})

    def __str__(self):
        return self.name


class Question(models.Model):
    class Type(models.TextChoices):
        SINGLE = "single", "Multiple choice (one answer)"
        MULTIPLE = "multiple", "Multiple choice (multiple answers)"
        TRUE_FALSE = "truefalse", "True/false"
        SHORT_ANSWER = "shortanswer", "Short answer"
        NUMERICAL = "numerical", "Numerical"
        MATCHING = "matching", "Matching"
        CLOZE = "cloze", "Cloze (fill in the blanks)"

    course = models.ForeignKey("courses.Course", null=True, on_delete=models.CASCADE)
    category = models.ForeignKey(QuestionCategory, null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=200)
    question_type = models.CharField(max_length=11, choices=Type.choices)
    text = models.TextField()
    general_feedback = models.TextField(blank=True)
    shuffle_answers = models.BooleanField(default=True)
    default_mark = models.DecimalField(max_digits=12, decimal_places=7, default=1,
                                       validators=[MinValueValidator(0), MaxValueValidator(Decimal("99999.99"))])
    penalty = models.DecimalField(max_digits=8, decimal_places=7, default=0,
                                  validators=[MinValueValidator(0), MaxValueValidator(1)])
    response_spec = models.JSONField(default=list, blank=True)
    cloze_source = models.TextField(blank=True)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.category_id and self.category.course_id != self.course_id:
            raise ValidationError({"category": "Choose a category from this course."})

    def save(self, *args, **kwargs):
        self.text = sanitize_text(self.text)
        self.general_feedback = sanitize_text(self.general_feedback)
        super().save(*args, **kwargs)


class Answer(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="answers")
    text = models.TextField()
    fraction = models.DecimalField(
        max_digits=8, decimal_places=7, validators=[MinValueValidator(-1), MaxValueValidator(1)],
    )
    feedback = models.TextField(blank=True)
    position = models.PositiveIntegerField(default=0)
    keep_in_place = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "pk"]

    def save(self, *args, **kwargs):
        self.text = sanitize_text(self.text)
        self.feedback = sanitize_text(self.feedback)
        super().save(*args, **kwargs)


class QuestionAsset(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    mime_type = models.CharField(max_length=32)
    data = models.BinaryField()


class Quiz(models.Model):
    class Navigation(models.TextChoices):
        FREE = "free", "Free"
        SEQUENTIAL = "sequential", "Sequential"

    class Shuffle(models.TextChoices):
        QUESTION = "question", "Use question setting"
        ALWAYS = "always", "Always"
        NEVER = "never", "Never"

    class Feedback(models.TextChoices):
        NONE = "none", "No feedback"
        SCORE = "score", "Score only"
        FULL = "full", "Full review"
        LAST = "last", "Full review after last attempt"

    class Grading(models.TextChoices):
        BEST = "best", "Best attempt"
        LATEST = "latest", "Latest attempt"

    course = models.ForeignKey("courses.Course", null=True, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    time_limit_minutes = models.PositiveSmallIntegerField(default=0, help_text="0 allows unlimited time.")
    attempt_limit = models.PositiveSmallIntegerField(default=1, help_text="0 allows unlimited attempts.")
    questions_per_page = models.PositiveSmallIntegerField(default=10, validators=[MinValueValidator(1)])
    navigation = models.CharField(max_length=10, choices=Navigation.choices, default=Navigation.FREE)
    shuffle_questions = models.BooleanField(default=False)
    shuffle_answers = models.CharField(max_length=8, choices=Shuffle.choices, default=Shuffle.QUESTION)
    feedback_mode = models.CharField(max_length=5, choices=Feedback.choices, default=Feedback.SCORE)
    grading_method = models.CharField(max_length=6, choices=Grading.choices, default=Grading.BEST)
    pool_category = models.ForeignKey(QuestionCategory, null=True, blank=True, on_delete=models.SET_NULL)
    pool_size = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(200)])
    pool_mark = models.DecimalField(
        max_digits=7, decimal_places=2, default=1, validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        ordering = ["title", "pk"]

    def __str__(self):
        return self.title


class QuizQuestion(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="quiz_questions")
    question = models.ForeignKey(Question, on_delete=models.RESTRICT)
    position = models.PositiveIntegerField(default=0)
    mark = models.DecimalField(
        max_digits=7, decimal_places=2, default=1, validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        ordering = ["position", "pk"]
        constraints = [models.UniqueConstraint(fields=["quiz", "question"], name="unique_quiz_question")]

    def clean(self):
        super().clean()
        if self.quiz_id and self.question_id and self.quiz.course_id != self.question.course_id:
            raise ValidationError({"question": "Choose a question from this course."})


class Attempt(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "In progress"
        SUBMITTED = "submitted", "Submitted"
        EXPIRED = "expired", "Expired"

    quiz = models.ForeignKey(Quiz, on_delete=models.RESTRICT, related_name="attempts")
    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quiz_attempts")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.OPEN)
    started_at = models.DateTimeField()
    deadline_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    score = models.DecimalField(max_digits=14, decimal_places=4, null=True)
    max_score = models.DecimalField(max_digits=14, decimal_places=2)
    shuffle_seed = models.PositiveBigIntegerField()
    questions_per_page = models.PositiveSmallIntegerField()
    navigation = models.CharField(max_length=10, choices=Quiz.Navigation.choices)
    current_page = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-started_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["quiz", "course", "student", "number"], name="unique_quiz_attempt_number"),
            models.UniqueConstraint(
                fields=["quiz", "course", "student"], condition=models.Q(status="open"), name="one_open_quiz_attempt",
            ),
        ]

    @property
    def elapsed(self):
        return self.submitted_at - self.started_at if self.submitted_at else None


class QuestionAttempt(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="questions")
    position = models.PositiveIntegerField()
    question_snapshot = models.JSONField()
    response = models.JSONField(default=list, blank=True)
    fraction_awarded = models.DecimalField(max_digits=8, decimal_places=7, null=True)
    mark_awarded = models.DecimalField(max_digits=11, decimal_places=4, null=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["attempt", "position"], name="unique_attempt_question_position"),
        ]
