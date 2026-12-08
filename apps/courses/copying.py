import logging

from django.db import transaction

from apps.quizzes.models import Answer, Question, QuestionCategory, Quiz, QuizQuestion

from .models import ContentBlock, Course, Section


logger = logging.getLogger(__name__)


def duplicate_row(row, **changes):
    fields = {
        field.attname: getattr(row, field.attname)
        for field in row._meta.concrete_fields if not field.primary_key
    }
    return type(row)(**(fields | changes))


def copy_quizzes(source, course):
    quizzes = list(Quiz.objects.select_for_update().filter(course=source).order_by("pk"))
    questions = list(Question.objects.select_for_update().filter(course=source).order_by("pk"))
    categories = {category.pk: category for category in QuestionCategory.objects.filter(course=source)}
    category_ids = {None: None}

    def copy_category(pk):
        if pk not in category_ids:
            original = categories[pk]
            clone = duplicate_row(original, course_id=course.pk, parent_id=copy_category(original.parent_id))
            clone.save()
            category_ids[pk] = clone.pk
        return category_ids[pk]

    for category_id in categories:
        copy_category(category_id)
    question_copies = Question.objects.bulk_create([
        duplicate_row(question, course_id=course.pk, category_id=category_ids[question.category_id])
        for question in questions
    ])
    question_ids = {original.pk: clone.pk for original, clone in zip(questions, question_copies)}
    Answer.objects.bulk_create([
        duplicate_row(answer, question_id=question_ids[answer.question_id])
        for answer in Answer.objects.filter(question_id__in=question_ids)
    ])
    quiz_copies = Quiz.objects.bulk_create([
        duplicate_row(quiz, course_id=course.pk, pool_category_id=category_ids[quiz.pool_category_id])
        for quiz in quizzes
    ])
    quiz_ids = {original.pk: clone.pk for original, clone in zip(quizzes, quiz_copies)}
    QuizQuestion.objects.bulk_create([
        duplicate_row(entry, quiz_id=quiz_ids[entry.quiz_id], question_id=question_ids[entry.question_id])
        for entry in QuizQuestion.objects.filter(quiz_id__in=quiz_ids)
    ])
    return quiz_ids


def copy_course(source_id, title):
    written_files = []
    try:
        with transaction.atomic():
            source = Course.objects.select_for_update().get(pk=source_id)
            course = duplicate_row(source, title=title, is_published=False)
            course.save()
            quiz_ids = copy_quizzes(source, course)
            section_ids = {}
            sections = list(source.sections.all())
            for section in sorted(sections, key=lambda section: section.parent_id is not None):
                clone = duplicate_row(section, course_id=course.pk, parent_id=section_ids.get(section.parent_id))
                clone.save()
                section_ids[section.pk] = clone.pk
            for block in ContentBlock.objects.filter(section_id__in=section_ids):
                clone = duplicate_row(
                    block, section_id=section_ids[block.section_id], quiz_id=quiz_ids.get(block.quiz_id), attachment="",
                )
                if block.attachment:
                    with block.attachment.open("rb") as attachment:
                        clone.attachment.save(block.filename, attachment, save=False)
                        written_files.append((clone.attachment.storage, clone.attachment.name))
                clone.save()
            return course
    except Exception:
        for storage, name in written_files:
            try:
                storage.delete(name)
            except Exception:
                logger.exception("Could not remove an attachment from a failed course copy.")
        raise
