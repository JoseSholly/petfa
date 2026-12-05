from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.functional import SimpleLazyObject

from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required, public, signed_in
from apps.accounts.services import AuditService
from apps.assessments.calculations import GradingScale
from apps.assessments.forms import SchemeStructureForm, ScorePickerForm
from apps.students.services import StudentService

from .analytics import TermAnalytics
from .calendar import current_session, current_term, current_term_label
from .forms import SchoolSettingsForm, StartSessionForm
from .models import SchoolSettings
from .preferences import get_prefs
from .rollover import SessionRolloverService
from .services import DashboardService


@public
def landing(request):
    """Public landing page. Signed-in staff go straight to the dashboard."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "landing.html")


@signed_in
def dashboard(request):
    policy = request.access
    service = DashboardService(policy)
    activity = service.score_activity()
    prefs = get_prefs(request)
    picker = ScorePickerForm(
        initial={
            "school_class": prefs.get("school_class"),
            "academic_year": prefs["academic_year"],
            "term": prefs["term"],
        },
        policy=policy,
    )
    my_sheets = [] if policy.is_admin else service.my_score_sheets()
    classes = service.class_progress()
    pipeline = service.pipeline(classes)
    staffed = sum(1 for c in classes if not c.is_unstaffed)
    students, new_students = service.student_counts()
    return render(
        request,
        "dashboard/index.html",
        {
            "students": students,
            "new_students": new_students,
            "activity": activity,
            # [label, value, x, y, previous period's value] for the chart tooltip
            "chart_points": [
                [p.label, p.value, p.x, p.y, q.value]
                for p, q in zip(activity.chart.points, activity.prior_chart.points, strict=True)
            ],
            "recent_students": service.recent_students(),
            "classes": classes,
            "overview": service.analytics.overview,
            "pass_mark": service.analytics.pass_mark,
            "pipeline": pipeline,
            "actions": service.actions(classes, pipeline),
            "staffed": staffed,
            "staffed_pct": round(100 * staffed / len(classes)) if classes else 0,
            "lagging_count": sum(1 for c in classes if c.is_lagging),
            "unstaffed_count": len(classes) - staffed if policy.is_admin else 0,
            "picker": picker,
            "my_sheets": my_sheets,
            "any_not_started": any(link.scheme is None for _, links in my_sheets for link in links),
            # Only read when a "not started" subject is shown, so most dashboards skip the query.
            "school_defaults_label": SimpleLazyObject(lambda: SchoolSettings.load().default_structure_label),
            "assignments": policy.assignments,
            "fees": _fees_summary() if policy.can(Capability.RECORD_PAYMENTS) else None,
        },
    )


def _fees_summary():
    from apps.payments.services import BalanceReport

    return BalanceReport(current_session(), current_term()).summary


def _last(value):
    """Sort key that puts missing figures (no marks yet) after the rest."""
    return (value is None, value or 0)


def _reliable_first(outcome, value):
    """Sort key for results: figures based on enough complete results first, then the rest."""
    return (not outcome.is_reliable, *_last(value))


# Column → (sort key, descending). Defaults surface what needs attention first.
SUBJECT_SORTS = {
    "name": (lambda r: r.name.lower(), False),
    "average": (lambda r: _reliable_first(r.outcome, r.outcome.average), False),
    "pass": (lambda r: _reliable_first(r.outcome, r.outcome.pass_rate), False),
    "entry": (lambda r: r.outcome.entry_percent, False),
    "coverage": (lambda r: -len(r.uncovered), False),
}
STAFF_SORTS = {
    "name": (lambda r: r.name.lower(), False),
    "entry": (lambda r: (r.subjects == 0, r.outcome.entry_percent), False),
    "load": (lambda r: r.subjects, True),
    "recent": (lambda r: r.entered_recent, True),
    "average": (lambda r: _reliable_first(r.outcome, r.outcome.average), False),
}


def _sort(rows, choice, options, default):
    key = choice if choice in options else default
    fn, reverse_ = options[key]
    return sorted(rows, key=fn, reverse=reverse_), key


@admin_required
def analytics(request):
    """School analytics for decision making: subjects, staff and classes this term."""
    data = TermAnalytics(request.access)
    subjects, subject_sort = _sort(data.subject_rows, request.GET.get("subjects"), SUBJECT_SORTS, "average")
    staff, staff_sort = _sort(data.staff_rows, request.GET.get("staff"), STAFF_SORTS, "entry")
    offered = sum(r.classes for r in subjects)
    uncovered = sum(len(r.uncovered) for r in subjects)

    def links(param, options, other):
        return {k: f"?{urlencode({param: k, **other})}" for k in options}

    return render(
        request,
        "dashboard/analytics.html",
        {
            "overview": data.overview,
            "findings": data.findings(),
            "classes": data.class_rows,
            "subjects": subjects,
            "staff": staff,
            "subject_sort": subject_sort,
            "staff_sort": staff_sort,
            "subject_links": links("subjects", SUBJECT_SORTS, {"staff": staff_sort}),
            "staff_links": links("staff", STAFF_SORTS, {"subjects": subject_sort}),
            "offered": offered,
            "covered_pct": round(100 * (offered - uncovered) / offered) if offered else 0,
            "uncovered": uncovered,
            "assigned_staff": sum(1 for r in staff if r.subjects),
            "pass_mark": data.pass_mark,
        },
    )


@capability_required(Capability.VIEW_STUDENTS)
def global_search(request):
    q = request.GET.get("q", "").strip()
    if request.headers.get("HX-Request"):
        results = StudentService.quick_search(q, policy=request.access)
        receipts = []
        if len(q) >= 3 and request.access.can(Capability.RECORD_PAYMENTS):
            from apps.payments.models import Payment

            receipts = list(
                Payment.objects.filter(receipt_number__icontains=q)
                .select_related("student")
                .order_by("-receipt_number")[:5]
            )
        return render(request, "partials/_search_results.html", {"results": results, "q": q, "receipts": receipts})
    return redirect(f"{reverse('students:list')}?q={q}")


@admin_required
def settings_view(request):
    """School settings: promotion pass mark and the grading scale."""
    school = SchoolSettings.load()
    calendar_before = (school.current_session, school.current_term)  # before the form copies new values in
    form = SchoolSettingsForm(request.POST or None, instance=school)
    # The school's default assessment structure, edited with the same builder as "Set up assessment".
    # A post without the default's fields leaves the default as it is.
    default_posted = request.method == "POST" and "default-test_count" in request.POST
    default_form = SchemeStructureForm(
        request.POST if default_posted else None, prefix="default", default_maxes=school.default_test_marks
    )
    if request.method == "POST" and form.is_valid() and (not default_posted or default_form.is_valid()):
        before = list(school.default_test_marks)
        settings_obj = form.save(commit=False)
        if default_posted:
            settings_obj.default_test_marks = default_form.cleaned_data["test_maxes"]
        settings_obj.save()
        if settings_obj.default_test_marks != before:
            AuditService.record(
                request.user,
                "settings.assessment_default_changed",
                settings_obj.default_structure_label,
                previous=before,
                new=settings_obj.default_test_marks,
            )
        calendar_after = (settings_obj.current_session, settings_obj.current_term)
        if calendar_after != calendar_before:
            AuditService.record(
                request.user,
                "settings.calendar_changed",
                f"{current_term_label()} · {current_session()}",
                session=calendar_after[0] or "from the date",
                term=calendar_after[1] or "from the date",
            )
        messages.success(request, "Settings saved.")
        return redirect("settings")
    return render(
        request,
        "settings/general.html",
        {
            "form": form,
            "default_form": default_form,
            "school": school,
            "grading": GradingScale.default().ranges(),
            "settings_tab": "general",
        },
    )


@admin_required
def new_session(request):
    """Start the next school session: advance the calendar and carry staff and assessments forward."""
    service = SessionRolloverService(request.user)
    preview = service.preview()
    form = StartSessionForm(request.POST or None, initial={"from_session": preview.from_session})
    if request.method == "POST" and form.is_valid():
        try:
            result = service.apply(
                form.cleaned_data["from_session"],
                copy_staff=form.cleaned_data["copy_staff"],
                set_up_assessments=form.cleaned_data["set_up_assessments"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                f"Started {result.session}. {result.assignments_copied} staff assignment"
                f"{'' if result.assignments_copied == 1 else 's'} carried forward"
                f"{f', {result.assignments_skipped} skipped' if result.assignments_skipped else ''}; "
                f"{result.assessments_created} assessment{'' if result.assessments_created == 1 else 's'} set up.",
            )
            return redirect("new_session")
    return render(
        request,
        "settings/new_session.html",
        {
            "form": form,
            "preview": preview,
            "school_default_label": SchoolSettings.load().default_structure_label,
            "settings_tab": "session",
        },
    )
