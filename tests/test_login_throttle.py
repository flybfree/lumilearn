import pytest
from django.urls import reverse

from apps.accounts.models import User


pytestmark = pytest.mark.django_db
PASSWORD = "valid-lantern-clock-92"


@pytest.fixture
def account():
    return User.objects.create_user("person@example.com", "Person", PASSWORD, is_active=True)


def sign_in(client, email, password):
    return client.post(reverse("login"), {"username": email, "password": password})


def test_repeated_failures_lock_the_address_even_with_the_right_password(client, account, settings):
    settings.LOGIN_MAX_FAILURES = 3
    for _ in range(3):
        response = sign_in(client, "person@example.com", "wrong")
        assert response.status_code == 200 and b"Too many" not in response.content
    locked = sign_in(client, "person@example.com", PASSWORD)
    assert locked.status_code == 200
    assert b"Too many failed sign-in attempts" in locked.content
    assert "_auth_user_id" not in client.session


def test_lock_ignores_email_case_and_does_not_affect_other_addresses(client, account, settings):
    settings.LOGIN_MAX_FAILURES = 2
    other = User.objects.create_user("other@example.com", "Other", PASSWORD, is_active=True)
    for _ in range(2):
        sign_in(client, "PERSON@Example.com", "wrong")
    assert b"Too many" in sign_in(client, "person@example.com", PASSWORD).content
    assert sign_in(client, other.email, PASSWORD).status_code == 302


def test_successful_sign_in_resets_the_counter(client, account, settings):
    settings.LOGIN_MAX_FAILURES = 3
    for _ in range(2):
        sign_in(client, account.email, "wrong")
    assert sign_in(client, account.email, PASSWORD).status_code == 302
    client.logout()
    for _ in range(2):
        assert b"Too many" not in sign_in(client, account.email, "wrong").content
    assert sign_in(client, account.email, PASSWORD).status_code == 302


def test_inactive_unknown_and_wrong_password_all_count(client, settings):
    settings.LOGIN_MAX_FAILURES = 2
    User.objects.create_user("pending@example.com", "Pending", PASSWORD, is_active=False)
    sign_in(client, "pending@example.com", PASSWORD)
    sign_in(client, "pending@example.com", "wrong")
    assert b"Too many" in sign_in(client, "pending@example.com", PASSWORD).content
    for _ in range(2):
        sign_in(client, "nobody@example.com", "wrong")
    assert b"Too many" in sign_in(client, "nobody@example.com", "wrong").content
