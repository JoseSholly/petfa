from django import forms

from apps.core.forms import BootstrapFormMixin, UUIDModelChoiceField

from .models import SchoolClass, Subject


class UUIDCheckboxMultipleField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def __init__(self, queryset, **kwargs):
        kwargs.setdefault("to_field_name", "uuid")
        super().__init__(queryset, **kwargs)


class SubjectForm(BootstrapFormMixin, forms.ModelForm):
    classes = UUIDCheckboxMultipleField(
        SchoolClass.objects.filter(active=True),
        required=False,
        label="Offer this subject in",
        help_text="Tick every class that takes this subject. You can change this later.",
    )

    class Meta:
        model = Subject
        fields = ["name", "code"]
        labels = {"name": "Subject name", "code": "Short code (optional)"}
        widgets = {"name": forms.TextInput(attrs={"placeholder": "e.g. Mathematics", "autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["classes"].widget.attrs["class"] = "form-check-input"


class AssignSubjectsForm(BootstrapFormMixin, forms.Form):
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), label="Class", empty_label="Select a class"
    )
    subjects = UUIDCheckboxMultipleField(Subject.objects.filter(active=True), label="Subjects")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subjects"].widget.attrs["class"] = "form-check-input"
