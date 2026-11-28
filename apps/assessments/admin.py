from django.contrib import admin

from .models import AssessmentComponent, AssessmentScheme, StudentScore


class ComponentInline(admin.TabularInline):
    model = AssessmentComponent
    extra = 0
    readonly_fields = ("uuid",)


@admin.register(AssessmentScheme)
class AssessmentSchemeAdmin(admin.ModelAdmin):
    list_display = ("class_subject", "academic_year", "term")
    list_filter = ("academic_year", "term")
    list_select_related = ("class_subject__school_class", "class_subject__subject")
    inlines = [ComponentInline]
    readonly_fields = ("uuid", "created_at", "updated_at")


@admin.register(StudentScore)
class StudentScoreAdmin(admin.ModelAdmin):
    list_display = ("student", "component", "score", "entered_by", "updated_at")
    list_select_related = ("student", "component", "entered_by")
    readonly_fields = ("uuid", "created_at", "updated_at")
