import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.urls import path, reverse

from apps.accounts.decorators import signed_in
from apps.accounts.models import AuditEvent, StaffProfile
from apps.accounts.roles import is_admin
from apps.accounts.services import PASSWORD_ALPHABET, StaffService, generate_password

from .conftest import PASSWORD, make_account

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()


def _login(client, email, password=PASSWORD):
    return client.post(reverse("login"), {"username": email, "password": password})


def test_sign_in_with_email_any_case(client):
    make_account("mrs.bello@petfa.test")
    response = _login(client, "  Mrs.Bello@PETFA.test ")
    assert response.status_code == 302 and response.url == reverse("dashboard")


def test_unknown_email_and_wrong_password_give_same_error(client):
    make_account("mrs.bello@petfa.test")
    wrong = _login(client, "mrs.bello@petfa.test", "nope").content.decode()
    unknown = _login(client, "nobody@petfa.test", "nope").content.decode()
    assert "Email or password is incorrect." in wrong and "Email or password is incorrect." in unknown


def test_deactivated_user_cannot_sign_in_and_is_signed_out(client, user):
    teacher = make_account("t@petfa.test")
    client.force_login(teacher)
    StaffService(user).deactivate(teacher)
    assert client.get(reverse("dashboard")).status_code == 302  # session ended
    assert "Email or password is incorrect." in _login(client, "t@petfa.test").content.decode()


def test_login_page_has_no_forgot_password_flow(client):
    html = client.get(reverse("login")).content.decode()
    assert "Ask the school administrator" in html
    assert "password_reset" not in html and "/password/reset" not in html


def test_lockout_after_five_failures(client):
    make_account("t@petfa.test")
    for _ in range(5):
        _login(client, "t@petfa.test", "wrong")
    response = _login(client, "t@petfa.test")  # correct password, but locked
    assert "Too many failed attempts" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_new_staff_must_choose_password_first(client, user):
    teacher, password = StaffService(user).create("Grace Eze", "grace@petfa.test", "STAFF")
    assert teacher.check_password(password) and password not in teacher.password  # only the hash is stored
    response = _login(client, "grace@petfa.test", password)
    assert response.url == reverse("account_password")
    # Every other page sends them back until they change it.
    assert client.get(reverse("students:list")).url == reverse("account_password")
    response = client.post(
        reverse("account_password"),
        {
            "old_password": password,
            "new_password1": "Correct-Horse-42",
            "new_password2": "Correct-Horse-42",
        },
    )
    assert response.status_code == 302
    assert not StaffProfile.objects.get(user=teacher).must_change_password
    assert client.get(reverse("dashboard")).status_code == 200


def test_generated_passwords():
    values = {generate_password() for _ in range(50)}
    assert len(values) == 50
    for v in values:
        assert len(v) == 12 and set(v) <= set(PASSWORD_ALPHABET)
        assert any(c.isdigit() for c in v) and any(c.isalpha() for c in v)


def test_create_admin_command(capsys):
    call_command("create_admin", email="Head@School.ng", name="Mrs Adebayo")
    out = capsys.readouterr().out
    user = User.objects.get(username="head@school.ng")
    password = out.split("(shown once): ")[1].split()[0]
    assert is_admin(user) and user.is_staff and user.check_password(password)
    assert AuditEvent.objects.filter(action="staff.created", target="head@school.ng").exists()


def test_my_account_page(client):
    teacher = make_account("t@petfa.test", name="Tola Ade")
    client.force_login(teacher)
    html = client.get(reverse("my_account")).content.decode()
    assert "Tola Ade" in html and "t@petfa.test" in html and "haven't been assigned" in html


# ----- Deny by default -----


def _no_rule_view(request):  # deliberately missing an access rule
    from django.http import HttpResponse

    return HttpResponse("leaked")


@signed_in
def _ruled_view(request):
    from django.http import HttpResponse

    return HttpResponse("ok")


urlpatterns = [path("no-rule/", _no_rule_view), path("ruled/", _ruled_view)]


@override_settings(ROOT_URLCONF=__name__)
def test_view_without_access_rule_is_blocked(client, user):
    client.force_login(user)  # even an Admin
    response = client.get("/no-rule/")
    assert response.status_code == 403 and b"leaked" not in response.content
    assert client.get("/ruled/").status_code == 200


def test_every_project_view_declares_an_access_rule():
    from django.urls import get_resolver

    missing = []

    def walk(patterns, prefix=""):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                if getattr(p, "namespace", None) == "admin":
                    continue
                walk(p.url_patterns, prefix + str(p.pattern))
            elif getattr(p.callback, "access_rule", None) is None:
                missing.append(prefix + str(p.pattern))

    walk(get_resolver().url_patterns)
    assert missing == [], f"Views without an access rule: {missing}"
