import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import User
from apps.courses.models import ContentBlock, Course, Enrolment, Section
from apps.quizzes.models import Answer, Attempt, Question, QuestionCategory, Quiz, QuizQuestion


pytestmark = pytest.mark.django_db


@pytest.fixture
def teacher(client):
    user = User.objects.create_superuser("teacher@example.com", "Teacher", "teacher-password")
    client.force_login(user)
    return user


@pytest.fixture
def student():
    return User.objects.create_user("student@example.com", "Student", "student-password", is_active=True)


def test_only_admin_can_delete_a_course_from_its_confirmation_page(client, teacher, student):
    course = Course.objects.create(title="Draft class")
    instructor = User.objects.create_user("regular@example.com", "Instructor", role=User.Role.TEACHER, is_active=True)
    course.teachers.add(instructor)
    course.students.add(student)
    delete_url = reverse("courses:delete", args=[course.pk])
    client.force_login(instructor)
    assert delete_url.encode() not in client.get(reverse("home")).content
    assert client.post(delete_url).status_code == 403
    client.force_login(teacher)
    assert delete_url.encode() in client.get(reverse("home")).content
    assert b"permanently deletes" in client.get(delete_url).content
    assert Course.objects.filter(pk=course.pk).exists()
    assert client.post(delete_url).status_code == 302
    assert not Course.objects.filter(pk=course.pk).exists()
    assert User.objects.filter(pk__in=[instructor.pk, student.pk]).count() == 2


def test_student_preview_filters_content_and_controls_for_assigned_teachers(client, teacher):
    course = Course.objects.create(title="Draft course")
    section = Section.objects.create(course=course, title="Visible section")
    Section.objects.create(course=course, parent=section, title="Hidden subsection", is_visible=False)
    ContentBlock.objects.create(section=section, block_type=ContentBlock.Type.TEXT, text="Hidden block", is_visible=False)
    quiz = Quiz.objects.create(course=course, title="Visible quiz")
    block = ContentBlock.objects.create(section=section, block_type=ContentBlock.Type.QUIZ, quiz=quiz)
    url = reverse("courses:detail", args=[course.pk])
    preview_url = url + "?view=student"
    assert b"View as student" in client.get(url).content
    assert client.get(preview_url).status_code == 200
    instructor = User.objects.create_user("other@example.com", "Instructor", role=User.Role.TEACHER, is_active=True)
    client.force_login(instructor)
    assert client.get(preview_url).status_code == 404
    course.teachers.add(instructor)
    preview = client.get(preview_url).content
    landing = reverse("quizzes:landing", args=[block.pk]) + "?view=student"
    assert b"Back to teacher view" in preview and b"Visible section" in preview and landing.encode() in preview
    assert b"Hidden subsection" not in preview and b"Hidden block" not in preview and b"New section" not in preview
    assert b"Student preview" in client.get(landing).content
    assert client.post(reverse("quizzes:start", args=[block.pk])).status_code == 403
    assert b"Hidden subsection" in client.get(url).content


def test_copy_course_resources_and_rename(client, teacher, student, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    course = Course.objects.create(title="Original", is_published=True, course_code="IT134", term="WIN26", section_code="M3")
    course.students.add(student)
    section = Section.objects.create(course=course, title="Day 1")
    subsection = Section.objects.create(course=course, parent=section, title="Readings", is_visible=False)
    bank = QuestionCategory.objects.create(course=course, name="Bank")
    category = QuestionCategory.objects.create(course=course, parent=bank, name="Chapter")
    question = Question.objects.create(
        course=course, category=category, name="Question", text="Question?", question_type=Question.Type.SINGLE,
    )
    Answer.objects.create(question=question, text="Yes", fraction=1)
    quiz = Quiz.objects.create(course=course, title="Quiz", pool_category=bank, pool_size=1)
    QuizQuestion.objects.create(quiz=quiz, question=question)
    ContentBlock.objects.create(section=subsection, block_type=ContentBlock.Type.QUIZ, quiz=quiz, quiz_heading_level=5)
    attachment = ContentBlock.objects.create(
        section=subsection, block_type=ContentBlock.Type.FILE, attachment=SimpleUploadedFile("notes.txt", b"Notes"),
    )
    copy_url = reverse("courses:copy", args=[course.pk])
    assert b"Copy of Original" in client.get(copy_url).content
    response = client.post(copy_url, {"title": "Duplicate"})
    copied = Course.objects.get(title="Duplicate")
    assert response.url == reverse("courses:detail", args=[copied.pk])
    assert not copied.is_published and not copied.students.exists()
    assert (copied.course_code, copied.term, copied.section_code) == ("IT134", "WIN26", "M3")
    assert not Attempt.objects.filter(course=copied).exists()
    copied_subsection = copied.sections.get(title="Readings")
    assert copied_subsection.parent.course_id == copied.pk and not copied_subsection.is_visible
    copied_quiz = copied_subsection.blocks.get(block_type=ContentBlock.Type.QUIZ)
    assert copied_quiz.quiz_heading_level == 5
    assert copied_quiz.quiz_id != quiz.pk and copied_quiz.quiz.course_id == copied.pk
    assert copied_quiz.quiz.pool_category.course_id == copied.pk
    copied_question = copied_quiz.quiz.quiz_questions.get().question
    assert copied_question.pk != question.pk and copied_question.category.parent_id == copied_quiz.quiz.pool_category_id
    assert copied_question.answers.get().text == "Yes"
    copied_attachment = copied_subsection.blocks.get(block_type=ContentBlock.Type.FILE)
    assert copied_attachment.attachment.name != attachment.attachment.name
    with copied_attachment.attachment.open("rb") as file:
        assert file.read() == b"Notes"

    rename_url = reverse("courses:edit", args=[copied.pk])
    assert client.post(rename_url, {
        "title": "Renamed copy", "course_code": "IT134", "term": "SPR27", "section_code": "E2",
    }).status_code == 302
    copied.refresh_from_db()
    course.refresh_from_db()
    assert copied.title == "Renamed copy" and course.title == "Original"
    assert (copied.term, copied.section_code) == ("SPR27", "E2")
    assert all(value in client.get(reverse("home")).content for value in (b"IT134", b"SPR27", b"E2"))
    client.force_login(student)
    assert client.post(copy_url, {"title": "Student copy"}).status_code == 403


def test_teacher_publishes_and_enrols_student(client, teacher, student):
    assert client.post(reverse("courses:create"), {"title": "Networks"}).status_code == 302
    course = Course.objects.get(title="Networks")
    detail = reverse("courses:detail", args=[course.pk])
    enrolments = reverse("courses:enrolments", args=[course.pk])
    assert client.post(enrolments, {"student": student.pk}).status_code == 302
    client.force_login(student)
    assert b"Networks" not in client.get(reverse("home")).content
    assert client.get(detail).status_code == 404
    assert client.get(enrolments).status_code == 403

    client.force_login(teacher)
    assert client.post(reverse("courses:edit", args=[course.pk]), {
        "title": course.title, "is_published": True,
    }).status_code == 302
    client.force_login(student)
    assert b"Networks" in client.get(reverse("home")).content
    assert client.get(detail).status_code == 200

    client.force_login(teacher)
    assert client.post(reverse("courses:remove_student", args=[course.pk, student.pk])).status_code == 302
    client.force_login(student)
    assert client.get(detail).status_code == 404


def test_content_sanitization_youtube_and_reordering(client, teacher):
    course = Course.objects.create(title="Networks")
    create_section = reverse("courses:section_create", args=[course.pk])
    for title in ["Routing", "Switching"]:
        assert client.post(create_section, {"title": title, "is_visible": True}).status_code == 302
    routing, switching = course.sections.all()
    order_url = reverse("courses:section_order", args=[course.pk])
    assert client.post(order_url, {"item": [switching.pk, routing.pk]}).status_code == 302
    assert list(course.sections.values_list("title", flat=True)) == ["Switching", "Routing"]

    create_text = reverse("courses:block_create", args=[course.pk, routing.pk, "text"])
    assert client.post(create_text, {
        "text": '<h3>Routing table</h3><h4>Entries</h4><h5>Routes</h5><h6>Metrics</h6>'
                '<p onclick="bad()"><strong>Example</strong></p><iframe src="bad"></iframe>',
        "is_visible": True,
    }).status_code == 302
    block = routing.blocks.get(block_type=ContentBlock.Type.TEXT)
    assert block.text == (
        "<h3>Routing table</h3><h4>Entries</h4><h5>Routes</h5><h6>Metrics</h6>"
        "<p><strong>Example</strong></p>"
    )
    youtube = reverse("courses:youtube_links", args=[course.pk, routing.pk])
    assert client.post(youtube, {"links": "https://youtu.be/abcDE123456\ninvalid"}).status_code == 200
    assert routing.blocks.count() == 1
    assert client.post(youtube, {"links": "https://youtu.be/abcDE123456?si=link"}).status_code == 302
    video = routing.blocks.get(block_type=ContentBlock.Type.VIDEO)
    block_order = reverse("courses:block_order", args=[course.pk, routing.pk])
    assert client.post(block_order, {"item": [video.pk, video.pk]}).status_code == 400
    assert client.post(block_order, {"item": [video.pk, block.pk]}).status_code == 302
    detail = client.get(reverse("courses:detail", args=[course.pk])).content
    assert f'form="blocks-{routing.pk}"'.encode() in detail
    embed = b"https://www.youtube-nocookie.com/embed/abcDE123456"
    assert detail.index(embed) < detail.index(b"Routing table")


def test_private_attachment_access_and_upload_limit(client, teacher, student, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.COURSE_UPLOAD_MAX_BYTES = 4
    course = Course.objects.create(title="Networks", is_published=True)
    section = Section.objects.create(course=course, title="Notes")
    upload = reverse("courses:block_create", args=[course.pk, section.pk, "file"])
    response = client.post(upload, {"attachment": SimpleUploadedFile("notes.pdf", b"12345")})
    assert b"exceeds the upload limit" in response.content
    assert not section.blocks.exists()
    assert client.post(upload, {
        "attachment": SimpleUploadedFile("notes.pdf", b"1234"), "is_visible": True,
    }).status_code == 302
    block = section.blocks.get()
    download = reverse("courses:attachment", args=[course.pk, block.pk])
    client.force_login(student)
    assert client.get(download).status_code == 404
    Enrolment.objects.create(course=course, student=student)
    response = client.get(download)
    assert response.status_code == 200
    assert response["Content-Disposition"] == 'attachment; filename="notes.pdf"'
    assert b"".join(response.streaming_content) == b"1234"
    assert client.get(f"/media/{block.attachment.name}").status_code == 404
    section.is_visible = False
    section.save()
    assert client.get(download).status_code == 404
    section.is_visible = True
    section.save()
    block.is_visible = False
    block.save()
    assert client.get(download).status_code == 404
    client.force_login(teacher)
    assert client.get(download).status_code == 200


def test_youtube_links_work_in_both_video_forms(client, teacher):
    course = Course.objects.create(title="Networks")
    section = Section.objects.create(course=course, title="Videos")
    create_url = reverse("courses:block_create", args=[course.pk, section.pk, "video"])
    response = client.post(create_url, {
        "video_id": "https://www.youtube.com/watch?v=abcDE123456&t=1m30s",
        "is_visible": True,
    })
    assert response.status_code == 302
    block = section.blocks.get()
    assert (block.video_id, block.start_seconds) == ("abcDE123456", 90)

    paste_url = reverse("courses:youtube_links", args=[course.pk, section.pk])
    response = client.post(paste_url, {"links": "https://example.com/watch?v=abcDE123456"})
    assert b"these lines: 1" in response.content
    assert section.blocks.count() == 1
    response = client.post(paste_url, {
        "links": "https://youtube.com/shorts/abCde123456\nhttps://youtu.be/abcde123456?t=45",
    })
    assert response.status_code == 302
    assert list(section.blocks.values_list("video_id", "start_seconds")) == [
        ("abcDE123456", 90), ("abCde123456", 0), ("abcde123456", 45),
    ]
