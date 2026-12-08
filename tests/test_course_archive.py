from io import BytesIO
import json
from zipfile import ZipFile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import ContentBlock, Course, Section
from apps.quizzes.models import Answer, Attempt, Question, QuestionAttempt, QuestionCategory, Quiz, QuizQuestion


@pytest.mark.django_db
def test_backup_restore_with_optional_students_and_results(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    admin = User.objects.create_superuser("admin@example.test", "Admin")
    instructor = User.objects.create_user("teacher@example.test", "Teacher", role=User.Role.TEACHER, is_active=True)
    student = User.objects.create_user("student@example.test", "Student", is_active=True)
    course = Course.objects.create(title="Source", is_published=True, course_code="IT134", term="WIN26", section_code="M3")
    course.teachers.add(instructor)
    course.students.add(student)
    category = QuestionCategory.objects.create(course=course, name="Bank", import_filename="bank.xml")
    child = QuestionCategory.objects.create(course=course, name="Topic", parent=category)
    question = Question.objects.create(
        course=course, category=child, name="Question", question_type=Question.Type.TRUE_FALSE, text="Question?",
    )
    answer = Answer.objects.create(question=question, text="True", fraction=1)
    quiz = Quiz.objects.create(course=course, title="Quiz")
    QuizQuestion.objects.create(quiz=quiz, question=question)
    day = Section.objects.create(course=course, title="Day 1")
    section = Section.objects.create(course=course, parent=day, title="Assignments", is_visible=False)
    ContentBlock.objects.create(section=section, block_type=ContentBlock.Type.QUIZ, quiz=quiz, quiz_heading_level=5)
    original_file = ContentBlock.objects.create(
        section=section, block_type=ContentBlock.Type.FILE, attachment=SimpleUploadedFile("notes.txt", b"Test data"),
    )
    now = timezone.now()
    attempt = Attempt.objects.create(
        course=course, quiz=quiz, student=student, status=Attempt.Status.SUBMITTED, number=1,
        started_at=now, submitted_at=now, max_score=1, score=1, shuffle_seed=123,
        questions_per_page=10, navigation=Quiz.Navigation.FREE,
    )
    snapshot = {"type": "truefalse", "mark": "1.00", "text": "Question?", "general_feedback": "", "answers": [
        {"id": str(answer.pk), "text": "True", "feedback": "", "fraction": "1.0000000"},
    ]}
    QuestionAttempt.objects.create(attempt=attempt, position=1, question_snapshot=snapshot,
                                   response=[str(answer.pk)], fraction_awarded=1, mark_awarded=1)
    backup = reverse("courses:backup", args=[course.pk])
    restore = reverse("courses:restore", args=[course.pk])
    client.force_login(instructor)
    contents_only = b"".join(client.post(backup, {}).streaming_content)
    with ZipFile(BytesIO(contents_only)) as archive:
        manifest = json.loads(archive.read("course.json"))
        assert "students" not in manifest and "attempts" not in manifest
    assert client.get(restore).status_code == 403
    client.force_login(admin)
    response = client.post(backup, {"include_students": True})
    complete = b"".join(response.streaming_content)
    assert response["Cache-Control"] == "private, no-store"
    export = reverse("courses:export", args=[course.pk])
    assert b"include_students" not in client.get(export).content
    export_response = client.post(export, {"include_students": True})
    assert export_response["Content-Disposition"] == 'attachment; filename="it134-win26-m3-source.zip"'
    exported = b"".join(export_response.streaming_content)
    with ZipFile(BytesIO(exported)) as archive:
        manifest = json.loads(archive.read("course.json"))
        assert {"students", "attempts", "results"}.isdisjoint(manifest)
        assert (manifest["course_code"], manifest["term"], manifest["section_code"]) == ("IT134", "WIN26", "M3")
    import_url = reverse("courses:import")
    assert b"include_students" not in client.get(import_url).content
    for title, payload in [("Exported content", exported), ("Content from backup", complete)]:
        response = client.post(import_url, {
            "file": SimpleUploadedFile("course.zip", payload), "title": title, "include_students": True,
        })
        assert response.status_code == 302
        imported = Course.objects.get(title=title)
        assert not imported.is_published and not imported.students.exists()
        assert (imported.course_code, imported.term, imported.section_code) == ("IT134", "WIN26", "M3")
        assert not Attempt.objects.filter(course=imported).exists()
        assert imported.sections.get(title="Assignments").blocks.count() == 2
    for title, include in [("Course only", False), ("With results", True)]:
        response = client.post(restore, {
            "file": SimpleUploadedFile("source.zip", complete), "title": title,
            "include_students": include,
        })
        assert response.status_code == 302, response.content
        copy = Course.objects.get(title=title)
        assert not copy.is_published
        assert copy.students.exists() == include
        assert not copy.teachers.exists()
        sub = copy.sections.get(title="Assignments")
        assert sub.parent.title == "Day 1" and not sub.is_visible
        new_quiz = sub.blocks.get(block_type=ContentBlock.Type.QUIZ)
        assert new_quiz.quiz.course_id == copy.pk and new_quiz.quiz_heading_level == 5
        assert new_quiz.quiz.quiz_questions.get().question.category.parent.import_filename == "bank.xml"
        new_file = sub.blocks.get(block_type=ContentBlock.Type.FILE)
        assert new_file.attachment.name != original_file.attachment.name
        with new_file.attachment.open("rb") as source:
            assert source.read() == b"Test data"
        if include:
            saved = Attempt.objects.get(course=copy, student=student)
            assert saved.score == 1 and saved.questions.get().question_snapshot == snapshot
        else:
            assert not Attempt.objects.filter(course=copy).exists()

    bad = client.post(restore, {"file": SimpleUploadedFile("invalid.zip", b"invalid"), "title": "Bad"})
    assert b"backup is invalid" in bad.content and not Course.objects.filter(title="Bad").exists()
