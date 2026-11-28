"""Every view declares who may use it. ``AccessRuleMiddleware`` refuses views that don't."""

from functools import wraps

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied

from .capabilities import Capability
from .roles import is_admin


def _mark(view, rule: str):
    view.access_rule = rule
    return view


def public(view):
    """Anyone, signed in or not (landing page, sign-in)."""
    return _mark(login_not_required(view), "public")


def signed_in(view):
    """Any active signed-in user. Data shown must still be scoped by ``AccessPolicy``."""
    return _mark(view, "signed_in")


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_admin(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return _mark(wrapper, "admin")


def capability_required(*caps: Capability, any_of: bool = False):
    """Require every listed capability (or at least one with ``any_of=True``)."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            policy = request.access
            checks = [policy.can(cap) for cap in caps]
            if not (any(checks) if any_of else all(checks)):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        joiner = "|" if any_of else "&"
        return _mark(wrapper, "cap:" + joiner.join(c.codename for c in caps))

    return decorator
