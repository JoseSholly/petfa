"""Settings → Staff: Admin-only screens to create staff, show credentials once, and manage accounts."""

from dataclasses import dataclass

from django.contrib import messages
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.students.services import current_session

from .decorators import admin_required
from .forms import StaffForm
from .models import StaffProfile, TeachingAssignment
from .roles import ADMIN_GROUP
from .services import AssignmentRow, StaffService

CREDENTIALS_KEY = "staff_credentials_once"


@dataclass(frozen=True)
class StaffRow:
    user: User
    profile: StaffProfile
    is_admin: bool
    assignments: list

    @property
    def name(self) -> str:
        return self.profile.full_name or self.user.email


def ensure_profiles() -> None:
    """Accounts made outside the app (e.g. createsuperuser) get a profile."""
    missing = User.objects.filter(profile__isnull=True)
    StaffProfile.objects.bulk_create(
        [
            StaffProfile(user=u, full_name=u.get_full_name() or u.email or u.username, must_change_password=False)
            for u in missing
        ]
    )


def _rows(qs, session: str) -> list[StaffRow]:
    users = qs.select_related("profile").prefetch_related(
        "groups",
        Prefetch(
            "assignments",
            queryset=TeachingAssignment.objects.filter(academic_year=session)
            .select_related("school_class")
            .prefetch_related("subjects"),
            to_attr="session_assignments",
        ),
    )
    return [
        StaffRow(
            user=u,
            profile=u.profile,
            is_admin=u.is_superuser or any(g.name == ADMIN_GROUP for g in u.groups.all()),
            assignments=sorted(u.session_assignments, key=lambda a: a.school_class.level_order),
        )
        for u in users
    ]


def _profile_or_404(uuid):
    return get_object_or_404(StaffProfile.objects.select_related("user"), uuid=uuid)


def _apply_errors(form, exc: ValidationError):
    if hasattr(exc, "error_dict"):
        for field, errors in exc.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, exc.messages)


@admin_required
def staff_list(request):
    ensure_profiles()
    session = current_session()
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    status = request.GET.get("status", "active")
    qs = User.objects.all()
    if q:
        qs = qs.filter(Q(profile__full_name__icontains=q) | Q(email__icontains=q))
    admin_q = Q(groups__name=ADMIN_GROUP) | Q(is_superuser=True)
    if role == "ADMIN":
        qs = qs.filter(admin_q)
    elif role == "STAFF":
        qs = qs.exclude(admin_q)
    if status == "active":
        qs = qs.filter(is_active=True)
    elif status == "deactivated":
        qs = qs.filter(is_active=False)
    if request.GET.get("unassigned"):
        qs = qs.exclude(assignments__academic_year=session).exclude(admin_q)
    rows = _rows(qs.distinct().order_by("profile__full_name", "email"), session)
    return render(
        request,
        "accounts/staff_list.html",
        {
            "rows": rows,
            "session": session,
            "settings_tab": "staff",
            "filters": {"q": q, "role": role, "status": status, "unassigned": bool(request.GET.get("unassigned"))},
        },
    )


@admin_required
def staff_create(request):
    form = StaffForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            user, password = StaffService(request.user).create(data["full_name"], data["email"], data["role"])
        except ValidationError as exc:
            _apply_errors(form, exc)
        else:
            request.session[CREDENTIALS_KEY] = {
                "profile": str(user.profile.uuid),
                "email": user.email,
                "password": password,
                "new": True,
            }
            return redirect("staff_credentials", uuid=user.profile.uuid)
    return render(request, "accounts/staff_form.html", {"form": form, "profile": None, "settings_tab": "staff"})


@admin_required
@never_cache
def staff_credentials(request, uuid):
    """Shows a new or reset password exactly once; a reload shows it's gone."""
    profile = _profile_or_404(uuid)
    creds = request.session.pop(CREDENTIALS_KEY, None)
    if creds and creds.get("profile") != str(profile.uuid):
        creds = None
    return render(
        request,
        "accounts/staff_credentials.html",
        {
            "profile": profile,
            "creds": creds,
            "settings_tab": "staff",
        },
    )


@admin_required
def staff_detail(request, uuid):
    profile = _profile_or_404(uuid)
    session = current_session()
    row = _rows(User.objects.filter(pk=profile.user_id), session)[0]
    return render(
        request,
        "accounts/staff_detail.html",
        {
            "row": row,
            "profile": profile,
            "session": session,
            "settings_tab": "staff",
            "is_self": profile.user_id == request.user.pk,
        },
    )


@admin_required
def staff_edit(request, uuid):
    profile = _profile_or_404(uuid)
    user = profile.user
    initial = {
        "full_name": profile.full_name,
        "email": user.email,
        "role": "ADMIN" if _rows(User.objects.filter(pk=user.pk), current_session())[0].is_admin else "STAFF",
    }
    form = StaffForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        service = StaffService(request.user)
        try:
            service.update_details(user, data["full_name"], data["email"])
            if data["role"] != initial["role"]:
                service.set_role(user, data["role"])
        except ValidationError as exc:
            _apply_errors(form, exc)
        else:
            messages.success(request, f"{data['full_name']} saved.")
            return redirect("staff_detail", uuid=profile.uuid)
    return render(request, "accounts/staff_form.html", {"form": form, "profile": profile, "settings_tab": "staff"})


@admin_required
@require_POST
def staff_reset_password(request, uuid):
    profile = _profile_or_404(uuid)
    password = StaffService(request.user).reset_password(profile.user)
    request.session[CREDENTIALS_KEY] = {
        "profile": str(profile.uuid),
        "email": profile.user.email,
        "password": password,
        "new": False,
    }
    return redirect("staff_credentials", uuid=profile.uuid)


@admin_required
@require_POST
def staff_set_active(request, uuid):
    profile = _profile_or_404(uuid)
    service = StaffService(request.user)
    try:
        if request.POST.get("active") == "1":
            service.reactivate(profile.user)
            messages.success(request, f"{profile.full_name} can sign in again.")
        else:
            service.deactivate(profile.user)
            messages.success(request, f"{profile.full_name} has been deactivated and signed out.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("staff_detail", uuid=profile.uuid)


def _previous_session(session: str) -> str:
    start = int(session[:4]) - 1
    return f"{start}/{start + 1}"


@admin_required
def staff_assignments(request, uuid):
    """Pick the classes (whole class) or subjects a staff member teaches in one session."""
    from django.utils import timezone

    from apps.academics.models import ClassSubject, SchoolClass
    from apps.assessments.models import validate_academic_year
    from apps.core.terms import academic_year_choices

    profile = _profile_or_404(uuid)
    user = profile.user
    session = request.GET.get("session") or request.POST.get("session") or current_session()
    try:
        validate_academic_year(session)
    except ValidationError:
        session = current_session()

    classes = list(SchoolClass.objects.filter(active=True).order_by("level_order"))
    offered: dict[int, list] = {c.id: [] for c in classes}
    for cs in ClassSubject.objects.filter(subject__active=True).select_related("subject").order_by("subject__name"):
        if cs.school_class_id in offered:
            offered[cs.school_class_id].append(cs.subject)

    errors = []
    if request.method == "POST":
        rows = []
        for c in classes:
            key = c.uuid.hex
            wanted = set(request.POST.getlist(f"sub_{key}"))
            subjects = [s for s in offered[c.id] if s.uuid.hex in wanted]
            unknown = wanted - {s.uuid.hex for s in offered[c.id]}
            if unknown:
                errors.append(f"Some subjects chosen for {c.name} aren't offered in that class.")
            rows.append(AssignmentRow(c, request.POST.get(f"ct_{key}") == "1", subjects))
        if not errors:
            try:
                count = StaffService(request.user).set_assignments(user, session, rows)
            except ValidationError as exc:
                errors = exc.messages
            else:
                messages.success(
                    request, f"{profile.full_name}: {count} class{'es' if count != 1 else ''} assigned for {session}."
                )
                return redirect("staff_detail", uuid=profile.uuid)

    source_session = _previous_session(session) if request.GET.get("copy") else session
    current = {a.school_class_id: a for a in StaffService.assignments_for(user, source_session)}
    copied = bool(request.GET.get("copy"))
    previous_exists = bool(StaffService.assignments_for(user, _previous_session(session)))
    class_rows = []
    for c in classes:
        a = current.get(c.id)
        if request.method == "POST":
            is_ct = request.POST.get(f"ct_{c.uuid.hex}") == "1"
            chosen = set(request.POST.getlist(f"sub_{c.uuid.hex}"))
        else:
            is_ct = bool(a and a.is_class_teacher)
            chosen = {s.uuid.hex for s in a.subjects.all()} if a and not a.is_class_teacher else set()
        class_rows.append({"school_class": c, "subjects": offered[c.id], "is_class_teacher": is_ct, "chosen": chosen})

    sessions = [y for y, _ in academic_year_choices(timezone.localdate(), back=1, forward=1)]
    return render(
        request,
        "accounts/staff_assignments.html",
        {
            "profile": profile,
            "session": session,
            "sessions": sessions,
            "class_rows": class_rows,
            "errors": errors,
            "copied": copied,
            "previous_session": _previous_session(session),
            "previous_exists": previous_exists,
            "settings_tab": "staff",
        },
    )


@admin_required
def permissions_view(request):
    """Settings → Permissions: switch each Staff capability on or off for every staff member."""
    from .capabilities import Capability
    from .services import CapabilityService

    service = CapabilityService(request.user)
    if request.method == "POST":
        wanted = {cap: request.POST.get(cap.codename) == "1" for cap in Capability}
        changed = service.apply(wanted)
        if changed:
            labels = ", ".join(f"{c.label} {'on' if wanted[c] else 'off'}" for c in changed)
            messages.success(request, f"Staff permissions updated: {labels}.")
        else:
            messages.info(request, "No changes to save.")
        return redirect("permissions")
    state = service.state()
    caps = [(cap, state[cap]) for cap in Capability]
    return render(request, "accounts/permissions.html", {"caps": caps, "settings_tab": "permissions"})


@admin_required
def audit_log(request):
    from django.core.paginator import Paginator

    from .models import AuditEvent

    page = Paginator(AuditEvent.objects.select_related("actor").order_by("-created_at"), 50).get_page(
        request.GET.get("page")
    )
    return render(request, "accounts/audit_log.html", {"page": page, "settings_tab": "audit"})
