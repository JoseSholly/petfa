from django.shortcuts import redirect, render
from django.urls import reverse

from apps.assessments.calculations import GradingScale
from apps.assessments.forms import ScorePickerForm
from apps.students.services import StudentService

from .preferences import get_prefs
from .services import DashboardService


def dashboard(request):
    service = DashboardService()
    prefs = get_prefs(request)
    picker = ScorePickerForm(initial={
        "school_class": prefs.get("school_class"),
        "academic_year": prefs["academic_year"],
        "term": prefs["term"],
    })
    return render(request, "dashboard/index.html", {
        "stats": service.stats(),
        "recent_students": service.recent_students(),
        "class_sizes": service.students_per_class(),
        "picker": picker,
    })


def global_search(request):
    q = request.GET.get("q", "").strip()
    if request.headers.get("HX-Request"):
        results = StudentService.quick_search(q)
        return render(request, "partials/_search_results.html", {"results": results, "q": q})
    return redirect(f"{reverse('students:list')}?q={q}")


def settings_view(request):
    return render(request, "dashboard/settings.html", {"grading": GradingScale.default().ranges()})
