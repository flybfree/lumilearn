from django.urls import path

from . import views


app_name = "courses"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("new/", views.edit_course, name="create"),
    path("<int:course_id>/", views.detail, name="detail"),
    path("<int:course_id>/edit/", views.edit_course, name="edit"),
    path("<int:course_id>/delete/", views.delete, name="delete"),
    path("<int:course_id>/enrolments/", views.enrolments, name="enrolments"),
    path("<int:course_id>/enrolments/<int:student_id>/remove/", views.remove_student, name="remove_student"),
    path("<int:course_id>/sections/new/", views.edit_section, name="section_create"),
    path("<int:course_id>/sections/order/", views.reorder, name="section_order"),
    path("<int:course_id>/sections/<int:section_id>/edit/", views.edit_section, name="section_edit"),
    path("<int:course_id>/sections/<int:section_id>/delete/", views.delete, name="section_delete"),
    path("<int:course_id>/sections/<int:section_id>/youtube/", views.youtube_links, name="youtube_links"),
    path("<int:course_id>/sections/<int:section_id>/blocks/order/", views.reorder, name="block_order"),
    path("<int:course_id>/sections/<int:section_id>/blocks/new/<str:block_type>/", views.edit_block, name="block_create"),
    path("<int:course_id>/sections/<int:section_id>/blocks/<int:block_id>/edit/", views.edit_block, name="block_edit"),
    path("<int:course_id>/sections/<int:section_id>/blocks/<int:block_id>/delete/", views.delete, name="block_delete"),
    path("<int:course_id>/files/<int:block_id>/", views.attachment, name="attachment"),
]
