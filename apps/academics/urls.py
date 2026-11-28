from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = "academics"

urlpatterns = [
    path("classes/", views.class_list, name="class_list"),
    path("classes/<uuid:uuid>/", views.class_detail, name="class_detail"),
    path("settings/subjects/", views.subject_settings, name="subject_list"),
    path("settings/subjects/new/", views.subject_create, name="subject_create"),
    path("settings/subjects/<uuid:uuid>/", views.subject_edit, name="subject_edit"),
    # Old addresses still work.
    path("subjects/", RedirectView.as_view(pattern_name="academics:subject_list", permanent=True)),
    path("subjects/new/", RedirectView.as_view(pattern_name="academics:subject_create", permanent=True)),
    path("subjects/assign/", views.assign_subjects, name="assign"),
    path("subjects/assign/<uuid:uuid>/remove/", views.unassign_subject, name="unassign"),
]
