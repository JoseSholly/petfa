import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.academics.models import ClassSubject, Subject
from apps.academics.services import SubjectAllocationService
from apps.core.models import SchoolSettings

pytestmark = pytest.mark.django_db


def test_subjects_live_under_settings_and_old_url_redirects(auth_client):
    assert reverse("academics:subject_list") == "/settings/subjects/"
    response = auth_client.get("/subjects/")
    assert response.status_code == 301 and response.url == "/settings/subjects/"
    assert b"Settings" in auth_client.get(reverse("academics:subject_list")).content


def test_edit_subject_renames_and_changes_classes(auth_client, primary2, primary3):
    subject = SubjectAllocationService().create_subject("Maths", "", [primary2])
    auth_client.post(
        reverse("academics:subject_edit", args=[subject.uuid]),
        {
            "name": "Mathematics",
            "code": "mth",
            "active": "on",
            "classes": [primary3.uuid],
        },
    )
    subject.refresh_from_db()
    assert (subject.name, subject.code, subject.active) == ("Mathematics", "MTH", True)
    assert list(subject.class_subjects.values_list("school_class__code", flat=True)) == ["PRI3"]


def test_cannot_remove_class_once_scores_are_recorded(scheme, maths, primary2, primary3, make_students):
    from decimal import Decimal

    from apps.assessments.services import ScoreEntryService

    pupil = make_students(primary3, 1)[0]
    ScoreEntryService(scheme).save({(pupil, scheme.components.first()): Decimal(5)})
    with pytest.raises(ValidationError, match="has scores recorded in Basic 3"):
        SubjectAllocationService().update_subject(maths.subject, "Mathematics", "", True, [primary2])
    assert ClassSubject.objects.filter(pk=maths.pk).exists()
    with pytest.raises(ValidationError, match="scores have been recorded"):
        SubjectAllocationService().unassign(maths)


def test_unscored_assessment_does_not_block_removal(primary2, primary3):
    """Assigning a subject sets up its assessment, so an assessment alone must not lock the class."""
    from apps.assessments.models import AssessmentScheme

    service = SubjectAllocationService()
    subject = service.create_subject("Art", "", [primary2, primary3])
    assert AssessmentScheme.objects.filter(class_subject__subject=subject).count() == 2
    service.update_subject(subject, "Art", "", True, [primary3])  # drop Basic 2
    assert list(subject.class_subjects.values_list("school_class__code", flat=True)) == ["PRI3"]
    assert AssessmentScheme.objects.filter(class_subject__subject=subject).count() == 1
    service.unassign(subject.class_subjects.get())
    assert not AssessmentScheme.objects.filter(class_subject__subject=subject).exists()


def test_locked_class_stays_ticked_in_form(auth_client, scheme, maths, primary3, make_students):
    from decimal import Decimal

    from apps.assessments.services import ScoreEntryService

    pupil = make_students(primary3, 1)[0]
    ScoreEntryService(scheme).save({(pupil, scheme.components.first()): Decimal(5)})  # locked once scored
    html = auth_client.get(reverse("academics:subject_edit", args=[maths.subject.uuid])).content.decode()
    assert f'type="hidden" name="classes" value="{maths.school_class.uuid}"' in html


def test_deactivated_subject_hidden_from_new_assessments(auth_client, maths, primary3):
    SubjectAllocationService().update_subject(maths.subject, "Mathematics", "", False, [primary3])
    html = auth_client.get(reverse("assessments:hx_subjects"), {"school_class": primary3.uuid}).content.decode()
    assert "Mathematics" not in html
    assert Subject.objects.get(pk=maths.subject_id).active is False


def test_pass_mark_setting(auth_client):
    assert SchoolSettings.load().pass_mark == 40
    auth_client.post(reverse("settings"), {"pass_mark": "45.5"})
    assert SchoolSettings.load().pass_mark == 45.5
    response = auth_client.post(reverse("settings"), {"pass_mark": "120"})
    assert response.status_code == 200 and SchoolSettings.load().pass_mark == 45.5


def test_report_card_settings_save_and_print(auth_client, primary3, make_students):
    import datetime

    auth_client.post(
        reverse("settings"),
        {
            "pass_mark": "40",
            "school_address": "12 Unity Road, Ikeja",
            "school_motto": "Learning with purpose",
            "head_teacher_name": "Mrs. A. Adebayo",
            "next_term_begins": "2027-01-11",
        },
    )
    s = SchoolSettings.load()
    assert (s.school_motto, s.next_term_begins) == ("Learning with purpose", datetime.date(2027, 1, 11))
    make_students(primary3, 1)
    from apps.students.services import current_session

    html = auth_client.get(
        reverse("reports:print", args=[primary3.uuid]) + f"?session={current_session()}&term=FIRST"
    ).content.decode()
    assert "12 Unity Road, Ikeja" in html and "Mrs. A. Adebayo" in html and "Monday, 11 January 2027" in html
