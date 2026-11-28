import pytest
from django.contrib.auth import get_user_model

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.assessments.services import AssessmentSchemeService
from apps.core.terms import FIRST
from apps.students.services import StudentService


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("teacher", password="s3cret-pass!", first_name="Ada")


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
