from django.urls import path

from . import views

app_name = "students"

urlpatterns = [
    path("", views.student_list, name="list"),
    path("new/", views.student_create, name="create"),
    path("promotion/", views.promotion_index, name="promotion"),
    path("promotion/<uuid:uuid>/", views.promotion_class, name="promotion_class"),
    path("next-id/", views.next_student_id, name="next_id"),
    path("check-admission-number/", views.check_admission_number, name="check_admission"),
    path("<uuid:uuid>/", views.student_detail, name="detail"),
    path("<uuid:uuid>/edit/", views.student_edit, name="edit"),
]
