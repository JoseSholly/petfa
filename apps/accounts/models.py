import uuid

from django.conf import settings
from django.db import models

from apps.academics.models import SchoolClass, Subject
from apps.core.models import BaseModel

from .capabilities import Capability


class StaffProfile(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    full_name = models.CharField(max_length=120)
    must_change_password = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.full_name


class StaffAccess(models.Model):
    """Holds the staff capability permissions. It has no rows of its own."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [(cap.codename, cap.label) for cap in Capability]
        verbose_name = verbose_name_plural = "staff capabilities"

    def __str__(self):
        return "Staff capabilities"


class TeachingAssignment(BaseModel):
    """What a staff member teaches in one session: a whole class, or some of its subjects."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="assignments")
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="assignments")
    academic_year = models.CharField(max_length=9)
    is_class_teacher = models.BooleanField(default=False)
    subjects = models.ManyToManyField(Subject, blank=True, related_name="assignments")

    class Meta:
        ordering = ["-academic_year", "school_class__level_order"]
        constraints = [
            models.UniqueConstraint(fields=["user", "school_class", "academic_year"], name="one_assignment_per_class"),
        ]

    def __str__(self):
        return f"{self.user} · {self.school_class} {self.academic_year}"


class AuditEvent(models.Model):
    """Who did what, and when, for sensitive actions."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    action = models.CharField(max_length=60)
    target = models.CharField(max_length=200, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.target}"
