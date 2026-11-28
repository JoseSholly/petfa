from django.conf import settings
from django.db import models

from apps.core.models import BaseModel
from apps.core.terms import TERM_CHOICES
from apps.students.models import Student


class ReportRemark(BaseModel):
    """Class teacher's and head teacher's remarks for one pupil's term report card."""

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="report_remarks")
    academic_year = models.CharField(max_length=9)
    term = models.CharField(max_length=6, choices=TERM_CHOICES)
    teacher_remark = models.TextField(blank=True)
    head_remark = models.TextField(blank=True)
    teacher_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    head_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "academic_year", "term"], name="one_remark_per_report"),
        ]

    def __str__(self):
        return f"{self.student} · {self.get_term_display()} {self.academic_year}"
