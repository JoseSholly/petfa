"""Score-sheet autosave, the audit trail for everyday actions, 50-per-page student lists and the demo seed."""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.accounts.models import AuditEvent
from apps.assessments.models import StudentScore
from apps.students.models import Student

from .conftest import ADMIN_EMAIL, PASSWORD, make_account

pytestmark = pytest.mark.django_db


def _cell(student, component):
    return f"s_{student.uuid.hex}_{component.uuid.hex}"


def _autosave(client, scheme, data):
    return client.post(reverse("assessments:scores", args=[scheme.uuid]), data, HTTP_X_AUTOSAVE="1")


def test_autosave_saves_and_returns_json(auth_client, scheme, primary3, make_students):
    (pupil,) = make_students(primary3, 1)
    test1 = scheme.components.order_by("order").first()
    response = _autosave(auth_client, scheme, {_cell(pupil, test1): "7.5"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "saved": 1, "cleared": 0, "students": 1}
    assert StudentScore.objects.get(student=pupil, component=test1).score == 7.5


def test_autosave_with_a_bad_cell_saves_nothing_and_names_the_cell(auth_client, scheme, primary3, make_students):
    pupil_a, pupil_b = make_students(primary3, 2)
    test1 = scheme.components.order_by("order").first()
    response = _autosave(auth_client, scheme, {_cell(pupil_a, test1): "6", _cell(pupil_b, test1): "11"})
    assert response.status_code == 400
    body = json.loads(response.content)
    assert body["ok"] is False and list(body["errors"]) == [_cell(pupil_b, test1)]
    assert not StudentScore.objects.exists()


def test_repeated_score_saves_merge_into_one_audit_event(auth_client, scheme, primary3, make_students):
    (pupil,) = make_students(primary3, 1)
    t1, t2 = list(scheme.components.order_by("order"))[:2]
    _autosave(auth_client, scheme, {_cell(pupil, t1): "5"})
    _autosave(auth_client, scheme, {_cell(pupil, t1): "5", _cell(pupil, t2): "6"})
    events = AuditEvent.objects.filter(action="scores.saved")
    assert events.count() == 1
    assert events.get().detail == {"saved": 2, "cleared": 0, "saves": 2}


def test_student_registration_and_edit_are_audited(auth_client, primary3):
    auth_client.post(
        reverse("students:create"),
        {"first_name": "Audit", "last_name": "Pupil", "school_class": primary3.uuid, "active": "on"},
    )
    student = Student.objects.get(first_name="Audit")
    assert AuditEvent.objects.filter(action="student.registered", target__contains=student.student_id).exists()

    auth_client.post(
        reverse("students:edit", args=[student.uuid]),
        {"first_name": "Audited", "last_name": "Pupil", "school_class": primary3.uuid, "active": "on"},
    )
    event = AuditEvent.objects.get(action="student.updated")
    assert event.detail == {"fields": ["first_name"]}


def test_sign_ins_and_failed_attempts_are_audited(client, user):
    client.post(reverse("login"), {"username": ADMIN_EMAIL, "password": "wrong"})
    client.post(reverse("login"), {"username": ADMIN_EMAIL, "password": PASSWORD})
    assert AuditEvent.objects.filter(action="account.sign_in_failed", target=ADMIN_EMAIL, actor=None).exists()
    assert AuditEvent.objects.filter(action="account.signed_in", actor=user).exists()


def test_audit_log_is_admin_only_and_paginated(client, user):
    AuditEvent.objects.bulk_create(AuditEvent(action="test.event", target=str(i)) for i in range(60))
    staff = make_account("teacher@petfa.test")
    client.force_login(staff)
    assert client.get(reverse("audit_log")).status_code == 403

    client.force_login(user)
    first = client.get(reverse("audit_log"))
    assert first.status_code == 200 and len(first.context["page"].object_list) == 50
    assert first.context["page"].paginator.num_pages == 2
    assert len(client.get(reverse("audit_log"), {"page": 2}).context["page"].object_list) >= 10


def test_student_list_shows_50_per_page(auth_client, primary3, make_students):
    make_students(primary3, 51)
    response = auth_client.get(reverse("students:list"))
    assert len(response.context["page"].object_list) == 50
    assert response.context["page"].paginator.num_pages == 2


def test_seed_demo_fills_every_class_to_50_and_is_idempotent(db):
    from apps.academics.models import SchoolClass

    call_command("seed_demo", stdout=StringIO())
    counts = {c.code: Student.objects.filter(school_class=c, active=True).count() for c in SchoolClass.objects.all()}
    assert counts and all(n == 50 for n in counts.values()), counts
    total = Student.objects.count()
    call_command("seed_demo", stdout=StringIO())
    assert Student.objects.count() == total
