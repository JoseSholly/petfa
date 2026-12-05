from django.contrib import admin

from .models import Payment, TermFee


@admin.register(TermFee)
class TermFeeAdmin(admin.ModelAdmin):
    list_display = ("school_class", "academic_year", "term", "amount", "updated_at")
    list_filter = ("academic_year", "term", "school_class")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    """Read-only: payments are recorded and voided in the app, so the audit log stays complete."""

    list_display = (
        "receipt_number",
        "student",
        "school_class",
        "academic_year",
        "term",
        "amount",
        "paid_on",
        "voided_at",
    )
    list_filter = ("academic_year", "term", "method", "school_class")
    search_fields = ("receipt_number", "student__first_name", "student__last_name", "student__student_id")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
