import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts.models import AuditEvent, StaffProfile
from apps.accounts.roles import is_admin
from apps.accounts.services import StaffService

from .conftest import make_account

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, user):
    client.force_login(user)
    return client


def _create(admin_client, email="grace@petfa.test", role="STAFF"):
    return admin_client.post(reverse("staff_create"), {"full_name": "Grace Eze", "email": email, "role": role})


def test_create_shows_password_once(admin_client):
    response = _create(admin_client)
    profile = StaffProfile.objects.get(user__email="grace@petfa.test")
    assert response.url == reverse("staff_credentials", args=[profile.uuid])
    page = admin_client.get(response.url)
    html = page.content.decode()
    password = html.split('id="cred-password">')[1].split("<")[0]
    assert profile.user.check_password(password)
    assert "no-store" in page["Cache-Control"] or "no-cache" in page["Cache-Control"]
    again = admin_client.get(response.url).content.decode()
    assert password not in again and "only shown once" in again
    assert profile.must_change_password and not is_admin(profile.user)


def test_duplicate_email_rejected(admin_client):
    _create(admin_client)
    response = _create(admin_client, email="GRACE@petfa.test")
    assert response.status_code == 200 and b"already exists" in response.content
    assert User.objects.filter(email="grace@petfa.test").count() == 1


def test_reset_password_signs_user_out(admin_client):
    from django.test import Client

    teacher = make_account("t@petfa.test")
    other = Client()
    other.force_login(teacher)
    assert other.get(reverse("dashboard")).status_code == 200
    profile = teacher.profile
    response = admin_client.post(reverse("staff_reset_password", args=[profile.uuid]))
    html = admin_client.get(response.url).content.decode()
    password = html.split('id="cred-password">')[1].split("<")[0]
    teacher.refresh_from_db()
    assert teacher.check_password(password)
    assert other.get(reverse("dashboard")).status_code == 302  # signed out
    assert StaffProfile.objects.get(pk=profile.pk).must_change_password
    assert AuditEvent.objects.filter(action="staff.password_reset", target="t@petfa.test").exists()


def test_reset_password_is_post_only(admin_client):
    teacher = make_account("t@petfa.test")
    assert admin_client.get(reverse("staff_reset_password", args=[teacher.profile.uuid])).status_code == 405


def test_edit_details_and_role(admin_client):
    teacher = make_account("t@petfa.test", name="Tola Ade")
    admin_client.post(
        reverse("staff_edit", args=[teacher.profile.uuid]),
        {"full_name": "Tola Adeyemi", "email": "Tola.New@petfa.test", "role": "ADMIN"},
    )
    teacher.refresh_from_db()
    assert (teacher.username, teacher.email, teacher.profile.full_name) == (
        "tola.new@petfa.test",
        "tola.new@petfa.test",
        "Tola Adeyemi",
    )
    assert is_admin(User.objects.get(pk=teacher.pk)) and teacher.is_staff


def test_last_admin_and_self_guards(user):
    service = StaffService(user)
    with pytest.raises(ValidationError, match="only active Admin"):
        service.set_role(user, "STAFF")
    with pytest.raises(ValidationError, match="your own account"):
        service.deactivate(user)
    second = make_account("second@petfa.test", "ADMIN")
    service.set_role(second, "STAFF")  # fine: another admin remains
    assert not is_admin(User.objects.get(pk=second.pk))


def test_deactivate_and_reactivate(admin_client):
    teacher = make_account("t@petfa.test")
    url = reverse("staff_set_active", args=[teacher.profile.uuid])
    admin_client.post(url, {"active": "0"})
    assert not User.objects.get(pk=teacher.pk).is_active
    admin_client.post(url, {"active": "1"})
    assert User.objects.get(pk=teacher.pk).is_active


def test_list_filters_and_unassigned(admin_client):
    make_account("t1@petfa.test", name="Tunde One")
    make_account("t2@petfa.test", name="Bola Two")
    html = admin_client.get(reverse("staff_list"), {"q": "tunde"}).content.decode()
    assert "Tunde One" in html and "Bola Two" not in html
    html = admin_client.get(reverse("staff_list"), {"role": "ADMIN"}).content.decode()
    assert "Ada Head" in html and "Tunde One" not in html
    html = admin_client.get(reverse("staff_list"), {"unassigned": "1"}).content.decode()
    assert "Unassigned" in html and "Ada Head" not in html


def test_staff_cannot_reach_staff_management(client):
    teacher = make_account("t@petfa.test")
    victim = make_account("v@petfa.test")
    client.force_login(teacher)
    uuid = victim.profile.uuid
    for name, args in [
        ("staff_list", []),
        ("staff_create", []),
        ("staff_detail", [uuid]),
        ("staff_edit", [uuid]),
        ("staff_credentials", [uuid]),
    ]:
        assert client.get(reverse(name, args=args)).status_code == 403, name
    for name in ("staff_reset_password", "staff_set_active"):
        assert client.post(reverse(name, args=[uuid]), {"active": "0"}).status_code == 403, name
    assert (
        client.post(reverse("staff_create"), {"full_name": "X", "email": "x@petfa.test", "role": "ADMIN"}).status_code
        == 403
    )
    victim.refresh_from_db()
    assert victim.is_active and not User.objects.filter(email="x@petfa.test").exists()


def test_unknown_profile_uuid_is_404(admin_client):
    import uuid

    assert admin_client.get(reverse("staff_detail", args=[uuid.uuid4()])).status_code == 404
