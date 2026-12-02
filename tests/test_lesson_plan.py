from io import BytesIO
from zipfile import ZipFile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from lxml import etree

from apps.accounts.models import User
from apps.courses.lesson_plan import parse_lesson_plan
from apps.courses.models import Course, LessonPlanDraft


def lesson_document(paragraphs=None):
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    w = "{" + namespace + "}"
    document = etree.Element(w + "document", nsmap={"w": namespace})
    body = etree.SubElement(document, w + "body")
    day = [
        ("Day 1", False), ("Objectives: Define the topic.", False), ("Lecture Topics:", False),
        ("Example topic: key <concept>", True), ("Textbook Readings: Chapter 1", False),
        ("Instructor Preparation:", False), ("Private teacher notes", False), ("Assignments:", False),
        ("Textbook Readings: Chapter 2", True),
    ]
    if paragraphs is None:
        paragraphs = day + day + [("Day 2", False), ("Objectives: Finish the project", False)]
    for text, bullet in paragraphs:
        paragraph = etree.SubElement(body, w + "p")
        if bullet:
            etree.SubElement(etree.SubElement(paragraph, w + "pPr"), w + "numPr")
        etree.SubElement(etree.SubElement(paragraph, w + "r"), w + "t").text = text
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", etree.tostring(document))
    return output.getvalue()


def test_lesson_titles_and_readings_inside_student_preparation():
    document = lesson_document([
        ("Daily Lesson Plan – Lesson 1— Linux Fundamentals", False),
        ("Lecture Topic:", False),
        ("System layers", False),
        ("Lab(s):", False),
        ("Lesson 1 – Practice Exercises", False),
        ("Practice activity", False),
        ("Student Preparation and Required Materials::", False),
        ("Read selection from McGraw-Hill text: Chapter 1", True),
        ("Required materials: workbook", True),
        ("Assignments:", False),
        ("Complete worksheet", False),
        ("Lesson 2 — The Shell", False),
        ("Objectives: Use the shell", False),
    ])
    days, repeats = parse_lesson_plan(BytesIO(document))
    assert not repeats
    assert [day["title"] for day in days] == ["Lesson 1 · Linux Fundamentals", "Lesson 2 · The Shell"]
    groups = days[0]["groups"]
    assert [entry["text"] for entry in groups["Lecture Topics"]] == ["System layers"]
    assert [entry["text"] for entry in groups["Textbook Readings"]] == ["Read selection from McGraw-Hill text: Chapter 1"]
    assert [entry["text"] for entry in groups["Assignments"]] == ["Complete worksheet"]


@pytest.mark.django_db
def test_lesson_import_previews_and_builds_editable_days(client):
    teacher = User.objects.create_superuser("teacher@example.test", "Teacher")
    client.force_login(teacher)
    response = client.post(reverse("courses:lesson_upload"), {
        "file": SimpleUploadedFile("Lesson.docx", lesson_document()),
    }, follow=True)
    assert b"2 days" in response.content
    assert b"Repeated day headings" in response.content
    assert b"Private teacher notes" not in response.content
    assert not Course.objects.exists()
    draft = LessonPlanDraft.objects.get()
    commit = reverse("courses:lesson_commit", args=[draft.pk])
    response = client.post(commit, {"title": "Imported course"}, follow=True)
    assert response.status_code == 200
    assert client.post(commit, {"title": "Duplicate course"}).status_code == 404
    course = Course.objects.get()
    assert not course.is_published
    first, second = course.sections.filter(parent__isnull=True)
    assert [first.title, second.title] == ["Day 1", "Day 2"]
    groups = list(first.subsections.all())
    assert [group.title for group in groups] == ["Objectives", "Lecture Topics", "Textbook Readings", "Assignments"]
    assert groups[1].blocks.get().text == "<ul><li>Example topic: key &lt;concept&gt;</li></ul>"
    assert groups[3].blocks.get().text == "<ul><li>Textbook Readings: Chapter 2</li></ul>"
    assert not second.subsections.get(title="Assignments").blocks.exists()
    assert response.content.count(b"course-subsection-heading") == 8

    order_url = reverse("courses:subsection_order", args=[course.pk, first.pk])
    assert client.post(order_url, {"item": [group.pk for group in reversed(groups)]}).status_code == 302
    assert first.subsections.first().title == "Assignments"
    course.is_published = True
    course.save()
    first.is_visible = False
    first.save()
    student = User.objects.create_user("student@example.test", "Student", is_active=True)
    course.students.add(student)
    client.force_login(student)
    response = client.get(reverse("courses:detail", args=[course.pk]))
    assert b"Finish the project" in response.content
    assert b"Define the topic" not in response.content
