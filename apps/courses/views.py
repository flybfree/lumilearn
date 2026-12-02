from pathlib import PurePosixPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Max, Prefetch, Q
from django.http import FileResponse, Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import User

from .access import administrator_check, administrator_required, course_teacher_required, is_teacher, visible_courses
from .copying import copy_course
from .forms import BlockForm, CopyCourseForm, CourseForm, CourseTeachersForm, EnrolmentForm, SectionForm
from .models import ContentBlock, Course, Enrolment, Section, sanitize_text
from .youtube import parse_video


BLOCK_LABELS = dict(ContentBlock.Type.choices)


@login_required
def dashboard(request):
    return render(request, "courses/dashboard.html", {
        "courses": visible_courses(request.user).prefetch_related(
            Prefetch("teachers", queryset=User.objects.filter(role=User.Role.TEACHER).only("name").order_by("name", "pk")),
        ),
    })


@login_required
def detail(request, course_id):
    teacher = is_teacher(request.user)
    student_preview = teacher and request.GET.get("view") == "student"
    show_teacher_tools = teacher and not student_preview
    sections = Section.objects.filter(parent__isnull=True)
    subsections = Section.objects.filter(parent__isnull=False)
    blocks = ContentBlock.objects.select_related("quiz")
    if not show_teacher_tools:
        sections = sections.filter(is_visible=True)
        subsections = subsections.filter(is_visible=True)
        blocks = blocks.filter(is_visible=True)
    course = get_object_or_404(
        visible_courses(request.user).prefetch_related(
            Prefetch("sections", queryset=sections.prefetch_related(
                Prefetch("blocks", queryset=blocks),
                Prefetch("subsections", queryset=subsections.prefetch_related(Prefetch("blocks", queryset=blocks))),
            )),
        ),
        pk=course_id,
    )
    return render(request, "courses/detail.html", {
        "course": course, "block_types": BLOCK_LABELS.items(),
        "show_teacher_tools": show_teacher_tools, "student_preview": student_preview,
    })


def edit_form(request, form, title, cancel_url, **context):
    return render(request, "courses/form.html", {
        "form": form, "title": title, "cancel_url": cancel_url, **context,
    })


@course_teacher_required
def edit_course(request, course_id=None):
    course = get_object_or_404(Course, pk=course_id) if course_id else Course()
    form = CourseForm(request.POST if request.method == "POST" else None, instance=course)
    if form.is_valid():
        course = form.save()
        return redirect("courses:detail", course_id=course.pk)
    return edit_form(request, form, "Rename or publish course" if course_id else "New course",
                     reverse("courses:detail", args=[course_id]) if course_id else reverse("courses:dashboard"))


@administrator_required
def duplicate_course(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = CopyCourseForm(
        request.POST if request.method == "POST" else None,
        initial={"title": f"Copy of {course.title[:192]}"},
    )
    if form.is_valid():
        try:
            copied = copy_course(course.pk, form.cleaned_data["title"])
        except Course.DoesNotExist as error:
            raise Http404 from error
        except OSError:
            form.add_error(None, "An attachment could not be copied. Check the files in the source course and try again.")
        else:
            messages.success(request, "Course copied as a draft.")
            return redirect("courses:detail", course_id=copied.pk)
    return render(request, "courses/copy.html", {"course": course, "form": form})


@administrator_required
@transaction.atomic
def course_teachers(request, course_id):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    form = CourseTeachersForm(
        request.POST if request.method == "POST" else None,
        initial={"teachers": list(course.teachers.values_list("pk", flat=True))},
    )
    if form.is_valid():
        course.teachers.set(form.cleaned_data["teachers"])
        messages.success(request, "Teacher assignments saved.")
        return redirect("courses:detail", course_id=course_id)
    return render(request, "courses/teachers.html", {"course": course, "form": form})


def next_position(items):
    return (items.aggregate(last=Max("position"))["last"] or 0) + 1


@course_teacher_required
@transaction.atomic
def edit_section(request, course_id, section_id=None, parent_id=None):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    parent = get_object_or_404(course.sections, pk=parent_id, parent__isnull=True) if parent_id else None
    section = get_object_or_404(course.sections, pk=section_id) if section_id else Section(course=course, parent=parent)
    form = SectionForm(request.POST if request.method == "POST" else None, instance=section)
    if form.is_valid():
        section = form.save(commit=False)
        if not section_id:
            section.position = next_position(course.sections.filter(parent=parent))
        section.save()
        return redirect("courses:detail", course_id=course_id)
    label = "subsection" if section.parent_id else "section"
    return edit_form(request, form, f"{'Edit' if section_id else 'New'} {label}",
                     reverse("courses:detail", args=[course_id]))


@course_teacher_required
@transaction.atomic
def edit_block(request, course_id, section_id, block_id=None, block_type=None):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    section = get_object_or_404(course.sections, pk=section_id)
    if block_id:
        block = get_object_or_404(section.blocks, pk=block_id)
    elif block_type in BLOCK_LABELS:
        block = ContentBlock(section=section, block_type=block_type)
    else:
        raise Http404
    old_attachment = block.attachment.name
    form = BlockForm(
        request.POST if request.method == "POST" else None, request.FILES or None, instance=block,
    )
    if form.is_valid():
        block = form.save(commit=False)
        if not block_id:
            block.position = next_position(section.blocks)
        block.save()
        if old_attachment and old_attachment != block.attachment.name:
            storage = block.attachment.storage
            transaction.on_commit(lambda: storage.delete(old_attachment), robust=True)
        return redirect("courses:detail", course_id=course_id)
    cancel_url = reverse("courses:detail", args=[course_id])
    text = sanitize_text(form["text"].value() or "") if block.block_type == ContentBlock.Type.TEXT else None
    return edit_form(request, form, f"{'Edit' if block_id else 'Add'} {block.get_block_type_display().lower()}",
                     cancel_url, block=block, editor_html=text)


@course_teacher_required
@transaction.atomic
def youtube_links(request, course_id, section_id):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    section = get_object_or_404(course.sections, pk=section_id)
    error = ""
    pasted_links = request.POST.get("links", "")
    if request.method == "POST":
        lines = [(number, line) for number, line in enumerate(pasted_links.splitlines(), 1) if line.strip()]
        videos = [parse_video(line) for _, line in lines]
        if videos and all(videos):
            position = next_position(section.blocks)
            section.blocks.bulk_create([
                ContentBlock(block_type=ContentBlock.Type.VIDEO, section=section,
                             video_id=video_id, start_seconds=start, position=position + offset)
                for offset, (video_id, start) in enumerate(videos)
            ])
            return redirect("courses:detail", course_id=course_id)
        invalid = [str(number) for (number, _), video in zip(lines, videos) if video is None]
        error = (
            f"Check the YouTube links or IDs on these lines: {', '.join(invalid)}."
            if invalid else "Enter one YouTube link or video ID per line."
        )
    return render(request, "courses/youtube.html", {
        "course": course, "links": pasted_links, "error": error,
    })


@course_teacher_required
@transaction.atomic
def delete(request, course_id, section_id=None, block_id=None):
    if section_id is None:
        administrator_check(request.user)
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    item = course
    if section_id:
        item = get_object_or_404(course.sections, pk=section_id)
    if block_id:
        item = get_object_or_404(item.blocks, pk=block_id)
    if request.method == "POST":
        item.delete()
        if section_id:
            return redirect("courses:detail", course_id=course_id)
        return redirect("courses:dashboard")
    return render(request, "courses/delete.html", {
        "course": course, "label": getattr(item, "title", None) or item.get_block_type_display(),
        "deleting_course": section_id is None,
    })


@course_teacher_required
@require_POST
@transaction.atomic
def reorder(request, course_id, section_id=None, parent_id=None):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    if section_id is not None:
        siblings = get_object_or_404(course.sections, pk=section_id).blocks.all()
    elif parent_id is not None:
        parent = get_object_or_404(course.sections, pk=parent_id, parent__isnull=True)
        siblings = course.sections.filter(parent=parent)
    else:
        siblings = course.sections.filter(parent__isnull=True)
    items = {str(item.pk): item for item in siblings.all()}
    submitted = request.POST.getlist("item")
    if len(submitted) != len(items) or set(submitted) != items.keys():
        return HttpResponseBadRequest("The items changed. Reload the course and try again.")
    ordered = [items[pk] for pk in submitted]
    for position, item in enumerate(ordered, start=1):
        item.position = position
    siblings.bulk_update(ordered, ["position"])
    return redirect("courses:detail", course_id=course_id)


@course_teacher_required
def enrolments(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = EnrolmentForm(request.POST if request.method == "POST" else None, course=course)
    if form.is_valid():
        Enrolment.objects.get_or_create(course=course, student=form.cleaned_data["student"])
        return redirect("courses:enrolments", course_id=course_id)
    return render(request, "courses/enrolments.html", {
        "course": course, "form": form, "students": course.students.order_by("name", "email"),
    })


@course_teacher_required
@require_POST
def remove_student(request, course_id, student_id):
    enrolment = get_object_or_404(Enrolment, course_id=course_id, student_id=student_id)
    enrolment.delete()
    return redirect("courses:enrolments", course_id=course_id)


@login_required
def attachment(request, course_id, block_id):
    blocks = ContentBlock.objects.filter(
        section__course__in=visible_courses(request.user), section__course_id=course_id,
        block_type=ContentBlock.Type.FILE,
    )
    if not is_teacher(request.user):
        blocks = blocks.filter(
            Q(section__parent__isnull=True) | Q(section__parent__is_visible=True),
            is_visible=True, section__is_visible=True,
        )
    block = get_object_or_404(blocks, pk=block_id)
    if not block.attachment:
        raise Http404
    try:
        file = block.attachment.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    response = FileResponse(file, as_attachment=True, filename=PurePosixPath(block.attachment.name).name,
                            content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    return response
