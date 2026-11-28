import logging

from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.functional import SimpleLazyObject

from .policy import AccessPolicy

logger = logging.getLogger("petfa.security")

# Views provided by Django itself that enforce their own access rules.
EXEMPT_NAMESPACES = {"admin"}
EXEMPT_MODULE_PREFIXES = ("django.views.static", "django.contrib.staticfiles")

PASSWORD_SESSION_FLAG = "must_change_password"


class AccessPolicyMiddleware:
    """Attach ``request.access`` (the user's ``AccessPolicy``), built on first use."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.access = SimpleLazyObject(lambda: AccessPolicy(request.user))
        return self.get_response(request)


class AccessRuleMiddleware:
    """Deny by default: a view without a declared access rule is never served."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match and match.namespace in EXEMPT_NAMESPACES:
            return None
        if getattr(view_func, "__module__", "").startswith(EXEMPT_MODULE_PREFIXES):
            return None
        if getattr(view_func, "access_rule", None) is None:
            logger.error("Blocked view with no access rule: %s", getattr(match, "view_name", view_func))
            raise PermissionDenied
        return None


class ForcePasswordChangeMiddleware:
    """Staff given a temporary password must choose their own before using the app."""

    ALLOWED_VIEWS = {"account_password", "logout"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.user.is_authenticated or not request.session.get(PASSWORD_SESSION_FLAG):
            return None
        match = request.resolver_match
        if match and (match.url_name in self.ALLOWED_VIEWS or match.namespace in EXEMPT_NAMESPACES):
            return None
        if getattr(view_func, "__module__", "").startswith(EXEMPT_MODULE_PREFIXES):
            return None
        return redirect(reverse("account_password"))
