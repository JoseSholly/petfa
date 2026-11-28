from django import forms


class UUIDModelChoiceField(forms.ModelChoiceField):
    """A ModelChoiceField whose option values are the object's public uuid."""

    def __init__(self, queryset, **kwargs):
        kwargs.setdefault("to_field_name", "uuid")
        super().__init__(queryset, **kwargs)


class BootstrapFormMixin:
    """Adds Bootstrap classes and accessibility attributes to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput,)):
                css = "form-check-input"
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                css = "form-select"
            else:
                css = "form-control"
            existing = widget.attrs.get("class", "")
            widget.attrs["class"] = f"{existing} {css}".strip()
            if field.required:
                widget.attrs.setdefault("aria-required", "true")

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                widget.attrs["class"] = widget.attrs.get("class", "") + " is-invalid"
                widget.attrs["aria-invalid"] = "true"
                widget.attrs["aria-describedby"] = f"id_{name}_error"


class SessionTermFilterForm(BootstrapFormMixin, forms.Form):
    """Filter by academic session (2026/2027) and term. Both are optional ("All")."""

    session = forms.ChoiceField(required=False, label="Session")
    term = forms.ChoiceField(required=False, label="Term")

    def __init__(self, *args, sessions=(), **kwargs):
        from .terms import TERM_CHOICES

        super().__init__(*args, **kwargs)
        self.fields["session"].choices = [("", "All sessions")] + [(s, s) for s in sessions]
        self.fields["term"].choices = [("", "All terms")] + list(TERM_CHOICES)

    def selected(self) -> tuple[str | None, str | None]:
        if not self.is_valid():
            return None, None
        return self.cleaned_data["session"] or None, self.cleaned_data["term"] or None


class SchoolSettingsForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        from .models import SchoolSettings

        model = SchoolSettings
        fields = ["pass_mark", "school_address", "school_motto", "head_teacher_name", "next_term_begins"]
        widgets = {
            "next_term_begins": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "pass_mark": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.5", "min": 0, "max": 100}),
        }
