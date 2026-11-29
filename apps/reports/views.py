from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.accounts.capabilities import Capability
from apps.accounts.decorators import capability_required
from apps.assessments.models import validate_academic_year
from apps.core.calendar import current_term
from apps.core.preferences import get_prefs, remember
from apps.core.terms import TERM_CHOICES, academic_year_choices
from apps.students.models import Enrollment, Student
from apps.students.services import current_session

from .services import RemarkService, ReportCardService

TERMS = dict(TERM_CHOICES)


def _session_and_term(request) -> tuple[str, str]:
    source = request.POST if request.method == "POST" else request.GET
    session = source.get("session", "")
    try:
        validate_academic_year(session)
    except ValidationError:
        session = current_session()
    term = source.get("term", "")
    if term not in TERMS:
        term = current_term()
    return session, term


def _report_class(request, uuid, session) -> SchoolClass:
    """Only classes the user may see report cards for; anything else is a 404."""
    return get_object_or_404(request.access.report_classes(SchoolClass.objects.all(), session), uuid=uuid)


def _report_sessions(policy, school_class, current) -> list[str]:
    """Sessions offered in the class report's session filter, newest first.

    Admins get the recent sessions; staff only sessions where they are this class's class teacher
    (worked out from their in-memory scope, so no extra queries)."""
    recent = [y for y, _ in academic_year_choices(timezone.localdate(), back=3, forward=0)]
    if policy.is_admin:
        sessions = set(recent)
    else:
        sessions = {
            year for (cid, year), subjects in policy.scope.items() if cid == school_class.id and subjects is None
        }
    sessions.add(current)
    return sorted(sessions, reverse=True)


def _qs(session, term) -> str:
    return f"?session={session}&term={term}"


@capability_required(Capability.PRINT_REPORT_CARDS)
def report_index(request):
    policy = request.access
    prefs = get_prefs(request)
    session = request.GET.get("session") or prefs["academic_year"]
    term = request.GET.get("term") or prefs["term"]
    classes = list(policy.report_classes(SchoolClass.objects.filter(active=True).order_by("level_order")))
    chosen = request.GET.get("school_class")
    if chosen:
        target = next((c for c in classes if str(c.uuid) == chosen), None)
        if target is None:
            raise Http404
        session, term = _session_and_term(request)
        remember(request, school_class=target.uuid, academic_year=session, term=term)
        return redirect(reverse("reports:class", args=[target.uuid]) + _qs(session, term))
    return render(
        request,
        "reports/index.html",
        {
            "classes": classes,
            "session": session,
            "term": term,
            "terms": TERM_CHOICES,
            "sessions": [y for y, _ in academic_year_choices(timezone.localdate(), back=3, forward=0)],
            "selected_class": prefs.get("school_class"),
        },
    )


@capability_required(Capability.PRINT_REPORT_CARDS)
def class_report(request, uuid):
    session, term = _session_and_term(request)
    school_class = _report_class(request, uuid, session)
    report = ReportCardService(school_class, session, term).build()
    return render(
        request,
        "reports/class.html",
        {
            "report": report,
            "sessions": _report_sessions(request.access, school_class, session),
            "qs": _qs(session, term),
            "can_edit_remarks": request.access.can(Capability.WRITE_TEACHER_REMARKS),
        },
    )


@capability_required(Capability.PRINT_REPORT_CARDS, Capability.WRITE_TEACHER_REMARKS)
def class_remarks(request, uuid):
    session, term = _session_and_term(request)
    school_class = _report_class(request, uuid, session)
    report = ReportCardService(school_class, session, term).build()
    if request.method == "POST":
        teacher, head = {}, {}
        for card in report.cards:  # only pupils on this report can be written
            key = card.student.uuid.hex
            if f"teacher_{key}" in request.POST:
                teacher[card.student.id] = request.POST[f"teacher_{key}"]
            if f"head_{key}" in request.POST:
                head[card.student.id] = request.POST[f"head_{key}"]
        changed = RemarkService(request.user, request.access).save_class(report, teacher, head)
        messages.success(request, f"Remarks saved ({changed} updated).")
        return redirect(reverse("reports:class", args=[school_class.uuid]) + _qs(session, term))
    return render(
        request,
        "reports/remarks.html",
        {
            "report": report,
            "qs": _qs(session, term),
            "is_admin": request.access.is_admin,
        },
    )


@capability_required(Capability.PRINT_REPORT_CARDS)
def class_print(request, uuid):
    session, term = _session_and_term(request)
    school_class = _report_class(request, uuid, session)
    report = ReportCardService(school_class, session, term).build()
    return render(
        request,
        "reports/print.html",
        {
            "report": report,
            "cards": report.cards,
            "qs": _qs(session, term),
            "back": reverse("reports:class", args=[school_class.uuid]) + _qs(session, term),
        },
    )


@capability_required(Capability.PRINT_REPORT_CARDS)
def student_report(request, uuid):
    session, term = _session_and_term(request)
    policy = request.access
    student = get_object_or_404(policy.students(Student.objects.all()), uuid=uuid)
    enrollment = (
        Enrollment.objects.filter(student=student, academic_year=session).select_related("school_class").first()
    )
    if enrollment is None:
        raise Http404
    school_class = _report_class(request, enrollment.school_class.uuid, session)
    report = ReportCardService(school_class, session, term).build()
    card = report.card_for(student)
    if card is None:
        raise Http404
    return render(
        request,
        "reports/print.html",
        {
            "report": report,
            "cards": [card],
            "qs": _qs(session, term),
            "back": student.get_absolute_url(),
        },
    )
