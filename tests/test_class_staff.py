"""Staff shown on the class list and class page; Admins add and remove them per class."""

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject
from apps.accounts.models import AuditEvent, TeachingAssignment
from apps.students.services import current_session

from .conftest import make_account

pytestmark = pytest.mark.django_db


def test_class_list_shows_staff_count_and_names(auth_client, world):
    html = auth_client.get(reverse("academics:class_list")).content.decode()
    assert "Class Teacher (class teacher)" in html  # Basic 3's class teacher
    assert "Maths Teacher" in html  # Basic 4's subject teacher
    assert "Unassigned" in html  # e.g. Creche


def test_class_page_lists_staff_with_their_role(auth_client, world):
    html = auth_client.get(reverse("academics:class_detail", args=[world["classes"]["PRI4"].uuid])).content.decode()
    assert "Maths Teacher" in html and "Mathematics" in html
    assert reverse("academics:class_staff_add", args=[world["classes"]["PRI4"].uuid]) in html


def _add(client, school_class, profile, class_teacher=False, subjects=()):
    data = {"staff": profile.uuid, "subjects": [s.uuid for s in subjects]}
    if class_teacher:
        data["is_class_teacher"] = "on"
    return client.post(reverse("academics:class_staff_add", args=[school_class.uuid]), data)


def test_admin_adds_a_subject_teacher_and_their_other_classes_stay(auth_client, world):
    teacher = world["mt"]  # already teaches Maths in Basic 4
    p2 = world["classes"]["PRI2"]
    english = ClassSubject.objects.get(school_class=p2, subject__name="English").subject
    response = _add(auth_client, p2, teacher.profile, subjects=[english])
    assert response.status_code == 302
    rows = {a.school_class.code: a for a in TeachingAssignment.objects.filter(user=teacher)}
    assert set(rows) == {"PRI2", "PRI4"}
    assert [s.name for s in rows["PRI2"].subjects.all()] == ["English"]
    assert AuditEvent.objects.filter(action="staff.class_assigned", target=teacher.email).exists()


def test_adding_someone_already_in_the_class_is_rejected(auth_client, world):
    teacher, p4 = world["mt"], world["classes"]["PRI4"]
    response = _add(auth_client, p4, teacher.profile, class_teacher=True)  # use Edit to change their role
    assert response.status_code == 200
    a = TeachingAssignment.objects.get(user=teacher, school_class=p4)
    assert not a.is_class_teacher and [s.name for s in a.subjects.all()] == ["Mathematics"]


def test_add_needs_a_role_and_a_staff_account(auth_client, world, user):
    p2 = world["classes"]["PRI2"]
    response = _add(auth_client, p2, world["mt"].profile)  # neither class teacher nor subjects
    assert response.status_code == 200 and "pick at least one subject" in response.content.decode()
    other_admin = make_account("admin2@petfa.test", role="ADMIN")
    response = _add(auth_client, p2, other_admin.profile, class_teacher=True)
    assert response.status_code == 200  # Admins aren't offered: they see every class
    assert not TeachingAssignment.objects.filter(user=other_admin).exists()


def test_admin_removes_staff_from_one_class_only(auth_client, world):
    teacher = world["mt"]
    p4 = world["classes"]["PRI4"]
    TeachingAssignment.objects.create(
        user=teacher, school_class=world["classes"]["PRI2"], academic_year=current_session(), is_class_teacher=True
    )
    a = TeachingAssignment.objects.get(user=teacher, school_class=p4)
    response = auth_client.post(reverse("academics:class_staff_remove", args=[a.uuid]))
    assert response.status_code == 302
    assert list(TeachingAssignment.objects.filter(user=teacher).values_list("school_class__code", flat=True)) == [
        "PRI2"
    ]
    assert AuditEvent.objects.filter(action="staff.class_unassigned", target=teacher.email).exists()


def test_staff_cannot_add_or_remove(client, world):
    client.force_login(world["ct"])
    p3 = world["classes"]["PRI3"]
    assert _add(client, p3, world["mt"].profile, class_teacher=True).status_code == 403
    a = TeachingAssignment.objects.get(user=world["ct"])
    assert client.post(reverse("academics:class_staff_remove", args=[a.uuid])).status_code == 403
    assert TeachingAssignment.objects.filter(pk=a.pk).exists()
    html = client.get(reverse("academics:class_detail", args=[p3.uuid])).content.decode()
    assert "Class Teacher" in html and "Add staff to" not in html  # sees colleagues, no controls


def test_add_dropdown_only_offers_staff_not_in_the_class(auth_client, world):
    response = auth_client.get(reverse("academics:class_detail", args=[world["classes"]["PRI4"].uuid]))
    offered = {p.user for p in response.context["staff_form"].fields["staff"].queryset}
    assert world["mt"] not in offered  # already teaches in Basic 4
    assert world["ct"] in offered


def test_admin_updates_an_assigned_teachers_subjects(auth_client, world):
    teacher, p4 = world["mt"], world["classes"]["PRI4"]
    a = TeachingAssignment.objects.get(user=teacher, school_class=p4)
    english = ClassSubject.objects.get(school_class=p4, subject__name="English").subject
    prefix = f"edit-{a.uuid.hex[:8]}"
    response = auth_client.post(
        reverse("academics:class_staff_update", args=[a.uuid]), {f"{prefix}-subjects": [english.uuid]}
    )
    assert response.status_code == 302
    a.refresh_from_db()
    assert [s.name for s in a.subjects.all()] == ["English"] and not a.is_class_teacher
    auth_client.post(reverse("academics:class_staff_update", args=[a.uuid]), {f"{prefix}-is_class_teacher": "on"})
    a.refresh_from_db()
    assert a.is_class_teacher and not a.subjects.exists()
    # Neither role: nothing changes.
    auth_client.post(reverse("academics:class_staff_update", args=[a.uuid]), {})
    a.refresh_from_db()
    assert a.is_class_teacher


def test_staff_detail_and_list_show_assigned_classes(auth_client, world):
    teacher = world["mt"]
    detail = auth_client.get(reverse("staff_detail", args=[teacher.profile.uuid])).content.decode()
    p4 = world["classes"]["PRI4"]
    assert p4.get_absolute_url() in detail and "Mathematics" in detail
    listing = auth_client.get(reverse("staff_list")).content.decode()
    assert p4.get_absolute_url() in listing


def test_class_list_summary_and_filter_counts(auth_client, world):
    response = auth_client.get(reverse("academics:class_list"))
    ctx = response.context
    assert ctx["class_count"] == len(ctx["classes"]) == ctx["assigned_count"] + ctx["unassigned_count"]
    assert ctx["assigned_count"] >= 2 and ctx["unassigned_count"] >= 1  # Basic 3 and Basic 4 have staff; Creche doesn't
    assert ctx["pupil_count"] == sum(c.student_count for c in ctx["classes"])
    assert "Early years" in ctx["levels"] and "Primary" in ctx["levels"]
    html = response.content.decode()
    assert f'All <span class="figure">({ctx["class_count"]})</span>' in html
    assert 'data-assigned="0"' in html and 'data-assigned="1"' in html  # what the Assigned/Unassigned filter reads
    assert 'data-search="basic 3' in html and "(class teacher)" in html  # searchable by class and teacher


def test_class_list_for_staff_only_counts_their_classes(client, world):
    client.force_login(world["ct"])
    ctx = client.get(reverse("academics:class_list")).context
    assert ctx["class_count"] == 1 and ctx["unassigned_count"] == 0
