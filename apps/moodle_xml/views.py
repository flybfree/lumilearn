import base64
from datetime import timedelta

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.courses.models import Course
from apps.courses.access import course_teacher_required

from .forms import ImportBanksForm, UploadBanksForm
from .importer import ImportError, import_bank, parse_files, preview_rows
from .models import ImportDraft


PREVIEW_LIFETIME = timedelta(hours=1)


def cutoff():
    return timezone.now() - PREVIEW_LIFETIME


def read_draft(draft):
    return parse_files([(item["name"], base64.b64decode(item["data"])) for item in draft.files])


@course_teacher_required
def upload(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = UploadBanksForm(request.POST or None, request.FILES or None)
    if form.is_valid():
        files = [(file.name, file.read()) for file in form.cleaned_data["files"]]
        try:
            parse_files(files)
        except ImportError as error:
            form.add_error("files", str(error))
        else:
            ImportDraft.objects.filter(created_at__lt=cutoff()).delete()
            draft = ImportDraft.objects.create(teacher=request.user, course=course, files=[
                {"name": name, "data": base64.b64encode(data).decode("ascii")} for name, data in files
            ])
            return redirect("moodle_xml:preview", course_id=course_id, draft_id=draft.pk)
    return render(request, "moodle_xml/upload.html", {"form": form, "course": course})


def preview_page(request, draft, form, bank):
    rows = preview_rows(bank, draft.course)
    return render(request, "moodle_xml/preview.html", {
        "draft": draft, "course": draft.course, "form": form, "rows": rows, "skipped": bank.skipped,
        "warnings": bank.warnings, "duplicates": sum(duplicate for _, _, duplicate in rows),
        "banks": dict.fromkeys(label for _, label, _ in rows),
    })


@course_teacher_required
def preview(request, course_id, draft_id):
    draft = get_object_or_404(ImportDraft, pk=draft_id, course_id=course_id, teacher=request.user, created_at__gte=cutoff())
    return preview_page(request, draft, ImportBanksForm(), read_draft(draft))


@course_teacher_required
@require_POST
@transaction.atomic
def commit(request, course_id, draft_id):
    draft = get_object_or_404(
        ImportDraft.objects.select_for_update(), pk=draft_id, course_id=course_id,
        teacher=request.user, created_at__gte=cutoff(),
    )
    form = ImportBanksForm(request.POST)
    bank = read_draft(draft)
    if not form.is_valid() or not bank.questions:
        return preview_page(request, draft, form, bank)
    counts = import_bank(bank, form.cleaned_data["duplicates"], draft.course)
    draft.delete()
    messages.success(request, (
        f"Imported {counts['imported']} questions. Replaced {counts['replaced']}. "
        f"Skipped {counts['duplicates_skipped']} duplicates and {len(bank.skipped)} unsupported or invalid questions."
    ))
    return redirect("quizzes:dashboard", course_id=course_id)
