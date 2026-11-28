from django import forms

from apps.academics.models import SchoolClass
from apps.core.forms import BootstrapFormMixin, UUIDModelChoiceField

from .models import Student
from .services import StudentService


class StudentForm(BootstrapFormMixin, forms.ModelForm):
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), label="Class", empty_label="Select a class"
    )

    class Meta:
        model = Student
        fields = [
            "first_name", "last_name", "other_names", "school_class", "admission_number",
            "gender", "date_of_birth", "guardian_name", "guardian_phone", "active",
        ]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "guardian_phone": forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel", "placeholder": "0803 000 0000"}),
            "first_name": forms.TextInput(attrs={"autocomplete": "off"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "off"}),
        }
        help_texts = {
            "admission_number": "Leave blank to generate the next number automatically.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["admission_number"].required = False
        self.fields["gender"].choices = [("", "Not specified")] + list(Student.Gender.choices)
        if not self.instance.pk:
            self.fields["admission_number"].widget.attrs["placeholder"] = StudentService.next_admission_number()

    def clean_admission_number(self):
        value = (self.cleaned_data.get("admission_number") or "").strip().upper()
        if value and StudentService.admission_number_taken(value, exclude=self.instance if self.instance.pk else None):
            raise forms.ValidationError("This admission number is already in use.")
        return value

    def validate_unique(self):
        # Uniqueness is checked in clean_admission_number (blank is auto-filled by the service).
        pass


class StudentFilterForm(BootstrapFormMixin, forms.Form):
    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive"), ("all", "All")]

    q = forms.CharField(required=False, label="Search", widget=forms.TextInput(attrs={
        "placeholder": "Name or admission no.", "type": "search",
    }))
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), required=False, label="Class", empty_label="All classes"
    )
    status = forms.ChoiceField(choices=STATUS_CHOICES, required=False, initial="active")
