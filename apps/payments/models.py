"""School fees: what each class owes per term, and the cash payments recorded against pupils.

Nothing here moves money. Fees are set per class per session and term; a payment is a record of
cash (or a transfer) the school has already received. Balances are never stored: they are worked
out from the fee and the valid payments every time, so changing a fee updates every balance.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse

from apps.academics.models import SchoolClass
from apps.assessments.models import validate_academic_year
from apps.core.models import BaseModel
from apps.core.terms import TERM_CHOICES
from apps.students.models import Student

MONEY = {"max_digits": 12, "decimal_places": 2}


class TermFee(BaseModel):
    """The fee every pupil in a class pays for one term."""

    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="term_fees")
    academic_year = models.CharField(max_length=9, validators=[validate_academic_year])
    term = models.CharField(max_length=6, choices=TERM_CHOICES)
    amount = models.DecimalField(**MONEY, validators=[MinValueValidator(Decimal("0"))])
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-academic_year", "term", "school_class__level_order"]
        constraints = [
            models.UniqueConstraint(fields=["school_class", "academic_year", "term"], name="one_fee_per_class_term"),
        ]

    def __str__(self):
        return f"{self.school_class} · {self.get_term_display()} {self.academic_year}: {self.amount}"


class PaymentQuerySet(models.QuerySet):
    def valid(self):
        return self.filter(voided_at__isnull=True)

    def for_term(self, academic_year: str, term: str):
        return self.filter(academic_year=academic_year, term=term)


class Payment(BaseModel):
    """Money received from a pupil's family for one term. Never deleted: a mistake is voided."""

    class Method(models.TextChoices):
        CASH = "CASH", "Cash"
        TRANSFER = "TRANSFER", "Bank transfer"
        POS = "POS", "POS"

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="payments")
    # The class the pupil was in that session, copied when the payment is recorded.
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name="payments")
    academic_year = models.CharField(max_length=9, validators=[validate_academic_year])
    term = models.CharField(max_length=6, choices=TERM_CHOICES)
    amount = models.DecimalField(**MONEY, validators=[MinValueValidator(Decimal("0.01"))])
    paid_on = models.DateField("date paid")
    method = models.CharField(max_length=8, choices=Method.choices, default=Method.CASH)
    note = models.CharField(max_length=200, blank=True, help_text="Optional, e.g. who brought the money.")
    receipt_number = models.CharField(max_length=20, unique=True, editable=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    void_reason = models.CharField(max_length=200, blank=True)

    objects = PaymentQuerySet.as_manager()

    class Meta:
        ordering = ["-paid_on", "-created_at"]
        indexes = [
            models.Index(fields=["student", "academic_year", "term"]),
            models.Index(fields=["academic_year", "term"]),
            models.Index(fields=["paid_on"]),
        ]

    def __str__(self):
        return f"{self.receipt_number} · {self.student} · {self.amount}"

    @property
    def is_void(self) -> bool:
        return self.voided_at is not None

    def get_absolute_url(self):
        return reverse("payments:receipt", kwargs={"uuid": self.uuid})
