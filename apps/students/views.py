import uuid as uuid_lib

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET

from apps.assessments.services import StudentResultService

from .forms import StudentFilterForm, StudentForm
from .models import Student
from .services import StudentService


def student_list(request):
    form = StudentFilterForm(request.GET or None)
    q, school_class, status = "", None, "active"
    if form.is_valid():
        q = form.cleaned_data["q"]
        school_class = form.cleaned_data["school_class"]
        status = form.cleaned_data["status"] or "active"
    page = Paginator(StudentService.search(q, school_class, status), 25).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "students/list.html", {
        "form": form, "page": page, "querystring": query.urlencode(),
        "filtered": bool(q or school_class or status != "active"),
    })


def _save_student(request, form, student=None):
    service = StudentService(request.user)
    try:
        if student is None:
            return service.register(form.cleaned_data)
        return service.update(student, form.cleaned_data)
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            form.add_error(None, exc.messages)
        return None


def student_create(request):
    form = StudentForm(request.POST or None, initial={"school_class": request.GET.get("class")})
    if request.method == "POST" and form.is_valid():
        student = _save_student(request, form)
        if student:
            messages.success(
                request, f"{student.full_name} registered in {student.school_class} as {student.admission_number}."
            )
            if "add_another" in request.POST:
                return redirect(f"{request.path}?class={student.school_class.uuid}")
            return redirect(student)
    return render(request, "students/form.html", {"form": form, "student": None})


def student_edit(request, uuid):
    student = get_object_or_404(Student.objects.with_class(), uuid=uuid)
    form = StudentForm(request.POST or None, instance=student)
    if request.method == "POST" and form.is_valid():
        if _save_student(request, form, student):
            messages.success(request, f"Changes to {student.full_name} saved.")
            return redirect(student)
    return render(request, "students/form.html", {"form": form, "student": student})


def student_detail(request, uuid):
    student = get_object_or_404(Student.objects.with_class(), uuid=uuid)
    return render(request, "students/detail.html", {
        "student": student, "results": StudentResultService(student).results(),
    })


@require_GET
def check_admission_number(request):
    value = request.GET.get("admission_number", "").strip()
    exclude = None
    try:
        if request.GET.get("student"):
            exclude = Student.objects.filter(uuid=uuid_lib.UUID(request.GET["student"])).first()
    except ValueError:
        exclude = None
    if value and StudentService.admission_number_taken(value, exclude=exclude):
        return HttpResponse(
            '<div class="invalid-feedback d-block" role="alert">This admission number is already in use.</div>'
        )
    return HttpResponse("")
