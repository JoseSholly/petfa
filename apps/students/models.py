from django.db import models
from django.db.models import Q
from django.urls import reverse

from apps.academics.models import SchoolClass
from apps.core.models import BaseModel


class StudentQuerySet(models.QuerySet):
    def with_class(self):
        return self.select_related("school_class")

    def active(self):
        return self.filter(active=True)

    def search(self, q: str):
        q = (q or "").strip()
        if not q:
            return self
        condition = Q(admission_number__icontains=q)
        for term in q.split():
            condition |= (
                Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(other_names__icontains=term)
            )
        return self.filter(condition)


class Student(BaseModel):
    class Gender(models.TextChoices):
        MALE = "M", "Male"
        FEMALE = "F", "Female"

    admission_number = models.CharField(max_length=20, unique=True)
    first_name = models.CharField(max_length=60)
    last_name = models.CharField(max_length=60)
    other_names = models.CharField(max_length=100, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, choices=Gender.choices, blank=True)
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="students")
    guardian_name = models.CharField("parent/guardian name", max_length=120, blank=True)
    guardian_phone = models.CharField("parent/guardian phone", max_length=20, blank=True)
    active = models.BooleanField("currently enrolled", default=True)

    objects = StudentQuerySet.as_manager()

    class Meta:
        ordering = ["last_name", "first_name"]
        indexes = [models.Index(fields=["school_class", "active"])]

    def __str__(self):
        return f"{self.full_name} ({self.admission_number})"

    @property
    def full_name(self) -> str:
        return " ".join(p for p in [self.first_name, self.other_names, self.last_name] if p)

    @property
    def initials(self) -> str:
        return f"{self.first_name[:1]}{self.last_name[:1]}".upper()

    def get_absolute_url(self):
        return reverse("students:detail", kwargs={"uuid": self.uuid})
