from django.contrib import admin

from .models import ClassSubject, SchoolClass, Subject
from .services import ensure_assessments


@admin.register(SchoolClass)
class SchoolClassAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "level_order", "active")
    readonly_fields = ("uuid", "created_at", "updated_at")


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "active")
    search_fields = ("name", "code")
    readonly_fields = ("uuid", "created_at", "updated_at")


@admin.register(ClassSubject)
class ClassSubjectAdmin(admin.ModelAdmin):
    list_display = ("school_class", "subject")
    list_filter = ("school_class",)
    list_select_related = ("school_class", "subject")
    readonly_fields = ("uuid", "created_at", "updated_at")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        ensure_assessments([obj])  # same as assigning in Settings → Subjects
