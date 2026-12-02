from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import ContentBlock, Course, Section
from apps.quizzes.models import Answer, Attempt, Question, Quiz, QuizQuestion


pytestmark = pytest.mark.django_db


@pytest.fixture
def quiz_course(client):
    course = Course.objects.create(title="Networking", is_published=True)
    section = Section.objects.create(course=course, title="Quiz section")
    quiz = Quiz.objects.create(course=course, title="Network quiz", attempt_limit=2, questions_per_page=1,
                              navigation=Quiz.Navigation.SEQUENTIAL, feedback_mode=Quiz.Feedback.LAST)
    block = ContentBlock.objects.create(section=section, block_type=ContentBlock.Type.QUIZ, quiz=quiz)
    student = User.objects.create_user("student@example.com", "Student", is_active=True)
    course.students.add(student)
    multiple = Question.objects.create(course=course, name="Multiple", text="Choose the options", question_type=Question.Type.MULTIPLE)
    correct = Answer.objects.create(question=multiple, text="Correct example", fraction=Decimal("0.5"))
    Answer.objects.create(question=multiple, text="Another correct example", fraction=Decimal("0.5"))
    Answer.objects.create(question=multiple, text="Included distractor", fraction=-1, keep_in_place=True)
    QuizQuestion.objects.create(quiz=quiz, question=multiple, mark=4, position=1)
    truefalse = Question.objects.create(course=course, name="TF", text="True or false?", question_type=Question.Type.TRUE_FALSE)
    Answer.objects.create(question=truefalse, text="False", fraction=0, position=1)
    Answer.objects.create(question=truefalse, text="True", fraction=1, position=2, feedback="Hidden feedback")
    QuizQuestion.objects.create(quiz=quiz, question=truefalse, mark=2, position=2)
    client.force_login(student)
    return block, student, multiple, correct


def start(client, block):
    return client.post(reverse("quizzes:start", args=[block.pk]))


def test_sequential_attempt_snapshots_grading_and_feedback(client, quiz_course):
    block, student, multiple, correct = quiz_course
    response = start(client, block)
    attempt = Attempt.objects.get()
    take_url = reverse("quizzes:take", args=[block.pk, attempt.pk])
    save_url = reverse("quizzes:save_page", args=[block.pk, attempt.pk])
    auto_url = reverse("quizzes:autosave", args=[block.pk, attempt.pk])
    assert response.url == take_url
    assert start(client, block).url == take_url
    first, second = attempt.questions.all()
    assert [option["text"] for option in second.question_snapshot["answers"]] == ["True", "False"]
    assert first.question_snapshot["answers"][-1]["text"] == "Included distractor"

    page = client.get(take_url + "?page=2").content
    assert b"Choose the options" in page
    assert b"Hidden feedback" not in page
    assert b"fraction" not in page
    assert client.post(auto_url, {"question": second.pk}).status_code == 404
    assert client.post(auto_url, {"question": first.pk, "answer": ["999999"]}).status_code == 400
    assert client.post(auto_url, {"question": first.pk, "answer": [correct.pk]}).json() == {"saved": True}
    assert b"checked" in client.get(take_url).content
    assert client.post(save_url, {"page": 1, "intent": "submit"}).status_code == 400
    assert client.post(save_url, {
        "page": 1, "intent": "page-2", f"answer-{first.pk}": [correct.pk],
    }).status_code == 302
    assert client.post(auto_url, {"question": first.pk}).status_code == 404

    multiple.text = "Edited after the attempt started"
    multiple.save()
    correct.fraction = 0
    correct.save()
    true_id = second.question_snapshot["answers"][0]["id"]
    assert client.post(auto_url, {"question": second.pk, "answer": [true_id, true_id]}).status_code == 400
    submit = client.post(save_url, {"page": 2, "intent": "submit", f"answer-{second.pk}": true_id})
    review = client.get(submit.url)
    assert b"Hidden feedback" not in review.content
    assert b"Score" not in review.content
    attempt.refresh_from_db()
    assert (attempt.status, attempt.score, attempt.max_score) == (Attempt.Status.SUBMITTED, 4, 6)

    second_url = start(client, block).url
    new_attempt = Attempt.objects.get(number=2)
    assert second_url != take_url
    new_save = reverse("quizzes:save_page", args=[block.pk, new_attempt.pk])
    client.post(new_save, {"page": 1, "intent": "page-2"})
    client.post(new_save, {"page": 2, "intent": "submit"})
    review = client.get(submit.url).content
    assert b"Choose the options" in review and b"Hidden feedback" in review
    assert b"Edited after the attempt started" not in review
    assert start(client, block).url == reverse("quizzes:landing", args=[block.pk])


def test_deadline_rejects_save_and_command_grades_other_attempts(client, quiz_course):
    block, student, _, correct = quiz_course
    block.quiz.time_limit_minutes = 1
    block.quiz.save()
    started = timezone.now()
    with patch("apps.quizzes.engine.timezone.now", return_value=started):
        start(client, block)
    attempt = Attempt.objects.get()
    question = attempt.questions.first()
    endpoint = reverse("quizzes:autosave", args=[block.pk, attempt.pk])
    assert client.post(endpoint, {"question": question.pk, "answer": [correct.pk]}).status_code == 200
    with patch("apps.quizzes.student.timezone.now", return_value=attempt.deadline_at):
        assert client.post(endpoint, {"question": question.pk}).status_code == 409
    attempt.refresh_from_db()
    assert attempt.status == Attempt.Status.EXPIRED
    assert attempt.score == 2
    assert attempt.submitted_at == attempt.deadline_at

    start(client, block)
    new_attempt = Attempt.objects.get(number=2)
    with patch("apps.quizzes.engine.timezone.now", return_value=new_attempt.deadline_at):
        call_command("expire_quiz_attempts")
    new_attempt.refresh_from_db()
    assert new_attempt.status == Attempt.Status.EXPIRED
    assert new_attempt.score == 0


def test_teacher_authors_quiz_and_attaches_it_to_course(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    course = Course.objects.create(title="Course", is_published=True)
    question_url = reverse("quizzes:question_create", args=[course.pk])
    assert client.get(question_url).status_code == 200
    response = client.post(question_url, {
        "name": "True/false authoring", "question_type": Question.Type.TRUE_FALSE,
        "text": "<b>Is this true?</b>", "correct_boolean": "false",
    })
    assert response.status_code == 302
    question = Question.objects.get()
    assert list(question.answers.values_list("text", "fraction")) == [("True", 0), ("False", 1)]
    quiz_url = reverse("quizzes:create", args=[course.pk])
    data = {
        "title": "Teacher quiz", "time_limit_minutes": 0, "attempt_limit": 1, "questions_per_page": 10,
        "navigation": Quiz.Navigation.FREE, "shuffle_answers": Quiz.Shuffle.QUESTION,
        "feedback_mode": Quiz.Feedback.FULL, "grading_method": Quiz.Grading.BEST,
        "quiz_questions-TOTAL_FORMS": 1, "quiz_questions-INITIAL_FORMS": 0,
        "quiz_questions-0-question": question.pk, "quiz_questions-0-position": 1, "quiz_questions-0-mark": "2",
    }
    assert client.post(quiz_url, data).status_code == 302
    quiz = Quiz.objects.get(title="Teacher quiz", course=course)
    section = Section.objects.create(course=course, title="Section")
    link = reverse("courses:block_create", args=[course.pk, section.pk, "quiz"])
    assert client.post(link, {"quiz": quiz.pk, "is_visible": True}).status_code == 302
    block = section.blocks.get()
    assert block.quiz_id == quiz.pk
    detail = reverse("courses:detail", args=[course.pk])
    assert b'<h3 class="quiz-heading">' in client.get(detail).content
    edit = reverse("courses:block_edit", args=[course.pk, section.pk, block.pk])
    assert client.post(edit, {
        "quiz": quiz.pk, "is_visible": True, "quiz_heading_level": 5,
    }).status_code == 302
    assert b'<h5 class="quiz-heading">' in client.get(detail).content


def test_access_and_teacher_report_csv_and_retry(client, quiz_course):
    block, student, _, _ = quiz_course
    take_url = start(client, block).url
    attempt = Attempt.objects.get()
    outsider = User.objects.create_user("outsider@example.com", "Outsider", is_active=True)
    block.section.course.students.add(outsider)
    client.force_login(outsider)
    assert client.get(take_url).status_code == 404
    block.is_visible = False
    block.save()
    assert client.get(reverse("quizzes:landing", args=[block.pk])).status_code == 404
    assert client.get(reverse("quizzes:attempts", args=[block.section.course_id, block.quiz_id])).status_code == 403
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    assert client.get(reverse("quizzes:attempts", args=[block.section.course_id, block.quiz_id])).status_code == 200
    response = client.get(reverse("quizzes:attempts_csv", args=[block.section.course_id, block.quiz_id]))
    assert b"student@example.com" in response.content
    assert client.get(reverse("quizzes:teacher_review", args=[block.section.course_id, attempt.pk])).status_code == 200
    assert client.post(reverse("quizzes:delete_attempt", args=[block.section.course_id, block.quiz_id, attempt.pk])).status_code == 302
    assert not Attempt.objects.exists()


def test_quiz_selection_and_course_deletion_are_scoped(client, quiz_course):
    block, _, question, _ = quiz_course
    course = block.section.course
    start(client, block)
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    other = Course.objects.create(title="Other course")
    other_section = Section.objects.create(course=other, title="Other section")
    edit = reverse("quizzes:edit", args=[other.pk, block.quiz_id])
    assert client.get(edit).status_code == 404
    create = reverse("quizzes:create", args=[other.pk])
    response = client.post(create, {
        "title": "Cross-course quiz", "time_limit_minutes": 0, "attempt_limit": 1, "questions_per_page": 10,
        "navigation": Quiz.Navigation.FREE, "shuffle_answers": Quiz.Shuffle.QUESTION,
        "feedback_mode": Quiz.Feedback.FULL, "grading_method": Quiz.Grading.BEST,
        "quiz_questions-TOTAL_FORMS": 1, "quiz_questions-INITIAL_FORMS": 0,
        "quiz_questions-0-question": question.pk, "quiz_questions-0-position": 1, "quiz_questions-0-mark": "2",
    })
    assert b"Select a valid choice" in response.content
    assert not Quiz.objects.filter(course=other).exists()
    attach = reverse("courses:block_create", args=[other.pk, other_section.pk, "quiz"])
    assert b"Select a valid choice" in client.post(attach, {"quiz": block.quiz_id}).content
    assert not other_section.blocks.exists()

    assert client.post(reverse("courses:delete", args=[course.pk])).status_code == 302
    assert not Course.objects.filter(pk=course.pk).exists()
    assert not Quiz.objects.filter(pk=block.quiz_id).exists()
    assert not Question.objects.filter(pk=question.pk).exists()
    assert not Attempt.objects.exists()


def test_teacher_can_delete_unused_questions_and_keeps_attempt_snapshots(client, quiz_course):
    block, student, question, _ = quiz_course
    course = block.section.course
    start(client, block)
    attempt = Attempt.objects.get()
    snapshot = attempt.questions.first().question_snapshot
    endpoint = reverse("quizzes:question_delete", args=[course.pk, question.pk])
    assert client.get(endpoint).status_code == 403
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    other = Course.objects.create(title="Other")
    assert client.post(reverse("quizzes:question_delete", args=[other.pk, question.pk])).status_code == 404
    assert b"Remove this question" in client.get(endpoint).content
    assert client.post(endpoint).status_code == 409
    assert Question.objects.filter(pk=question.pk).exists()

    QuizQuestion.objects.filter(question=question).delete()
    assert b"permanently removes" in client.get(endpoint).content
    assert Question.objects.filter(pk=question.pk).exists()
    response = client.post(endpoint + "?q=Multiple&page=2")
    assert response.status_code == 302 and "q=Multiple&page=2" in response.url
    assert not Question.objects.filter(pk=question.pk).exists()
    assert attempt.questions.first().question_snapshot == snapshot
