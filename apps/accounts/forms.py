from django import forms
from django.contrib.auth.forms import AuthenticationForm

from apps.core.forms import BootstrapFormMixin

from .roles import ROLE_CHOICES
from .services import normalise_email


class EmailLoginForm(AuthenticationForm):
    """Sign in with email + password. Django's username holds the lowercased email."""

    error_messages = {
        "invalid_login": "Email or password is incorrect.",
        "inactive": "Email or password is incorrect.",
    }

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.fields["username"] = forms.EmailField(
            label="Email",
            max_length=150,
            widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True, "autocapitalize": "none"}),
        )

    def clean_username(self):
        return normalise_email(self.cleaned_data.get("username"))


class StaffForm(BootstrapFormMixin, forms.Form):
    full_name = forms.CharField(label="Full name", max_length=120)
    email = forms.EmailField(label="Email", max_length=150, widget=forms.EmailInput(attrs={"autocomplete": "off"}))
    role = forms.ChoiceField(choices=ROLE_CHOICES, initial="STAFF", widget=forms.RadioSelect)

    def clean_email(self):
        return normalise_email(self.cleaned_data["email"])
