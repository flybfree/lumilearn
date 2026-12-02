"""Access-control guarantees: who can reach which course, file, quiz and attempt."""
import base64
from decimal import Decimal

import pytest
from django.core.files.base import ContentFile
from django.urls import reverse

from apps.accounts.models import User
from apps.courses.models import ContentBlock, Course, Section
from apps.moodle_xml.models import ImportDraft
from apps.quizzes.models import Answer, Attempt, Question, Quiz, QuizQuestion


pytestmark = pytest.mark.django_db
PASSWORD = "valid-lantern-clock-92"


def make_user(email, role=User.Role.STUDENT, **extra):
    return User.objects.create_user(email, email.split("@")[0], PASSWORD, role=role, is_active=True, **extra)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def world():
    """Course A (published, with a file and a quiz) and an unrelated course B."""
    ns = type("World", (), {})()
    ns.admin = User.objects.create_superuser("admin@example.com", "Admin", PASSWORD)
    ns.teacher = make_user("teacher@example.com", User.Role.TEACHER)
    ns.other_teacher = make_user("other-teacher@example.com", User.Role.TEACHER)
    ns.student = make_user("student@example.com")
    ns.outsider = make_user("outsider@example.com")
    ns.course = Course.objects.create(title="Course A", is_published=True)
    ns.course.teachers.add(ns.teacher)
    ns.course.students.add(ns.student)
    ns.other_course = Course.objects.create(title="Course B", is_published=True)
    ns.other_course.teachers.add(ns.other_teacher)
    ns.section = Section.objects.create(course=ns.course, title="Open section")
    ns.file_block = ContentBlock.objects.create(section=ns.section, block_type=ContentBlock.Type.FILE)
    ns.file_block.attachment.save("notes.txt", ContentFile(b"secret notes"))
    quiz = ns.quiz = Quiz.objects.create(course=ns.course, title="Quiz", attempt_limit=0)
    ns.quiz_block = ContentBlock.objects.create(section=ns.section, block_type=ContentBlock.Type.QUIZ, quiz=quiz)
    question = Question.objects.create(course=ns.course, name="Q", text="Pick one", question_type=Question.Type.SINGLE)
    Answer.objects.create(question=question, text="Right", fraction=Decimal(1))
    Answer.objects.create(question=question, text="Wrong", fraction=Decimal(0))
    QuizQuestion.objects.create(quiz=quiz, question=question)
    return ns


def status(client, url, method="get", **data):
    return getattr(client, method)(url, data).status_code


# --- anonymous visitors -------------------------------------------------------------------------

def test_anonymous_visitors_are_sent_to_sign_in_everywhere(client, world):
    urls = [
        reverse("home"), reverse("courses:detail", args=[world.course.pk]),
        reverse("courses:attachment", args=[world.course.pk, world.file_block.pk]),
        reverse("quizzes:landing", args=[world.quiz_block.pk]),
        reverse("quizzes:dashboard", args=[world.course.pk]),
        reverse("quizzes:attempts_csv", args=[world.course.pk, world.quiz.pk]),
        reverse("courses:enrolments", args=[world.course.pk]),
        reverse("courses:backup", args=[world.course.pk]),
        reverse("moodle_xml:upload", args=[world.course.pk]),
        reverse("students"), reverse("teachers"),
    ]
    for url in urls:
        response = client.get(url)
        assert response.status_code == 302 and response.url.startswith(reverse("login")), url


# --- students and course visibility ---------------------------------------------------------------

def test_student_sees_only_enrolled_published_courses(client, world):
    client.force_login(world.student)
    assert status(client, reverse("courses:detail", args=[world.course.pk])) == 200
    assert status(client, reverse("courses:detail", args=[world.other_course.pk])) == 404
    world.course.is_published = False
    world.course.save()
    assert status(client, reverse("courses:detail", args=[world.course.pk])) == 404
    assert b"Course A" not in client.get(reverse("home")).content


def test_unenrolled_student_cannot_see_a_course(client, world):
    client.force_login(world.outsider)
    assert status(client, reverse("courses:detail", args=[world.course.pk])) == 404


def test_student_cannot_use_teacher_or_admin_pages(client, world):
    client.force_login(world.student)
    cid = world.course.pk
    for url in [
        reverse("courses:edit", args=[cid]), reverse("courses:create"), reverse("courses:enrolments", args=[cid]),
        reverse("courses:backup", args=[cid]), reverse("courses:section_create", args=[cid]),
        reverse("quizzes:dashboard", args=[cid]), reverse("quizzes:attempts", args=[cid, world.quiz.pk]),
        reverse("quizzes:attempts_csv", args=[cid, world.quiz.pk]), reverse("moodle_xml:upload", args=[cid]),
        reverse("students"), reverse("teachers"), reverse("courses:lesson_upload"),
    ]:
        assert status(client, url) == 403, url
    for url in [
        reverse("courses:delete", args=[cid]), reverse("courses:remove_student", args=[cid, world.student.pk]),
        reverse("quizzes:delete_attempt", args=[cid, world.quiz.pk, 1]), reverse("courses:section_order", args=[cid]),
    ]:
        assert status(client, url, "post") == 403, url
    assert world.course.students.filter(pk=world.student.pk).exists()


def test_student_cannot_use_teacher_preview_mode(client, world):
    client.force_login(world.student)
    response = client.get(reverse("courses:detail", args=[world.course.pk]) + "?view=student")
    assert response.status_code == 200 and b"Add section" not in response.content


# --- teachers --------------------------------------------------------------------------------------

def test_teacher_is_limited_to_assigned_courses(client, world):
    cid = world.course.pk
    own = [
        reverse("courses:detail", args=[cid]), reverse("courses:edit", args=[cid]),
        reverse("courses:enrolments", args=[cid]), reverse("quizzes:dashboard", args=[cid]),
        reverse("quizzes:attempts", args=[cid, world.quiz.pk]), reverse("moodle_xml:upload", args=[cid]),
        reverse("courses:backup", args=[cid]),
    ]
    client.force_login(world.teacher)
    for url in own:
        assert status(client, url) == 200, url
    client.force_login(world.other_teacher)
    for url in own:
        assert status(client, url) == 404, url
    assert status(client, reverse("courses:remove_student", args=[cid, world.student.pk]), "post") == 404
    assert status(client, reverse("courses:section_order", args=[cid]), "post") == 404
    assert world.course.students.filter(pk=world.student.pk).exists()


def test_assigned_teacher_still_cannot_do_admin_only_actions(client, world):
    client.force_login(world.teacher)
    cid = world.course.pk
    for url in [reverse("courses:teachers", args=[cid]), reverse("courses:restore", args=[cid]),
                reverse("courses:copy", args=[cid]), reverse("courses:create"), reverse("courses:lesson_upload"),
                reverse("teachers")]:
        assert status(client, url) == 403, url
    assert status(client, reverse("courses:delete", args=[cid]), "post") == 403
    assert Course.objects.filter(pk=cid).exists()


def test_teacher_cannot_edit_a_block_through_another_courses_url(client, world):
    other_section = Section.objects.create(course=world.other_course, title="B section")
    client.force_login(world.other_teacher)
    url = reverse("courses:block_edit", args=[world.other_course.pk, other_section.pk, world.file_block.pk])
    assert status(client, url) == 404
    url = reverse("courses:block_delete", args=[world.other_course.pk, other_section.pk, world.file_block.pk])
    assert status(client, url, "post") == 404
    assert ContentBlock.objects.filter(pk=world.file_block.pk).exists()


# --- file downloads --------------------------------------------------------------------------------

def attachment_url(world, course=None, block=None):
    return reverse("courses:attachment", args=[(course or world.course).pk, (block or world.file_block).pk])


def test_enrolled_student_downloads_the_file_as_an_attachment(client, world):
    client.force_login(world.student)
    response = client.get(attachment_url(world))
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"secret notes"
    assert response["Content-Disposition"].startswith("attachment")
    assert response["Content-Type"] == "application/octet-stream"
    assert "no-store" in response["Cache-Control"]


def test_files_are_refused_to_outsiders_and_through_the_wrong_course(client, world):
    client.force_login(world.outsider)
    assert status(client, attachment_url(world)) == 404
    client.force_login(world.student)
    assert status(client, attachment_url(world, course=world.other_course)) == 404
    client.force_login(world.other_teacher)
    assert status(client, attachment_url(world)) == 404
    client.force_login(world.teacher)
    assert status(client, attachment_url(world)) == 200


def test_students_cannot_download_hidden_or_unpublished_files(client, world):
    client.force_login(world.student)
    world.file_block.is_visible = False
    world.file_block.save()
    assert status(client, attachment_url(world)) == 404
    world.file_block.is_visible = True
    world.file_block.save()
    world.section.is_visible = False
    world.section.save()
    assert status(client, attachment_url(world)) == 404
    world.section.is_visible = True
    world.section.save()
    parent = Section.objects.create(course=world.course, title="Hidden parent", is_visible=False)
    world.section.parent = parent
    world.section.save()
    assert status(client, attachment_url(world)) == 404
    world.section.parent = None
    world.section.save()
    world.course.is_published = False
    world.course.save()
    assert status(client, attachment_url(world)) == 404
    client.force_login(world.teacher)
    assert status(client, attachment_url(world)) == 200


def test_uploaded_files_are_not_served_from_a_public_url(client, world):
    assert client.get("/media/" + world.file_block.attachment.name).status_code == 404


# --- quizzes ---------------------------------------------------------------------------------------

def start_attempt(client, world):
    client.post(reverse("quizzes:start", args=[world.quiz_block.pk]))
    return Attempt.objects.get(student=world.student)


def test_only_enrolled_students_can_start_or_view_a_quiz(client, world):
    landing = reverse("quizzes:landing", args=[world.quiz_block.pk])
    start = reverse("quizzes:start", args=[world.quiz_block.pk])
    client.force_login(world.outsider)
    assert status(client, landing) == 404
    assert status(client, start, "post") == 404
    assert not Attempt.objects.exists()
    client.force_login(world.teacher)
    assert status(client, start, "post") == 403
    assert status(client, landing) == 403
    assert status(client, landing + "?view=student") == 200
    client.force_login(world.other_teacher)
    assert status(client, landing + "?view=student") == 404


def test_hidden_quiz_blocks_and_unpublished_courses_block_attempts(client, world):
    start = reverse("quizzes:start", args=[world.quiz_block.pk])
    client.force_login(world.student)
    world.quiz_block.is_visible = False
    world.quiz_block.save()
    assert status(client, start, "post") == 404
    world.quiz_block.is_visible = True
    world.quiz_block.save()
    world.course.is_published = False
    world.course.save()
    assert status(client, start, "post") == 404
    assert not Attempt.objects.exists()


def test_a_student_cannot_touch_another_students_attempt(client, world):
    classmate = make_user("classmate@example.com")
    world.course.students.add(classmate)
    client.force_login(world.student)
    attempt = start_attempt(client, world)
    question = attempt.questions.get()
    args = [world.quiz_block.pk, attempt.pk]
    client.force_login(classmate)
    assert status(client, reverse("quizzes:take", args=args)) == 404
    assert status(client, reverse("quizzes:review", args=args)) == 404
    assert status(client, reverse("quizzes:autosave", args=args), "post", question=question.pk) == 404
    assert status(client, reverse("quizzes:save_page", args=args), "post", page=1, intent="submit") == 404
    attempt.refresh_from_db()
    assert attempt.status == Attempt.Status.OPEN and attempt.questions.get().response == []


def test_attempt_ids_do_not_work_through_a_different_quiz_block(client, world):
    other_quiz = Quiz.objects.create(course=world.course, title="Second quiz")
    other_block = ContentBlock.objects.create(section=world.section, block_type=ContentBlock.Type.QUIZ, quiz=other_quiz)
    client.force_login(world.student)
    attempt = start_attempt(client, world)
    assert status(client, reverse("quizzes:take", args=[other_block.pk, attempt.pk])) == 404


def test_teacher_attempt_review_is_limited_to_the_teachers_own_courses(client, world):
    client.force_login(world.student)
    attempt = start_attempt(client, world)
    client.post(reverse("quizzes:save_page", args=[world.quiz_block.pk, attempt.pk]), {"page": 1, "intent": "submit"})
    review = reverse("quizzes:teacher_review", args=[world.course.pk, attempt.pk])
    assert status(client, review) == 403
    client.force_login(world.teacher)
    assert status(client, review) == 200
    client.force_login(world.other_teacher)
    assert status(client, review) == 404
    wrong_course = reverse("quizzes:teacher_review", args=[world.other_course.pk, attempt.pk])
    assert status(client, wrong_course) == 404


def test_teacher_cannot_delete_or_export_another_courses_attempts(client, world):
    client.force_login(world.student)
    attempt = start_attempt(client, world)
    client.force_login(world.other_teacher)
    delete = reverse("quizzes:delete_attempt", args=[world.course.pk, world.quiz.pk, attempt.pk])
    assert status(client, delete, "post") == 404
    assert status(client, reverse("quizzes:attempts_csv", args=[world.course.pk, world.quiz.pk])) == 404
    assert Attempt.objects.filter(pk=attempt.pk).exists()


# --- imports and invitations ------------------------------------------------------------------------

def make_draft(teacher, course):
    return ImportDraft.objects.create(
        teacher=teacher, course=course, files=[{"name": "q.xml", "data": base64.b64encode(b"<quiz/>").decode()}],
    )


def test_import_drafts_belong_to_their_teacher_and_course(client, world):
    second = make_user("second-teacher@example.com", User.Role.TEACHER)
    world.course.teachers.add(second)
    draft = make_draft(world.teacher, world.course)
    preview = reverse("moodle_xml:preview", args=[world.course.pk, draft.pk])
    commit = reverse("moodle_xml:commit", args=[world.course.pk, draft.pk])
    client.force_login(second)
    assert status(client, preview) == 404
    assert status(client, commit, "post") == 404
    client.force_login(world.other_teacher)
    assert status(client, preview) == 404
    wrong_course = reverse("moodle_xml:preview", args=[world.other_course.pk, draft.pk])
    assert status(client, wrong_course) == 404


def test_only_admins_invite_teachers_and_only_teachers_invite_students(client, world):
    client.force_login(world.teacher)
    assert status(client, reverse("teachers")) == 403
    assert status(client, reverse("students")) == 200
    client.force_login(world.student)
    assert status(client, reverse("students")) == 403
    pending = User.objects.create_user("pending@example.com", "Pending", role=User.Role.STUDENT)
    assert status(client, reverse("resend_invite", args=[pending.pk]), "post") == 403
    client.force_login(world.admin)
    assert status(client, reverse("teachers")) == 200


def test_invite_resend_never_targets_active_accounts_or_administrators(client, world):
    client.force_login(world.admin)
    for target in (world.student, world.admin):
        assert status(client, reverse("resend_teacher_invite", args=[target.pk]), "post") == 404
    client.force_login(world.teacher)
    assert status(client, reverse("resend_invite", args=[world.student.pk]), "post") == 404
