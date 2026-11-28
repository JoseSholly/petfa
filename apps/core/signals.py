from django.contrib import messages
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver


@receiver(user_logged_out)
def announce_logout(sender, request, user, **kwargs):
    if request is not None:
        messages.success(request, "You have signed out successfully.", fail_silently=True)


@receiver(user_logged_in)
def announce_login(sender, request, user, **kwargs):
    if request is not None:
        from apps.accounts.models import StaffProfile

        profile = StaffProfile.objects.filter(user=user).first()
        name = (profile.full_name if profile else "") or user.get_full_name() or user.email
        first_time = profile is not None and profile.must_change_password
        messages.success(request, f"Welcome, {name}." if first_time else f"Welcome back, {name}.", fail_silently=True)
