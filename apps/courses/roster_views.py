from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache

from .access import course_teacher_required
from .models import Course
from .roster import RosterForm, StudentInviteForm, enrol_roster


@course_teacher_required
@never_cache
def invite_students(request, course_id, bulk=False):
    course = get_object_or_404(Course, pk=course_id)
    data = request.POST if request.method == "POST" else None
    form = RosterForm(data, request.FILES or None) if bulk else StudentInviteForm(data)
    results = None
    if form.is_valid():
        roster = form.cleaned_data["roster"] if bulk else [form.cleaned_data]
        try:
            results = enrol_roster(course, roster)
        except ValidationError as error:
            form.add_error(None, error)
    response = render(request, "courses/invite_students.html", {
        "course": course, "form": form, "results": results, "bulk": bulk,
    })
    response["Referrer-Policy"] = "no-referrer"
    return response
