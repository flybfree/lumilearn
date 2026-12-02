import logging
from zipfile import BadZipFile
from zlib import error as CompressionError

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify

from .access import administrator_required, course_teacher_required
from .archive import MAX_ARCHIVE, backup_course, restore_course
from .models import Course


logger = logging.getLogger(__name__)


class BackupForm(forms.Form):
    include_students = forms.BooleanField(label="Include students and completed quiz results", required=False)


class RestoreForm(BackupForm):
    file = forms.FileField(label="Course backup", widget=forms.ClearableFileInput(attrs={"accept": ".zip"}))
    title = forms.CharField(label="Course title", max_length=200, required=False,
                            help_text="Leave blank to use the title from the backup.")
    field_order = ["file", "title", "include_students"]

    def clean_file(self):
        file = self.cleaned_data["file"]
        if not file.name.lower().endswith(".zip") or file.size > MAX_ARCHIVE:
            raise forms.ValidationError("Choose a LumiLearn .zip backup of 100 MiB or less.")
        return file


@course_teacher_required
def backup(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = BackupForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            contents = backup_course(course.pk, form.cleaned_data["include_students"])
        except Course.DoesNotExist as error:
            raise Http404 from error
        except ValueError as error:
            form.add_error(None, str(error))
        except OSError:
            logger.exception("Could not create a course backup.")
            form.add_error(None, "An attachment could not be read. Check the course files and try again.")
        else:
            filename = slugify(course.title) or f"course-{course.pk}"
            response = FileResponse(contents, as_attachment=True, filename=f"{filename}.zip", content_type="application/zip")
            response["Cache-Control"] = "private, no-store"
            return response
    return render(request, "courses/backup.html", {"course": course, "form": form})


@administrator_required
def restore(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = RestoreForm(request.POST, request.FILES) if request.method == "POST" else RestoreForm()
    if form.is_valid():
        try:
            restored = restore_course(form.cleaned_data["file"], form.cleaned_data["title"],
                                      form.cleaned_data["include_students"])
        except (ValueError, ValidationError, KeyError, TypeError, AttributeError, OverflowError, IntegrityError,
                BadZipFile, CompressionError, RuntimeError, NotImplementedError, OSError) as error:
            logger.warning("Course restore rejected: %s", type(error).__name__)
            form.add_error("file", "The backup is invalid or contains records that cannot be restored.")
        else:
            messages.success(request, "Course restored as a draft.")
            return redirect("courses:detail", course_id=restored.pk)
    return render(request, "courses/restore.html", {"course": course, "form": form})
