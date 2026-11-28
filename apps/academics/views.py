from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import AssignSubjectsForm, SubjectForm
from .models import ClassSubject, SchoolClass
from .services import ClassService, SubjectAllocationService


def class_list(request):
    return render(request, "academics/class_list.html", {"classes": ClassService.list_with_counts()})


def class_detail(request, uuid):
    school_class = get_object_or_404(ClassService.detail_queryset(), uuid=uuid)
    assigned_ids = {cs.subject_id for cs in school_class.class_subjects.all()}
    form = AssignSubjectsForm(initial={"school_class": school_class.uuid})
    form.fields["subjects"].queryset = form.fields["subjects"].queryset.exclude(id__in=assigned_ids)
    return render(request, "academics/class_detail.html", {"school_class": school_class, "assign_form": form})


def subject_list(request):
    return render(request, "academics/subject_list.html", {"subjects": ClassService.subjects_with_classes()})


def subject_create(request):
    form = SubjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            subject = SubjectAllocationService().create_subject(
                form.cleaned_data["name"], form.cleaned_data["code"], form.cleaned_data["classes"]
            )
        except ValidationError as exc:
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            count = len(form.cleaned_data["classes"])
            messages.success(request, f"{subject.name} created and assigned to {count} class{'es' if count != 1 else ''}.")
            if "add_another" in request.POST:
                return redirect("academics:subject_create")
            return redirect("academics:subject_list")
    return render(request, "academics/subject_form.html", {"form": form})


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
