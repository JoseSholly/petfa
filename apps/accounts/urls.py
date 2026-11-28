from django.urls import path

from . import staff_views, views

urlpatterns = [
    path("accounts/login/", views.login_view, name="login"),
    path("accounts/logout/", views.logout_view, name="logout"),
    path("account/", views.my_account, name="my_account"),
    path("account/password/", views.password_change_view, name="account_password"),
    path("settings/permissions/", staff_views.permissions_view, name="permissions"),
    path("settings/audit-log/", staff_views.audit_log, name="audit_log"),
    path("settings/staff/", staff_views.staff_list, name="staff_list"),
    path("settings/staff/new/", staff_views.staff_create, name="staff_create"),
    path("settings/staff/<uuid:uuid>/", staff_views.staff_detail, name="staff_detail"),
    path("settings/staff/<uuid:uuid>/edit/", staff_views.staff_edit, name="staff_edit"),
    path("settings/staff/<uuid:uuid>/credentials/", staff_views.staff_credentials, name="staff_credentials"),
    path("settings/staff/<uuid:uuid>/reset-password/", staff_views.staff_reset_password, name="staff_reset_password"),
    path("settings/staff/<uuid:uuid>/assignments/", staff_views.staff_assignments, name="staff_assignments"),
    path("settings/staff/<uuid:uuid>/active/", staff_views.staff_set_active, name="staff_set_active"),
]
