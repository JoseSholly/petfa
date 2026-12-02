from django import forms


class UUIDModelChoiceField(forms.ModelChoiceField):
    """A ModelChoiceField whose option values are the object's public uuid."""

    def __init__(self, queryset, **kwargs):
        kwargs.setdefault("to_field_name", "uuid")
        super().__init__(queryset, **kwargs)

    def has_changed(self, initial, data):
        # A bound ModelForm's initial is the integer pk, but the posted value is the uuid; compare like with like.
        if initial not in (None, "") and not hasattr(initial, "_meta"):
            initial = self.queryset.model._default_manager.filter(pk=initial).first() or initial
        return super().has_changed(initial, data)


def widget_css(widget) -> tuple[str, str]:
    """daisyUI (base class, error class) for a widget, so `{{ field }}` renders styled anywhere."""
    if isinstance(widget, forms.CheckboxSelectMultiple):
        return "checkbox checkbox-sm", "checkbox-error"
    if isinstance(widget, forms.CheckboxInput):
        return "toggle", "toggle-error"
    if isinstance(widget, (forms.Select, forms.SelectMultiple)):
        return "select w-full", "select-error"
    if isinstance(widget, forms.Textarea):
        return "textarea w-full", "textarea-error"
    return "input w-full", "input-error"


class StyledFormMixin:
    """Adds daisyUI classes and accessibility attributes to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            css, _ = widget_css(widget)
            existing = widget.attrs.get("class", "")
            if css.split()[0] not in existing.split():
                widget.attrs["class"] = f"{existing} {css}".strip()
            if field.required and not isinstance(widget, forms.CheckboxSelectMultiple):
                widget.attrs.setdefault("aria-required", "true")

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                _, error_css = widget_css(widget)
                widget.attrs["class"] = f"{widget.attrs.get('class', '')} {error_css}".strip()
                widget.attrs["aria-invalid"] = "true"
                widget.attrs["aria-describedby"] = f"id_{name}_error"


class StartSessionForm(StyledFormMixin, forms.Form):
    """Settings → New session. ``from_session`` is the session the Admin was shown, so a repeat click is refused."""

    from_session = forms.CharField(widget=forms.HiddenInput)
    copy_staff = forms.BooleanField(required=False, initial=True, label="Carry staff assignments forward")
    set_up_assessments = forms.BooleanField(
        required=False, initial=True, label="Set up First Term assessments from the school default"
    )


class SessionTermFilterForm(StyledFormMixin, forms.Form):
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


class SchoolSettingsForm(StyledFormMixin, forms.ModelForm):
    current_session = forms.ChoiceField(required=False, label="Current session")
    current_term = forms.ChoiceField(required=False, label="Current term")

    class Meta:
        from .models import SchoolSettings

        model = SchoolSettings
        fields = [
            "current_session",
            "current_term",
            "pass_mark",
            "school_address",
            "school_motto",
            "head_teacher_name",
            "next_term_begins",
        ]
        widgets = {
            "next_term_begins": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "pass_mark": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.5", "min": 0, "max": 100}),
        }

    def __init__(self, *args, **kwargs):
        from django.utils import timezone

        from .terms import TERM_CHOICES, academic_year_choices, academic_year_for, term_for

        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        sessions = [y for y, _ in academic_year_choices(today, back=2, forward=1)]
        saved = self.instance.current_session if self.instance else ""
        if saved and saved not in sessions:  # keep an older saved value selectable
            sessions.append(saved)
        self.fields["current_session"].choices = [
            ("", f"From the date (now {academic_year_for(today)})"),
            *[(y, y) for y in sorted(sessions, reverse=True)],
        ]
        self.fields["current_term"].choices = [
            ("", f"From the date (now {dict(TERM_CHOICES)[term_for(today)]})"),
            *TERM_CHOICES,
        ]
        for name in ("current_session", "current_term"):
            self.fields[name].help_text = ""
