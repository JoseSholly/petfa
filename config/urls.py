from django.contrib import admin
from django.urls import include, path

from apps.accounts.admin import admin_login
from apps.assessments import views as assessment_views

urlpatterns = [
    path("", include("apps.accounts.urls")),
    path("admin/login/", admin_login, name="admin_login_redirect"),
    path("admin/", admin.site.urls),
    path("students/", include("apps.students.urls")),
    path("assessments/", include("apps.assessments.urls")),
    path("results/", assessment_views.results_index, name="results_index"),
    path("reports/", include("apps.reports.urls")),
    path("payments/", include("apps.payments.urls")),
    path("", include("apps.academics.urls")),
    path("", include("apps.core.urls")),
]
