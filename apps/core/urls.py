from django.urls import path

from . import views

urlpatterns = [
    path("", views.landing, name="landing"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("analytics/", views.analytics, name="analytics"),
    path("search/", views.global_search, name="search"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/new-session/", views.new_session, name="new_session"),
]
