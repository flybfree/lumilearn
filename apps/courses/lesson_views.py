from datetime import timedelta
from pathlib import Path

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .lesson_plan import SUBSECTIONS, create_course_from_plan, parse_lesson_plan
from .models import LessonPlanDraft
from .access import administrator_required


class LessonPlanUploadForm(forms.Form):
    file = forms.FileField(label="Word lesson plan", widget=forms.ClearableFileInput(attrs={"accept": ".docx"}))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if not file.name.lower().endswith(".docx") or file.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Choose a .docx file of 5 MiB or less.")
        return file


class LessonPlanCourseForm(forms.Form):
    title = forms.CharField(label="Course title", max_length=200)


def active_drafts(request):
    return LessonPlanDraft.objects.filter(teacher=request.user, created_at__gte=timezone.now() - timedelta(hours=1))


def render_preview(request, draft, form):
    days = [(day["title"], [(label, day["groups"][label]) for label in SUBSECTIONS]) for day in draft.days]
    return render(request, "courses/lesson_preview.html", {"draft": draft, "days": days, "form": form})


@administrator_required
def upload(request):
    form = LessonPlanUploadForm(request.POST, request.FILES) if request.method == "POST" else LessonPlanUploadForm()
    if form.is_valid():
        file = form.cleaned_data["file"]
        try:
            days, repeats = parse_lesson_plan(file)
        except ValueError as error:
            form.add_error("file", str(error))
        else:
            LessonPlanDraft.objects.filter(created_at__lt=timezone.now() - timedelta(hours=1)).delete()
            draft = LessonPlanDraft.objects.create(
                teacher=request.user, title=Path(file.name).stem[:200], days=days, repeats=repeats,
            )
            return redirect("courses:lesson_preview", draft_id=draft.pk)
    return render(request, "courses/lesson_upload.html", {"form": form})


@administrator_required
def preview(request, draft_id):
    draft = get_object_or_404(active_drafts(request), pk=draft_id)
    form = LessonPlanCourseForm(initial={"title": draft.title})
    return render_preview(request, draft, form)


@administrator_required
@require_POST
@transaction.atomic
def commit(request, draft_id):
    draft = get_object_or_404(active_drafts(request).select_for_update(), pk=draft_id)
    form = LessonPlanCourseForm(request.POST)
    if not form.is_valid():
        return render_preview(request, draft, form)
    course = create_course_from_plan(form.cleaned_data["title"], draft.days)
    draft.delete()
    messages.success(request, "Lesson plan imported as a draft course.")
    return redirect("courses:detail", course_id=course.pk)
