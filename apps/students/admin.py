from django.contrib import admin

from .models import Enrollment, Student


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("student_id", "first_name", "last_name", "school_class", "admission_year", "active")
    list_filter = ("school_class", "admission_year", "active")
    search_fields = ("student_id", "admission_number", "first_name", "last_name")
    list_select_related = ("school_class",)
    readonly_fields = ("student_id", "admission_year", "uuid", "created_at", "updated_at")

    def save_model(self, request, obj, form, change):
        if not change:  # new students get their PETFA ID from the service
            from .services import StudentService

            data = {k: getattr(obj, k) for k in StudentService.EDITABLE_FIELDS}
            created = StudentService(request.user).register(data)
            obj.pk, obj.student_id, obj.admission_year = created.pk, created.student_id, created.admission_year
            obj._state.adding = False
            return
        super().save_model(request, obj, form, change)


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "school_class", "academic_year", "outcome", "session_average")
    list_filter = ("academic_year", "school_class", "outcome")
    search_fields = ("student__student_id", "student__first_name", "student__last_name")
    list_select_related = ("student", "school_class")
    readonly_fields = ("uuid", "created_at", "updated_at", "decided_by", "decided_at")
