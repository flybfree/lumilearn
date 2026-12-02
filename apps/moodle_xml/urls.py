from django.shortcuts import redirect
from django.urls import path

from . import views


app_name = "moodle_xml"

urlpatterns = [
    path("", lambda request: redirect("courses:dashboard"), name="legacy_upload"),
    path("<int:course_id>/", views.upload, name="upload"),
    path("<int:course_id>/<uuid:draft_id>/", views.preview, name="preview"),
    path("<int:course_id>/<uuid:draft_id>/commit/", views.commit, name="commit"),
]
