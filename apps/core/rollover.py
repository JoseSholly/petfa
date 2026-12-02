"""Starting a new school session.

A session is only a string (``2026/2027``), so "starting" one means deliberately moving the school
calendar on and making sure the new session isn't empty:

- the calendar is set to the next session, First Term;
- staff assignments are carried forward (existing ones in the new session are never overwritten);
- First Term assessments are set up from the school default (``ensure_defaults``), and later terms
  are set up when their score sheet is first opened, as before.

Promotion is what moves pupils into the new session, so it should be confirmed first. ``preview``
shows what is outstanding and ``apply`` refuses until it's done (and it is Third Term). There is no override.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.academics.models import ClassSubject
from apps.accounts.models import TeachingAssignment
from apps.accounts.services import AuditService, StaffService
from apps.assessments.models import AssessmentScheme
from apps.assessments.services import AssessmentSchemeService
from apps.students.promotion import ClassProgress, PromotionService, next_session

from .models import SchoolSettings
from .terms import FIRST, THIRD, academic_year_for, term_for


@dataclass
class AssignmentPlan:
    """What copying staff assignments would do. ``create`` rows are (user, class, is_class_teacher, subjects)."""

    create: list[tuple] = field(default_factory=list)
    already_set: int = 0
    skipped: list[str] = field(default_factory=list)


@dataclass
class RolloverPreview:
    from_session: str
    to_session: str
    term: str  # the term the new session starts in
    in_third_term: bool
    unconfirmed: list[ClassProgress]
    assignments: AssignmentPlan
    assessments_to_create: int

    @property
    def undecided_pupils(self) -> int:
        return sum(p.pupils - p.decided for p in self.unconfirmed)

    @property
    def blocked(self) -> bool:
        """True while promotion is incomplete or it is too early in the session to have finished it."""
        return bool(self.unconfirmed) or not self.in_third_term


@dataclass(frozen=True)
class RolloverResult:
    session: str
    assignments_copied: int
    assignments_skipped: int
    assessments_created: int


def effective_session(school: SchoolSettings) -> str:
    """The current session of a settings row: what's pinned, else what the date gives."""
    return school.current_session or academic_year_for(timezone.localdate())


def effective_term(school: SchoolSettings) -> str:
    return school.current_term or term_for(timezone.localdate())


class SessionRolloverService:
    def __init__(self, user=None):
        self.user = user

    # ----- Reading -----

    def preview(self) -> RolloverPreview:
        school = SchoolSettings.load()
        from_session = effective_session(school)
        to_session = next_session(from_session)
        return RolloverPreview(
            from_session=from_session,
            to_session=to_session,
            term=FIRST,
            in_third_term=effective_term(school) == THIRD,
            unconfirmed=[p for p in PromotionService.progress(from_session) if p.pupils and not p.done],
            assignments=self._plan_assignments(from_session, to_session),
            assessments_to_create=len(self._class_subjects_without_assessment(to_session)),
        )

    @staticmethod
    def _plan_assignments(from_session: str, to_session: str) -> AssignmentPlan:
        plan = AssignmentPlan()
        allowed_users = set(StaffService.assignable_staff().values_list("user_id", flat=True))
        offered: dict[int, set[int]] = {}
        for class_id, subject_id in ClassSubject.objects.filter(
            subject__active=True, school_class__active=True
        ).values_list("school_class_id", "subject_id"):
            offered.setdefault(class_id, set()).add(subject_id)
        existing = set(
            TeachingAssignment.objects.filter(academic_year=to_session).values_list("user_id", "school_class_id")
        )
        rows = (
            TeachingAssignment.objects.filter(academic_year=from_session)
            .select_related("user__profile", "school_class")
            .prefetch_related("subjects")
            .order_by("user__profile__full_name", "school_class__level_order")
        )
        for a in rows:
            who = getattr(getattr(a.user, "profile", None), "full_name", "") or a.user.get_username()
            label = f"{who} · {a.school_class.name}"
            if (a.user_id, a.school_class_id) in existing:
                plan.already_set += 1
            elif a.user_id not in allowed_users:
                plan.skipped.append(f"{label}: account is switched off or is an Admin")
            elif not a.school_class.active:
                plan.skipped.append(f"{label}: class is no longer active")
            elif a.is_class_teacher:
                plan.create.append((a.user, a.school_class, True, []))
            else:
                subjects = [s for s in a.subjects.all() if s.id in offered.get(a.school_class_id, set())]
                if subjects:
                    plan.create.append((a.user, a.school_class, False, subjects))
                else:
                    plan.skipped.append(f"{label}: none of their subjects is offered any more")
        return plan

    @staticmethod
    def _class_subjects_without_assessment(session: str) -> list[ClassSubject]:
        have = AssessmentScheme.objects.filter(academic_year=session, term=FIRST).values("class_subject_id")
        return list(ClassSubject.objects.filter(subject__active=True, school_class__active=True).exclude(pk__in=have))

    # ----- Command -----

    @transaction.atomic
    def apply(self, expected_from: str, copy_staff: bool = True, set_up_assessments: bool = True) -> RolloverResult:
        """Start the session after ``expected_from``.

        ``expected_from`` is the session the Admin was shown. If the calendar has moved since (a second
        click, or another Admin), nothing happens, so the same session can't be started twice."""
        SchoolSettings.load()  # makes sure the row exists
        school = SchoolSettings.objects.select_for_update().get(pk=1)
        from_session = effective_session(school)
        if from_session != expected_from:
            raise ValidationError(
                f"The school is now in {from_session}, not {expected_from}. Reload the page to see where things stand."
            )
        to_session = next_session(from_session)

        preview = self.preview()
        if preview.unconfirmed:
            names = ", ".join(p.school_class.name for p in preview.unconfirmed)
            raise ValidationError(f"Promotion isn't confirmed for {names}. Finish it first.")
        if not preview.in_third_term:
            raise ValidationError("A new session can only start in Third Term, once promotion is done.")

        school.current_session, school.current_term = to_session, FIRST
        school.save()  # also clears the per-request copy so everything below sees the new calendar

        copied = skipped = created = 0
        if copy_staff:
            copied, skipped = self._copy_assignments(preview.assignments, to_session)
        if set_up_assessments:
            created = AssessmentSchemeService().ensure_defaults(
                self._class_subjects_without_assessment(to_session), to_session, FIRST
            )

        AuditService.record(
            self.user,
            "settings.session_started",
            to_session,
            previous=from_session,
            assignments_copied=copied,
            assignments_skipped=skipped,
            assessments_created=created,
        )
        return RolloverResult(to_session, copied, skipped, created)

    @staticmethod
    def _copy_assignments(plan: AssignmentPlan, to_session: str) -> tuple[int, int]:
        copied = 0
        for user, school_class, is_class_teacher, subjects in plan.create:
            assignment, made = TeachingAssignment.objects.get_or_create(
                user=user,
                school_class=school_class,
                academic_year=to_session,
                defaults={"is_class_teacher": is_class_teacher},
            )
            if not made:  # created by someone else a moment ago: theirs wins
                continue
            if not is_class_teacher:
                assignment.subjects.set(subjects)
            copied += 1
        return copied, len(plan.skipped)


def session_alert(request) -> dict | None:
    """A banner for Admins when the school calendar needs attention, else None.

    Cheap on most pages: it reads the settings row already loaded for the request, and only asks the
    database about promotion during Third Term."""
    access = getattr(request, "access", None)
    if access is None or not getattr(request.user, "is_authenticated", False) or not access.is_admin:
        return None
    match = getattr(request, "resolver_match", None)
    if match is not None and match.url_name == "new_session":
        return None
    school = SchoolSettings.load()
    session = effective_session(school)
    date_session = academic_year_for(timezone.localdate())
    if session < date_session:
        return {
            "message": f"The calendar is still on {session}, but today falls in {date_session}.",
            "cta": f"Start {next_session(session)}",
        }
    if effective_term(school) == THIRD:
        progress = [p for p in PromotionService.progress(session) if p.pupils]
        if progress and all(p.done for p in progress):
            return {
                "message": f"Every class is promoted for {session}.",
                "cta": f"Start {next_session(session)}",
            }
    return None
