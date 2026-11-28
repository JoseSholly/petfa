from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.assessments import views as assessment_views

urlpatterns = [
    path("accounts/login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
    path("students/", include("apps.students.urls")),
    path("assessments/", include("apps.assessments.urls")),
    path("results/", assessment_views.results_index, name="results_index"),
    path("", include("apps.academics.urls")),
    path("", include("apps.core.urls")),
]

admin.site.site_header = "School administration"
