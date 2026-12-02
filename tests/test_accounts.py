import re
from datetime import datetime, timedelta
from smtplib import SMTPException
from unittest.mock import patch

import pytest
from django.core import mail
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.views import invite_tokens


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
