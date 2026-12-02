import re
from datetime import datetime, timedelta
from smtplib import SMTPException
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.views import invite_tokens
from apps.courses.models import Course


pytestmark = pytest.mark.django_db
PASSWORD = "valid-lantern-clock-92"


@pytest.fixture
def teacher(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher", PASSWORD)
    client.force_login(teacher)
    return teacher


def latest_invite():
    return re.search(r"https?://\S+", mail.outbox[-1].body).group()


def test_invite_verify_sign_in_and_role_permissions(client, teacher):
    response = client.post(reverse("students"), {"name": "Student", "email": "Student@EXAMPLE.COM"})
    assert response.status_code == 302
    student = User.objects.get(email="student@example.com")
    assert not student.is_active
    assert not student.has_usable_password()
    assert mail.outbox[-1].to == [student.email]
    url = latest_invite()

    client.logout()
    assert not client.login(email=student.email, password=PASSWORD)
    response = client.get(url)
    assert response.status_code == 302
    assert response.url.endswith("/set-password/")
    result = client.post(response.url, {"new_password1": PASSWORD, "new_password2": PASSWORD})
    assert result.url == reverse("login")
    student.refresh_from_db()
    assert student.is_active and student.email_verified_at is not None
    assert client.login(email="STUDENT@example.com", password=PASSWORD)
    assert client.get(reverse("home")).status_code == 200
    assert client.get(reverse("students")).status_code == 403
    assert client.post(reverse("resend_invite", args=[student.pk])).status_code == 403
    assert b"already used" in client.get(url).content


def test_expired_invite_can_be_resent(client, teacher, settings):
    with patch.object(invite_tokens, "_now", return_value=datetime.now() - timedelta(
        seconds=settings.PASSWORD_RESET_TIMEOUT + 5,
    )):
        client.post(reverse("students"), {"name": "Student", "email": "student@example.com"})
    expired_url = latest_invite()
    student = User.objects.get(email="student@example.com")
    assert b"expired" in client.get(expired_url).content
    assert client.post(reverse("resend_invite", args=[student.pk])).status_code == 302
    assert client.get(latest_invite()).status_code == 302


def test_student_invite_opens_access_to_an_enrolled_course(client, teacher):
    course = Course.objects.create(title="Invitation test course", is_published=True)
    email = "course-invite@example.test"
    assert client.post(reverse("students"), {"name": "Invite Test Student", "email": email}).status_code == 302
    student = User.objects.get(email=email)
    assert not student.is_active
    assert mail.outbox[-1].to == [email]
    assert client.post(reverse("courses:enrolments", args=[course.pk]), {"student": student.pk}).status_code == 302
    invitation = latest_invite()

    client.logout()
    setup = client.get(invitation)
    assert setup.status_code == 302
    assert client.post(setup.url, {"new_password1": PASSWORD, "new_password2": PASSWORD}).url == reverse("login")
    assert client.login(email=email, password=PASSWORD)
    assert b"Invitation test course" in client.get(reverse("home")).content
    assert client.get(reverse("courses:detail", args=[course.pk])).status_code == 200


def test_link_invite_enrols_without_sending_mail(client, teacher, mailoutbox):
    course = Course.objects.create(title="Published course", is_published=True)
    response = client.post(reverse("courses:invite_student", args=[course.pk]), {
        "name": "Link Student", "email": "link@example.test",
    })
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert not mailoutbox
    student = course.students.get()
    invitation = re.search(rb'value="(http[^"]+/invite/[^"]+)"', response.content)[1].decode()
    client.logout()
    setup = client.get(invitation)
    assert client.post(setup.url, {"new_password1": PASSWORD, "new_password2": PASSWORD}).url == reverse("login")
    assert client.login(email=student.email, password=PASSWORD)
    assert client.get(reverse("courses:detail", args=[course.pk])).status_code == 200


def test_csv_roster_matches_students_and_rolls_back_invalid_rows(client, teacher, mailoutbox):
    course = Course.objects.create(title="Roster course")
    existing = User.objects.create_user("existing@example.test", "Existing", PASSWORD, is_active=True)
    url = reverse("courses:import_roster", args=[course.pk])
    bad = b"name,email\nNew,new@example.test\nTeacher,teacher@example.com\n"
    response = client.post(url, {"roster": SimpleUploadedFile("roster.csv", bad)})
    assert b"belongs to a staff account" in response.content
    assert not course.students.exists() and not User.objects.filter(email="new@example.test").exists()
    good = b'\xef\xbb\xbfName,Email,Notes\n"New, Student",new@example.test,Lab\nUpdated,EXISTING@example.test,Lab\n'
    response = client.post(url, {"roster": SimpleUploadedFile("roster.csv", good)})
    assert response.content.count(b"Copy invitation link") == 1
    assert b"Can sign in with their existing account" in response.content
    assert set(course.students.values_list("email", flat=True)) == {"new@example.test", existing.email}
    existing.refresh_from_db()
    assert existing.name == "Existing" and not mailoutbox


def test_delivery_failure_can_be_retried_without_duplicate_account(client, teacher):
    data = {"name": "Student", "email": "student@example.com"}
    with patch("apps.accounts.views.send_mail", side_effect=SMTPException):
        response = client.post(reverse("students"), data, follow=True)
    assert b"could not be sent" in response.content
    response = client.post(reverse("students"), data)
    assert b"already has an account" in response.content
    student = User.objects.get(email=data["email"])
    response = client.post(reverse("resend_invite", args=[student.pk]), follow=True)
    assert b"Invitation sent" in response.content
    assert mail.outbox[-1].to == [student.email]


def test_bootstrap_admin_must_change_password_and_is_not_reset(client):
    call_command("bootstrap_admin")
    assert client.login(email="admin@lumilearn.test", password="lumilearn")
    change = reverse("password_change")
    for target in (reverse("home"), reverse("teachers"), reverse("admin:index")):
        assert client.get(target).url == change
    assert client.get(change).status_code == 200
    response = client.post(change, {
        "old_password": "lumilearn", "new_password1": PASSWORD, "new_password2": PASSWORD,
    })
    assert response.url == reverse("home")
    assert client.get(reverse("teachers")).status_code == 200
    call_command("bootstrap_admin")
    client.logout()
    assert not client.login(email="admin@lumilearn.test", password="lumilearn")
    assert client.login(email="admin@lumilearn.test", password=PASSWORD)


def test_admin_invites_teacher_and_can_grant_and_revoke_multiple_course_assignments(client, teacher):
    first = Course.objects.create(title="Assigned one")
    second = Course.objects.create(title="Assigned two")
    other = Course.objects.create(title="Unassigned")
    response = client.post(reverse("teachers"), {"name": "Instructor", "email": "instructor@example.test"})
    assert response.status_code == 302
    invited = User.objects.get(email="instructor@example.test")
    assert invited.role == User.Role.TEACHER and not invited.is_superuser and not invited.is_active
    assert client.post(reverse("courses:teachers", args=[first.pk]), {"teachers": [invited.pk]}).status_code == 302
    assert client.post(reverse("courses:teachers", args=[second.pk]), {"teachers": [invited.pk]}).status_code == 302
    invitation = latest_invite()
    client.logout()
    setup = client.get(invitation).url
    assert client.post(setup, {"new_password1": PASSWORD, "new_password2": PASSWORD}).url == reverse("login")
    assert client.login(email=invited.email, password=PASSWORD)
    dashboard = client.get(reverse("home")).content
    assert b"Assigned one" in dashboard and b"Assigned two" in dashboard and b"Unassigned" not in dashboard
    assert client.post(reverse("courses:edit", args=[first.pk]), {"title": "Edited"}).status_code == 302
    assert client.get(reverse("courses:edit", args=[second.pk])).status_code == 200
    assert client.get(reverse("courses:detail", args=[other.pk])).status_code == 404
    assert client.post(reverse("courses:edit", args=[other.pk]), {"title": "Forbidden"}).status_code == 404
    assert client.get(reverse("quizzes:bank_questions", args=[other.pk])).status_code == 404
    assert client.get(reverse("moodle_xml:upload", args=[other.pk])).status_code == 404
    assert client.post(reverse("courses:teachers", args=[first.pk]), {}).status_code == 403
    assert client.post(reverse("teachers"), {"name": "Another", "email": "another@example.test"}).status_code == 403

    client.force_login(teacher)
    assert client.post(reverse("courses:teachers", args=[first.pk]), {}).status_code == 302
    assert client.login(email=invited.email, password=PASSWORD)
    assert client.get(reverse("courses:detail", args=[first.pk])).status_code == 404
    assert client.get(reverse("courses:detail", args=[second.pk])).status_code == 200
