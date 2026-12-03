from django import forms
from django.urls import reverse_lazy
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.core.forms import StyledFormMixin, UUIDModelChoiceField
from apps.core.terms import academic_year_choices

from .models import Student
from .services import StudentService, current_admission_year


def admission_session_choices():
    """Sessions a student can be admitted in: the current one and earlier ones (for existing pupils)."""
    return [(int(value[:4]), label) for value, label in academic_year_choices(timezone.localdate(), back=9, forward=0)]


class StudentForm(StyledFormMixin, forms.ModelForm):
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), label="Class", empty_label="Select a class"
    )
    admission_year = forms.TypedChoiceField(
        label="Admission session",
        coerce=int,
        required=False,
        empty_value=None,
        help_text="The session the student joined PETFA. It sets the year in the student ID.",
    )

    class Meta:
        model = Student
        fields = [
            "first_name",
            "last_name",
            "other_names",
            "school_class",
            "admission_number",
            "gender",
            "date_of_birth",
            "guardian_name",
            "guardian_phone",
            "guardian_address",
            "active",
        ]
        labels = {"admission_number": "Admission number (optional)"}
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "guardian_phone": forms.TextInput(
                attrs={"inputmode": "tel", "autocomplete": "tel", "placeholder": "0803 000 0000"}
            ),
            "guardian_address": forms.Textarea(attrs={"rows": 2, "autocomplete": "street-address"}),
            "first_name": forms.TextInput(attrs={"autocomplete": "off"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "off"}),
        }
        help_texts = {
            "admission_number": (
                "Only if the school already has its own number for this student, e.g. from paper records."
            ),
        }

    def __init__(self, *args, policy=None, **kwargs):
        super().__init__(*args, **kwargs)
        if policy is not None:  # staff can only choose classes they're assigned this session
            from .services import current_session

            field = self.fields["school_class"]
            field.queryset = policy.school_classes(field.queryset, session=current_session())
        self.fields["gender"].choices = [("", "Not specified")] + list(Student.Gender.choices)
        if self.instance.pk:
            # The student ID (and so the admission session) never changes after registration.
            del self.fields["admission_year"]
        else:
            self.fields["admission_year"].choices = admission_session_choices()
            self.fields["admission_year"].initial = current_admission_year()
            self.fields["admission_year"].widget.attrs.update(
                {
                    "hx-get": reverse_lazy("students:next_id"),
                    "hx-trigger": "change",
                    "hx-target": "#next-id",
                }
            )

    def clean_admission_number(self):
        value = StudentService.normalise_admission_number(self.cleaned_data.get("admission_number"))
        if StudentService.admission_number_taken(value, exclude=self.instance if self.instance.pk else None):
            raise forms.ValidationError("This admission number is already used by another student.")
        return value

    def validate_unique(self):
        # Admission-number uniqueness is checked in clean_admission_number; the student ID is set by the service.
        pass


class StudentFilterForm(StyledFormMixin, forms.Form):
    STATUS_CHOICES = [("active", "Active"), ("graduated", "Graduated"), ("inactive", "Left"), ("all", "All")]

    q = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Name, student ID or admission no.",
                "type": "search",
            }
        ),
    )
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), required=False, label="Class", empty_label="All classes"
    )
    admission_year = forms.TypedChoiceField(required=False, coerce=int, empty_value=None, label="Admitted")
    status = forms.ChoiceField(choices=STATUS_CHOICES, required=False, initial="active")

    def __init__(self, *args, policy=None, **kwargs):
        super().__init__(*args, **kwargs)
        if policy is not None:
            field = self.fields["school_class"]
            field.queryset = policy.school_classes(field.queryset)
        self.fields["admission_year"].choices = [("", "Any session")] + [
            (y, f"{y}/{y + 1}") for y in StudentService.admission_years(policy)
        ]
