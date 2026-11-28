from django.contrib import admin

from .models import Student


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("admission_number", "first_name", "last_name", "school_class", "active")
    list_filter = ("school_class", "active")
    search_fields = ("admission_number", "first_name", "last_name")
    list_select_related = ("school_class",)
    readonly_fields = ("uuid", "created_at", "updated_at")
