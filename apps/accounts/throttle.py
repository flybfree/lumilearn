import hashlib

from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError


def failure_key(email):
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    return f"login-failures:{digest}"


class ThrottledAuthenticationForm(AuthenticationForm):
    """Lock sign-in for an email address after repeated failures.

    The counter lives in Django's cache, so it is per process with the default
    local-memory cache. LumiLearn runs a single gunicorn worker; configure a
    shared cache before adding workers.
    """

    def clean(self):
        email = self.data.get(self.add_prefix("username"), "") or ""
        key = failure_key(email)
        limit = settings.LOGIN_MAX_FAILURES
        if cache.get(key, 0) >= limit:
            raise ValidationError(
                "Too many failed sign-in attempts. Try again in %(minutes)d minutes.",
                code="throttled", params={"minutes": settings.LOGIN_LOCKOUT_SECONDS // 60},
            )
        try:
            cleaned = super().clean()
        except ValidationError:
            cache.add(key, 0, settings.LOGIN_LOCKOUT_SECONDS)
            cache.incr(key)
            raise
        cache.delete(key)
        return cleaned
