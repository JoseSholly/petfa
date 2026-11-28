from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required, public, signed_in
from apps.assessments.calculations import GradingScale
from apps.assessments.forms import ScorePickerForm
from apps.students.services import StudentService

from .forms import SchoolSettingsForm
from .models import SchoolSettings
from .preferences import get_prefs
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
    return render(
        request,
        "dashboard/index.html",
        {
            "stats": service.stats(),
            "term": service.term_snapshot(),
            "activity": activity,
            "chart_points": [[p.label, p.value, p.x, p.y] for p in activity.chart.points],
            "recent_students": service.recent_students(),
            "class_sizes": service.students_per_class(),
            "picker": picker,
            "my_sheets": [] if policy.is_admin else service.my_score_sheets(),
            "assignments": policy.assignments,
        },
    )


@capability_required(Capability.VIEW_STUDENTS)
def global_search(request):
    q = request.GET.get("q", "").strip()
    if request.headers.get("HX-Request"):
        results = StudentService.quick_search(q, policy=request.access)
        return render(request, "partials/_search_results.html", {"results": results, "q": q})
    return redirect(f"{reverse('students:list')}?q={q}")


@admin_required
def settings_view(request):
    """School settings: promotion pass mark and the grading scale."""
    school = SchoolSettings.load()
    form = SchoolSettingsForm(request.POST or None, instance=school)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Pass mark saved: {school.pass_mark:g}.")
        return redirect("settings")
    return render(
        request,
        "settings/general.html",
        {
            "form": form,
            "grading": GradingScale.default().ranges(),
            "settings_tab": "general",
        },
    )
