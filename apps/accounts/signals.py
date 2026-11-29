"""Audit sign-ins and failed sign-in attempts."""

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.dispatch import receiver

from .services import AuditService


@receiver(user_logged_in, dispatch_uid="audit_signed_in")
def audit_signed_in(sender, request, user, **kwargs):
    AuditService.record(user, "account.signed_in", user.email)


@receiver(user_login_failed, dispatch_uid="audit_sign_in_failed")
def audit_sign_in_failed(sender, credentials, request=None, **kwargs):
    # The password is never in `credentials` here: Django scrubs it before sending the signal.
    AuditService.record(None, "account.sign_in_failed", (credentials or {}).get("username", ""))
