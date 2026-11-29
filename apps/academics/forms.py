from django import forms

from apps.core.forms import StyledFormMixin, UUIDModelChoiceField

from .models import SchoolClass, Subject


class UUIDCheckboxMultipleField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def __init__(self, queryset, **kwargs):
        kwargs.setdefault("to_field_name", "uuid")
        super().__init__(queryset, **kwargs)


class SubjectForm(StyledFormMixin, forms.ModelForm):
    """Create or edit a subject, including which classes offer it."""

    classes = UUIDCheckboxMultipleField(
        SchoolClass.objects.filter(active=True),
        required=False,
        label="Offer this subject in",
        help_text="Tick every class that takes this subject. You can change this later.",
    )

    class Meta:
        model = Subject
        fields = ["name", "code", "active"]
        labels = {"name": "Subject name", "code": "Short code (optional)", "active": "Currently taught"}
        help_texts = {"active": "Switch off for subjects no longer offered. Past results are kept."}
        widgets = {"name": forms.TextInput(attrs={"placeholder": "e.g. Mathematics", "autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["classes"].widget.attrs["class"] = "checkbox checkbox-sm"
        if self.instance.pk and not self.is_bound:
            self.initial["classes"] = [cs.school_class.uuid for cs in self.instance.class_subjects.all()]


class AssignSubjectsForm(StyledFormMixin, forms.Form):
    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), label="Class", empty_label="Select a class"
    )
    subjects = UUIDCheckboxMultipleField(Subject.objects.filter(active=True), label="Subjects")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subjects"].widget.attrs["class"] = "checkbox checkbox-sm"


class ClassStaffRoleForm(StyledFormMixin, forms.Form):
    """A staff member's role in one class: class teacher, or some of the class's subjects."""

    is_class_teacher = forms.BooleanField(required=False, label="Class teacher (all subjects)")
    subjects = UUIDCheckboxMultipleField(Subject.objects.none(), required=False, label="Subjects they teach")

    def __init__(self, *args, school_class, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subjects"].queryset = Subject.objects.filter(
            active=True, class_subjects__school_class=school_class
        ).order_by("name")
        self.fields["subjects"].widget.attrs["class"] = "checkbox checkbox-sm"

    @classmethod
    def for_assignment(cls, assignment, data=None):
        """The edit form for one assignment, prefixed so several can sit on one page."""
        return cls(
            data,
            prefix=f"edit-{assignment.uuid.hex[:8]}",
            school_class=assignment.school_class,
            initial={
                "is_class_teacher": assignment.is_class_teacher,
                "subjects": [s.uuid for s in assignment.subjects.all()],
            },
        )

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("is_class_teacher") and not cleaned.get("subjects"):
            self.add_error("subjects", "Make them class teacher, or pick at least one subject.")
        return cleaned


class ClassStaffForm(ClassStaffRoleForm):
    """Add a staff member to one class. Only offers staff not already assigned to it this session."""

    staff = UUIDModelChoiceField(queryset=None, label="Staff member", empty_label="Choose a staff member")
    field_order = ["staff", "is_class_teacher", "subjects"]

    def __init__(self, *args, school_class, session, **kwargs):
        from apps.accounts.services import StaffService

        super().__init__(*args, school_class=school_class, **kwargs)
        self.fields["staff"].queryset = StaffService.assignable_staff().exclude(
            user__assignments__school_class=school_class, user__assignments__academic_year=session
        )
        self.fields["staff"].label_from_instance = lambda p: f"{p.full_name} ({p.user.email})"
