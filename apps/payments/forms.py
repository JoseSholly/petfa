from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.core.forms import StyledFormMixin, UUIDModelChoiceField
from apps.core.terms import TERM_CHOICES, academic_year_choices
from apps.students.models import Student

from .models import Payment

STATUS_FILTERS = [
    ("owing", "Owing (not fully paid)"),
    ("unpaid", "Not paid at all"),
    ("part", "Part-paid"),
    ("paid", "Fully paid"),
    ("no_fee", "No fee set"),
    ("all", "Everyone"),
]


def session_choices(include: str | None = None) -> list[tuple[str, str]]:
    choices = academic_year_choices(timezone.localdate(), back=3, forward=1)
    if include and include not in dict(choices):
        choices = sorted([*choices, (include, include)], reverse=True)
    return choices


class TermPickerForm(StyledFormMixin, forms.Form):
    """Session + term (+ optional class) at the top of the payments pages."""

    session = forms.ChoiceField(label="Session")
    term = forms.ChoiceField(label="Term", choices=TERM_CHOICES)
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), required=False, label="Class", empty_label="All classes"
    )

    def __init__(self, *args, current_session: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].choices = session_choices(current_session)


class BalanceFilterForm(TermPickerForm):
    q = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(attrs={"placeholder": "Name, student ID or admission no.", "type": "search"}),
    )
    status = forms.ChoiceField(choices=STATUS_FILTERS, required=False, label="Status")
    arrears = forms.BooleanField(required=False, label="Owes from earlier terms")


class PaymentLogFilterForm(StyledFormMixin, forms.Form):
    q = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(attrs={"placeholder": "Pupil, student ID or receipt no.", "type": "search"}),
    )
    session = forms.ChoiceField(required=False, label="Session")
    term = forms.ChoiceField(required=False, label="Term")
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), required=False, label="Class", empty_label="All classes"
    )
    method = forms.ChoiceField(required=False, label="Method")
    date_from = forms.DateField(
        required=False, label="From", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    date_to = forms.DateField(
        required=False, label="To", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    show_void = forms.BooleanField(required=False, label="Include voided")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].choices = [("", "All sessions"), *session_choices()]
        self.fields["term"].choices = [("", "All terms"), *TERM_CHOICES]
        self.fields["method"].choices = [("", "Any method"), *Payment.Method.choices]

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "The end date is before the start date.")
        return data


class PaymentForm(StyledFormMixin, forms.Form):
    student = UUIDModelChoiceField(
        Student.objects.all(),
        label="Pupil",
        widget=forms.HiddenInput,
        error_messages={"required": "Choose the pupil who paid.", "invalid_choice": "Choose the pupil who paid."},
    )
    session = forms.ChoiceField(label="Session")
    term = forms.ChoiceField(label="Term", choices=TERM_CHOICES)
    amount = forms.DecimalField(
        label="Amount paid (₦)",
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "any", "placeholder": "e.g. 2000"}),
    )
    paid_on = forms.DateField(label="Date paid", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    method = forms.ChoiceField(label="Method", choices=Payment.Method.choices, initial=Payment.Method.CASH)
    note = forms.CharField(
        label="Note",
        required=False,
        max_length=200,
        help_text="Optional, e.g. who brought the money.",
    )

    def __init__(self, *args, current_session: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].choices = session_choices(current_session)
        self.fields["paid_on"].widget.attrs["max"] = timezone.localdate().isoformat()
        # The record page checks the amount against the balance as it's typed (Alpine).
        self.fields["amount"].widget.attrs.update({"x-model": "amount", ":class": "over && 'input-error'"})

    def clean_paid_on(self):
        value = self.cleaned_data["paid_on"]
        if value > timezone.localdate():
            raise forms.ValidationError("The date can't be in the future.")
        return value


class VoidForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(
        label="Reason",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Entered for the wrong pupil"}),
    )


class ReceiptNoteForm(StyledFormMixin, forms.Form):
    receipt_footer = forms.CharField(
        label="Note printed on receipts",
        required=False,
        max_length=200,
        help_text="e.g. the bursar's phone number, or “Fees are not refundable”.",
    )
