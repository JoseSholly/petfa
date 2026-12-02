from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Subquery

from apps.assessments.models import AssessmentScheme, StudentScore

from .models import ClassSubject, SchoolClass, Subject


def _delete_unscored_assessments(class_subjects) -> None:
    """Remove the assessments of class-subjects that are being unassigned. Callers have already
    checked that none has scores, so nothing is lost."""
    from apps.assessments.models import AssessmentScheme

    AssessmentScheme.objects.filter(class_subject__in=class_subjects).delete()


def ensure_assessments(class_subjects) -> int:
    """Set up the school-default assessment (current session and term) for newly assigned subjects."""
    from apps.assessments.services import AssessmentSchemeService

    return AssessmentSchemeService().ensure_defaults(class_subjects)


class SubjectAllocationService:
    """Creates subjects and controls which classes offer them.

    Every way of assigning a subject to a class also sets up its assessment from the school default
    (Settings → General), so a score sheet is ready straight away. Switched-off subjects get none until
    they're switched back on.
    """

    @transaction.atomic
    def create_subject(self, name: str, code: str = "", classes=()) -> Subject:
        subject = Subject(name=name.strip(), code=(code or "").strip().upper())
        subject.full_clean()
        subject.save()
        self.assign_many(subject, classes)
        return subject

    @transaction.atomic
    def update_subject(self, subject: Subject, name: str, code: str, active: bool, classes) -> Subject:
        """Rename, (de)activate and set the classes that offer a subject in one step.

        A class can only be removed while no scores are recorded for this subject in it, so scores
        are never lost. An assessment with no scores goes with the class (assigning a subject sets
        one up automatically, so having an assessment alone must not block removal).
        """
        subject.name, subject.code, subject.active = name.strip(), (code or "").strip().upper(), active
        subject.full_clean()
        subject.save()
        wanted = {c.id: c for c in classes}
        current = {
            cs.school_class_id: cs
            for cs in subject.class_subjects.select_related("school_class").annotate(
                score_count=Count("schemes__components__scores", distinct=True)
            )
        }
        blocked = [cs.school_class.name for cid, cs in current.items() if cid not in wanted and cs.score_count]
        if blocked:
            raise ValidationError(
                f"{subject.name} has scores recorded in {', '.join(blocked)}, so it can't be removed from "
                f"{'that class' if len(blocked) == 1 else 'those classes'}. Switch the subject off instead."
            )
        removing = ClassSubject.objects.filter(subject=subject).exclude(school_class_id__in=wanted)
        _delete_unscored_assessments(removing)
        removing.delete()
        ClassSubject.objects.bulk_create(
            [ClassSubject(school_class=c, subject=subject) for cid, c in wanted.items() if cid not in current]
        )
        if subject.active:  # new classes, and every class again if the subject was just switched back on
            ensure_assessments(ClassSubject.objects.filter(subject=subject))
        return subject

    def assign(self, school_class: SchoolClass, subject: Subject) -> ClassSubject:
        if ClassSubject.objects.filter(school_class=school_class, subject=subject).exists():
            raise ValidationError(f"{subject} is already assigned to {school_class}.")
        class_subject = ClassSubject.objects.create(school_class=school_class, subject=subject)
        ensure_assessments([class_subject])
        return class_subject

    @transaction.atomic
    def assign_many(self, subject: Subject, classes) -> list[ClassSubject]:
        """Assign one subject to several classes, skipping ones already assigned."""
        classes = list(classes)
        existing = set(
            ClassSubject.objects.filter(subject=subject, school_class__in=classes).values_list(
                "school_class_id", flat=True
            )
        )
        new = [ClassSubject(school_class=c, subject=subject) for c in classes if c.id not in existing]
        ClassSubject.objects.bulk_create(new)
        ensure_assessments(ClassSubject.objects.filter(subject=subject, school_class__in=classes))
        return new

    @transaction.atomic
    def assign_to_class(self, school_class: SchoolClass, subjects, *, with_assessments=True) -> list[ClassSubject]:
        """Assign several subjects to one class, skipping ones already assigned.

        Pass ``with_assessments=False`` when the caller sets up assessments itself (``seed_subjects``)."""
        subjects = list(subjects)
        existing = set(
            ClassSubject.objects.filter(school_class=school_class, subject__in=subjects).values_list(
                "subject_id", flat=True
            )
        )
        new = [ClassSubject(school_class=school_class, subject=s) for s in subjects if s.id not in existing]
        ClassSubject.objects.bulk_create(new)
        if with_assessments:
            ensure_assessments(ClassSubject.objects.filter(school_class=school_class, subject__in=subjects))
        return new

    def unassign(self, class_subject: ClassSubject) -> None:
        if StudentScore.objects.filter(component__scheme__class_subject=class_subject).exists():
            raise ValidationError(
                f"{class_subject.subject} cannot be removed from {class_subject.school_class} "
                "because scores have been recorded for it."
            )
        _delete_unscored_assessments(ClassSubject.objects.filter(pk=class_subject.pk))
        class_subject.delete()


class ClassService:
    @staticmethod
    def list_with_counts():
        return SchoolClass.objects.annotate(
            student_count=Count("students", filter=Q(students__active=True), distinct=True),
            subject_count=Count("class_subjects", distinct=True),
        ).order_by("level_order")

    @staticmethod
    def with_staff(qs, session: str):
        """Attach ``staff_assignments``: who teaches each class this session, class teachers first."""
        from apps.accounts.models import TeachingAssignment

        return qs.prefetch_related(
            Prefetch(
                "assignments",
                queryset=TeachingAssignment.objects.filter(academic_year=session)
                .select_related("user__profile")
                .prefetch_related("subjects")
                .order_by("-is_class_teacher", "user__profile__full_name"),
                to_attr="staff_assignments",
            )
        )

    @staticmethod
    def detail_queryset():
        """A class with its subjects and pupils.

        Each subject carries ``score_count`` (scores ever recorded, which locks it against removal) and,
        for the current session and term, ``has_assessment``, ``scheme_uuid``, ``component_count`` (marks per
        pupil) and ``term_scores``."""
        from apps.core.calendar import current_session, current_term
        from apps.students.models import Student

        year, term = current_session(), current_term()
        this_term = Q(schemes__academic_year=year, schemes__term=term)
        this_scheme = AssessmentScheme.objects.filter(class_subject=OuterRef("pk"), academic_year=year, term=term)
        return SchoolClass.objects.prefetch_related(
            Prefetch(
                "class_subjects",
                queryset=ClassSubject.objects.select_related("subject")
                .annotate(
                    score_count=Count("schemes__components__scores", distinct=True),
                    term_scores=Count("schemes__components__scores", filter=this_term, distinct=True),
                    component_count=Count("schemes__components", filter=this_term, distinct=True),
                    has_assessment=Exists(this_scheme),
                    scheme_uuid=Subquery(this_scheme.values("uuid")[:1]),
                )
                .order_by("id"),  # the order they were assigned (the curriculum order), not A-Z
            ),
            Prefetch("students", queryset=Student.objects.filter(active=True), to_attr="active_students"),
        )

    @staticmethod
    def subjects_for(school_class: SchoolClass):
        return (
            ClassSubject.objects.filter(school_class=school_class).select_related("subject").order_by("subject__name")
        )

    @staticmethod
    def subjects_with_classes():
        return Subject.objects.prefetch_related(
            Prefetch(
                "class_subjects",
                queryset=ClassSubject.objects.select_related("school_class")
                .annotate(score_count=Count("schemes__components__scores", distinct=True))
                .order_by("school_class__level_order"),
            )
        ).order_by("-active", "name")
