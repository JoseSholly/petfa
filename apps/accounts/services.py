"""Staff accounts, capabilities and the audit log. Only Admin views call the write methods."""

import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth.models import Group, Permission, User
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.academics.models import ClassSubject

from .capabilities import Capability
from .models import AuditEvent, StaffProfile, TeachingAssignment
from .roles import ADMIN_GROUP, STAFF_GROUP, is_admin

# No look-alike characters (0/O, 1/l/I) so passwords can be read aloud or copied by hand.
PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_password(length: int = 12) -> str:
    while True:
        value = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))
        if any(c.isdigit() for c in value) and any(c.isalpha() for c in value):
            return value


def normalise_email(value: str) -> str:
    return (value or "").strip().lower()


class AuditService:
    @staticmethod
    def record(actor, action: str, target: str = "", **detail) -> AuditEvent:
        actor = actor if getattr(actor, "is_authenticated", False) else None
        return AuditEvent.objects.create(actor=actor, action=action, target=str(target)[:200], detail=detail)

    @staticmethod
    def record_merged(actor, action: str, target: str = "", window_minutes: int = 30, **counts) -> AuditEvent:
        """Record a repeated action as one event: add `counts` into the actor's latest event for the same
        action and target if it's within the window, otherwise start a new one. Used for score autosave,
        which would otherwise log an event every few seconds."""
        actor = actor if getattr(actor, "is_authenticated", False) else None
        target = str(target)[:200]
        since = timezone.now() - timedelta(minutes=window_minutes)
        latest = (
            AuditEvent.objects.filter(actor=actor, action=action, target=target, created_at__gte=since)
            .order_by("-created_at")
            .first()
        )
        if latest is None:
            return AuditEvent.objects.create(actor=actor, action=action, target=target, detail=counts)
        for key, value in counts.items():
            latest.detail[key] = latest.detail.get(key, 0) + value
        latest.detail["saves"] = latest.detail.get("saves", 1) + 1
        AuditEvent.objects.filter(pk=latest.pk).update(detail=latest.detail, created_at=timezone.now())
        return latest


def end_sessions(user: User, keep_session_key: str | None = None) -> int:
    """Sign a user out everywhere (e.g. after a password reset or deactivation)."""
    ended = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        if session.session_key == keep_session_key:
            continue
        if str(session.get_decoded().get("_auth_user_id")) == str(user.pk):
            session.delete()
            ended += 1
    return ended


@dataclass(frozen=True)
class AssignmentRow:
    school_class: object
    is_class_teacher: bool
    subjects: list


class StaffService:
    def __init__(self, actor):
        self.actor = actor

    # ----- Queries -----

    @staticmethod
    def active_admin_count() -> int:
        return (
            User.objects.filter(is_active=True)
            .filter(Q(groups__name=ADMIN_GROUP) | Q(is_superuser=True))
            .distinct()
            .count()
        )

    @staticmethod
    def email_taken(email: str, exclude: User | None = None) -> bool:
        qs = User.objects.filter(username__iexact=normalise_email(email))
        if exclude is not None:
            qs = qs.exclude(pk=exclude.pk)
        return qs.exists()

    # ----- Accounts -----

    @transaction.atomic
    def create(self, full_name: str, email: str, role: str) -> tuple[User, str]:
        email = normalise_email(email)
        validate_email(email)
        if self.email_taken(email):
            raise ValidationError({"email": "A staff account with this email already exists."})
        password = generate_password()
        first, _, last = full_name.strip().partition(" ")
        user = User(username=email, email=email, first_name=first[:150], last_name=last[:150])
        user.set_password(password)
        user.save()
        StaffProfile.objects.create(user=user, full_name=full_name.strip(), must_change_password=True)
        self._apply_role(user, role)
        AuditService.record(self.actor, "staff.created", email, role=role)
        return user, password

    @transaction.atomic
    def update_details(self, user: User, full_name: str, email: str) -> User:
        email = normalise_email(email)
        validate_email(email)
        if self.email_taken(email, exclude=user):
            raise ValidationError({"email": "A staff account with this email already exists."})
        old = user.email
        first, _, last = full_name.strip().partition(" ")
        user.username, user.email, user.first_name, user.last_name = email, email, first[:150], last[:150]
        user.save()
        StaffProfile.objects.update_or_create(user=user, defaults={"full_name": full_name.strip()})
        AuditService.record(self.actor, "staff.updated", email, previous_email=old)
        return user

    @transaction.atomic
    def reset_password(self, user: User) -> str:
        password = generate_password()
        user.set_password(password)
        user.save(update_fields=["password"])
        StaffProfile.objects.update_or_create(user=user, defaults={"must_change_password": True})
        end_sessions(user)
        AuditService.record(self.actor, "staff.password_reset", user.email)
        return password

    def _guard_last_admin(self, user: User) -> None:
        if is_admin(user) and self.active_admin_count() <= 1:
            raise ValidationError("This is the only active Admin. Make someone else an Admin first.")

    @transaction.atomic
    def set_role(self, user: User, role: str) -> None:
        if role not in ("ADMIN", "STAFF"):
            raise ValidationError("Unknown role.")
        if role == "STAFF":
            self._guard_last_admin(user)
            if user.is_superuser:
                raise ValidationError("A superuser's role can only be changed from the command line.")
        self._apply_role(user, role)
        AuditService.record(self.actor, "staff.role_changed", user.email, role=role)

    @staticmethod
    def _apply_role(user: User, role: str) -> None:
        admin_group, _ = Group.objects.get_or_create(name=ADMIN_GROUP)
        staff_group, _ = Group.objects.get_or_create(name=STAFF_GROUP)
        if role == "ADMIN":
            user.groups.remove(staff_group)
            user.groups.add(admin_group)
        else:
            user.groups.remove(admin_group)
            user.groups.add(staff_group)
        user.is_staff = role == "ADMIN"  # Django's flag for the admin site
        user.save(update_fields=["is_staff"])
        user.__dict__.pop("_petfa_is_admin", None)

    @transaction.atomic
    def deactivate(self, user: User) -> None:
        if user.pk == getattr(self.actor, "pk", None):
            raise ValidationError("You can't deactivate your own account.")
        self._guard_last_admin(user)
        user.is_active = False
        user.save(update_fields=["is_active"])
        end_sessions(user)
        AuditService.record(self.actor, "staff.deactivated", user.email)

    @transaction.atomic
    def reactivate(self, user: User) -> None:
        user.is_active = True
        user.save(update_fields=["is_active"])
        AuditService.record(self.actor, "staff.reactivated", user.email)

    # ----- Teaching assignments -----

    @staticmethod
    def assignments_for(user: User, academic_year: str) -> list[TeachingAssignment]:
        return list(
            TeachingAssignment.objects.filter(user=user, academic_year=academic_year)
            .select_related("school_class")
            .prefetch_related("subjects")
        )

    @transaction.atomic
    def set_assignments(self, user: User, academic_year: str, rows: list[AssignmentRow]) -> int:
        """Replace a user's assignments for one session with ``rows`` (validated first)."""
        offered: dict[int, set[int]] = {}
        for class_id, subject_id in ClassSubject.objects.filter(
            school_class__in=[r.school_class for r in rows], subject__active=True
        ).values_list("school_class_id", "subject_id"):
            offered.setdefault(class_id, set()).add(subject_id)
        errors = []
        for row in rows:
            if not row.is_class_teacher and not row.subjects:
                continue
            bad = [s.name for s in row.subjects if s.id not in offered.get(row.school_class.id, set())]
            if bad:
                errors.append(f"{row.school_class} doesn't offer {', '.join(bad)}.")
        if errors:
            raise ValidationError(errors)

        TeachingAssignment.objects.filter(user=user, academic_year=academic_year).delete()
        saved = 0
        for row in rows:
            if not row.is_class_teacher and not row.subjects:
                continue
            assignment = TeachingAssignment.objects.create(
                user=user,
                school_class=row.school_class,
                academic_year=academic_year,
                is_class_teacher=row.is_class_teacher,
            )
            if not row.is_class_teacher:
                assignment.subjects.set(row.subjects)
            saved += 1
        AuditService.record(
            self.actor,
            "staff.assignments_set",
            user.email,
            session=academic_year,
            classes=[
                {
                    "class": r.school_class.name,
                    "class_teacher": r.is_class_teacher,
                    "subjects": [s.name for s in r.subjects],
                }
                for r in rows
                if r.is_class_teacher or r.subjects
            ],
        )
        return saved

    @staticmethod
    def assignable_staff():
        """Active Staff accounts (not Admins: they already see every class), by name."""
        return (
            StaffProfile.objects.filter(user__is_active=True, user__is_superuser=False)
            .exclude(user__groups__name=ADMIN_GROUP)
            .select_related("user")
            .order_by("full_name")
        )

    @transaction.atomic
    def assign_to_class(
        self, user: User, school_class, academic_year: str, is_class_teacher: bool, subjects: list
    ) -> TeachingAssignment:
        """Add (or change) one staff member's assignment to one class for a session.

        Their assignments to other classes are untouched. Same rules as ``set_assignments``."""
        if is_admin(user) or not user.is_active or not StaffProfile.objects.filter(user=user).exists():
            raise ValidationError("Choose an active Staff account. Admins already see every class.")
        if not is_class_teacher and not subjects:
            raise ValidationError("Make them class teacher, or pick at least one subject they teach here.")
        offered = set(
            ClassSubject.objects.filter(school_class=school_class, subject__active=True).values_list(
                "subject_id", flat=True
            )
        )
        bad = [s.name for s in subjects if s.id not in offered]
        if bad and not is_class_teacher:
            raise ValidationError(f"{school_class} doesn't offer {', '.join(bad)}.")
        assignment, created = TeachingAssignment.objects.update_or_create(
            user=user,
            school_class=school_class,
            academic_year=academic_year,
            defaults={"is_class_teacher": is_class_teacher},
        )
        assignment.subjects.set([] if is_class_teacher else subjects)
        AuditService.record(
            self.actor,
            "staff.class_assigned" if created else "staff.class_assignment_changed",
            user.email,
            session=academic_year,
            classes=[
                {
                    "class": school_class.name,
                    "class_teacher": is_class_teacher,
                    "subjects": [] if is_class_teacher else [s.name for s in subjects],
                }
            ],
        )
        return assignment

    @transaction.atomic
    def remove_from_class(self, assignment: TeachingAssignment) -> None:
        """Take a staff member off one class for that session (their other classes stay)."""
        AuditService.record(
            self.actor,
            "staff.class_unassigned",
            assignment.user.email,
            session=assignment.academic_year,
            classes=[{"class": assignment.school_class.name}],
        )
        assignment.delete()


class CapabilityService:
    """Turns Staff capabilities on or off for every Staff member."""

    def __init__(self, actor=None):
        self.actor = actor

    @staticmethod
    def state() -> dict[Capability, bool]:
        group, _ = Group.objects.get_or_create(name=STAFF_GROUP)
        enabled = set(group.permissions.filter(content_type__app_label="accounts").values_list("codename", flat=True))
        return {cap: cap.codename in enabled for cap in Capability}

    @transaction.atomic
    def set(self, cap: Capability, enabled: bool) -> None:
        group, _ = Group.objects.get_or_create(name=STAFF_GROUP)
        perm = Permission.objects.get(content_type__app_label="accounts", codename=cap.codename)
        (group.permissions.add if enabled else group.permissions.remove)(perm)
        AuditService.record(self.actor, "capability.changed", cap.codename, enabled=enabled)

    @transaction.atomic
    def apply(self, wanted: dict[Capability, bool]) -> list[Capability]:
        current = self.state()
        changed = [cap for cap, on in wanted.items() if current.get(cap) != on]
        for cap in changed:
            self.set(cap, wanted[cap])
        return changed
