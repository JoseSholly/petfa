"""Passwords are stored with Argon2; older PBKDF2 hashes still work and are upgraded at sign-in."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.urls import reverse

from config.settings import common as project_settings

pytestmark = pytest.mark.django_db


@pytest.fixture
def real_hashers(settings):
    # The test suite swaps in a fast hasher (conftest); use the project's real list here.
    settings.PASSWORD_HASHERS = project_settings.PASSWORD_HASHERS


def test_argon2_is_the_default(real_hashers):
    assert project_settings.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"
    user = get_user_model().objects.create_user("new@petfa.test", password="a-long-pass-phrase")
    assert user.password.startswith("argon2")


def test_old_pbkdf2_password_signs_in_and_is_upgraded(client, real_hashers):
    from .conftest import make_account

    user = make_account("old@petfa.test")
    user.password = make_password("an-old-password", hasher="pbkdf2_sha256")
    user.save(update_fields=["password"])

    response = client.post(reverse("login"), {"username": "old@petfa.test", "password": "an-old-password"})
    assert response.status_code == 302  # signed in
    user.refresh_from_db()
    assert user.password.startswith("argon2")
