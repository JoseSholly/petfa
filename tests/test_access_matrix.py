"""Every URL × every kind of user, checked against the rule each view declares.

Adding a URL that takes a UUID without listing it in OBJECT_ROUTES fails this test,
so new routes can't slip past the access checks unnoticed."""

import uuid as uuid_lib

import pytest
from django.apps import apps
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from apps.accounts.capabilities import Capability
from apps.accounts.services import CapabilityService

from .conftest import make_account

pytestmark = pytest.mark.django_db

# Which object each UUID route takes. Staff are always given an object OUTSIDE their scope.
OBJECT_ROUTES = {
    "students:detail": "pupil",
    "students:edit": "pupil",
    "students:promotion_class": "class",
    "academics:class_detail": "class",
    "academics:class_staff_add": "class",
    "academics:class_staff_update": "assignment",
    "academics:class_staff_remove": "assignment",
    "academics:subject_edit": "subject",
    "academics:unassign": "class_subject",
    "academics:class_subject_assessment": "class_subject",
    "assessments:edit": "scheme",
    "assessments:scores": "scheme",
    "assessments:results": "scheme",
    "staff_detail": "profile",
    "staff_edit": "profile",
    "staff_credentials": "profile",
    "staff_reset_password": "profile",
    "staff_set_active": "profile",
    "staff_assignments": "profile",
    "reports:class": "class",
    "reports:remarks": "class",
    "reports:print": "class",
    "reports:student": "pupil",
    "payments:statement": "pupil",
    "payments:receipt": "payment",
    "payments:void": "payment",
}
ALLOWED_OK = {200, 302, 405}


def _routes():
    routes = []

    def walk(patterns, namespace=None, prefix=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                if p.namespace == "admin":
                    continue
                walk(p.url_patterns, p.namespace or namespace, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                name = f"{namespace}:{p.name}" if namespace and p.name else p.name
                routes.append((name, prefix + str(p.pattern), p.callback))

    walk(get_resolver().url_patterns)
    return routes


def _objects(world):
    from apps.academics.models import ClassSubject, Subject

    p2 = world["classes"]["PRI2"]
    victim = make_account("victim@petfa.test")
    from apps.accounts.models import TeachingAssignment
    from apps.students.services import current_session

    # A separate account: the profile routes above (e.g. staff_assignments) may rewrite the victim's assignments.
    assigned = make_account("assigned@petfa.test")
    victim_assignment = TeachingAssignment.objects.create(
        user=assigned, school_class=p2, academic_year=current_session(), is_class_teacher=True
    )
    import datetime
    from decimal import Decimal

    from apps.core.calendar import current_term
    from apps.payments.models import TermFee
    from apps.payments.services import PaymentService

    pupil = world["pupils"]["PRI2"][0]
    TermFee.objects.create(school_class=p2, academic_year=current_session(), term=current_term(), amount=10000)
    payment = PaymentService().record(
        pupil, current_session(), current_term(), Decimal(1000), datetime.date.today() - datetime.timedelta(days=1)
    )
    return {
        "payment": payment.uuid,
        "assignment": victim_assignment.uuid,
        "pupil": world["pupils"]["PRI2"][0].uuid,
        "class": p2.uuid,
        "subject": Subject.objects.get(name="English").uuid,
        "class_subject": ClassSubject.objects.filter(school_class=p2).first().uuid,
        "scheme": world["schemes"][("PRI2", "Mathematics")].uuid,
        "profile": victim.profile.uuid,
    }


def _url(name, pattern, objects):
    if "<uuid:uuid>" in pattern:
        assert name in OBJECT_ROUTES, f"Add {name} ({pattern}) to OBJECT_ROUTES in this test"
        return reverse(name, kwargs={"uuid": objects[OBJECT_ROUTES[name]]})
    if "<" in pattern:
        pytest.fail(f"Route {name} ({pattern}) has parameters this test doesn't know about")
    return reverse(name) if name else "/" + pattern


def _caps_ok(rule: str, granted: set[str]) -> bool:
    body = rule.split(":", 1)[1]
    if "|" in body:
        return any(c in granted for c in body.split("|"))
    return all(c in granted for c in body.split("&"))


def _expected_for_staff(name, rule, granted, takes_object):
    if name == "admin_login_redirect":
        return {403}
    if rule == "public":
        return {200, 302}
    if rule == "admin":
        return {403}  # (a 301 to an admin page still lands on a 403)
    if rule == "signed_in":
        return ALLOWED_OK
    if not _caps_ok(rule, granted):
        return {403}
    return {404, 405} if takes_object else ALLOWED_OK


@pytest.fixture
def actors(world, user):
    unassigned = make_account("nobody@petfa.test")
    gone = make_account("gone@petfa.test")
    gone.is_active = False
    gone.save()
    return {
        "admin": user,
        "class_teacher": world["ct"],
        "subject_teacher": world["mt"],
        "unassigned": unassigned,
        "deactivated": gone,
    }


@pytest.mark.parametrize("method", ["get", "post"])
def test_access_matrix(client, world, actors, method):
    objects = _objects(world)
    granted = {cap.codename for cap, on in CapabilityService.state().items() if on}
    failures = []
    routes = [(n, p, cb) for n, p, cb in _routes() if getattr(cb, "access_rule", None) is not None]
    # Everyone else first; the Admin last, because an Admin's POSTs (e.g. to Permissions) change state.
    for who in (None, "class_teacher", "subject_teacher", "unassigned", "deactivated", "admin"):
        for name, pattern, callback in routes:
            rule = callback.access_rule
            url = _url(name, pattern, objects)
            takes_object = "<uuid:uuid>" in pattern
            client.logout()
            if who is not None:
                client.force_login(actors[who])
            response = getattr(client, method)(url)
            code = response.status_code
            if who is None or who == "deactivated":
                ok = (rule == "public" and code < 500) or (code == 302 and response.url.startswith(reverse("login")))
            elif who == "admin":
                ok = code in ALLOWED_OK | {301}
            else:
                ok = code in _expected_for_staff(name, rule, granted, takes_object)
            if not ok:
                failures.append(f"{method.upper()} {url} as {who or 'anonymous'} → {code} (rule {rule})")
    assert not failures, "\n".join(failures)


def test_staff_posts_outside_scope_change_nothing(client, world, user):
    """Every write a staff member could attempt against another class leaves the database untouched."""
    from apps.academics.models import ClassSubject

    for cap in (Capability.EDIT_STUDENTS, Capability.SETUP_ASSESSMENTS, Capability.REGISTER_STUDENTS):
        CapabilityService(user).set(cap, True)
    counted = [
        "students.Student",
        "students.Enrollment",
        "assessments.AssessmentScheme",
        "assessments.AssessmentComponent",
        "assessments.StudentScore",
        "academics.ClassSubject",
        "accounts.TeachingAssignment",
        "auth.User",
        "payments.Payment",
        "payments.TermFee",
    ]

    def snapshot():
        return {label: apps.get_model(label).objects.count() for label in counted}

    objects = _objects(world)
    before = snapshot()
    pupil = world["pupils"]["PRI2"][0]
    p2 = world["classes"]["PRI2"]
    scheme = world["schemes"][("PRI2", "Mathematics")]
    comp = scheme.components.first()
    p2_maths = ClassSubject.objects.get(school_class=p2, subject__name="Mathematics")
    client.force_login(world["ct"])
    attempts = [
        (
            reverse("students:edit", args=[pupil.uuid]),
            {"first_name": "Hacked", "last_name": "X", "school_class": p2.uuid, "active": "on"},
        ),
        (reverse("assessments:scores", args=[scheme.uuid]), {f"s_{pupil.uuid.hex}_{comp.uuid.hex}": "10"}),
        (reverse("assessments:edit", args=[scheme.uuid]), {"test_count": 1, "test_1": 30}),
        (
            reverse("assessments:create"),
            {
                "school_class": p2.uuid,
                "class_subject": p2_maths.uuid,
                "academic_year": scheme.academic_year,
                "term": "SECOND",
                "test_count": 1,
                "test_1": 30,
            },
        ),
        (reverse("students:create"), {"first_name": "Sneaky", "last_name": "X", "school_class": p2.uuid}),
        (reverse("academics:unassign", args=[objects["class_subject"]]), {}),
        (reverse("students:promotion_class", args=[p2.uuid]), {"action": "undo"}),
        (reverse("staff_set_active", args=[objects["profile"]]), {"active": "0"}),
        (reverse("staff_reset_password", args=[objects["profile"]]), {}),
        (reverse("staff_assignments", args=[world["ct"].profile.uuid]), {f"ct_{p2.uuid.hex}": "1"}),
        (reverse("staff_create"), {"full_name": "X", "email": "x@petfa.test", "role": "ADMIN"}),
        (reverse("permissions"), {cap.codename: "1" for cap in Capability}),
        (
            reverse("payments:record"),
            {
                "student": pupil.uuid,
                "session": scheme.academic_year,
                "term": "FIRST",
                "amount": "500",
                "paid_on": "2026-01-05",
                "method": "CASH",
            },
        ),
        (reverse("payments:void", args=[objects["payment"]]), {"reason": "nope"}),
        (reverse("payments:fees"), {"session": scheme.academic_year, "term": "FIRST", f"fee_{p2.uuid.hex}": "1"}),
    ]
    for url, data in attempts:
        response = client.post(url, data)
        assert response.status_code in (200, 403, 404), (url, response.status_code)
    assert snapshot() == before
    pupil.refresh_from_db()
    assert pupil.first_name != "Hacked"
    assert CapabilityService.state()[Capability.VIEW_RESULTS]  # the Permissions POST was refused


def test_random_uuids_are_404_not_500(client, world):
    client.force_login(world["ct"])
    for name in ("students:detail", "assessments:scores", "assessments:results", "academics:class_detail"):
        assert client.get(reverse(name, args=[uuid_lib.uuid4()])).status_code == 404
    assert client.get("/students/1/").status_code == 404  # integer ids never resolve


@pytest.mark.parametrize("size", [1, 25])
def test_staff_pages_have_flat_query_counts(client, world, make_students, django_assert_max_num_queries, size):
    from decimal import Decimal

    from apps.assessments.services import ScoreEntryService

    p3 = world["classes"]["PRI3"]
    extra = make_students(p3, size, prefix="Bulk")
    scheme = world["schemes"][("PRI3", "Mathematics")]
    ScoreEntryService(scheme).save({(s, c): Decimal(5) for s in extra for c in scheme.components.all()})
    client.force_login(world["ct"])
    for url, limit in {
        reverse("dashboard"): 19,
        reverse("students:list"): 12,
        reverse("assessments:list"): 11,
        reverse("assessments:scores", args=[scheme.uuid]): 12,
        reverse("assessments:results", args=[scheme.uuid]): 12,
        reverse("students:detail", args=[extra[0].uuid]): 13,
        reverse(
            "academics:class_detail", args=[p3.uuid]
        ): 16,  # +2 staff panel; +2 score analysis (scope + one read of marks)
    }.items():
        # +1 on every page: the school settings row (current session and term), read once per request.
        with django_assert_max_num_queries(limit + 1):
            assert client.get(url).status_code == 200, url
