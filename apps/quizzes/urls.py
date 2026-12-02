from django.shortcuts import redirect
from django.urls import include, path

from . import student, teacher


app_name = "quizzes"

course_patterns = [
    path("", teacher.dashboard, name="dashboard"),
    path("questions/new/", teacher.question_editor, name="question_create"),
    path("questions/bank/", teacher.bank_questions, name="bank_questions"),
    path("questions/<int:pk>/edit/", teacher.question_editor, name="question_edit"),
    path("questions/<int:pk>/delete/", teacher.delete_question, name="question_delete"),
    path("categories/new/", teacher.category_editor, name="category_create"),
    path("new/", teacher.quiz_editor, name="create"),
    path("<int:pk>/edit/", teacher.quiz_editor, name="edit"),
    path("<int:pk>/attempts/", teacher.attempts, name="attempts"),
    path("<int:pk>/attempts.csv", teacher.export_attempts, name="attempts_csv"),
    path("<int:pk>/attempts/<int:attempt_id>/delete/", teacher.delete_attempt, name="delete_attempt"),
    path("attempts/<int:attempt_id>/review/", student.review, name="teacher_review"),
]

urlpatterns = [
    path("", lambda request: redirect("courses:dashboard"), name="legacy_dashboard"),
    path("course/<int:course_id>/", include(course_patterns)),
    path("course-block/<int:block_id>/", student.landing, name="landing"),
    path("course-block/<int:block_id>/start/", student.start, name="start"),
    path("course-block/<int:block_id>/<int:attempt_id>/", student.take, name="take"),
    path("course-block/<int:block_id>/<int:attempt_id>/autosave/", student.autosave, name="autosave"),
    path("course-block/<int:block_id>/<int:attempt_id>/save/", student.save_page, name="save_page"),
    path("course-block/<int:block_id>/<int:attempt_id>/review/", student.review, name="review"),
]
