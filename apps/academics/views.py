from collections import defaultdict

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required, signed_in
from apps.accounts.models import TeachingAssignment
from apps.accounts.services import AuditService, StaffService
from apps.assessments.services import AssessmentSchemeService, ClassScoreAnalysis
from apps.core.calendar import current_term
from apps.students.promotion import PromotionService
from apps.students.services import current_session

from .forms import AssignSubjectsForm, ClassStaffForm, ClassStaffRoleForm, SubjectForm
from .models import ClassSubject, SchoolClass, Subject
from .services import ClassService, SubjectAllocationService


@signed_in
def class_list(request):
    session = current_session()
    classes = list(
        ClassService.with_staff(
            request.access.school_classes(ClassService.list_with_counts(), session=session), session
        )
    )
    for c in classes:
        c.has_staff = bool(c.staff_assignments)
    pupils = sum(c.student_count for c in classes)
    early = [PromotionService.is_early_years(c) for c in classes]
    levels = [label for label, present in (("Early years", any(early)), ("Primary", not all(early))) if present]
    return render(
        request,
        "academics/class_list.html",
        {
            "classes": classes,
            "session": session,
            "class_count": len(classes),
            "pupil_count": pupils,
            "pupils_per_class": round(pupils / len(classes)) if classes else 0,
            "unassigned_count": sum(1 for c in classes if not c.has_staff),
            "assigned_count": sum(1 for c in classes if c.has_staff),
            "levels": " & ".join(levels),
        },
    )


@capability_required(Capability.VIEW_STUDENTS)
def class_detail(request, uuid, staff_form=None):
    policy = request.access
    session = current_session()
    school_class = get_object_or_404(
        policy.school_classes(ClassService.with_staff(ClassService.detail_queryset(), session), session=session),
        uuid=uuid,
    )
    assigned_ids = {cs.subject_id for cs in school_class.class_subjects.all()}
    form = AssignSubjectsForm(initial={"school_class": school_class.uuid})
    form.fields["subjects"].queryset = form.fields["subjects"].queryset.exclude(id__in=assigned_ids)
    can_reports = (
        policy.can(Capability.PRINT_REPORT_CARDS)
        and policy.report_classes(SchoolClass.objects.filter(pk=school_class.pk), current_session()).exists()
    )
    analysis, analysis_partial = _score_analysis(policy, school_class, session)
    reopen_staff = staff_form is not None  # a failed "add staff" post: show the Staff tab and its dialog
    if staff_form is None and policy.is_admin:
        staff_form = ClassStaffForm(school_class=school_class, session=session)
    return render(
        request,
        "academics/class_detail.html",
        {
            **_class_summary(school_class),
            "analysis": analysis,
            "can_analyse": analysis is not None,
            "analysis_partial": analysis_partial,
            "show_pupil_lists": policy.is_class_teacher(school_class.id, session),
            "can_add_staff": bool(staff_form and staff_form.fields["staff"].queryset.exists()),
            "initial_tab": "staff" if reopen_staff else "overview",
            "school_class": school_class,
            "assign_form": form,
            "can_manage": policy.is_admin,
            "can_reports": can_reports,
            "session": session,
            "staff_form": staff_form,
            "edit_forms": (
                {a.id: ClassStaffRoleForm.for_assignment(a) for a in school_class.staff_assignments}
                if policy.is_admin
                else {}
            ),
        },
    )


def _score_analysis(policy, school_class, session):
    """This term's score analysis for the class page, and whether it covers only some subjects.

    Needs the View results capability. Staff see only the subjects they teach in this class (the same
    scope as the Results page); pupil rankings are shown to Admins and the class teacher only."""
    if not policy.can(Capability.VIEW_RESULTS):
        return None, False
    subjects = list(school_class.class_subjects.all())
    partial = False
    if not policy.is_admin:
        visible = set(
            policy.class_subjects(ClassSubject.objects.filter(school_class=school_class), session).values_list(
                "id", flat=True
            )
        )
        partial = len(visible) < len(subjects)
        subjects = [cs for cs in subjects if cs.id in visible]
    analysis = ClassScoreAnalysis().analyse(subjects, school_class.active_students, session, current_term())
    return analysis, partial


def _class_summary(school_class) -> dict:
    """Figures for the class page: pupils, subjects, staff, and how many subjects have an assessment this term.

    Also puts ``teachers`` (names of who teaches it) on each class-subject. Works on the lists the page
    already loaded, so it adds no queries."""
    students = school_class.active_students
    assignments = list(school_class.staff_assignments)
    class_teachers, by_subject = [], defaultdict(list)
    for a in assignments:
        name = getattr(getattr(a.user, "profile", None), "full_name", "") or a.user.email
        if a.is_class_teacher:
            class_teachers.append(name)
        else:
            for subject in a.subjects.all():
                by_subject[subject.id].append(name)
    subjects = list(school_class.class_subjects.all())
    for cs in subjects:
        cs.teachers = by_subject.get(cs.subject_id, [])
    active = [cs for cs in subjects if cs.subject.active]
    configured = sum(1 for cs in active if cs.has_assessment)
    return {
        "is_early_years": PromotionService.is_early_years(school_class),
        "student_count": len(students),
        "female_count": sum(1 for s in students if s.gender == "F"),
        "male_count": sum(1 for s in students if s.gender == "M"),
        "active_subject_count": len(active),
        "staff_count": len(assignments),
        "class_teacher_count": len(class_teachers),
        "subject_teacher_count": len(assignments) - len(class_teachers),
        "class_teacher_names": class_teachers,
        "configured_count": configured,
        "pending_count": len(active) - configured,
        "readiness_percent": round(100 * configured / len(active)) if active else 0,
    }


def _class_for_admin(uuid):
    return get_object_or_404(SchoolClass.objects.all(), uuid=uuid)


@admin_required
@require_POST
def class_staff_add(request, uuid):
    """Add a staff member to this class for the current session (or change their role in it)."""
    school_class = _class_for_admin(uuid)
    form = ClassStaffForm(request.POST, school_class=school_class, session=current_session())
    if form.is_valid():
        data = form.cleaned_data
        try:
            StaffService(request.user).assign_to_class(
                data["staff"].user, school_class, current_session(), data["is_class_teacher"], list(data["subjects"])
            )
        except ValidationError as exc:
            form.add_error(None, exc.messages)
        else:
            role = "class teacher" if data["is_class_teacher"] else ", ".join(s.name for s in data["subjects"])
            messages.success(request, f"{data['staff'].full_name} assigned to {school_class} ({role}).")
            return redirect(f"{school_class.get_absolute_url()}#staff")
    return class_detail(request, uuid, staff_form=form)


@admin_required
@require_POST
def class_staff_update(request, uuid):
    """Change one staff member's role in a class: class teacher, or which subjects they teach."""
    assignment = get_object_or_404(
        TeachingAssignment.objects.select_related("user__profile", "school_class").prefetch_related("subjects"),
        uuid=uuid,
    )
    school_class = assignment.school_class
    name = getattr(getattr(assignment.user, "profile", None), "full_name", "") or assignment.user.email
    form = ClassStaffRoleForm.for_assignment(assignment, request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            StaffService(request.user).assign_to_class(
                assignment.user,
                school_class,
                assignment.academic_year,
                data["is_class_teacher"],
                list(data["subjects"]),
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, f"{name}'s role in {school_class} updated.")
    else:
        messages.error(request, f"{name} not updated: make them class teacher, or pick at least one subject.")
    return redirect(f"{school_class.get_absolute_url()}#staff")


@admin_required
@require_POST
def class_staff_remove(request, uuid):
    """Take one staff member off a class for that session; their other classes are untouched."""
    assignment = get_object_or_404(
        TeachingAssignment.objects.select_related("user__profile", "school_class"), uuid=uuid
    )
    school_class = assignment.school_class
    name = assignment.user.profile.full_name if hasattr(assignment.user, "profile") else assignment.user.email
    StaffService(request.user).remove_from_class(assignment)
    messages.success(request, f"{name} removed from {school_class} for {assignment.academic_year}.")
    return redirect(f"{school_class.get_absolute_url()}#staff")


@admin_required
def subject_settings(request):
    """Settings → Subjects: every subject, the classes that offer it, and whether it is taught."""
    return render(
        request,
        "settings/subjects.html",
        {
            "subjects": ClassService.subjects_with_classes(),
            "settings_tab": "subjects",
        },
    )


def _subject_form_errors(form, exc: ValidationError):
    if hasattr(exc, "error_dict"):
        for field, errors in exc.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, exc.messages)


@admin_required
def subject_create(request):
    form = SubjectForm(request.POST or None, initial={"active": True})
    if request.method == "POST" and form.is_valid():
        try:
            subject = SubjectAllocationService().create_subject(
                form.cleaned_data["name"], form.cleaned_data["code"], form.cleaned_data["classes"]
            )
        except ValidationError as exc:
            _subject_form_errors(form, exc)
        else:
            AuditService.record(request.user, "subject.created", subject.name)
            count = len(form.cleaned_data["classes"])
            messages.success(
                request, f"{subject.name} created and offered in {count} class{'es' if count != 1 else ''}."
            )
            if "add_another" in request.POST:
                return redirect("academics:subject_create")
            return redirect("academics:subject_list")
    return render(request, "settings/subject_form.html", {"form": form, "subject": None, "settings_tab": "subjects"})


@admin_required
def subject_edit(request, uuid):
    subject = get_object_or_404(Subject.objects.prefetch_related("class_subjects__school_class"), uuid=uuid)
    form = SubjectForm(request.POST or None, instance=subject)
    locked = [
        str(cs.school_class.uuid)
        for cs in subject.class_subjects.select_related("school_class").annotate(
            n=Count("schemes__components__scores", distinct=True)
        )
        if cs.n
    ]
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            SubjectAllocationService().update_subject(
                subject, data["name"], data["code"], data["active"], data["classes"]
            )
        except ValidationError as exc:
            _subject_form_errors(form, exc)
        else:
            AuditService.record(request.user, "subject.updated", subject.name, active=data["active"])
            messages.success(request, f"{subject.name} saved.")
            return redirect("academics:subject_list")
    return render(
        request,
        "settings/subject_form.html",
        {
            "form": form,
            "subject": subject,
            "locked_classes": locked,
            "settings_tab": "subjects",
        },
    )


@admin_required
def assign_subjects(request):
    form = AssignSubjectsForm(request.POST or None, initial={"school_class": request.GET.get("class")})
    if request.method == "POST" and form.is_valid():
        school_class = form.cleaned_data["school_class"]
        created = SubjectAllocationService().assign_to_class(school_class, form.cleaned_data["subjects"])
        skipped = len(form.cleaned_data["subjects"]) - len(created)
        msg = f"{len(created)} subject{'s' if len(created) != 1 else ''} assigned to {school_class}."
        if skipped:
            msg += f" {skipped} already assigned and skipped."
        messages.success(request, msg)
        return redirect(f"{school_class.get_absolute_url()}#subjects")
    return render(request, "academics/assign_form.html", {"form": form})


@admin_required
@require_POST
def unassign_subject(request, uuid):
    class_subject = get_object_or_404(ClassSubject.objects.with_related(), uuid=uuid)
    try:
        SubjectAllocationService().unassign(class_subject)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"{class_subject.subject} removed from {class_subject.school_class}.")
    return redirect(f"{class_subject.school_class.get_absolute_url()}#subjects")


@capability_required(Capability.SETUP_ASSESSMENTS)
@require_POST
def class_subject_assessment(request, uuid):
    """Set up this term's assessment for one subject of a class from the school default."""
    session = current_session()
    class_subject = get_object_or_404(
        request.access.class_subjects(ClassSubject.objects.with_related(), session), uuid=uuid
    )
    name, where = class_subject.subject.name, class_subject.school_class.name
    if not class_subject.subject.active:
        messages.error(request, f"{name} is switched off, so it has no assessment. Switch it on first.")
    elif AssessmentSchemeService().ensure_defaults([class_subject]):
        messages.success(request, f"{name} in {where}: assessment set up from the school default.")
    else:
        messages.info(request, f"{name} in {where} already has an assessment this term.")
    return redirect(f"{class_subject.school_class.get_absolute_url()}#subjects")
