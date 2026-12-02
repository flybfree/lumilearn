import csv
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import RestrictedError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.courses.access import course_teacher_required
from apps.courses.models import Course

from .engine import expire_attempt, pool_questions
from .forms import AnswerForms, CategoryForm, QuestionForm, QuizForm, QuizQuestionForms
from .models import Answer, Attempt, Question, QuestionCategory, Quiz
from .response_types import STRUCTURED_TYPES


def bank_search(request, course):
    categories = list(QuestionCategory.objects.filter(course=course))
    by_id = {category.pk: category for category in categories}
    children = defaultdict(list)
    for category in categories:
        children[category.parent_id].append(category.pk)

    def path(category):
        return f"{path(by_id[category.parent_id])} / {category.name}" if category.parent_id else category.name

    labels = sorted(((category.pk, path(category)) for category in categories), key=lambda item: item[1].casefold())
    questions = Question.objects.filter(course=course).select_related("category")
    category = request.GET.get("category", "")
    if category:
        if category == "uncategorized":
            questions = questions.filter(category__isnull=True)
        elif category.isascii() and category.isdecimal() and len(category) <= 18:
            queue = [int(category)]
            category_ids = set()
            while queue:
                category_id = queue.pop()
                if category_id not in category_ids:
                    category_ids.add(category_id)
                    queue.extend(children[category_id])
            questions = questions.filter(category_id__in=category_ids)
        else:
            questions = questions.none()
    query = request.GET.get("q", "").strip()[:100]
    if query:
        questions = questions.filter(Q(name__icontains=query) | Q(text__icontains=query))
    page = Paginator(questions, 50).get_page(request.GET.get("page"))
    return labels, page, category, query


@course_teacher_required
def dashboard(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    labels, page, category, query = bank_search(request, course)
    paths = dict(labels)
    return render(request, "quizzes/dashboard.html", {
        "course": course, "quizzes": Quiz.objects.filter(course=course), "question_page": page, "banks": labels,
        "bank_rows": [(question, paths.get(question.category_id)) for question in page],
        "category": category, "query": query,
    })


@course_teacher_required
def bank_questions(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    labels, page, _, _ = bank_search(request, course)
    paths = dict(labels)
    return JsonResponse({
        "questions": [
            {"id": question.pk, "name": question.name, "type": question.get_question_type_display(),
             "bank": paths.get(question.category_id, "Uncategorized"),
             "mark": str(max(Decimal("0.01"), question.default_mark.quantize(
                 Decimal("0.01"), rounding=ROUND_HALF_UP,
             )))}
            for question in page
        ],
        "page": page.number, "pages": page.paginator.num_pages, "total": page.paginator.count,
    })


@course_teacher_required
@transaction.atomic
def question_editor(request, course_id, pk=None):
    course = get_object_or_404(Course, pk=course_id)
    question = get_object_or_404(
        Question.objects.select_for_update(), pk=pk, course=course,
    ) if pk else Question(course=course)
    data = request.POST if request.method == "POST" else None
    form = QuestionForm(data, instance=question)
    answers = AnswerForms(data, instance=question)
    if form.is_valid():
        kind = form.cleaned_data["question_type"]
        answers.question_type = kind
        if kind == Question.Type.TRUE_FALSE or kind in STRUCTURED_TYPES or answers.is_valid():
            question = form.save()
            if kind == Question.Type.TRUE_FALSE:
                question.answers.all().delete()
                correct = form.cleaned_data["correct_boolean"]
                Answer.objects.bulk_create([
                    Answer(question=question, text=label, fraction=int(label.lower() == correct), position=index)
                    for index, label in enumerate(("True", "False"), start=1)
                ])
            elif kind in STRUCTURED_TYPES:
                question.answers.all().delete()
            else:
                answers.save()
            return redirect("quizzes:dashboard", course_id=course_id)
    return render(request, "quizzes/editor.html", {
        "title": "Edit question" if pk else "New question", "form": form, "formset": answers,
        "group": "Answers", "add_label": "Add answer", "question_editor": True, "course": course,
        "question_id": pk,
    })


@course_teacher_required
@transaction.atomic
def delete_question(request, course_id, pk):
    questions = Question.objects.filter(course_id=course_id)
    if request.method == "POST":
        questions = questions.select_for_update()
    question = get_object_or_404(questions, pk=pk)
    filters = {key: request.GET[key] for key in ("category", "q", "page") if key in request.GET}
    return_url = reverse("quizzes:dashboard", args=[course_id], query=filters)
    quizzes = Quiz.objects.filter(quiz_questions__question=question)
    if request.method == "POST" and not quizzes.exists():
        try:
            question.delete()
        except RestrictedError:
            pass
        else:
            messages.success(request, "Question deleted.")
            return redirect(return_url)
    return render(request, "quizzes/delete_question.html", {
        "question": question, "quizzes": quizzes, "return_url": return_url,
    }, status=409 if request.method == "POST" else 200)


@course_teacher_required
@transaction.atomic
def quiz_editor(request, course_id, pk=None):
    course = get_object_or_404(Course, pk=course_id)
    quiz = get_object_or_404(Quiz.objects.select_for_update(), pk=pk, course=course) if pk else Quiz(course=course)
    data = request.POST if request.method == "POST" else None
    form = QuizForm(data, instance=quiz)
    questions = QuizQuestionForms(data, instance=quiz, queryset=quiz.quiz_questions.select_related("question")
                                  if quiz.pk else None)
    valid_form = form.is_valid()
    valid_questions = questions.is_valid()
    if valid_form and valid_questions:
        fixed_ids = [
            row.cleaned_data["question"].pk for row in questions.forms
            if row.cleaned_data.get("question") and not row.cleaned_data.get("DELETE")
        ]
        if not fixed_ids and not quiz.pool_size:
            form.add_error(None, "Select questions or configure a random draw.")
        elif quiz.pool_size and len(fixed_ids) + quiz.pool_size > 200:
            form.add_error("pool_size", "A quiz can contain up to 200 questions, including fixed and drawn questions.")
        elif quiz.pool_size and pool_questions(quiz, fixed_ids).count() < quiz.pool_size:
            form.add_error("pool_size", "There are too few unused questions in the selected bank.")
        else:
            form.save()
            questions.save()
            return redirect("quizzes:dashboard", course_id=course_id)
    banks, _, _, _ = bank_search(request, course)
    return render(request, "quizzes/editor.html", {
        "title": "Edit quiz" if pk else "New quiz", "form": form, "formset": questions,
        "group": "Quiz questions", "banks": banks, "quiz_editor": True, "course": course,
    })


@course_teacher_required
def category_editor(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = CategoryForm(request.POST if request.method == "POST" else None, instance=QuestionCategory(course=course))
    if form.is_valid():
        form.save()
        return redirect("quizzes:dashboard", course_id=course_id)
    return render(request, "courses/form.html", {
        "title": "New question category", "form": form, "cancel_url": reverse("quizzes:dashboard", args=[course_id]),
    })


def report_attempts(quiz):
    related = quiz.attempts.filter(course_id=quiz.course_id)
    for pk in related.filter(status=Attempt.Status.OPEN, deadline_at__lte=timezone.now()).values_list("pk", flat=True):
        expire_attempt(pk)
    return related.select_related("student", "course")


@course_teacher_required
def attempts(request, course_id, pk):
    quiz = get_object_or_404(Quiz, pk=pk, course_id=course_id)
    return render(request, "quizzes/attempts.html", {"quiz": quiz, "attempts": report_attempts(quiz)})


def spreadsheet_text(value):
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@course_teacher_required
def export_attempts(request, course_id, pk):
    quiz = get_object_or_404(Quiz, pk=pk, course_id=course_id)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="quiz-{quiz.pk}-attempts.csv"'
    writer = csv.writer(response)
    writer.writerow(["Student", "Email", "Course", "Attempt", "Status", "Score", "Maximum", "Seconds", "Started"])
    for attempt in report_attempts(quiz):
        duration = attempt.submitted_at - attempt.started_at if attempt.submitted_at else None
        writer.writerow([
            spreadsheet_text(attempt.student.name), spreadsheet_text(attempt.student.email),
            spreadsheet_text(attempt.course.title), attempt.number, attempt.get_status_display(),
            attempt.score, attempt.max_score, round(duration.total_seconds()) if duration is not None else "",
            attempt.started_at.isoformat(),
        ])
    return response


@course_teacher_required
@require_POST
@transaction.atomic
def delete_attempt(request, course_id, pk, attempt_id):
    quiz = get_object_or_404(Quiz.objects.select_for_update(), pk=pk, course_id=course_id)
    attempt = get_object_or_404(quiz.attempts.select_for_update(), pk=attempt_id, course_id=course_id)
    attempt.delete()
    messages.success(request, "Attempt deleted.")
    return redirect("quizzes:attempts", course_id=course_id, pk=pk)
