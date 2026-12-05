from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("students/", views.student_balances, name="students"),
    path("log/", views.payment_log, name="log"),
    path("record/", views.record_payment, name="record"),
    path("lookup/", views.student_lookup, name="lookup"),
    path("balance/", views.balance_card, name="balance"),
    path("fees/", views.fees, name="fees"),
    path("student/<uuid:uuid>/", views.student_statement, name="statement"),
    path("<uuid:uuid>/receipt/", views.receipt, name="receipt"),
    path("<uuid:uuid>/void/", views.void_payment, name="void"),
]
