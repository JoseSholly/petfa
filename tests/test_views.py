import re
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.academics.models import ClassSubject, SchoolClass, Subject
from apps.assessments.models import AssessmentScheme, StudentScore
from apps.assessments.services import ScoreEntryService
from apps.core.calendar import current_term
from apps.students.models import Student
from apps.students.services import current_session

pytestmark = pytest.mark.django_db


# ---------- Authentication ----------


@pytest.mark.parametrize(
    "name", ["dashboard", "students:list", "academics:class_list", "assessments:list", "results_index", "settings"]
)
def test_pages_require_login(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))


def test_login_redirects_to_dashboard_and_honours_next(client, user):
    response = client.post(reverse("login"), {"username": "HEAD@petfa.test", "password": "s3cret-pass!"})
    assert response.status_code == 302 and response.url == reverse("dashboard")
    client.logout()
    target = reverse("students:list")
    response = client.post(
        f"{reverse('login')}?next={target}", {"username": "head@petfa.test", "password": "s3cret-pass!", "next": target}
    )
    assert response.url == target


def test_login_with_wrong_password_shows_error(client, user):
    response = client.post(reverse("login"), {"username": "head@petfa.test", "password": "nope"})
    assert response.status_code == 200
    assert b'role="alert"' in response.content


def test_logout_requires_post(auth_client):
    assert auth_client.get(reverse("logout")).status_code == 405
    response = auth_client.post(reverse("logout"), follow=True)
    assert response.redirect_chain[-1][0] == reverse("login")
    assert b"signed out successfully" in response.content
    assert auth_client.get(reverse("dashboard")).status_code == 302


# ---------- UUIDs in URLs, never integer ids ----------


def test_detail_urls_use_uuid(auth_client, primary3, make_students):
    student = make_students(primary3, 1)[0]
    assert str(student.uuid) in student.get_absolute_url()
    assert auth_client.get(student.get_absolute_url()).status_code == 200
    assert auth_client.get(f"/students/{student.pk}/").status_code == 404


def test_no_integer_ids_in_rendered_links(auth_client, primary3, make_students, scheme):
    make_students(primary3, 3)
    for url in [
        reverse("students:list"),
        reverse("academics:class_detail", args=[primary3.uuid]),
        reverse("assessments:list"),
        reverse("assessments:scores", args=[scheme.uuid]),
    ]:
        html = auth_client.get(url).content.decode()
        assert not re.search(r'href="/(students|classes|assessments)/\d+/', html), url
        # Select options and hidden inputs that identify records carry uuids, not integer pks.
        assert not re.search(r'<option value="(?!(19|20)\d\d")\d+"', html), url  # years (2026) are not ids
        assert not re.search(r'name="(school_class|class_subject|subjects|student)" value="\d+"', html), url


# ---------- Students ----------


def test_register_student_flow(auth_client, primary3):
    response = auth_client.post(
        reverse("students:create"),
        {
            "first_name": "Ada",
            "last_name": "Okafor",
            "school_class": primary3.uuid,
            "active": "on",
        },
        follow=True,
    )
    student = Student.objects.get(first_name="Ada")
    assert student.student_id == f"PET/{student.admission_year}/0001" and student.school_class == primary3
    assert student.admission_number == ""
    assert f"Student ID: {student.student_id}".encode() in response.content


def test_duplicate_admission_number_rejected(auth_client, primary3, make_students):
    existing = make_students(primary3, 1)[0]
    existing.admission_number = "ADM-77"
    existing.save()
    response = auth_client.post(
        reverse("students:create"),
        {
            "first_name": "B",
            "last_name": "C",
            "school_class": primary3.uuid,
            "admission_number": existing.admission_number,
        },
    )
    assert response.status_code == 200 and b"already used by another student" in response.content
    hx = auth_client.get(reverse("students:check_admission"), {"admission_number": existing.admission_number})
    assert b"already in use" in hx.content


def test_student_search_and_filter(auth_client, primary3, primary2, make_students):
    make_students(primary3, 2, prefix="Three")
    make_students(primary2, 2, prefix="Two")
    html = auth_client.get(reverse("students:list"), {"school_class": primary2.uuid}).content.decode()
    assert "Two0" in html and "Three0" not in html
    hx = auth_client.get(reverse("search"), {"q": "Three1"}, HTTP_HX_REQUEST="true").content.decode()
    assert "Three1" in hx and "Two0" not in hx


# ---------- Subjects ----------


def test_create_and_assign_subjects(auth_client, primary3, primary2):
    auth_client.post(reverse("academics:subject_create"), {"name": "English", "classes": [primary3.uuid]})
    english = Subject.objects.get(name="English")
    art = Subject.objects.create(name="Art")
    auth_client.post(reverse("academics:assign"), {"school_class": primary2.uuid, "subjects": [english.uuid, art.uuid]})
    assert ClassSubject.objects.filter(subject=english).count() == 2
    response = auth_client.post(
        reverse("academics:assign"), {"school_class": primary2.uuid, "subjects": [english.uuid]}, follow=True
    )
    assert b"already assigned and skipped" in response.content


def test_unassign_is_post_only(auth_client, maths):
    url = reverse("academics:unassign", args=[maths.uuid])
    assert auth_client.get(url).status_code == 405
    assert auth_client.post(url).status_code == 302
    assert not ClassSubject.objects.filter(pk=maths.pk).exists()


# ---------- Assessments ----------


def test_hx_subject_options(auth_client, maths, primary3):
    html = auth_client.get(reverse("assessments:hx_subjects"), {"school_class": primary3.uuid}).content.decode()
    assert str(maths.uuid) in html and "Mathematics" in html
    assert auth_client.get(reverse("assessments:hx_subjects"), {"school_class": "not-a-uuid"}).status_code == 200


def test_scheme_form_validates_on_server(auth_client, maths, primary3):
    data = {
        "school_class": primary3.uuid,
        "class_subject": maths.uuid,
        "academic_year": "2026/2027",
        "term": "FIRST",
        "test_count": 2,
        "test_1": 60,
        "test_2": 40,
    }
    response = auth_client.post(reverse("assessments:create"), data)
    assert response.status_code == 200 and AssessmentScheme.objects.count() == 0
    assert b"leave some marks for the examination" in response.content


def test_locked_scheme_is_read_only(auth_client, scheme, primary3, make_students, user):
    student = make_students(primary3, 1)[0]
    ScoreEntryService(scheme, user).save({(student, scheme.components.first()): Decimal(5)})
    url = reverse("assessments:edit", args=[scheme.uuid])
    assert b"locked" in auth_client.get(url).content
    auth_client.post(url, {"test_count": 1, "test_1": 30})
    assert scheme.components.count() == 4


def test_score_grid_rejects_invalid_cells(auth_client, scheme, primary3, make_students):
    student = make_students(primary3, 1)[0]
    t1 = scheme.components.first()
    response = auth_client.post(
        reverse("assessments:scores", args=[scheme.uuid]),
        {
            f"s_{student.uuid.hex}_{t1.uuid.hex}": "11",
        },
    )
    assert response.status_code == 200 and b"Nothing was saved" in response.content
    assert StudentScore.objects.count() == 0


def test_end_to_end_demo_journey(auth_client):
    """Register a student -> Basic 3 -> Maths 3 tests + exam -> scores -> results."""
    primary3 = SchoolClass.objects.get(code="PRI3")
    auth_client.post(reverse("academics:subject_create"), {"name": "Mathematics", "classes": [primary3.uuid]})
    maths = ClassSubject.objects.get(school_class=primary3, subject__name="Mathematics")
    auth_client.post(
        reverse("students:create"),
        {"first_name": "Ada", "last_name": "Okafor", "school_class": primary3.uuid, "active": "on"},
    )
    ada = Student.objects.get(first_name="Ada")

    # Assigning the subject already set up its assessment from the school default, so setting it up again
    # is refused with a pointer to the existing one. Change that one to 3 tests of 10 plus a 70-mark exam.
    scheme = AssessmentScheme.objects.get()
    response = auth_client.post(
        reverse("assessments:create"),
        {
            "school_class": primary3.uuid,
            "class_subject": maths.uuid,
            "academic_year": current_session(),
            "term": current_term(),
            "test_count": 1,
            "test_1": 10,
        },
    )
    assert response.status_code == 200 and b"already has an assessment" in response.content
    response = auth_client.post(
        reverse("assessments:edit", args=[scheme.uuid]), {"test_count": 3, "test_1": 10, "test_2": 10, "test_3": 10}
    )
    assert AssessmentScheme.objects.count() == 1
    assert response.url == reverse("assessments:scores", args=[scheme.uuid])

    t1, t2, t3, exam = scheme.components.all()
    assert exam.max_mark == 70

    def cell(c):
        return f"s_{ada.uuid.hex}_{c.uuid.hex}"

    response = auth_client.post(
        response.url, {cell(t1): "8", cell(t2): "7", cell(t3): "9", cell(exam): "56"}, follow=True
    )
    assert b"Scores saved for 1 student" in response.content

    html = auth_client.get(reverse("assessments:results", args=[scheme.uuid])).content.decode()
    assert ">80<" in html and "Excellent" in html

    # The dashboard picker jumps straight to the score sheet next time.
    response = auth_client.get(
        reverse("assessments:enter_scores"),
        {
            "school_class": primary3.uuid,
            "class_subject": maths.uuid,
            "academic_year": current_session(),
            "term": current_term(),
        },
    )
    assert response.url == reverse("assessments:scores", args=[scheme.uuid])


# ---------- No N+1: query counts stay flat as the class grows ----------


def _seed_scores(scheme, students, user):
    data = {}
    for s in students:
        for c in scheme.components.all():
            data[(s, c)] = Decimal(min(5, c.max_mark))
    ScoreEntryService(scheme, user).save(data)


@pytest.mark.parametrize("size", [1, 30])
def test_query_counts_do_not_grow(
    auth_client, scheme, primary3, make_students, user, django_assert_max_num_queries, size
):
    students = make_students(primary3, size)
    _seed_scores(scheme, students, user)
    pages = {
        reverse("dashboard"): 17,  # +4: the school fees tile (fees, enrollments, payments)
        reverse("analytics"): 12,
        reverse("students:list"): 9,
        reverse("academics:class_list"): 7,
        reverse("academics:class_detail", args=[primary3.uuid]): 11,  # +1: score analysis reads this term's marks once
        reverse("academics:subject_list"): 7,
        reverse("assessments:list"): 8,
        reverse("results_index"): 8,
        reverse("assessments:scores", args=[scheme.uuid]): 9,
        reverse("assessments:results", args=[scheme.uuid]): 9,
        students[0].get_absolute_url(): 12,  # +4: the school fees panel
    }
    for url, limit in pages.items():
        # +1 on every page: the school settings row (current session and term), read once per request.
        with django_assert_max_num_queries(limit + 1):
            assert auth_client.get(url).status_code == 200, url


@pytest.mark.parametrize("size", [1, 30])
def test_score_save_query_count(auth_client, scheme, primary3, make_students, django_assert_max_num_queries, size):
    students = make_students(primary3, size)
    data = {f"s_{s.uuid.hex}_{c.uuid.hex}": "5" for s in students for c in scheme.components.all()}
    # 14 for the save itself + 2 for the merged audit event (find the latest one, then insert/update it).
    # The bound is the same for 1 and 30 pupils: no per-pupil queries.
    with django_assert_max_num_queries(16):
        response = auth_client.post(reverse("assessments:scores", args=[scheme.uuid]), data)
    assert response.status_code == 302
    assert StudentScore.objects.count() == size * 4
