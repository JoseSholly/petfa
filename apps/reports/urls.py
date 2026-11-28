from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report_index, name="index"),
    path("class/<uuid:uuid>/", views.class_report, name="class"),
    path("class/<uuid:uuid>/remarks/", views.class_remarks, name="remarks"),
    path("class/<uuid:uuid>/print/", views.class_print, name="print"),
    path("student/<uuid:uuid>/", views.student_report, name="student"),
]
