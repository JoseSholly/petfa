import uuid as uuid_lib

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET

from apps.academics.models import SchoolClass
from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required
from apps.accounts.services import AuditService
from apps.assessments.models import validate_academic_year
from apps.assessments.services import StudentResultService
from apps.core.forms import SessionTermFilterForm
from apps.core.models import SchoolSettings

from .forms import StudentFilterForm, StudentForm
from .models import Student
from .promotion import PromotionService, next_session, promotion_window
from .services import StudentService, current_session

STUDENTS_PER_PAGE = 50


@capability_required(Capability.VIEW_STUDENTS)
def student_list(request):
    policy = request.access
    form = StudentFilterForm(request.GET or None, policy=policy)
    q, school_class, status, admission_year = "", None, "active", None
    if form.is_valid():
        q = form.cleaned_data["q"]
        school_class = form.cleaned_data["school_class"]
        status = form.cleaned_data["status"] or "active"
        admission_year = form.cleaned_data["admission_year"]
    results = StudentService.search(q, school_class, status, admission_year, policy=policy)
    page = Paginator(results, STUDENTS_PER_PAGE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "students/list.html",
        {
            "form": form,
            "page": page,
            "querystring": query.urlencode(),
            "filtered": bool(q or school_class or admission_year or status != "active"),
        },
    )


def _save_student(request, form, student=None):
    service = StudentService(request.user, policy=request.access)
    try:
        if student is None:
            saved = service.register(form.cleaned_data)
            AuditService.record(request.user, "student.registered", f"{saved.student_id} {saved.full_name}")
            return saved
        changed = list(form.changed_data)
        saved = service.update(student, form.cleaned_data)
        if changed:
            AuditService.record(
                request.user, "student.updated", f"{saved.student_id} {saved.full_name}", fields=changed
            )
        return saved
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            form.add_error(None, exc.messages)
        return None


@capability_required(Capability.REGISTER_STUDENTS)
def student_create(request):
    form = StudentForm(request.POST or None, initial={"school_class": request.GET.get("class")}, policy=request.access)
    if request.method == "POST" and form.is_valid():
        student = _save_student(request, form)
        if student:
            messages.success(
                request, f"{student.full_name} registered in {student.school_class}. Student ID: {student.student_id}."
            )
            if "add_another" in request.POST:
                return redirect(f"{request.path}?class={student.school_class.uuid}")
            return redirect(student)
    year = form["admission_year"].value()
    return render(
        request,
        "students/form.html",
        {
            "form": form,
            "student": None,
            "next_student_id": StudentService.next_student_id(_year_or_none(year)),
        },
    )


@capability_required(Capability.EDIT_STUDENTS)
def student_edit(request, uuid):
    student = get_object_or_404(request.access.students(Student.objects.with_class()), uuid=uuid)
    form = StudentForm(request.POST or None, instance=student, policy=request.access)
    if request.method == "POST" and form.is_valid() and _save_student(request, form, student):
        messages.success(request, f"Changes to {student.full_name} saved.")
        return redirect(student)
    return render(request, "students/form.html", {"form": form, "student": student})


@capability_required(Capability.VIEW_STUDENTS)
def student_detail(request, uuid):
    """Student profile with results grouped by session and term, filterable by both."""
    policy = request.access
    student = get_object_or_404(policy.students(Student.objects.with_class()), uuid=uuid)
    service = StudentResultService(student, scope=policy.score_q())
    filters = SessionTermFilterForm(request.GET or None, sessions=service.sessions())
    session, term = filters.selected()
    # Which class+session report cards this user may open ("<class id>:<session>"); None means all.
    report_keys = set()
    if policy.can(Capability.PRINT_REPORT_CARDS):
        report_keys = (
            None
            if policy.is_admin
            else {f"{cid}:{year}" for (cid, year), subjects in policy.scope.items() if subjects is None}
        )
    return render(
        request,
        "students/detail.html",
        {
            "student": student,
            "history": StudentService.class_history(student, policy=policy),
            "can_edit": policy.can(Capability.EDIT_STUDENTS),
            "report_keys": report_keys,
            "filters": filters,
            "filtered": bool(session or term),
            "sessions": service.by_session(session, term),
            "fees": _fee_summary(student) if policy.can(Capability.RECORD_PAYMENTS) else None,
        },
    )


def _fee_summary(student):
    """This term's fee position for the profile's School fees panel."""
    from apps.core.calendar import current_term
    from apps.payments.services import BalanceReport

    report = BalanceReport(current_session(), current_term(), student=student)
    return {"label": report.label, "row": report.row_for(student)}


def _year_or_none(value):
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 2000 <= year <= 2100 else None


@capability_required(Capability.REGISTER_STUDENTS)
@require_GET
def next_student_id(request):
    """HTMX: preview the ID the next student admitted in the chosen session will get."""
    return HttpResponse(StudentService.next_student_id(_year_or_none(request.GET.get("admission_year"))))


@capability_required(Capability.REGISTER_STUDENTS, Capability.EDIT_STUDENTS, any_of=True)
@require_GET
def check_admission_number(request):
    value = request.GET.get("admission_number", "").strip()
    exclude = None
    try:
        if request.GET.get("student"):
            exclude = (
                request.access.students(Student.objects.all())
                .filter(uuid=uuid_lib.UUID(request.GET["student"]))
                .first()
            )
    except ValueError:
        exclude = None
    if value and StudentService.admission_number_taken(value, exclude=exclude):
        return HttpResponse('<p class="field-error" role="alert">This admission number is already in use.</p>')
    return HttpResponse("")


# ---------------- End-of-session promotion ----------------


def _session_param(request) -> str:
    value = request.GET.get("session") or request.POST.get("session") or ""
    try:
        validate_academic_year(value)
        return value
    except ValidationError:
        return current_session()


@admin_required
def promotion_index(request):
    """Settings → Promotion: each class's progress for a session."""
    session = _session_param(request)
    sessions = sorted(set(PromotionService.sessions()) | {current_session(), session}, reverse=True)
    progress = PromotionService.progress(session)
    return render(
        request,
        "students/promotion_index.html",
        {
            "session": session,
            "sessions": sessions,
            "progress": progress,
            "next_year": next_session(session),
            "settings_tab": "promotion",
            "closed_reason": promotion_window(session)[1],
            "pass_mark": SchoolSettings.load().pass_mark,
        },
    )


@admin_required
def promotion_class(request, uuid):
    """Review one class: suggested Promote/Repeat per pupil, staff confirm the whole class."""
    school_class = get_object_or_404(SchoolClass, uuid=uuid)
    session = _session_param(request)
    service = PromotionService(request.user)
    review = service.review(school_class, session)
    errors = []
    chosen = {}
    if request.method == "POST" and request.POST.get("action") == "undo":
        try:
            count = service.undo(review)
            AuditService.record(request.user, "promotion.undone", f"{school_class} {session}", pupils=count)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request,
                f"Promotion undone for {school_class} {session}: "
                f"{count} pupil{'s' if count != 1 else ''} back in {school_class}.",
            )
        return redirect(f"{request.path}?session={session}")
    if request.method == "POST":
        by_uuid = {str(r.enrollment.uuid): r for r in review.pending}
        for key, row in by_uuid.items():
            value = request.POST.get(f"d_{key}")
            if value:
                chosen[row.enrollment.id] = value
        try:
            result = service.apply(review, chosen)
            AuditService.record(
                request.user,
                "promotion.confirmed",
                f"{school_class} {session}",
                promoted=result.promoted,
                repeated=result.repeated,
                graduated=result.graduated,
            )
        except ValidationError as exc:
            errors = exc.messages
        else:
            parts = []
            if result.promoted:
                parts.append(f"{result.promoted} promoted to {review.next_class}")
            if result.graduated:
                parts.append(f"{result.graduated} graduated")
            if result.repeated:
                parts.append(f"{result.repeated} repeating {school_class}")
            messages.success(request, f"{school_class} {session}: " + ", ".join(parts) + ".")
            return redirect(f"{request.path}?session={session}")
    return render(
        request,
        "students/promotion_class.html",
        {
            "review": review,
            "session": session,
            "errors": errors,
            "chosen": chosen,
            "settings_tab": "promotion",
        },
    )
