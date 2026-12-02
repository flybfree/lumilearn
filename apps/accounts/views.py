from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.contrib.auth.password_validation import password_changed
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordChangeView, PasswordResetConfirmView
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.views.decorators.http import require_POST

from .models import User


class InviteTokenGenerator(PasswordResetTokenGenerator):
    key_salt = "apps.accounts.invite"

    def check_token(self, user, token):
        return (
            user is not None
            and user.role in User.Role.values
            and not user.is_superuser
            and not user.is_active
            and user.email_verified_at is None
            and not user.has_usable_password()
            and super().check_token(user, token)
        )


invite_tokens = InviteTokenGenerator()


class InviteForm(forms.Form):
    name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data["email"])
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("This email address already has an account.")
        return email


def invitation_link(student):
    path = reverse("accept_invite", args=[
        urlsafe_base64_encode(force_bytes(student.pk)),
        invite_tokens.make_token(student),
    ])
    return f"{settings.PUBLIC_BASE_URL}{path}"


def send_invite(request, student):
    url = invitation_link(student)
    try:
        delivered = send_mail(
            "Your LumiLearn invitation",
            f"Set your LumiLearn password using this link:\n\n{url}",
            settings.DEFAULT_FROM_EMAIL,
            [student.email],
        )
    except (SMTPException, OSError):
        delivered = 0

    if delivered:
        messages.success(request, f"Invitation sent to {student.email}.")
    else:
        messages.error(request, "The invitation could not be sent. You can resend it below.")


def require_teacher(user):
    if user.role != User.Role.TEACHER:
        raise PermissionDenied


def require_admin(user):
    if not user.is_superuser:
        raise PermissionDenied


class AccountPasswordForm(PasswordChangeForm):
    def clean(self):
        data = super().clean()
        if data.get("new_password2") and data.get("new_password2") == data.get("old_password"):
            self.add_error("new_password2", "Choose a password different from your current password.")
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.must_change_password = False
        if commit:
            user.save(update_fields=["password", "must_change_password"])
        return user


class AccountPasswordView(PasswordChangeView):
    form_class = AccountPasswordForm
    template_name = "accounts/password.html"
    success_url = reverse_lazy("home")

    def form_valid(self, form):
        messages.success(self.request, "Password changed.")
        return super().form_valid(form)


@login_required
def students(request):
    require_teacher(request.user)
    return invite_page(request, User.Role.STUDENT, "students", "resend_invite")


@login_required
def teachers(request):
    require_admin(request.user)
    return invite_page(request, User.Role.TEACHER, "teachers", "resend_teacher_invite")


def invite_page(request, role, endpoint, resend_endpoint):
    form = InviteForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            with transaction.atomic():
                account = User.objects.create_user(**form.cleaned_data, role=role)
        except IntegrityError:
            form.add_error("email", "This email address already has an account.")
        else:
            send_invite(request, account)
            return redirect(endpoint)

    return render(request, "accounts/students.html", {
        "form": form, "account_role": role, "resend_endpoint": resend_endpoint,
        "accounts": User.objects.filter(role=role, is_superuser=False).order_by("name", "email"),
    })


@login_required
@require_POST
def resend_invite(request, pk):
    require_teacher(request.user)
    return resend_account_invite(request, pk, User.Role.STUDENT, "students")


@login_required
@require_POST
def resend_teacher_invite(request, pk):
    require_admin(request.user)
    return resend_account_invite(request, pk, User.Role.TEACHER, "teachers")


def resend_account_invite(request, pk, role, endpoint):
    account = get_object_or_404(
        User, pk=pk, role=role, is_superuser=False, is_active=False, email_verified_at__isnull=True,
    )
    if account.has_usable_password():
        raise PermissionDenied
    send_invite(request, account)
    return redirect(endpoint)


class AcceptInviteView(PasswordResetConfirmView):
    token_generator = invite_tokens
    form_class = SetPasswordForm
    template_name = "accounts/accept_invite.html"
    success_url = reverse_lazy("login")

    def form_valid(self, form):
        original_password = self.user.password
        with transaction.atomic():
            self.user.is_active = True
            self.user.email_verified_at = timezone.now()
            self.user.set_password(form.cleaned_data["new_password1"])
            updated = User.objects.filter(
                pk=self.user.pk,
                role=self.user.role,
                is_superuser=False,
                email=self.user.email,
                password=original_password,
                is_active=False,
                email_verified_at__isnull=True,
            ).update(
                password=self.user.password,
                is_active=True,
                email_verified_at=self.user.email_verified_at,
            )
            if updated:
                password_changed(form.cleaned_data["new_password1"], self.user)

        if not updated:
            self.validlink = False
            return self.render_to_response(self.get_context_data())
        self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
        messages.success(self.request, "Your email is verified. Sign in with your new password.")
        return redirect(self.success_url)
