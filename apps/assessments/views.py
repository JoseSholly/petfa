from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET

from apps.academics.models import ClassSubject, SchoolClass
from apps.accounts.capabilities import Capability
from apps.accounts.decorators import capability_required
from apps.accounts.services import AuditService
from apps.core.calendar import current_session
from apps.core.models import SchoolSettings
from apps.core.preferences import get_prefs, remember
from apps.core.terms import TERM_CHOICES

from .calculations import GradingScale
from .forms import SchemeForm, SchemeStructureForm, ScoreGridForm, ScorePickerForm
from .models import AssessmentScheme
from .services import AssessmentSchemeService, ResultService, ScoreEntryService


def _get_scheme(request, uuid):
    """Only schemes inside the user's assignments can be found; anything else is a 404."""
    return get_object_or_404(request.access.schemes(AssessmentScheme.objects.with_related()), uuid=uuid)


def _apply_errors(form, exc: ValidationError):
    for message in exc.messages:
        form.add_error(None, message)


@capability_required(Capability.ENTER_SCORES, Capability.VIEW_RESULTS, Capability.SETUP_ASSESSMENTS, any_of=True)
def scheme_list(request, mode="schemes"):
    policy = request.access
    schemes = policy.schemes(AssessmentScheme.objects.with_related().with_counts())
    classes = list(policy.school_classes(SchoolClass.objects.filter(active=True)))
    selected = {k: request.GET.get(k, "") for k in ("class", "year", "term")}
    selected_class = next((c for c in classes if str(c.uuid) == selected["class"]), None)
    if selected_class:
        schemes = schemes.filter(class_subject__school_class=selected_class)
    if selected["year"]:
        schemes = schemes.filter(academic_year=selected["year"])
    if selected["term"]:
        schemes = schemes.filter(term=selected["term"])
    return render(
        request,
        "assessments/scheme_list.html",
        {
            "schemes": schemes,
            "classes": classes,
            "years": [
                (y, y) for y in policy.schemes(AssessmentScheme.objects.all()).sessions(include=current_session())
            ],
            "terms": TERM_CHOICES,
            "selected": selected,
            "mode": mode,
        },
    )


@capability_required(Capability.VIEW_RESULTS)
def results_index(request):
    return scheme_list(request, mode="results")


@capability_required(Capability.SETUP_ASSESSMENTS)
def scheme_create(request):
    prefs = get_prefs(request)
    initial = {
        "school_class": request.GET.get("class") or prefs.get("school_class"),
        "academic_year": request.GET.get("year") or prefs["academic_year"],
        "term": request.GET.get("term") or prefs["term"],
        "class_subject": request.GET.get("subject"),
    }
    form = SchemeForm(request.POST or None, initial=initial, policy=request.access)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            scheme = AssessmentSchemeService(request.user, policy=request.access).create(
                data["class_subject"], data["academic_year"], data["term"], data["test_maxes"]
            )
        except ValidationError as exc:
            _apply_errors(form, exc)
        else:
            remember(
                request, school_class=data["school_class"].uuid, academic_year=data["academic_year"], term=data["term"]
            )
            messages.success(
                request, f"Assessment set up for {scheme.subject} – {scheme.school_class}. You can enter scores now."
            )
            return redirect("assessments:scores", uuid=scheme.uuid)
    return render(request, "assessments/scheme_form.html", {"form": form, "scheme": None})


def _back_url(request) -> str | None:
    """Where ``?next=`` says to return to (a path on this site), else None."""
    target = request.GET.get("next", "")
    safe = url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    return target if target and safe else None


@capability_required(Capability.SETUP_ASSESSMENTS)
def scheme_edit(request, uuid):
    scheme = _get_scheme(request, uuid)
    back_url = _back_url(request)
    if scheme.is_locked:
        return render(
            request,
            "assessments/scheme_form.html",
            {
                "scheme": scheme,
                "locked": True,
                "components": scheme.components.all(),
                "back_url": back_url,
            },
        )
    form = SchemeStructureForm(request.POST or None, initial=SchemeStructureForm.initial_for(scheme))
    if request.method == "POST" and form.is_valid():
        try:
            AssessmentSchemeService(request.user, policy=request.access).update(scheme, form.cleaned_data["test_maxes"])
        except ValidationError as exc:
            _apply_errors(form, exc)
        else:
            messages.success(request, "Assessment structure updated.")
            return redirect(back_url) if back_url else redirect("assessments:scores", uuid=scheme.uuid)
    return render(request, "assessments/scheme_form.html", {"form": form, "scheme": scheme, "back_url": back_url})


@capability_required(Capability.ENTER_SCORES)
def score_entry(request, uuid):
    scheme = _get_scheme(request, uuid)
    service = ScoreEntryService(scheme, request.user, policy=request.access)
    students, components = service.roster(), service.components()
    form = ScoreGridForm(
        request.POST or None,
        students=students,
        components=components,
        existing=service.existing_scores() if request.method == "GET" else None,
    )
    autosave = request.method == "POST" and request.headers.get("X-Autosave") == "1"
    if request.method == "POST" and form.is_valid():
        try:
            result = service.save(form.service_data())
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            remember(
                request, school_class=scheme.school_class.uuid, academic_year=scheme.academic_year, term=scheme.term
            )
            if result.saved or result.cleared:
                AuditService.record_merged(
                    request.user, "scores.saved", str(scheme), saved=result.saved, cleared=result.cleared
                )
            if autosave:
                return JsonResponse(
                    {"ok": True, "saved": result.saved, "cleared": result.cleared, "students": result.students}
                )
            if result.saved or result.cleared:
                messages.success(
                    request, f"Scores saved for {result.students} student{'s' if result.students != 1 else ''}."
                )
            else:
                messages.info(request, "All scores are already saved.")
            return redirect("assessments:scores", uuid=scheme.uuid)
    if autosave:  # invalid: report each bad cell so the browser can mark it; nothing was saved
        errors = {name: [str(e) for e in errs] for name, errs in form.errors.items()}
        return JsonResponse({"ok": False, "errors": errors}, status=400)
    return render(
        request,
        "assessments/score_entry.html",
        {
            "scheme": scheme,
            "form": form,
            "components": components,
            "rows": form.rows(),
            "cell_errors": form.error_list() if form.is_bound else [],
            "grading_json": [[int(b.min_score), b.grade] for b in GradingScale.default().bands],
        },
    )


@capability_required(Capability.VIEW_RESULTS)
def results(request, uuid):
    scheme = _get_scheme(request, uuid)
    service = ResultService(scheme)
    return render(
        request,
        "assessments/results.html",
        {
            "scheme": scheme,
            "components": service.components(),
            "rows": service.rows(),
            "summary": service.summary(),
        },
    )


@capability_required(Capability.ENTER_SCORES)
def enter_scores(request):
    """Dashboard picker: jump straight to the score sheet, setting it up from the school default if needed."""
    policy = request.access
    form = ScorePickerForm(request.GET or None, policy=policy)
    if form.is_valid():
        data = form.cleaned_data
        remember(
            request, school_class=data["school_class"].uuid, academic_year=data["academic_year"], term=data["term"]
        )
        scheme = (
            policy.schemes(AssessmentScheme.objects.all())
            .filter(class_subject=data["class_subject"], academic_year=data["academic_year"], term=data["term"])
            .first()
        )
        if scheme is None:
            # No assessment yet: set it up from the school default so scores can be entered straight away.
            # Staff only reach subjects inside their assignments (the picker and the service both check).
            scheme = AssessmentSchemeService(request.user, policy=policy).create_default(
                data["class_subject"], data["academic_year"], data["term"]
            )
            label = SchoolSettings.load().default_structure_label
            hint = (
                " Change it under Structure before scores are entered."
                if policy.can(Capability.SETUP_ASSESSMENTS)
                else ""
            )
            messages.info(request, f"Set up with the school default: {label}.{hint}")
        return redirect("assessments:scores", uuid=scheme.uuid)
    return render(request, "assessments/enter_scores.html", {"form": form})


@capability_required(Capability.ENTER_SCORES, Capability.SETUP_ASSESSMENTS, Capability.VIEW_RESULTS, any_of=True)
@require_GET
def hx_class_subjects(request):
    class_key = request.GET.get("school_class", "")
    session = request.GET.get("academic_year") or current_session()
    term = request.GET.get("term", "")
    unassessed = request.GET.get("unassessed") == "1"  # Set up assessment: hide subjects already set up
    options, hidden = [], 0
    if class_key:
        try:
            qs = ClassSubject.objects.filter(school_class__uuid=class_key, subject__active=True)
            options = list(
                request.access.class_subjects(qs, session).select_related("subject").order_by("subject__name")
            )
        except ValidationError:
            options = []
        if unassessed and term and options:
            assessed = set(
                AssessmentScheme.objects.filter(
                    class_subject__in=options, academic_year=session, term=term
                ).values_list("class_subject_id", flat=True)
            )
            hidden = len(assessed)
            options = [cs for cs in options if cs.id not in assessed]
    return render(
        request,
        "assessments/partials/_subject_options.html",
        {
            "options": options,
            "has_class": bool(class_key),
            "all_assessed": unassessed and hidden and not options,
        },
    )
