from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordChangeForm
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator

from apps.core.forms import BootstrapFormMixin

from .decorators import public, signed_in
from .forms import EmailLoginForm
from .middleware import PASSWORD_SESSION_FLAG
from .models import StaffProfile
from .roles import role_of
from .services import AuditService

LOCKOUT_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60


def _client_ip(request) -> str:
    return request.META.get("REMOTE_ADDR", "")


def _lock_key(request, email: str) -> str:
    return f"login-fail:{(email or '').strip().lower()}:{_client_ip(request)}"


class EmailLoginView(auth_views.LoginView):
    """Email + password sign-in, with a lockout after repeated failures."""

    form_class = EmailLoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        key = _lock_key(request, request.POST.get("username"))
        if cache.get(key, 0) >= LOCKOUT_ATTEMPTS:
            form = self.get_form()
            form.is_bound = True
            form._errors = {"__all__": form.error_class(["Too many failed attempts. Try again in 15 minutes."])}
            return self.render_to_response(self.get_context_data(form=form))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = _lock_key(self.request, self.request.POST.get("username"))
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, LOCKOUT_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_lock_key(self.request, form.cleaned_data.get("username")))
        response = super().form_valid(form)
        profile = StaffProfile.objects.filter(user=self.request.user).only("must_change_password").first()
        if profile and profile.must_change_password:
            self.request.session[PASSWORD_SESSION_FLAG] = True
            return redirect("account_password")
        return response


login_view = public(EmailLoginView.as_view())
logout_view = signed_in(auth_views.LogoutView.as_view())


class StyledPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    pass


@method_decorator(signed_in, name="dispatch")
class ChangePasswordView(auth_views.PasswordChangeView):
    form_class = StyledPasswordChangeForm
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)  # keeps this session signed in
        StaffProfile.objects.filter(user=self.request.user).update(must_change_password=False)
        self.request.session.pop(PASSWORD_SESSION_FLAG, None)
        AuditService.record(self.request.user, "account.password_changed", self.request.user.email)
        messages.success(self.request, "Your new password is saved.")
        return response

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.request.session.get(PASSWORD_SESSION_FLAG):
            form.fields["old_password"].label = "Temporary password"
            form.fields["old_password"].help_text = "The password the administrator gave you."
        return form

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["forced"] = bool(self.request.session.get(PASSWORD_SESSION_FLAG))
        return ctx


password_change_view = signed_in(ChangePasswordView.as_view())


@signed_in
def my_account(request):
    policy = request.access
    return render(
        request,
        "accounts/my_account.html",
        {
            "role": role_of(request.user),
            "assignments": policy.assignments,
            "profile": StaffProfile.objects.filter(user=request.user).first(),
        },
    )
