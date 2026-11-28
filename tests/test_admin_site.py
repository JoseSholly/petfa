import pytest
from django.urls import reverse

from .conftest import make_account

pytestmark = pytest.mark.django_db


def test_admin_index_for_admin(client, user):
    client.force_login(user)
    response = client.get(reverse("admin:index"))
    assert response.status_code == 200 and b"PETFA" in response.content


@pytest.mark.parametrize(
    "name",
    [
        "admin:index",
        "admin:auth_user_changelist",
        "admin:students_student_changelist",
        "admin:accounts_auditevent_changelist",
    ],
)
def test_staff_are_kept_out_of_admin(client, name):
    teacher = make_account("t@petfa.test")
    client.force_login(teacher)
    response = client.get(reverse(name))
    assert response.status_code in (302, 403)
    if response.status_code == 302:
        assert client.get(response.url).status_code == 403  # admin login page refuses signed-in staff


def test_anonymous_admin_goes_to_email_sign_in(client):
    response = client.get(reverse("admin:index"), follow=True)
    assert response.redirect_chain[-1][0].startswith(reverse("login"))


def test_admin_cannot_add_users_or_edit_audit_log(client, user):
    client.force_login(user)
    assert client.get(reverse("admin:auth_user_add")).status_code == 403
    assert client.get(reverse("admin:accounts_auditevent_add")).status_code == 403


def test_user_admin_keeps_is_staff_in_step_with_role(client, user):
    from django.contrib.auth.models import Group

    teacher = make_account("t@petfa.test")
    client.force_login(user)
    admin_group = Group.objects.get(name="Admin")
    response = client.post(
        reverse("admin:auth_user_change", args=[teacher.pk]),
        {
            "username": teacher.username,
            "email": "T@petfa.test",
            "first_name": "T",
            "last_name": "",
            "is_active": "on",
            "groups": [admin_group.pk],
            "profile-TOTAL_FORMS": "1",
            "profile-INITIAL_FORMS": "1",
            "profile-MIN_NUM_FORMS": "0",
            "profile-MAX_NUM_FORMS": "1",
            "profile-0-id": teacher.profile.pk,
            "profile-0-user": teacher.pk,
            "profile-0-full_name": "T",
            "assignments-TOTAL_FORMS": "0",
            "assignments-INITIAL_FORMS": "0",
            "assignments-MIN_NUM_FORMS": "0",
            "assignments-MAX_NUM_FORMS": "1000",
        },
    )
    assert response.status_code == 302, response.content.decode()[:500]
    teacher.refresh_from_db()
    assert teacher.is_staff and teacher.username == "t@petfa.test"


def test_admin_password_change_and_delete_go_through_the_app(client, user):
    teacher = make_account("t@petfa.test")
    client.force_login(user)
    response = client.get(reverse("admin:auth_user_password_change", args=[teacher.pk]))
    assert response.status_code == 302 and response.url == reverse("staff_detail", args=[teacher.profile.uuid])
    assert client.post(reverse("admin:auth_user_delete", args=[teacher.pk]), {"post": "yes"}).status_code == 403
    assert teacher.__class__.objects.filter(pk=teacher.pk).exists()
