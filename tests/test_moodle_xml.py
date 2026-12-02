import base64
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import User
from apps.courses.models import Course
from apps.moodle_xml.importer import import_bank, parse_files
from apps.moodle_xml.models import ImportDraft
from apps.quizzes.assets import asset_urls, insert_assets
from apps.quizzes.engine import grade
from apps.quizzes.models import Question, QuestionAsset, QuestionCategory


pytestmark = pytest.mark.django_db
ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZ1kAAAAASUVORK5CYII="
)
XML = f"""<quiz>
<question type="category"><category><text>$course$/Networks/Chapter 1</text></category></question>
<question type="multichoice">
  <name><text>Sample question</text></name>
  <questiontext format="html"><text><![CDATA[<p>Choose three.</p>
    <img src="@@PLUGINFILE@@/image.png" alt="Diagram"><script>bad()</script>]]></text>
    <file name="image.png" path="/" encoding="base64">{base64.b64encode(PNG).decode()}</file>
  </questiontext>
  <generalfeedback><text>See option B.</text></generalfeedback>
  <defaultgrade>2.5</defaultgrade><penalty>0.3333333</penalty><single>false</single><shuffleanswers>0</shuffleanswers>
  <answer fraction="33.3333"><text>First</text><feedback><text>Feedback</text></feedback></answer>
  <answer fraction="33.3333"><text>Second</text></answer>
  <answer fraction="33.3333"><text>Third</text></answer>
  <answer fraction="-50"><text>None of the above</text></answer>
</question>
<question type="essay"><name><text>Essay example</text></name></question>
<question type="description"><name><text>Description example</text></name></question>
<question type="cloze"><name><text>Cloze example</text></name></question>
<question type="matching"><name><text>Matching example</text></name></question>
<question type="numerical"><name><text>Numerical example</text></name></question>
<question type="shortanswer"><name><text>Short answer example</text></name></question>
</quiz>""".encode()


def test_import_all_reference_banks_and_sample_questions():
    course = Course.objects.create(title="Networking")
    samples = sorted((ROOT / "SampleQuestions").glob("*.xml"))
    converted = sorted((ROOT / "reference" / "converted_xml").glob("*.xml"))
    assert len(samples) == 2 and len(converted) == 41
    for paths, expected in [(samples, 60), (converted, 1370)]:
        bank = parse_files([(path.name, path.read_bytes()) for path in paths])
        assert not bank.skipped
        assert len(bank.questions) == expected
        assert import_bank(bank, "copy", course)["imported"] == expected
    assert Question.objects.count() == 1430
    assert Question.objects.filter(question_type=Question.Type.MULTIPLE).count() == 164


def test_preview_import_duplicates_assets_and_bank_search(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    course = Course.objects.create(title="Networks")
    upload = reverse("moodle_xml:upload", args=[course.pk])
    response = client.post(upload, {"files": SimpleUploadedFile("first.xml", XML)}, follow=True)
    assert b"0 possible duplicates" in response.content
    assert b"Essay example" in response.content and b"answer letter" in response.content
    assert not Question.objects.exists()
    draft = ImportDraft.objects.get()
    commit = reverse("moodle_xml:commit", args=[course.pk, draft.pk])
    response = client.post(commit, {"duplicates": "skip"}, follow=True)
    assert b"Imported 1 questions" in response.content
    assert client.post(commit, {"duplicates": "copy"}).status_code == 404

    question = Question.objects.get()
    assert question.category.name == "Chapter 1" and question.category.parent.name == "Networks"
    assert question.default_mark == 2.5 and str(question.penalty) == "0.3333333"
    assert not question.shuffle_answers
    assert "bad()" not in question.text
    assert QuestionAsset.objects.count() == 1
    assert "data:image/png;base64," in insert_assets(question.text, asset_urls([question.text]))
    answers = list(question.answers.all())
    assert answers[-1].keep_in_place and answers[-1].fraction == -0.5
    assert answers[0].feedback == "Feedback"
    assert grade({"type": question.question_type, "answers": [
        {"id": str(answer.pk), "fraction": str(answer.fraction)} for answer in answers
    ]}, [str(answer.pk) for answer in answers[:3]]) == 1

    bank_url = reverse("quizzes:bank_questions", args=[course.pk])
    root = QuestionCategory.objects.get(parent=None)
    response = client.get(bank_url, {"category": root.pk, "q": "sample"})
    assert response.json()["questions"] == [{
        "id": question.pk, "name": "Sample question", "type": "Multiple choice (multiple answers)",
        "bank": "first / Networks / Chapter 1", "mark": "2.50",
    }]
    original_id = question.pk
    update = parse_files([("first.xml", XML.replace(b"Feedback", b"Updated feedback"))])
    assert import_bank(update, "replace", course)["replaced"] == 1
    assert Question.objects.get().pk == original_id
    assert question.answers.first().feedback == "Updated feedback"


def test_multi_file_upload_keeps_bank_labels_and_moodle_topics(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    course = Course.objects.create(title="Networking")
    upload = reverse("moodle_xml:upload", args=[course.pk])
    files = [
        SimpleUploadedFile("Core_topics.xml", XML),
        SimpleUploadedFile("Review_topics.xml", XML),
    ]
    preview = client.post(upload, {"files": files}, follow=True)
    assert b"Core topics" in preview.content and b"Review topics" in preview.content
    assert b"0 possible duplicates" in preview.content
    draft = ImportDraft.objects.get()
    assert client.post(reverse("moodle_xml:commit", args=[course.pk, draft.pk]), {
        "duplicates": "skip",
    }).status_code == 302
    roots = list(QuestionCategory.objects.filter(course=course, parent=None))
    assert [(root.name, root.import_filename) for root in roots] == [
        ("Core topics", "Core_topics.xml"), ("Review topics", "Review_topics.xml"),
    ]
    bank_url = reverse("quizzes:bank_questions", args=[course.pk])
    for root in roots:
        result = client.get(bank_url, {"category": root.pk}).json()
        assert [q["bank"] for q in result["questions"]] == [f"{root.name} / Networks / Chapter 1"]
    assert Question.objects.filter(course=course).count() == 2
    assert import_bank(parse_files([("Core_topics.xml", XML)]), "skip", course)["duplicates_skipped"] == 1
    changed_topic = XML.replace(b"/Chapter 1", b"/Chapter 2")
    assert import_bank(parse_files([("Core_topics.xml", changed_topic)]), "skip", course)["imported"] == 1
    assert QuestionCategory.objects.filter(course=course, parent=None).count() == 2


def test_import_rejects_document_types_and_checks_preview_ownership(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    other = User.objects.create_superuser("other@example.com", "Other")
    client.force_login(teacher)
    course = Course.objects.create(title="Networks")
    upload = reverse("moodle_xml:upload", args=[course.pk])
    data = b'<!DOCTYPE quiz [<!ENTITY external SYSTEM "file:///secret">]><quiz>&external;</quiz>'
    response = client.post(upload, {"files": SimpleUploadedFile("invalid.xml", data)})
    assert b"no document type declaration" in response.content
    assert not ImportDraft.objects.exists()
    response = client.post(upload, {"files": SimpleUploadedFile("valid.xml", XML)})
    client.force_login(other)
    assert client.get(response.url).status_code == 404


def test_bank_imports_and_duplicate_checks_are_course_specific(client):
    teacher = User.objects.create_superuser("teacher@example.com", "Teacher")
    client.force_login(teacher)
    first = Course.objects.create(title="First")
    second = Course.objects.create(title="Second")
    bank = parse_files([("sample.xml", XML)])
    assert import_bank(bank, "skip", first)["imported"] == 1
    response = client.post(reverse("moodle_xml:upload", args=[second.pk]), {
        "files": SimpleUploadedFile("sample.xml", XML),
    }, follow=True)
    assert b"0 possible duplicates" in response.content
    draft = ImportDraft.objects.get()
    wrong_commit = reverse("moodle_xml:commit", args=[first.pk, draft.pk])
    assert client.post(wrong_commit, {"duplicates": "skip"}).status_code == 404
    right_commit = reverse("moodle_xml:commit", args=[second.pk, draft.pk])
    assert client.post(right_commit, {"duplicates": "skip"}).status_code == 302
    first_question = Question.objects.get(course=first)
    second_question = Question.objects.get(course=second)
    assert first_question.category_id != second_question.category_id
    results = client.get(reverse("quizzes:bank_questions", args=[first.pk])).json()["questions"]
    assert [question["id"] for question in results] == [first_question.pk]
    foreign_category = client.get(reverse("quizzes:bank_questions", args=[first.pk]), {
        "category": second_question.category_id,
    })
    assert foreign_category.json()["questions"] == []
    assert client.get(reverse("quizzes:question_edit", args=[first.pk, second_question.pk])).status_code == 404
