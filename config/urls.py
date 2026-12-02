from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path

from apps.accounts import views
from apps.accounts.throttle import ThrottledAuthenticationForm
from apps.courses.views import dashboard


urlpatterns = [
    path("", dashboard, name="home"),
    path("courses/", include("apps.courses.urls")),
    path("quizzes/", include("apps.quizzes.urls")),
    path("question-import/", include("apps.moodle_xml.urls")),
    path("login/", LoginView.as_view(authentication_form=ThrottledAuthenticationForm), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("account/password/", views.AccountPasswordView.as_view(), name="password_change"),
    path("teachers/", views.teachers, name="teachers"),
    path("teachers/<int:pk>/resend/", views.resend_teacher_invite, name="resend_teacher_invite"),
    path("students/", views.students, name="students"),
    path("students/<int:pk>/resend/", views.resend_invite, name="resend_invite"),
    path("invite/<uidb64>/<token>/", views.AcceptInviteView.as_view(), name="accept_invite"),
    path("admin/", admin.site.urls),
]
