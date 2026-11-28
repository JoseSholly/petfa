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
        name = user.get_full_name() or user.get_username()
        messages.success(request, f"Welcome back, {name}.", fail_silently=True)
