from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.urls import reverse_lazy
from django.utils import timezone

from apps.academics.models import ClassSubject, SchoolClass
from apps.core.forms import StyledFormMixin, UUIDModelChoiceField
from apps.core.terms import TERM_CHOICES, academic_year_choices, academic_year_for

from .calculations import AssessmentCalculator

MAX_TESTS = AssessmentCalculator.MAX_TESTS


class SchemeStructureForm(StyledFormMixin, forms.Form):
    """Number of tests and each test's maximum mark. The exam takes the remainder."""

    test_count = forms.IntegerField(
        label="Number of tests",
        min_value=1,
        max_value=MAX_TESTS,
        initial=3,
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "data-role": "test-count"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for i in range(1, MAX_TESTS + 1):
            self.fields[f"test_{i}"] = forms.IntegerField(
                label=f"Test {i}",
                required=False,
                min_value=1,
                max_value=99,
                initial=10 if i <= 3 else None,
                widget=forms.NumberInput(
                    attrs={
                        "class": "input w-full",
                        "inputmode": "numeric",
                        "data-role": "test-max",
                        "data-index": i,
                        "min": 1,
                        "max": 99,
                    }
                ),
            )

    def test_fields(self):
        return [self[f"test_{i}"] for i in range(1, MAX_TESTS + 1)]

    def clean(self):
        cleaned = super().clean()
        count = cleaned.get("test_count")
        if not count:
            return cleaned
        maxes = []
        for i in range(1, count + 1):
            value = cleaned.get(f"test_{i}")
            if value is None and f"test_{i}" not in self.errors:
                self.add_error(f"test_{i}", "Enter a maximum mark.")
            maxes.append(value)
        if not self.errors:
            for message in AssessmentCalculator().validate_test_maxes(maxes):
                self.add_error(None, message)
        cleaned["test_maxes"] = maxes
        return cleaned

    @classmethod
    def initial_for(cls, scheme) -> dict:
        tests = [c for c in scheme.components.all() if c.kind == "TEST"]
        initial = {"test_count": len(tests)}
        initial.update({f"test_{i}": c.max_mark for i, c in enumerate(tests, start=1)})
        return initial


class ClassSubjectPickerMixin(forms.Form):
    """Class -> subject (filtered to that class) -> academic year -> term."""

    school_class = UUIDModelChoiceField(
        SchoolClass.objects.filter(active=True), label="Class", empty_label="Select a class"
    )
    class_subject = UUIDModelChoiceField(ClassSubject.objects.none(), label="Subject", empty_label="Select a subject")
    academic_year = forms.ChoiceField(label="Academic year")
    term = forms.ChoiceField(choices=TERM_CHOICES)

    def __init__(self, *args, policy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.policy = policy
        self.fields["academic_year"].choices = academic_year_choices(timezone.localdate())
        class_key = self.data.get(self.add_prefix("school_class")) if self.is_bound else None
        class_key = class_key or (self.initial.get("school_class") and str(self.initial["school_class"]))
        session = (
            (self.data.get(self.add_prefix("academic_year")) if self.is_bound else None)
            or self.initial.get("academic_year")
            or academic_year_for(timezone.localdate())
        )
        qs = ClassSubject.objects.filter(subject__active=True).select_related("subject").order_by("subject__name")
        if policy is not None:  # staff only see the classes and subjects they're assigned
            qs = policy.class_subjects(qs, session)
            self.fields["school_class"].queryset = policy.school_classes(self.fields["school_class"].queryset)
        try:
            self.fields["class_subject"].queryset = qs.filter(school_class__uuid=class_key) if class_key else qs.none()
        except ValidationError:  # a malformed class value
            self.fields["class_subject"].queryset = qs.none()
        subject_target = f"#{self['class_subject'].id_for_label}"
        self.fields["academic_year"].widget.attrs.update(
            {
                "hx-get": reverse_lazy("assessments:hx_subjects"),
                "hx-trigger": "change",
                "hx-target": subject_target,
                "hx-include": f"#{self['school_class'].id_for_label}, this",
            }
        )
        self.fields["class_subject"].label_from_instance = lambda cs: cs.subject.name
        self.fields["school_class"].widget.attrs["data-role"] = "class-select"

    def clean(self):
        cleaned = super().clean()
        school_class, class_subject = cleaned.get("school_class"), cleaned.get("class_subject")
        if school_class and class_subject and class_subject.school_class_id != school_class.id:
            self.add_error("class_subject", "This subject is not offered in the selected class.")
        session = cleaned.get("academic_year")
        if self.policy is not None and class_subject and session:
            allowed = self.policy.class_subjects(ClassSubject.objects.filter(pk=class_subject.pk), session)
            if not allowed.exists():
                self.add_error("class_subject", "You're not assigned to this subject for that session.")
        return cleaned


class SchemeForm(ClassSubjectPickerMixin, SchemeStructureForm):
    field_order = ["school_class", "class_subject", "academic_year", "term", "test_count"]


class ScorePickerForm(StyledFormMixin, ClassSubjectPickerMixin):
    """Quick jump to a class's score sheet."""


class ScoreGridForm(forms.Form):
    """One decimal field per (student, component) cell: s_<student uuid>_<component uuid>."""

    def __init__(self, *args, students, components, existing=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.students = students
        self.components = components
        existing = existing or {}
        self._cells = {}
        for student in students:
            for component in components:
                name = f"s_{student.uuid.hex}_{component.uuid.hex}"
                value = existing.get((student.id, component.id))
                self.fields[name] = forms.DecimalField(
                    required=False,
                    min_value=Decimal("0"),
                    max_value=Decimal(component.max_mark),
                    max_digits=5,
                    decimal_places=2,
                    # Plain notation: Decimal("60").normalize() alone renders as "6E+1".
                    initial=f"{value.normalize():f}" if value is not None else None,
                    widget=forms.NumberInput(
                        attrs={
                            "class": "input score-input",
                            "inputmode": "decimal",
                            "step": "0.5",
                            "min": 0,
                            "max": component.max_mark,
                            "data-max": component.max_mark,
                            "aria-label": f"{student.full_name} – {component.name}, out of {component.max_mark}",
                            "autocomplete": "off",
                        }
                    ),
                    error_messages={
                        "max_value": f"Max is {component.max_mark}.",
                        "min_value": "Cannot be negative.",
                        "invalid": "Enter a number.",
                    },
                )
                self._cells[name] = (student, component)

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                w = self.fields[name].widget
                w.attrs["class"] += " input-error"
                w.attrs["aria-invalid"] = "true"

    def rows(self):
        """[(student, [(component, bound field), ...]), ...] in roster order for the template."""
        return [(s, [(c, self[f"s_{s.uuid.hex}_{c.uuid.hex}"]) for c in self.components]) for s in self.students]

    def service_data(self):
        return {cell: self.cleaned_data.get(name) for name, cell in self._cells.items()}

    def error_list(self):
        out = []
        for name, errors in self.errors.items():
            if name in self._cells:
                student, component = self._cells[name]
                out.append((f"id_{name}", f"{student.full_name} – {component.name}: {errors[0]}"))
        return out
