from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required, signed_in
from apps.accounts.services import AuditService
from apps.students.services import current_session

from .forms import AssignSubjectsForm, SubjectForm
from .models import ClassSubject, SchoolClass, Subject
from .services import ClassService, SubjectAllocationService


@signed_in
def class_list(request):
    classes = request.access.school_classes(ClassService.list_with_counts(), session=current_session())
    return render(request, "academics/class_list.html", {"classes": classes})


@capability_required(Capability.VIEW_STUDENTS)
def class_detail(request, uuid):
    policy = request.access
    school_class = get_object_or_404(
        policy.school_classes(ClassService.detail_queryset(), session=current_session()), uuid=uuid
    )
    assigned_ids = {cs.subject_id for cs in school_class.class_subjects.all()}
    form = AssignSubjectsForm(initial={"school_class": school_class.uuid})
    form.fields["subjects"].queryset = form.fields["subjects"].queryset.exclude(id__in=assigned_ids)
    can_reports = (
        policy.can(Capability.PRINT_REPORT_CARDS)
        and policy.report_classes(SchoolClass.objects.filter(pk=school_class.pk), current_session()).exists()
    )
    return render(
        request,
        "academics/class_detail.html",
        {
            "school_class": school_class,
            "assign_form": form,
            "can_manage": policy.is_admin,
            "can_reports": can_reports,
            "session": current_session(),
        },
    )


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
        for cs in subject.class_subjects.select_related("school_class").annotate(n=Count("schemes"))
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
        return redirect(school_class)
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
    return redirect(class_subject.school_class)
