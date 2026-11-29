from django.db import models
from django.urls import reverse

from apps.core.models import BaseModel


class SchoolClass(BaseModel):
    """A level in the school, e.g. Creche, KG 1, Nursery 2, Basic 3."""

    name = models.CharField(max_length=50, unique=True)
    code = models.CharField(max_length=10, unique=True)
    level_order = models.PositiveSmallIntegerField(unique=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["level_order"]
        verbose_name = "class"
        verbose_name_plural = "classes"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("academics:class_detail", kwargs={"uuid": self.uuid})


class Subject(BaseModel):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ClassSubjectQuerySet(models.QuerySet):
    def with_related(self):
        return self.select_related("school_class", "subject")


class ClassSubject(BaseModel):
    """Links a subject to the class that offers it."""

    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="class_subjects")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="class_subjects")

    objects = ClassSubjectQuerySet.as_manager()

    class Meta:
        ordering = ["school_class__level_order", "subject__name"]
        constraints = [
            models.UniqueConstraint(fields=["school_class", "subject"], name="unique_class_subject"),
        ]

    def __str__(self):
        return f"{self.school_class} — {self.subject}"
