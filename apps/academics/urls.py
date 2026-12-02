from django.urls import path
from django.views.generic import RedirectView

from apps.accounts.decorators import admin_required

from . import views

app_name = "academics"


def _redirect(name):
    return admin_required(RedirectView.as_view(pattern_name=name, permanent=True))


urlpatterns = [
    path("classes/", views.class_list, name="class_list"),
    path("classes/<uuid:uuid>/", views.class_detail, name="class_detail"),
    path("classes/<uuid:uuid>/staff/", views.class_staff_add, name="class_staff_add"),
    path("classes/staff/<uuid:uuid>/", views.class_staff_update, name="class_staff_update"),
    path("classes/staff/<uuid:uuid>/remove/", views.class_staff_remove, name="class_staff_remove"),
    path("settings/subjects/", views.subject_settings, name="subject_list"),
    path("settings/subjects/new/", views.subject_create, name="subject_create"),
    path("settings/subjects/<uuid:uuid>/", views.subject_edit, name="subject_edit"),
    # Old addresses still work.
    path("subjects/", admin_required(RedirectView.as_view(pattern_name="academics:subject_list", permanent=True))),
    path(
        "subjects/new/", admin_required(RedirectView.as_view(pattern_name="academics:subject_create", permanent=True))
    ),
    path("subjects/assign/", views.assign_subjects, name="assign"),
    # Before "unassign": the access-matrix test reuses one object per route and deletes it last.
    path("subjects/<uuid:uuid>/assessment/", views.class_subject_assessment, name="class_subject_assessment"),
    path("subjects/assign/<uuid:uuid>/remove/", views.unassign_subject, name="unassign"),
]
