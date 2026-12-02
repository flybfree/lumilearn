import csv
from io import StringIO

from django import forms
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.accounts.views import invitation_link

from .models import Enrolment


class StudentInviteForm(forms.Form):
    name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"])


class RosterForm(forms.Form):
    roster = forms.FileField(label="CSV roster", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))

    def clean_roster(self):
        upload = self.cleaned_data["roster"]
        if upload.size > 1024 * 1024:
            raise ValidationError("Choose a CSV file of 1 MiB or less.")
        try:
            data = upload.read().decode("utf-8-sig")
            rows = csv.reader(StringIO(data, newline=""), strict=True)
            header = [column.strip().lower() for column in next(rows, [])]
            if len(set(header)) != len(header) or not {"name", "email"}.issubset(header):
                raise ValidationError("The CSV needs name and email columns.")
            name_index, email_index = header.index("name"), header.index("email")
            students = []
            seen = set()
            invalid = []
            for row in rows:
                if not any(cell.strip() for cell in row):
                    continue
                if len(students) + len(invalid) >= 1000:
                    raise ValidationError("Import up to 1,000 students at a time.")
                line = rows.line_num
                if len(row) != len(header):
                    invalid.append(f"Line {line}: the number of columns does not match the header.")
                    continue
                form = StudentInviteForm({"name": row[name_index], "email": row[email_index]})
                if not form.is_valid():
                    invalid.append(f"Line {line}: enter a valid name and email.")
                    continue
                student = form.cleaned_data
                if student["email"] in seen:
                    invalid.append(f"Line {line}: this email already appears in the roster.")
                    continue
                seen.add(student["email"])
                students.append(student)
        except (UnicodeDecodeError, csv.Error) as error:
            raise ValidationError("Choose a valid UTF-8 CSV file.") from error
        if invalid:
            raise ValidationError(invalid[:20])
        if not students:
            raise ValidationError("The CSV has no student rows.")
        return students


@transaction.atomic
def enrol_roster(course, roster):
    accounts = {}
    # Acquire account locks in email order when multiple enrolments overlap.
    for row in sorted(roster, key=lambda item: item["email"]):
        account, _ = User.objects.select_for_update().get_or_create(email=row["email"], defaults={
            "name": row["name"], "role": User.Role.STUDENT, "password": make_password(None),
        })
        if account.role != User.Role.STUDENT or account.is_superuser:
            raise ValidationError(f"{account.email} belongs to a staff account.")
        accounts[account.email] = account

    results = []
    for row in roster:
        account = accounts[row["email"]]
        Enrolment.objects.get_or_create(course=course, student=account)
        pending = not account.is_active and not account.email_verified_at and not account.has_usable_password()
        results.append({
            "student": account, "link": invitation_link(account) if pending else "",
        })
    return results
