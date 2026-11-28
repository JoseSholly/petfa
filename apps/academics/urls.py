from django.urls import path

from . import views

app_name = "academics"

urlpatterns = [
    path("classes/", views.class_list, name="class_list"),
    path("classes/<uuid:uuid>/", views.class_detail, name="class_detail"),
    path("subjects/", views.subject_list, name="subject_list"),
    path("subjects/new/", views.subject_create, name="subject_create"),
    path("subjects/assign/", views.assign_subjects, name="assign"),
    path("subjects/assign/<uuid:uuid>/remove/", views.unassign_subject, name="unassign"),
]
