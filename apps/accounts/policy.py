"""Who may see and change what. Every view, form and service asks this one object.

Admins see everything. Staff see only what their teaching assignments cover:
- a class + session pair (from ``TeachingAssignment``) gives access to the pupils
  enrolled in that class that session;
- a class teacher covers every subject in the class; otherwise only the listed subjects.
Objects outside the scope are filtered out of querysets, so lookups return 404.
"""

from functools import cached_property

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from .capabilities import Capability
from .models import TeachingAssignment
from .roles import is_admin

NOTHING = Q(pk__in=[])


class AccessPolicy:
    def __init__(self, user):
        self.user = user

    # ----- Role and capabilities -----

    @cached_property
    def is_admin(self) -> bool:
        return is_admin(self.user)

    def can(self, cap: Capability) -> bool:
        if not getattr(self.user, "is_authenticated", False) or not self.user.is_active:
            return False
        return self.is_admin or self.user.has_perm(cap.perm)

    def require(self, cap: Capability) -> None:
        if not self.can(cap):
            raise PermissionDenied

    # ----- Assignments -----

    @cached_property
    def assignments(self) -> list[TeachingAssignment]:
        if not getattr(self.user, "is_authenticated", False) or self.is_admin:
            return []
        return list(
            TeachingAssignment.objects.filter(user=self.user)
            .select_related("school_class")
            .prefetch_related("subjects")
        )

    @cached_property
    def scope(self) -> dict[tuple[int, str], frozenset[int] | None]:
        """{(class_id, session): subject ids, or None for a class teacher (all subjects)}."""
        result = {}
        for a in self.assignments:
            result[(a.school_class_id, a.academic_year)] = (
                None if a.is_class_teacher else frozenset(s.id for s in a.subjects.all())
            )
        return result

    def sessions(self) -> list[str]:
        return sorted({year for _, year in self.scope}, reverse=True)

    def is_class_teacher(self, school_class_id: int, academic_year: str) -> bool:
        if self.is_admin:
            return True
        return (school_class_id, academic_year) in self.scope and self.scope[(school_class_id, academic_year)] is None

    # ----- Q objects for scoping querysets -----

    def enrollment_q(self, prefix: str = "", session: str | None = None) -> Q | None:
        """Rows linked to an enrollment in an assigned class + session. None means no limit."""
        if self.is_admin:
            return None
        q = NOTHING
        for class_id, year in self.scope:
            if session and year != session:
                continue
            q |= Q(**{f"{prefix}school_class_id": class_id, f"{prefix}academic_year": year})
        return q

    def scheme_q(self, prefix: str = "", session: str | None = None) -> Q | None:
        """Assessment schemes covered by the assignments (class, session and subject)."""
        if self.is_admin:
            return None
        q = NOTHING
        for (class_id, year), subjects in self.scope.items():
            if session and year != session:
                continue
            part = Q(**{f"{prefix}class_subject__school_class_id": class_id, f"{prefix}academic_year": year})
            if subjects is not None:
                part &= Q(**{f"{prefix}class_subject__subject_id__in": subjects})
            q |= part
        return q

    # ----- Scoped querysets -----

    def students(self, qs, session: str | None = None):
        q = self.enrollment_q("enrollments__", session)
        return qs if q is None else qs.filter(q).distinct()

    def schemes(self, qs, session: str | None = None):
        q = self.scheme_q("", session)
        return qs if q is None else qs.filter(q)

    def school_classes(self, qs, session: str | None = None):
        if self.is_admin:
            return qs
        ids = {cid for cid, year in self.scope if not session or year == session}
        return qs.filter(id__in=ids)

    def class_subjects(self, qs, session: str):
        """ClassSubject rows this user may set up or enter scores for in a session."""
        if self.is_admin:
            return qs
        q = NOTHING
        for (class_id, year), subjects in self.scope.items():
            if year != session:
                continue
            part = Q(school_class_id=class_id)
            if subjects is not None:
                part &= Q(subject_id__in=subjects)
            q |= part
        return qs.filter(q)

    def report_classes(self, qs, session: str | None = None):
        """Classes whose report cards the user may see: every class for Admins; for staff,
        only classes where they are class teacher (a report card shows every subject)."""
        if self.is_admin:
            return qs
        ids = {
            cid for (cid, year), subjects in self.scope.items() if subjects is None and (not session or year == session)
        }
        return qs.filter(id__in=ids)

    def score_q(self, prefix: str = "component__scheme__") -> Q | None:
        """Scores the user may see (results on profiles)."""
        return self.scheme_q(prefix)
