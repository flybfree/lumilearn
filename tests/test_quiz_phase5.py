from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.courses.models import ContentBlock, Course, Section
from apps.moodle_xml.importer import import_bank, parse_files
from apps.quizzes.models import Answer, Attempt, Question, QuestionCategory, Quiz, QuizQuestion


pytestmark = pytest.mark.django_db
ADVANCED_BANK = b"""<quiz>
<question type="category"><category><text>$course$/Advanced</text></category></question>
<question type="shortanswer"><name><text>Short</text></name>
  <questiontext><text>Name the city.</text></questiontext><usecase>0</usecase>
  <answer fraction="100"><text>Paris*</text><feedback><text>Good short answer.</text></feedback></answer>
</question>
<question type="numerical"><name><text>Number</text></name>
  <questiontext><text>Estimate the value.</text></questiontext>
  <answer fraction="100"><text>12</text><tolerance>0.25</tolerance></answer>
  <answer fraction="50"><text>12</text><tolerance>0.5</tolerance></answer>
</question>
<question type="matching"><name><text>Matching</text></name>
  <questiontext><text>Match each prompt.</text></questiontext>
  <subquestion><text>Prompt A</text><answer><text>Choice A</text></answer></subquestion>
  <subquestion><text>Prompt B</text><answer><text>Choice B</text></answer></subquestion>
  <subquestion><text></text><answer><text>Distractor</text></answer></subquestion>
</question>
<question type="cloze"><name><text>Cloze</text></name>
  <questiontext><text><![CDATA[<p>Choose a color {1:MULTICHOICE:Blue~=Green}
  and supply the length {2:NUMERICAL:=38:0.5#Exact enough}.</p>]]></text></questiontext>
</question>
</quiz>"""


def start_as_student(client, quiz):
    section = Section.objects.create(course=quiz.course, title="Section")
    block = ContentBlock.objects.create(section=section, quiz=quiz, block_type=ContentBlock.Type.QUIZ)
    student = User.objects.create_user("student@example.test", "Student", is_active=True)
    quiz.course.students.add(student)
    client.force_login(student)
    response = client.post(reverse("quizzes:start", args=[block.pk]))
    return block, student, response


def test_imported_question_types_render_autosave_and_grade(client):
    course = Course.objects.create(title="Course", is_published=True)
    bank = parse_files([("advanced.xml", ADVANCED_BANK)])
    assert not bank.skipped
    assert import_bank(bank, "copy", course)["imported"] == 4
    quiz = Quiz.objects.create(course=course, title="Advanced quiz", feedback_mode=Quiz.Feedback.FULL,
                              shuffle_answers=Quiz.Shuffle.ALWAYS)
    questions = {question.name: question for question in Question.objects.filter(course=course)}
    for position, name in enumerate(("Short", "Number", "Matching", "Cloze"), 1):
        QuizQuestion.objects.create(quiz=quiz, question=questions[name], mark=1, position=position)
    block, _, response = start_as_student(client, quiz)
    attempt = quiz.attempts.get()
    first, second, third, fourth = attempt.questions.all()
    page = client.get(response.url).content
    assert b"Paris*" not in page and b"Exact enough" not in page
    assert b"Prompt A" in page and b"Prompt B" in page and b"Distractor" in page
    assert b"[Blank 1]" in page and b"[Blank 2]" in page
    assert b"inputmode=" in page

    match_a, match_b = third.question_snapshot["parts"]
    assert [item["value"] for item in match_a["options"]] == [item["value"] for item in match_b["options"]]
    first_match = next(item["id"] for item in match_a["options"] if item["value"] == "Choice A")
    color, _ = fourth.question_snapshot["parts"]
    green = next(item["id"] for item in color["options"] if item["value"] == "Green")
    autosave = reverse("quizzes:autosave", args=[block.pk, attempt.pk])
    assert client.post(autosave, {"question": second.pk, "answer": "Infinity"}).status_code == 400
    assert client.post(autosave, {"question": fourth.pk, "answer": [green, ""]}).status_code == 200
    assert client.post(autosave, {"question": third.pk, "answer": ["fake", ""]}).status_code == 400
    assert client.get(response.url).content.count(b" selected") >= 1
    submit = client.post(reverse("quizzes:save_page", args=[block.pk, attempt.pk]), {
        "intent": "submit", "page": 1, f"answer-{first.pk}": "pARIS, France",
        f"answer-{second.pk}": "12.25", f"answer-{third.pk}": [first_match, ""],
        f"answer-{fourth.pk}": [green, "39"],
    })
    assert submit.status_code == 302
    attempt.refresh_from_db()
    assert attempt.score == Decimal("2.8333")
    review = client.get(submit.url).content
    assert b"Good short answer." in review and b"Unanswered" in review


def test_teacher_authors_new_types_and_uses_a_pool_without_fixed_questions(client):
    teacher = User.objects.create_superuser("teacher@example.test", "Teacher")
    client.force_login(teacher)
    course = Course.objects.create(title="Course", is_published=True)
    root = QuestionCategory.objects.create(course=course, name="Bank")
    child = QuestionCategory.objects.create(course=course, name="Nested", parent=root)
    author = reverse("quizzes:question_create", args=[course.pk])
    data = {"name": "Number", "question_type": "numerical", "text": "Estimate the value.",
            "answer_key": "12|-0.25", "category": child.pk}
    assert b"non-negative tolerances" in client.post(author, data).content
    data["answer_key"] = "12|0.25"
    assert client.post(author, data).status_code == 302
    assert client.post(author, {"name": "Short", "question_type": "shortanswer", "text": "Give a city.",
                                "answer_key": "Paris", "category": root.pk}).status_code == 302
    assert client.post(author, {"name": "Match", "question_type": "matching", "text": "Match the colors.",
                                "answer_key": "Sky|Blue\nGrass|Green\n|Red", "category": root.pk}).status_code == 302
    assert client.post(author, {"name": "Fill", "question_type": "cloze",
                                "text": "A city is {1:SHORTANSWER:=Paris}."}).status_code == 302
    assert Question.objects.get(name="Fill").text == "A city is  [Blank 1] ."

    quiz_url = reverse("quizzes:create", args=[course.pk])
    quiz_data = {
        "title": "Random draw", "time_limit_minutes": 0, "attempt_limit": 1, "questions_per_page": 10,
        "navigation": Quiz.Navigation.FREE, "shuffle_answers": Quiz.Shuffle.QUESTION,
        "feedback_mode": Quiz.Feedback.FULL, "grading_method": Quiz.Grading.BEST,
        "pool_category": root.pk, "pool_size": 4, "pool_mark": "2.5",
        "quiz_questions-TOTAL_FORMS": 0, "quiz_questions-INITIAL_FORMS": 0,
    }
    assert b"too few unused questions" in client.post(quiz_url, quiz_data).content
    quiz_data["pool_size"] = 3
    assert client.post(quiz_url, quiz_data).status_code == 302
    quiz = Quiz.objects.get()
    assert not quiz.quiz_questions.exists()
    block, _, response = start_as_student(client, quiz)
    attempt = Attempt.objects.get()
    assert attempt.max_score == Decimal("7.5")
    assert client.post(reverse("quizzes:start", args=[block.pk])).url == response.url
    assert {row.question_snapshot["type"] for row in attempt.questions.all()} == {"shortanswer", "numerical", "matching"}


def test_random_draw_excludes_fixed_questions_and_stays_in_course(client):
    course = Course.objects.create(title="Course", is_published=True)
    bank = QuestionCategory.objects.create(course=course, name="Bank")
    other_course = Course.objects.create(title="Other")
    other_bank = QuestionCategory.objects.create(course=other_course, name="Bank")

    def make_question(name, owner, category):
        question = Question.objects.create(course=owner, category=category, name=name, text=name,
                                           question_type=Question.Type.TRUE_FALSE)
        Answer.objects.create(question=question, text="True", fraction=1)
        Answer.objects.create(question=question, text="False", fraction=0)
        return question

    fixed = make_question("Fixed", course, bank)
    make_question("Drawn", course, bank)
    make_question("Foreign", other_course, other_bank)
    quiz = Quiz.objects.create(course=course, title="Quiz", pool_category=bank, pool_size=1)
    QuizQuestion.objects.create(quiz=quiz, question=fixed, mark=2)
    _, _, _ = start_as_student(client, quiz)
    attempt = quiz.attempts.get()
    assert [question.question_snapshot["text"] for question in attempt.questions.all()] == ["Fixed", "Drawn"]
    assert attempt.max_score == 3
