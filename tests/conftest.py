import pytest
from django.contrib.auth import get_user_model

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.assessments.services import AssessmentSchemeService
from apps.core.terms import FIRST
from apps.students.services import StudentService

ADMIN_EMAIL = "head@petfa.test"
PASSWORD = "s3cret-pass!"


def make_account(email, role="STAFF", password=PASSWORD, name="Test User"):
    """A signed-up account with a known password and no forced password change."""
    from django.contrib.auth.models import Group

    from apps.accounts.models import StaffProfile
    from apps.accounts.services import StaffService

    user = get_user_model().objects.create_user(email, email=email, password=password, first_name=name.split()[0])
    StaffProfile.objects.create(user=user, full_name=name, must_change_password=False)
    StaffService._apply_role(user, role)
    Group.objects.get_or_create(name="Staff")
    return user


@pytest.fixture(autouse=True)
def _fast_password_hashing(settings):
    """Tests create many accounts; the real PBKDF2 hasher makes each one slow. Tests only."""
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def _fresh_school_settings():
    """SchoolSettings are remembered per request; start every test without a stale copy."""
    from apps.core.models import SchoolSettings

    SchoolSettings.forget()
    yield
    SchoolSettings.forget()


@pytest.fixture
def user(db):
    """The school Admin. Existing tests act as the Admin."""
    return make_account(ADMIN_EMAIL, "ADMIN", name="Ada Head")


@pytest.fixture
def auth_client(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def primary3(db):
    return SchoolClass.objects.get(code="PRI3")


@pytest.fixture
def primary2(db):
    return SchoolClass.objects.get(code="PRI2")


@pytest.fixture
def maths(primary3):
    subject = Subject.objects.create(name="Mathematics", code="MTH")
    return ClassSubject.objects.create(school_class=primary3, subject=subject)


@pytest.fixture
def make_students():
    def make(school_class, n, prefix="Pupil"):
        service = StudentService()
        return [
            service.register({"first_name": f"{prefix}{i}", "last_name": "Test", "school_class": school_class})
            for i in range(n)
        ]

    return make


@pytest.fixture
def scheme(maths, user):
    return AssessmentSchemeService(user).create(maths, "2026/2027", FIRST, [10, 10, 10])


@pytest.fixture
def world(user, primary2, primary3, make_students):
    """Two classes with pupils and Maths + English schemes; a P3 class teacher and a P4 maths teacher."""
    from apps.accounts.services import AssignmentRow, StaffService

    primary4 = SchoolClass.objects.get(code="PRI4")
    maths, english = Subject.objects.create(name="Mathematics"), Subject.objects.create(name="English")
    schemes = {}
    for c in (primary2, primary3, primary4):
        for subj in (maths, english):
            cs = ClassSubject.objects.create(school_class=c, subject=subj)
            schemes[(c.code, subj.name)] = AssessmentSchemeService().create(cs, _current_session(), FIRST, [10, 10, 10])
    pupils = {
        "PRI2": make_students(primary2, 2, prefix="Twoey"),
        "PRI3": make_students(primary3, 2, prefix="Threey"),
        "PRI4": make_students(primary4, 2, prefix="Fourey"),
    }
    class_teacher = make_account("ct@petfa.test", name="Class Teacher")
    maths_teacher = make_account("mt@petfa.test", name="Maths Teacher")
    StaffService(user).set_assignments(class_teacher, _current_session(), [AssignmentRow(primary3, True, [])])
    StaffService(user).set_assignments(maths_teacher, _current_session(), [AssignmentRow(primary4, False, [maths])])
    return {
        "schemes": schemes,
        "pupils": pupils,
        "ct": class_teacher,
        "mt": maths_teacher,
        "classes": {"PRI2": primary2, "PRI3": primary3, "PRI4": primary4},
    }


def _current_session():
    from apps.students.services import current_session

    return current_session()
