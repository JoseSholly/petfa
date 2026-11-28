import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.accounts.models import TeachingAssignment
from apps.accounts.services import AssignmentRow, StaffService
from apps.students.services import current_session

from .conftest import make_account

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup_subjects(primary3, primary2):
    maths = Subject.objects.create(name="Mathematics")
    english = Subject.objects.create(name="English")
    art = Subject.objects.create(name="Art")
    for c in (primary3, primary2):
        ClassSubject.objects.create(school_class=c, subject=maths)
        ClassSubject.objects.create(school_class=c, subject=english)
    ClassSubject.objects.create(school_class=primary2, subject=art)  # Art only in Primary 2
    return maths, english, art


def test_save_class_teacher_and_subject_assignments(client, user, primary3, primary2, setup_subjects):
    maths, english, art = setup_subjects
    teacher = make_account("t@petfa.test")
    client.force_login(user)
    url = reverse("staff_assignments", args=[teacher.profile.uuid])
    response = client.post(
        url,
        {
            "session": current_session(),
            f"ct_{primary3.uuid.hex}": "1",
            f"sub_{primary2.uuid.hex}": [maths.uuid.hex, art.uuid.hex],
        },
    )
    assert response.status_code == 302
    rows = {a.school_class.code: a for a in TeachingAssignment.objects.filter(user=teacher)}
    assert rows["PRI3"].is_class_teacher
    assert {s.name for s in rows["PRI2"].subjects.all()} == {"Mathematics", "Art"}


def test_subject_not_offered_in_class_is_rejected(client, user, primary3, setup_subjects):
    maths, english, art = setup_subjects
    teacher = make_account("t@petfa.test")
    client.force_login(user)
    response = client.post(
        reverse("staff_assignments", args=[teacher.profile.uuid]),
        {
            "session": current_session(),
            f"sub_{primary3.uuid.hex}": [art.uuid.hex],  # tampered: Art isn't in Primary 3
        },
    )
    assert response.status_code == 200 and b"aren&#x27;t offered" in response.content
    assert not TeachingAssignment.objects.filter(user=teacher).exists()


def test_service_rejects_subject_from_other_class(user, primary3, setup_subjects):
    from django.core.exceptions import ValidationError

    _, _, art = setup_subjects
    teacher = make_account("t@petfa.test")
    with pytest.raises(ValidationError, match="doesn't offer Art"):
        StaffService(user).set_assignments(teacher, current_session(), [AssignmentRow(primary3, False, [art])])


def test_copy_from_last_session_prefills_without_saving(client, user, primary3, setup_subjects):
    teacher = make_account("t@petfa.test")
    last = f"{int(current_session()[:4]) - 1}/{current_session()[:4]}"
    StaffService(user).set_assignments(teacher, last, [AssignmentRow(primary3, True, [])])
    client.force_login(user)
    url = reverse("staff_assignments", args=[teacher.profile.uuid])
    html = client.get(url, {"session": current_session(), "copy": "1"}).content.decode()
    assert "Filled in from" in html and f'id="ct_{primary3.uuid.hex}" data-ct checked' in html
    assert not TeachingAssignment.objects.filter(user=teacher, academic_year=current_session()).exists()


def test_saving_replaces_the_sessions_assignments(user, primary3, primary2, setup_subjects):
    teacher = make_account("t@petfa.test")
    service = StaffService(user)
    service.set_assignments(teacher, current_session(), [AssignmentRow(primary3, True, [])])
    service.set_assignments(teacher, current_session(), [AssignmentRow(primary2, True, [])])
    codes = TeachingAssignment.objects.filter(user=teacher).values_list("school_class__code", flat=True)
    assert list(codes) == ["PRI2"]


def test_staff_cannot_open_assignments(client, primary3):
    teacher = make_account("t@petfa.test")
    client.force_login(teacher)
    url = reverse("staff_assignments", args=[teacher.profile.uuid])
    assert client.get(url).status_code == 403
    assert client.post(url, {f"ct_{primary3.uuid.hex}": "1"}).status_code == 403
    assert not TeachingAssignment.objects.exists()
    assert SchoolClass.objects.count() == 9
