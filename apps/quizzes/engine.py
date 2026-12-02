from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
import random
import secrets

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.courses.models import sanitize_text

from .models import Attempt, Question, QuestionAttempt, Quiz, QuizQuestion
from .response_types import CHOICE, NUMBER, STRUCTURED_TYPES, matching_option, number_value


def snapshot(entry, rng, answer_setting):
    question = entry.question
    should_shuffle = answer_setting == Quiz.Shuffle.ALWAYS or (
        answer_setting == Quiz.Shuffle.QUESTION and question.shuffle_answers
    )
    if question.question_type in STRUCTURED_TYPES:
        parts = []
        shared_order = None
        for spec in question.response_spec:
            options = [
                {**item, "id": str(index)} for index, item in enumerate(spec["options"], start=1)
            ]
            if spec["kind"] == CHOICE and should_shuffle and (
                answer_setting == Quiz.Shuffle.ALWAYS or spec.get("shuffle", True)
            ):
                if question.question_type == Question.Type.MATCHING:
                    if shared_order is None:
                        shared_order = list(range(len(options)))
                        rng.shuffle(shared_order)
                    options = [options[index] for index in shared_order]
                else:
                    rng.shuffle(options)
            parts.append({**spec, "options": options})
        return {
            "type": question.question_type, "text": sanitize_text(question.text),
            "general_feedback": sanitize_text(question.general_feedback), "mark": str(entry.mark),
            "parts": parts,
        }
    answers = list(question.answers.all())
    if question.question_type == Question.Type.TRUE_FALSE:
        answers.sort(key=lambda answer: answer.text.casefold() != "true")
    elif should_shuffle:
        indices = [index for index, answer in enumerate(answers) if not answer.keep_in_place]
        movable = [answers[index] for index in indices]
        rng.shuffle(movable)
        for index, answer in zip(indices, movable):
            answers[index] = answer
    return {
        "type": question.question_type,
        "text": sanitize_text(question.text),
        "general_feedback": sanitize_text(question.general_feedback),
        "mark": str(entry.mark),
        "answers": [
            {
                "id": str(answer.pk), "text": sanitize_text(answer.text),
                "feedback": sanitize_text(answer.feedback), "fraction": str(answer.fraction),
            } for answer in answers
        ],
    }


def validate_response(snapshot_data, response):
    if "parts" in snapshot_data:
        parts = snapshot_data["parts"]
        if len(response) != len(parts):
            raise ValidationError("Enter one response per blank or matching prompt.")
        for spec, value in zip(parts, response):
            if len(value) > 500:
                raise ValidationError("Keep each answer to 500 characters or fewer.")
            if value and spec["kind"] == CHOICE and not any(item["id"] == value for item in spec["options"]):
                raise ValidationError("Choose an option from this question.")
            if value.strip() and spec["kind"] == NUMBER and number_value(value.strip()) is None:
                raise ValidationError("Enter a valid number.")
        return
    if snapshot_data["type"] != Question.Type.MULTIPLE and len(response) > 1:
        raise ValidationError("Choose at most one answer.")
    allowed = {answer["id"] for answer in snapshot_data["answers"]}
    if len(set(response)) != len(response) or not allowed.issuperset(response):
        raise ValidationError("Choose answers from this question.")


def grade(snapshot_data, response):
    if "parts" in snapshot_data:
        parts = snapshot_data["parts"]
        score = Decimal(0)
        for spec, value in zip(parts, response):
            if item := matching_option(spec, value.strip()):
                score += Decimal(item["fraction"]) * spec["weight"]
        return max(Decimal(0), min(Decimal(1), score / sum(spec["weight"] for spec in parts)))
    fractions = [(answer["id"], Decimal(answer["fraction"])) for answer in snapshot_data["answers"]]
    fraction = sum((credit for answer_id, credit in fractions if answer_id in response), Decimal(0))
    if snapshot_data["type"] == Question.Type.MULTIPLE and Decimal("0.9999") <= fraction < 1:
        fully_correct = all(
            (credit <= 0 or answer_id in response) and (credit >= 0 or answer_id not in response)
            for answer_id, credit in fractions
        )
        if fully_correct:
            return Decimal(1)
    return max(Decimal(0), min(Decimal(1), fraction))


def finalize(attempt, status, now):
    if attempt.status != Attempt.Status.OPEN:
        return
    questions = list(attempt.questions.all())
    for question in questions:
        question.fraction_awarded = grade(question.question_snapshot, question.response)
        question.mark_awarded = (
            Decimal(question.question_snapshot["mark"]) * question.fraction_awarded
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    attempt.questions.bulk_update(questions, ["fraction_awarded", "mark_awarded"])
    attempt.score = sum(question.mark_awarded for question in questions)
    attempt.status = status
    attempt.submitted_at = attempt.deadline_at if status == Attempt.Status.EXPIRED else now
    attempt.save(update_fields=["score", "status", "submitted_at"])


def expire_if_due(attempt, now):
    if attempt.deadline_at and attempt.deadline_at <= now:
        finalize(attempt, Attempt.Status.EXPIRED, now)


def attempts_for(quiz, course, student):
    return Attempt.objects.filter(quiz=quiz, course=course, student=student)


def pool_questions(quiz, fixed_ids):
    categories = list(quiz.course.questioncategory_set.values_list("pk", "parent_id"))
    eligible = {quiz.pool_category_id}
    while True:
        descendants = {pk for pk, parent_id in categories if parent_id in eligible}
        if descendants.issubset(eligible):
            break
        eligible.update(descendants)
    return Question.objects.filter(course_id=quiz.course_id, category_id__in=eligible).exclude(pk__in=fixed_ids)


@transaction.atomic
def expire_attempt(attempt_id):
    attempt = Attempt.objects.select_for_update().filter(pk=attempt_id).first()
    if attempt:
        expire_if_due(attempt, timezone.now())
    return attempt


@transaction.atomic
def start_attempt(quiz_id, course, student):
    quiz = Quiz.objects.select_for_update().get(pk=quiz_id, course=course)
    attempts = attempts_for(quiz, course, student)
    active = attempts.select_for_update().filter(status=Attempt.Status.OPEN).first()
    now = timezone.now()
    if active:
        expire_if_due(active, now)
        if active.status == Attempt.Status.OPEN:
            return active, None
    if quiz.attempt_limit and attempts.count() >= quiz.attempt_limit:
        return None, "You have used all available attempts."

    seed = secrets.randbits(63)
    rng = random.Random(seed)
    entries = list(quiz.quiz_questions.all())
    if quiz.pool_size:
        if not quiz.pool_category_id:
            return None, "This quiz needs a question bank for its random draw."
        candidates = list(pool_questions(quiz, [entry.question_id for entry in entries])
                          .order_by("pk").values_list("pk", flat=True))
        if len(candidates) < quiz.pool_size:
            return None, "This quiz's question bank no longer has enough questions for the random draw."
        entries.extend(
            QuizQuestion(question_id=pk, mark=quiz.pool_mark) for pk in rng.sample(candidates, quiz.pool_size)
        )
    questions = Question.objects.select_for_update().filter(
        pk__in=[entry.question_id for entry in entries], course=course,
    ).order_by("pk").prefetch_related("answers")
    by_id = {question.pk: question for question in questions}
    for entry in entries:
        question = by_id.get(entry.question_id)
        if not question or not (question.response_spec if question.question_type in STRUCTURED_TYPES
                                else question.answers.all()):
            return None, "This quiz is missing questions or answers."
        entry.question = question
    if not entries:
        return None, "This quiz is missing questions or answers."
    if quiz.shuffle_questions:
        rng.shuffle(entries)
    deadline = now + timedelta(minutes=quiz.time_limit_minutes) if quiz.time_limit_minutes else None
    attempt = attempts.create(
        quiz=quiz, course=course, student=student, started_at=now, deadline_at=deadline,
        number=(attempts.aggregate(highest=Max("number"))["highest"] or 0) + 1,
        max_score=sum(entry.mark for entry in entries), shuffle_seed=seed,
        questions_per_page=quiz.questions_per_page, navigation=quiz.navigation,
    )
    QuestionAttempt.objects.bulk_create([
        QuestionAttempt(attempt=attempt, position=position, question_snapshot=snapshot(entry, rng, quiz.shuffle_answers))
        for position, entry in enumerate(entries, start=1)
    ])
    return attempt, None
