from django.urls import path

from . import views

app_name = "assessments"

urlpatterns = [
    path("", views.scheme_list, name="list"),
    path("new/", views.scheme_create, name="create"),
    path("enter-scores/", views.enter_scores, name="enter_scores"),
    path("hx/subjects/", views.hx_class_subjects, name="hx_subjects"),
    path("<uuid:uuid>/edit/", views.scheme_edit, name="edit"),
    path("<uuid:uuid>/scores/", views.score_entry, name="scores"),
    path("<uuid:uuid>/results/", views.results, name="results"),
]
