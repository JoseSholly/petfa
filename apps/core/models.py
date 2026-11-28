import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class BaseModel(models.Model):
    """Abstract base for all domain models.

    The integer ``id`` primary key is used internally (foreign keys, joins,
    service-layer lookups). The ``uuid`` is the only identifier exposed to the
    browser: URLs, form values, query parameters and HTMX requests.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SchoolSettings(models.Model):
    """School-wide settings. A single row (pk=1); use ``SchoolSettings.load()``."""

    pass_mark = models.DecimalField(
        "promotion pass mark",
        max_digits=5,
        decimal_places=2,
        default=Decimal("40"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Minimum session average for a Primary pupil to be suggested for promotion.",
    )
    # Shown on report cards
    school_address = models.CharField(max_length=200, blank=True)
    school_motto = models.CharField(max_length=120, blank=True)
    head_teacher_name = models.CharField("head teacher's name", max_length=120, blank=True)
    next_term_begins = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = "school settings"

    def __str__(self):
        return "School settings"

    @classmethod
    def load(cls) -> "SchoolSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
