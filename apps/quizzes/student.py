from decimal import Decimal
from math import ceil
from string import ascii_uppercase

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.courses.access import is_teacher, managed_courses
from apps.courses.models import ContentBlock

from .assets import asset_urls, insert_assets
from .engine import (
    attempts_for, expire_attempt, expire_if_due, finalize, start_attempt, validate_response,
)
from .models import Attempt, Question, Quiz
from .response_types import CHOICE, NUMBER, matching_option


def visible_quiz_blocks(block_id):
    return ContentBlock.objects.select_related("quiz", "section__course").filter(
        Q(section__parent__isnull=True) | Q(section__parent__is_visible=True),
        pk=block_id, block_type=ContentBlock.Type.QUIZ, is_visible=True,
        section__is_visible=True,
        quiz__course_id=F("section__course_id"),
    )


def get_quiz_block(user, block_id):
    if user.role != User.Role.STUDENT:
        raise PermissionDenied
    return get_object_or_404(visible_quiz_blocks(block_id), section__course__is_published=True,
                            section__course__students=user)


def get_student_attempt(request, block_id, attempt_id, lock=False):
    block = get_quiz_block(request.user, block_id)
    attempts = attempts_for(block.quiz, block.section.course, request.user)
    if lock:
        attempts = attempts.select_for_update()
    return block, get_object_or_404(attempts, pk=attempt_id)


def result_permissions(quiz, attempts):
    if quiz.feedback_mode == Quiz.Feedback.NONE:
        return False, False
    if quiz.feedback_mode == Quiz.Feedback.LAST:
        released = bool(quiz.attempt_limit and len(attempts) >= quiz.attempt_limit) and all(
            attempt.status != Attempt.Status.OPEN for attempt in attempts
        )
        return released, released
    return True, quiz.feedback_mode == Quiz.Feedback.FULL


@login_required
def landing(request, block_id):
    if is_teacher(request.user) and request.GET.get("view") == "student":
        block = get_object_or_404(visible_quiz_blocks(block_id), section__course__in=managed_courses(request.user))
        return render(request, "quizzes/landing.html", {
            "quiz_block": block, "quiz": block.quiz, "course": block.section.course, "student_preview": True,
        })
    block = get_quiz_block(request.user, block_id)
    quiz, course = block.quiz, block.section.course
    related = attempts_for(quiz, course, request.user)
    for pk in related.filter(status=Attempt.Status.OPEN, deadline_at__lte=timezone.now()).values_list("pk", flat=True):
        expire_attempt(pk)
    attempts = list(related)
    active = next((item for item in attempts if item.status == Attempt.Status.OPEN), None)
    finished = [item for item in attempts if item.score is not None]
    score_allowed, _ = result_permissions(quiz, attempts)
    best = max(finished, key=lambda item: item.score / item.max_score, default=None) if score_allowed else None
    counted = (finished[0] if quiz.grading_method == Quiz.Grading.LATEST else best) if best else None
    return render(request, "quizzes/landing.html", {
        "quiz_block": block, "quiz": quiz, "course": course, "attempts": attempts, "active": active,
        "score_allowed": score_allowed, "best": best, "counted": counted,
        "can_start": not quiz.attempt_limit or len(attempts) < quiz.attempt_limit,
    })


@login_required
@require_POST
def start(request, block_id):
    block = get_quiz_block(request.user, block_id)
    attempt, error = start_attempt(block.quiz_id, block.section.course, request.user)
    if error:
        messages.error(request, error)
        return redirect("quizzes:landing", block_id=block.pk)
    return redirect("quizzes:take", block_id=block.pk, attempt_id=attempt.pk)


def answer_letter(index):
    label = ""
    while index >= 0:
        index, remainder = divmod(index, len(ascii_uppercase))
        label = ascii_uppercase[remainder] + label
        index -= 1
    return label


def display_question(item, review=False):
    data = item.question_snapshot
    if "parts" in data:
        return display_structured_question(item, data, review)
    texts = [data["text"], *(answer["text"] for answer in data["answers"])]
    if review:
        texts.extend([data["general_feedback"], *(answer["feedback"] for answer in data["answers"])])
    assets = asset_urls(texts)
    options = []
    for index, answer in enumerate(data["answers"]):
        option = {
            "id": answer["id"], "text": insert_assets(answer["text"], assets),
            "selected": answer["id"] in item.response,
            "letter": answer_letter(index),
        }
        if review:
            option.update(feedback=insert_assets(answer["feedback"], assets), fraction=answer["fraction"])
        options.append(option)
    result = {
        "id": item.pk, "position": item.position, "text": insert_assets(data["text"], assets), "mark": data["mark"],
        "multiple": data["type"] == Question.Type.MULTIPLE, "options": options,
    }
    if review:
        result.update(general_feedback=insert_assets(data["general_feedback"], assets), mark_awarded=item.mark_awarded)
    return result


def display_structured_question(item, data, review):
    texts = [data["text"], *(spec["label"] for spec in data["parts"])]
    if review:
        texts.extend([data["general_feedback"], *(
            answer["feedback"] for spec in data["parts"] for answer in spec["options"]
        )])
    assets = asset_urls(texts)
    parts = []
    for index, spec in enumerate(data["parts"]):
        value = item.response[index] if index < len(item.response) else ""
        part = {
            "label": insert_assets(spec["label"], assets), "value": value,
            "numeric": spec["kind"] == NUMBER,
            "choices": [
                {"id": answer["id"], "value": answer["value"], "selected": answer["id"] == value}
                for answer in spec["options"]
            ] if spec["kind"] == CHOICE else [],
        }
        if review:
            selected = matching_option(spec, value.strip())
            part["value"] = selected["value"] if selected and part["choices"] else value
            part["feedback"] = insert_assets(selected["feedback"], assets) if selected else ""
            part["accepted"] = [answer["value"] for answer in spec["options"] if Decimal(answer["fraction"]) > 0]
        parts.append(part)
    return {
        "id": item.pk, "position": item.position, "text": insert_assets(data["text"], assets),
        "mark": data["mark"], "parts": parts, "mark_awarded": item.mark_awarded if review else None,
        "general_feedback": insert_assets(data["general_feedback"], assets) if review else "",
    }


def page_count(attempt):
    return max(1, ceil(attempt.questions.count() / attempt.questions_per_page))


def page_questions(attempt, page):
    first = (page - 1) * attempt.questions_per_page
    return attempt.questions.filter(position__gt=first, position__lte=first + attempt.questions_per_page)


@login_required
@never_cache
def take(request, block_id, attempt_id):
    block, attempt = get_student_attempt(request, block_id, attempt_id)
    if attempt.status == Attempt.Status.OPEN and attempt.deadline_at and attempt.deadline_at <= timezone.now():
        attempt = expire_attempt(attempt.pk)
        if not attempt:
            raise Http404
    if attempt.status != Attempt.Status.OPEN:
        return redirect("quizzes:review", block_id=block_id, attempt_id=attempt.pk)

    total = page_count(attempt)
    sequential = attempt.navigation == Quiz.Navigation.SEQUENTIAL
    try:
        page = attempt.current_page if sequential else int(request.GET.get("page", "1"))
    except ValueError:
        raise Http404
    if not 1 <= page <= total:
        raise Http404
    return render(request, "quizzes/take.html", {
        "quiz_block": block, "attempt": attempt, "quiz": block.quiz,
        "questions": [display_question(item) for item in page_questions(attempt, page)],
        "page": page, "total_pages": total, "pages": range(1, total + 1), "sequential": sequential,
        "seconds_remaining": max(0, ceil((attempt.deadline_at - timezone.now()).total_seconds()))
        if attempt.deadline_at else None,
    })


@login_required
@require_POST
@transaction.atomic
def autosave(request, block_id, attempt_id):
    _, attempt = get_student_attempt(request, block_id, attempt_id, lock=True)
    expire_if_due(attempt, timezone.now())
    if attempt.status != Attempt.Status.OPEN:
        return JsonResponse({"error": "This attempt has ended."}, status=409)
    try:
        question_id = int(request.POST.get("question", ""))
        if not 0 < question_id < 2**63:
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "Invalid question."}, status=400)
    items = attempt.questions.all()
    if attempt.navigation == Quiz.Navigation.SEQUENTIAL:
        items = page_questions(attempt, attempt.current_page)
    item = get_object_or_404(items, pk=question_id)
    response = request.POST.getlist("answer")
    try:
        validate_response(item.question_snapshot, response)
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    item.response = response
    item.save(update_fields=["response"])
    return JsonResponse({"saved": True})


@login_required
@require_POST
@transaction.atomic
def save_page(request, block_id, attempt_id):
    _, attempt = get_student_attempt(request, block_id, attempt_id, lock=True)
    now = timezone.now()
    expire_if_due(attempt, now)
    if attempt.status != Attempt.Status.OPEN:
        return redirect("quizzes:review", block_id=block_id, attempt_id=attempt_id)
    total = page_count(attempt)
    sequential = attempt.navigation == Quiz.Navigation.SEQUENTIAL
    try:
        page = int(request.POST.get("page", ""))
    except ValueError:
        return HttpResponseBadRequest("Invalid quiz page.")
    if not 1 <= page <= total or (sequential and page != attempt.current_page):
        return HttpResponseBadRequest("This quiz page is no longer available.")
    intent = request.POST.get("intent", "save")
    if intent == "submit" and sequential and page != total:
        return HttpResponseBadRequest("Complete the remaining pages before submitting.")
    is_page_change = intent.startswith("page-")
    if is_page_change:
        try:
            target = int(intent.removeprefix("page-"))
        except ValueError:
            return HttpResponseBadRequest("Invalid quiz page.")
        if not 1 <= target <= total or (sequential and target != page + 1):
            return HttpResponseBadRequest("This quiz page is unavailable.")
    elif intent not in {"save", "submit"}:
        return HttpResponseBadRequest("Invalid quiz action.")

    items = list(page_questions(attempt, page))
    try:
        for item in items:
            response = request.POST.getlist(f"answer-{item.pk}")
            item.response = [] if response == [""] and "parts" not in item.question_snapshot else response
            validate_response(item.question_snapshot, item.response)
    except ValidationError as error:
        return HttpResponseBadRequest(error.messages[0])
    attempt.questions.bulk_update(items, ["response"])
    if intent == "submit":
        finalize(attempt, Attempt.Status.SUBMITTED, now)
        return redirect("quizzes:review", block_id=block_id, attempt_id=attempt_id)
    if is_page_change and sequential:
        attempt.current_page = target
        attempt.save(update_fields=["current_page"])
    response = redirect("quizzes:take", block_id=block_id, attempt_id=attempt_id)
    response["Location"] += f"?page={target if is_page_change else page}"
    return response


@login_required
@never_cache
def review(request, attempt_id, block_id=None, course_id=None):
    if block_id is None:
        if request.user.role != User.Role.TEACHER:
            raise PermissionDenied
        attempt = get_object_or_404(
            Attempt.objects.select_related("quiz", "student", "course"),
            pk=attempt_id, course_id=course_id, quiz__course_id=course_id,
            course__in=managed_courses(request.user),
        )
        score_allowed, full = True, True
    else:
        block, attempt = get_student_attempt(request, block_id, attempt_id)
        related = attempts_for(attempt.quiz, attempt.course, request.user)
        for pk in related.filter(status=Attempt.Status.OPEN, deadline_at__lte=timezone.now()).values_list("pk", flat=True):
            expire_attempt(pk)
        attempt.refresh_from_db()
        if attempt.status == Attempt.Status.OPEN:
            return redirect("quizzes:take", block_id=block_id, attempt_id=attempt_id)
        score_allowed, full = result_permissions(attempt.quiz, list(related))

    return render(request, "quizzes/review.html", {
        "attempt": attempt, "block_id": block_id, "score_allowed": score_allowed,
        "questions": [display_question(item, review=True) for item in attempt.questions.all()]
        if full and attempt.status != Attempt.Status.OPEN else [],
    })
