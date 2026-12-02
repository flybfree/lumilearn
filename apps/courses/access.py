from functools import wraps

from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import PermissionDenied
from django.http import Http404

from apps.accounts.models import User

from .models import Course


def is_teacher(user):
    return user.role == User.Role.TEACHER


def teacher_check(user):
    if not is_teacher(user):
        raise PermissionDenied
    return True


def administrator_check(user):
    if not user.is_superuser:
        raise PermissionDenied
    return True


def administrator_required(view):
    return login_required(user_passes_test(administrator_check)(view))


def managed_courses(user):
    if user.is_superuser:
        return Course.objects.all()
    return Course.objects.filter(teachers=user)


def course_teacher_required(view):
    @login_required
    @user_passes_test(teacher_check)
    @wraps(view)
    def checked(request, *args, **kwargs):
        course_id = kwargs.get("course_id")
        if course_id is None:
            administrator_check(request.user)
        elif not managed_courses(request.user).filter(pk=course_id).exists():
            raise Http404
        return view(request, *args, **kwargs)

    return checked


def visible_courses(user):
    if is_teacher(user):
        return managed_courses(user)
    return user.enrolled_courses.filter(is_published=True)
