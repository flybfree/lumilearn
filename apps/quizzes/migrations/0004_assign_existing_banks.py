from django.db import migrations


def assign_existing_banks(apps, schema_editor):
    db = schema_editor.connection.alias
    courses = apps.get_model("courses", "Course").objects.using(db)
    blocks = apps.get_model("courses", "ContentBlock").objects.using(db)
    quizzes = apps.get_model("quizzes", "Quiz").objects.using(db)
    questions = apps.get_model("quizzes", "Question").objects.using(db)
    categories = apps.get_model("quizzes", "QuestionCategory").objects.using(db)
    answers = apps.get_model("quizzes", "Answer").objects.using(db)
    entries = apps.get_model("quizzes", "QuizQuestion").objects.using(db)
    attempts = apps.get_model("quizzes", "Attempt").objects.using(db)

    course_ids = list(courses.order_by("pk").values_list("pk", flat=True)[:2])
    if len(course_ids) == 1:
        for rows in (categories, questions, quizzes):
            rows.filter(course_id__isnull=True).update(course_id=course_ids[0])
        return
    if not course_ids:
        return

    def fields_for(row, omit):
        return {field.attname: getattr(row, field.attname) for field in row._meta.concrete_fields
                if not field.primary_key and field.attname not in omit}

    category_copies = {}
    question_copies = {}

    def copy_category(category, course_id):
        if not category:
            return None
        key = (category.pk, course_id)
        if key not in category_copies:
            parent_id = copy_category(category.parent, course_id)
            copy, _ = categories.get_or_create(course_id=course_id, name=category.name, parent_id=parent_id)
            category_copies[key] = copy.pk
        return category_copies[key]

    def copy_question(question, course_id):
        key = (question.pk, course_id)
        if key not in question_copies:
            copy = questions.create(
                course_id=course_id, category_id=copy_category(question.category, course_id),
                **fields_for(question, {"course_id", "category_id"}),
            )
            for answer in answers.filter(question_id=question.pk):
                answers.create(question_id=copy.pk, **fields_for(answer, {"question_id"}))
            question_copies[key] = copy.pk
        return question_copies[key]

    for quiz in list(quizzes.filter(course_id__isnull=True)):
        linked_blocks = blocks.filter(quiz_id=quiz.pk)
        linked_attempts = attempts.filter(quiz_id=quiz.pk)
        owners = sorted(set(linked_blocks.values_list("section__course_id", flat=True))
                        | set(linked_attempts.values_list("course_id", flat=True)))
        if not owners:
            continue
        original_entries = list(entries.filter(quiz_id=quiz.pk).select_related("question__category"))
        for index, course_id in enumerate(owners):
            if index == 0:
                quizzes.filter(pk=quiz.pk).update(course_id=course_id)
                for entry in original_entries:
                    entries.filter(pk=entry.pk).update(question_id=copy_question(entry.question, course_id))
            else:
                copy = quizzes.create(course_id=course_id, **fields_for(quiz, {"course_id"}))
                for entry in original_entries:
                    entries.create(quiz_id=copy.pk, question_id=copy_question(entry.question, course_id),
                                   position=entry.position, mark=entry.mark)
                linked_blocks.filter(section__course_id=course_id).update(quiz_id=copy.pk)
                linked_attempts.filter(course_id=course_id).update(quiz_id=copy.pk)


class Migration(migrations.Migration):
    dependencies = [
        ("quizzes", "0003_remove_questioncategory_unique_root_question_category_and_more"),
    ]

    operations = [migrations.RunPython(assign_existing_banks)]
