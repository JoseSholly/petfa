"""Every main page renders for an Admin and for a class teacher, with sound basic markup:
no duplicate ids, every <label for> points at a real element, and no leftovers from the
old Bootstrap templates."""

from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.urls import reverse

from apps.assessments.services import ScoreEntryService

pytestmark = pytest.mark.django_db

BOOTSTRAP_LEFTOVERS = (
    "data-bs-",
    "form-control",
    "form-select",
    "invalid-feedback",
    "visually-hidden",
    "btn-outline-primary",
)


class _Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.label_targets, self.duplicates = set(), set(), set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            if attrs["id"] in self.ids:
                self.duplicates.add(attrs["id"])
            self.ids.add(attrs["id"])
        if tag == "label" and attrs.get("for"):
            self.label_targets.add(attrs["for"])


def _check(response, url):
    assert response.status_code == 200, url
    html = response.content.decode()
    for leftover in BOOTSTRAP_LEFTOVERS:
        assert leftover not in html, f"{url}: found {leftover!r}"
    parser = _Markup()
    parser.feed(html)
    assert not parser.duplicates, f"{url}: duplicate ids {sorted(parser.duplicates)}"
    missing = parser.label_targets - parser.ids
    assert not missing, f"{url}: <label for> without a matching id {sorted(missing)}"


def _admin_urls(world):
    scheme = world["schemes"][("PRI3", "Mathematics")]
    pupil = world["pupils"]["PRI3"][0]
    p3 = world["classes"]["PRI3"]
    profile = world["ct"].profile
    subject = scheme.class_subject.subject
    return [
        reverse("dashboard"),
        reverse("analytics"),
        reverse("analytics") + "?subjects=pass&staff=load",
        reverse("analytics") + "?subjects=nonsense&staff=nonsense",
        reverse("students:list"),
        reverse("students:list") + "?q=nobody-matches",
        reverse("students:create"),
        reverse("students:detail", args=[pupil.uuid]),
        reverse("students:edit", args=[pupil.uuid]),
        reverse("students:promotion"),
        reverse("students:promotion_class", args=[p3.uuid]),
        reverse("academics:class_list"),
        reverse("academics:class_detail", args=[p3.uuid]),
        reverse("academics:subject_list"),
        reverse("academics:subject_create"),
        reverse("academics:subject_edit", args=[subject.uuid]),
        reverse("academics:assign"),
        reverse("assessments:list"),
        reverse("assessments:create"),
        reverse("assessments:edit", args=[scheme.uuid]),
        reverse("assessments:enter_scores"),
        reverse("assessments:scores", args=[scheme.uuid]),
        reverse("assessments:results", args=[scheme.uuid]),
        reverse("results_index"),
        reverse("reports:index"),
        reverse("reports:class", args=[p3.uuid]),
        reverse("reports:remarks", args=[p3.uuid]),
        reverse("reports:print", args=[p3.uuid]),
        reverse("reports:student", args=[pupil.uuid]),
        reverse("settings"),
        reverse("permissions"),
        reverse("audit_log"),
        reverse("staff_list"),
        reverse("staff_create"),
        reverse("staff_detail", args=[profile.uuid]),
        reverse("staff_edit", args=[profile.uuid]),
        reverse("staff_credentials", args=[profile.uuid]),
        reverse("staff_assignments", args=[profile.uuid]),
        reverse("my_account"),
        reverse("account_password"),
    ]


def test_admin_pages_render(client, world, user):
    scheme = world["schemes"][("PRI3", "Mathematics")]
    pupils = world["pupils"]["PRI3"]
    ScoreEntryService(scheme, user).save({(pupils[0], c): Decimal(5) for c in scheme.components.all()})
    client.force_login(user)
    for url in _admin_urls(world):
        _check(client.get(url), url)

    # Whole-number scores show in plain notation (Decimal("60").normalize() would print "6E+1").
    ScoreEntryService(scheme, user).save({(pupils[1], scheme.components.order_by("-max_mark").first()): Decimal(60)})
    html = client.get(reverse("assessments:scores", args=[scheme.uuid])).content.decode()
    assert 'value="60"' in html and "6E+1" not in html

    # The sidebar marks the current section (the attribute must not be autoescaped).
    html = client.get(reverse("students:list")).content.decode()
    assert f'href="{reverse("students:list")}" aria-current="page"' in html


def test_class_teacher_pages_render(client, world):
    client.force_login(world["ct"])
    scheme = world["schemes"][("PRI3", "Mathematics")]
    for url in [
        reverse("dashboard"),
        reverse("students:list"),
        reverse("academics:class_list"),
        reverse("assessments:list"),
        reverse("assessments:scores", args=[scheme.uuid]),
        reverse("reports:index"),
        reverse("my_account"),
    ]:
        _check(client.get(url), url)


def test_public_pages_render(client, world):
    _check(client.get(reverse("landing")), "landing")
    _check(client.get(reverse("login")), "login")
    response = client.post(reverse("login"), {"username": "nobody@petfa.test", "password": "wrong"})
    _check(response, "login (failed)")


def test_stylesheet_url_changes_with_the_file_so_a_rebuild_is_never_stale(client):
    import re

    from apps.core.templatetags.ui import static_v

    html = client.get("/").content.decode()  # the public landing page
    assert re.search(r'href="/static/css/app\.css\?v=\d+"', html)
    assert static_v("css/does-not-exist.css") == "/static/css/does-not-exist.css"  # no file, no version
