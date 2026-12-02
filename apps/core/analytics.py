"""Term analytics: marks entered, averages and pass rates by class, subject and staff member.

A pupil's subject total is the sum of their marks (out of 100) and the pass mark comes from School
settings, as everywhere else. Averages, pass rates and grades here count **complete results only**: a
pupil-subject with every test and exam mark in. A total from one test out of 10 isn't a result yet, and
counting it would make a subject look failing (or a class look excellent) while marks are still coming
in. Those are reported as "in progress" instead. A pupil's term average is the mean of their complete
subject totals. Marks only count for pupils currently in the class.

Every figure is scoped by ``AccessPolicy``, and the cost is a fixed number of queries however many
pupils there are.
"""

import datetime
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import cached_property
from statistics import median

from django.db.models import Count, F, Max, Q, Sum
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import ClassSubject, SchoolClass
from apps.assessments.calculations import GradeResult, GradingScale
from apps.assessments.models import AssessmentScheme, StudentScore

from .calendar import current_session, current_term

ONE_PLACE = Decimal("0.1")

# Grades grouped the way the ``grade-good|mid|low`` colours group them.
GRADE_GROUPS = (("good", "A–B", {"A", "B"}), ("mid", "C–D", {"C", "D"}), ("low", "E–F", {"E", "F"}))


def _mean(values) -> Decimal | None:
    values = list(values)
    if not values:
        return None
    return (sum(values, Decimal(0)) / len(values)).quantize(ONE_PLACE, ROUND_HALF_UP)


def _pct(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


def _num(value: Decimal) -> str:
    """40.00 -> '40', 52.50 -> '52.5'."""
    return f"{value.normalize():f}"


@dataclass(frozen=True)
class Outcome:
    """Marks entered and how pupils did, for a group of complete results.

    ``values`` holds complete results only: one per pupil-subject with every mark in (or, for class
    and school figures, one term average per pupil over their complete subjects)."""

    entered: int
    expected: int
    values: tuple[Decimal, ...]
    pass_mark: Decimal
    grading: GradingScale = field(repr=False, compare=False)
    in_progress: int = 0  # pupil-subjects with some marks but not all; left out of averages
    possible: int = 0  # pupil-subjects that would count once complete (pupils × subjects set up)

    # A result group is worth comparing once it has this many complete results and at least half of
    # what it could have. Below that, one or two pupils decide the average.
    MIN_RESULTS = 5

    @property
    def is_reliable(self) -> bool:
        return self.scored >= self.MIN_RESULTS and self.scored * 2 >= self.possible

    @property
    def complete_percent(self) -> int:
        return _pct(self.scored, self.possible)

    @property
    def entry_percent(self) -> int:
        return min(_pct(self.entered, self.expected), 100)

    @property
    def entry_label(self) -> str:
        """The percent for reading: "<1%" when some marks are in but fewer than one in a hundred."""
        if self.entered and self.entry_percent == 0:
            return "<1%"
        return f"{self.entry_percent}%"

    @property
    def scored(self) -> int:
        return len(self.values)

    @cached_property
    def average(self) -> Decimal | None:
        return _mean(self.values)

    @property
    def grade(self) -> GradeResult | None:
        return self.grading.grade_for(self.average) if self.average is not None else None

    @property
    def pass_rate(self) -> int | None:
        if not self.values:
            return None
        return _pct(sum(1 for v in self.values if v >= self.pass_mark), len(self.values))

    @property
    def below_pass(self) -> int:
        return sum(1 for v in self.values if v < self.pass_mark)

    @cached_property
    def grade_counts(self) -> Counter:
        return Counter(self.grading.grade_for(v).grade for v in self.values)

    @property
    def mix(self) -> list[dict]:
        """A–B / C–D / E–F shares, for the three-colour grade bar."""
        return [
            {"key": key, "label": label, "count": n, "pct": _pct(n, self.scored)}
            for key, label, letters in GRADE_GROUPS
            for n in [sum(self.grade_counts[g] for g in letters)]
        ]

    @property
    def distribution(self) -> list[dict]:
        """One row per grade, best first, with its share of the largest bar (for a column chart)."""
        bands = [(g, r) for _, g, r in self.grading.ranges()]
        peak = max((self.grade_counts[g] for g, _ in bands), default=0)
        return [
            {
                "grade": g,
                "remark": remark,
                "count": self.grade_counts[g],
                "pct": _pct(self.grade_counts[g], self.scored),
                "height": _pct(self.grade_counts[g], peak),
            }
            for g, remark in bands
        ]


@dataclass(frozen=True)
class ClassRow:
    school_class: SchoolClass
    pupils: int
    subjects: int  # active subjects offered (that the viewer covers)
    set_up: int  # with an assessment this term
    scored: int  # with at least one mark this term
    outcome: Outcome  # over pupil term averages
    staff: int | None  # assigned staff this session; None when the viewer doesn't see staffing

    @property
    def awaiting(self) -> int:
        return self.set_up - self.scored

    @property
    def not_set_up(self) -> int:
        return max(self.subjects - self.set_up, 0)

    @property
    def scored_pct(self) -> int:
        return _pct(self.scored, self.subjects)

    @property
    def is_unstaffed(self) -> bool:
        return self.staff == 0

    @property
    def is_lagging(self) -> bool:
        """Fewer than half of its subjects have marks."""
        return self.subjects > 0 and self.scored * 2 < self.subjects


@dataclass(frozen=True)
class SubjectRow:
    name: str
    subject_uuid: object
    classes: int
    set_up: int
    teachers: int
    uncovered: list[SchoolClass]  # classes offering it with nobody teaching it
    outcome: Outcome  # over pupil-subject totals


@dataclass(frozen=True)
class StaffRow:
    name: str
    email: str
    profile_uuid: object | None
    classes: list[SchoolClass]
    class_teacher_of: list[SchoolClass]
    subjects: int  # class-subjects they teach
    pupils: int
    set_up: int
    outcome: Outcome  # marks and results across everything they teach
    entered_term: int  # marks this person typed in this term
    entered_recent: int  # ... of which in the last 30 days
    last_entry: datetime.datetime | None

    @property
    def status(self) -> tuple[str, str]:
        """(tone, label) for the status badge."""
        if not self.subjects:
            return "neutral", "No classes"
        if not self.outcome.entered:
            return "error", "No marks yet"
        if self.outcome.entry_percent >= 100:
            return "success", "Complete"
        if self.outcome.entry_percent < 50:
            return "warning", "Behind"
        return "info", "In progress"


@dataclass(frozen=True)
class Finding:
    """One sentence for "Key findings": tone (error, warning, success, neutral), an icon and a link."""

    tone: str
    icon: str
    title: str
    detail: str
    url: str = ""
    cta: str = ""


class TermAnalytics:
    """This term's figures for the classes and subjects the viewer covers.

    Base data costs four queries (classes, class-subjects, assessments, marks); staffing adds two
    (Admins only) and staff rows two more."""

    RECENT_DAYS = 30

    def __init__(self, policy, session: str | None = None, term: str | None = None):
        from .models import SchoolSettings

        self.policy = policy
        self.session = session or current_session()
        self.term = term or current_term()
        self.grading = GradingScale.default()
        self.pass_mark = Decimal(SchoolSettings.load().pass_mark)

    # ----- Base data -----

    @cached_property
    def classes(self) -> list[SchoolClass]:
        """Active classes in scope, each with ``pupils`` (active pupils in it)."""
        return list(
            self.policy.school_classes(SchoolClass.objects.filter(active=True), session=self.session)
            .annotate(pupils=Count("students", filter=Q(students__active=True)))
            .order_by("level_order")
        )

    @cached_property
    def class_subjects(self) -> list[ClassSubject]:
        ids = [c.id for c in self.classes]
        return list(
            self.policy.class_subjects(
                ClassSubject.objects.filter(school_class_id__in=ids, subject__active=True), self.session
            )
            .select_related("subject")
            .order_by("subject__name")
        )

    @cached_property
    def components(self) -> dict[int, int]:
        """{class-subject id: number of marks per pupil} for those set up this term."""
        return dict(
            AssessmentScheme.objects.filter(
                class_subject_id__in=[cs.id for cs in self.class_subjects],
                academic_year=self.session,
                term=self.term,
            )
            .order_by()
            .values_list("class_subject_id")
            .annotate(n=Count("components"))
        )

    @cached_property
    def _marks(self) -> list[tuple[int, int, Decimal, int]]:
        """(pupil id, class-subject id, subject total, marks recorded), pupils in the class only."""
        if not self.components:
            return []
        return list(
            StudentScore.objects.filter(
                component__scheme__class_subject_id__in=list(self.components),
                component__scheme__academic_year=self.session,
                component__scheme__term=self.term,
                student__active=True,
                student__school_class_id=F("component__scheme__class_subject__school_class_id"),
            )
            .order_by()
            .values_list("student_id", "component__scheme__class_subject_id")
            .annotate(total=Sum("score"), n=Count("id"))
        )

    def _is_complete(self, cs_id: int, marks: int) -> bool:
        return marks >= self.components.get(cs_id, 0) > 0

    @cached_property
    def _by_subject(self) -> tuple[dict, Counter, Counter]:
        """Per class-subject: complete totals, marks recorded, and pupils still in progress."""
        totals, entered, in_progress = defaultdict(list), Counter(), Counter()
        for _, cs_id, total, n in self._marks:
            entered[cs_id] += n
            if self._is_complete(cs_id, n):
                totals[cs_id].append(total)
            else:
                in_progress[cs_id] += 1
        return totals, entered, in_progress

    @cached_property
    def _pupils_by_class(self) -> dict[int, tuple[list[Decimal], int]]:
        """{class id: (term averages of pupils with a complete subject, pupils with marks but none complete)}.

        A pupil's term average is the mean of their complete subject totals."""
        cs_class = {cs.id: cs.school_class_id for cs in self.class_subjects}
        complete, marked = defaultdict(list), set()
        for pupil, cs_id, total, n in self._marks:
            key = (cs_class[cs_id], pupil)
            marked.add(key)
            if self._is_complete(cs_id, n):
                complete[key].append(total)
        result = defaultdict(lambda: ([], 0))
        for class_id, pupil in marked:
            averages, waiting = result[class_id]
            totals = complete.get((class_id, pupil))
            if totals:
                averages.append(_mean(totals))
                result[class_id] = (averages, waiting)
            else:
                result[class_id] = (averages, waiting + 1)
        return result

    def _expected(self, cs) -> int:
        return self._pupils[cs.school_class_id] * self.components.get(cs.id, 0)

    @cached_property
    def _pupils(self) -> dict[int, int]:
        return {c.id: c.pupils for c in self.classes}

    def _outcome(self, entered: int, expected: int, values, in_progress: int = 0, possible: int = 0) -> Outcome:
        return Outcome(entered, expected, tuple(values), self.pass_mark, self.grading, in_progress, possible)

    def _subjects_outcome(self, class_subjects) -> Outcome:
        """Pupil-subject results across these class-subjects."""
        totals, entered, in_progress = self._by_subject
        set_up = [cs for cs in class_subjects if cs.id in self.components]
        return self._outcome(
            sum(entered[cs.id] for cs in class_subjects),
            sum(self._expected(cs) for cs in class_subjects),
            [t for cs in class_subjects for t in totals.get(cs.id, [])],
            sum(in_progress[cs.id] for cs in class_subjects),
            sum(self._pupils[cs.school_class_id] for cs in set_up),
        )

    def _pupils_outcome(self, class_ids, marks: Outcome) -> Outcome:
        """Pupil term averages for these classes, with the marks figures of their subjects."""
        averages, waiting = [], 0
        for class_id in class_ids:
            values, n = self._pupils_by_class.get(class_id, ([], 0))
            averages += values
            waiting += n
        has_set_up = {cs.school_class_id for cs in self.class_subjects if cs.id in self.components}
        possible = sum(self._pupils[i] for i in class_ids if i in has_set_up)
        return self._outcome(marks.entered, marks.expected, averages, waiting, possible)

    # ----- Staffing (Admins) -----

    @cached_property
    def assignments(self):
        from apps.accounts.models import TeachingAssignment

        if not self.policy.is_admin:
            return []
        return list(
            TeachingAssignment.objects.filter(
                academic_year=self.session, user__is_active=True, school_class__active=True
            ).prefetch_related("subjects")
        )

    @cached_property
    def _cover(self) -> dict[int, set[int]]:
        """{class-subject id: ids of staff who teach it} (class teachers cover every subject)."""
        by_class = defaultdict(list)
        for cs in self.class_subjects:
            by_class[cs.school_class_id].append(cs)
        cover = defaultdict(set)
        for a in self.assignments:
            subject_ids = None if a.is_class_teacher else {s.id for s in a.subjects.all()}
            for cs in by_class.get(a.school_class_id, []):
                if subject_ids is None or cs.subject_id in subject_ids:
                    cover[cs.id].add(a.user_id)
        return cover

    # ----- Rows -----

    @cached_property
    def _staff_per_class(self) -> dict[int, int] | None:
        """{class id: assigned staff this session}, for Admins (one light query; the dashboard needs
        counts only, so it doesn't load assignments and their subjects)."""
        from apps.accounts.models import TeachingAssignment

        if not self.policy.is_admin:
            return None
        if "assignments" in self.__dict__:  # already loaded for the staff and subject tables
            return Counter(cid for _, cid in {(a.user_id, a.school_class_id) for a in self.assignments})
        return dict(
            TeachingAssignment.objects.filter(academic_year=self.session, user__is_active=True)
            .order_by()
            .values_list("school_class_id")
            .annotate(n=Count("user_id", distinct=True))
        )

    @cached_property
    def overview(self) -> Outcome:
        """The whole school (or the viewer's scope): marks entered, and pupils' term averages."""
        return self._pupils_outcome([c.id for c in self.classes], self._subjects_outcome(self.class_subjects))

    @cached_property
    def class_rows(self) -> list[ClassRow]:
        by_class = defaultdict(list)
        for cs in self.class_subjects:
            by_class[cs.school_class_id].append(cs)
        _, entered, _ = self._by_subject
        staff = self._staff_per_class
        rows = []
        for c in self.classes:
            subjects = by_class.get(c.id, [])
            rows.append(
                ClassRow(
                    school_class=c,
                    pupils=c.pupils,
                    subjects=len(subjects),
                    set_up=sum(1 for cs in subjects if cs.id in self.components),
                    scored=sum(1 for cs in subjects if entered[cs.id]),
                    outcome=self._pupils_outcome([c.id], self._subjects_outcome(subjects)),
                    staff=None if staff is None else staff.get(c.id, 0),
                )
            )
        return rows

    @cached_property
    def subject_rows(self) -> list[SubjectRow]:
        classes = {c.id: c for c in self.classes}
        by_subject = defaultdict(list)
        for cs in self.class_subjects:
            by_subject[cs.subject_id].append(cs)
        rows = []
        for group in by_subject.values():
            subject = group[0].subject
            rows.append(
                SubjectRow(
                    name=subject.name,
                    subject_uuid=subject.uuid,
                    classes=len(group),
                    set_up=sum(1 for cs in group if cs.id in self.components),
                    teachers=len(set().union(*(self._cover.get(cs.id, set()) for cs in group))),
                    uncovered=[classes[cs.school_class_id] for cs in group if not self._cover.get(cs.id)]
                    if self.policy.is_admin
                    else [],
                    outcome=self._subjects_outcome(group),
                )
            )
        return sorted(rows, key=lambda r: r.name)

    @cached_property
    def staff_rows(self) -> list[StaffRow]:
        """Every active staff member (not Admins): what they teach and how its marks are going."""
        from django.contrib.auth import get_user_model

        from apps.accounts.roles import ADMIN_GROUP

        if not self.policy.is_admin:
            return []
        users = list(
            get_user_model()
            .objects.filter(is_active=True)
            .exclude(Q(groups__name=ADMIN_GROUP) | Q(is_superuser=True))
            .select_related("profile")
            .distinct()
        )
        since = timezone.now() - datetime.timedelta(days=self.RECENT_DAYS)
        typed = {
            row["entered_by"]: row
            for row in StudentScore.objects.filter(
                entered_by__in=users, component__scheme__academic_year=self.session, component__scheme__term=self.term
            )
            .order_by()
            .values("entered_by")
            .annotate(n=Count("id"), recent=Count("id", filter=Q(created_at__gte=since)), last=Max("created_at"))
        }
        classes = {c.id: c for c in self.classes}
        cs_by_id = {cs.id: cs for cs in self.class_subjects}
        scope = defaultdict(set)
        for cs_id, user_ids in self._cover.items():
            for user_id in user_ids:
                scope[user_id].add(cs_id)
        teaches, leads = defaultdict(set), defaultdict(set)
        for a in self.assignments:
            if a.school_class_id in classes:
                teaches[a.user_id].add(a.school_class_id)
                if a.is_class_teacher:
                    leads[a.user_id].add(a.school_class_id)

        rows = []
        for u in users:
            mine = [cs_by_id[i] for i in scope.get(u.id, ())]
            class_ids = sorted(teaches.get(u.id, ()), key=lambda i: classes[i].level_order)
            t = typed.get(u.id, {})
            profile = getattr(u, "profile", None)
            rows.append(
                StaffRow(
                    name=(profile.full_name if profile else "") or u.email,
                    email=u.email,
                    profile_uuid=profile.uuid if profile else None,
                    classes=[classes[i] for i in class_ids],
                    class_teacher_of=[classes[i] for i in class_ids if i in leads.get(u.id, ())],
                    subjects=len(mine),
                    pupils=sum(self._pupils[i] for i in class_ids),
                    set_up=sum(1 for cs in mine if cs.id in self.components),
                    outcome=self._subjects_outcome(mine),
                    entered_term=t.get("n", 0),
                    entered_recent=t.get("recent", 0),
                    last_entry=t.get("last"),
                )
            )
        return sorted(rows, key=lambda r: r.name.lower())

    # ----- Findings -----

    def findings(self) -> list[Finding]:
        """Plain-language observations for decision making, most urgent first (Admins)."""
        out: list[Finding] = []
        uncovered = [(r, c) for r in self.subject_rows for c in r.uncovered]
        if uncovered:
            n = len(uncovered)
            first = uncovered[0][1]
            out.append(
                Finding(
                    "error",
                    "bi-person-x",
                    f"{n} class subject{'s have' if n != 1 else ' has'} nobody teaching {'them' if n != 1 else 'it'}",
                    ", ".join(f"{r.name} ({c.name})" for r, c in uncovered[:4]) + ("…" if n > 4 else "."),
                    f"{first.get_absolute_url()}#staff",
                    f"Assign staff to {first.name}",
                )
            )
        silent = [r for r in self.staff_rows if r.subjects and not r.outcome.entered]
        if silent:
            n = len(silent)
            out.append(
                Finding(
                    "warning",
                    "bi-hourglass-split",
                    f"{n} staff member{'s have' if n != 1 else ' has'} entered no marks this term",
                    ", ".join(r.name for r in silent[:4]) + ("…" if n > 4 else "."),
                    f"{reverse('analytics')}?staff=entry#staff",
                    "See staff",
                )
            )
        idle = [r for r in self.staff_rows if not r.subjects]
        if idle:
            n = len(idle)
            out.append(
                Finding(
                    "neutral",
                    "bi-person-dash",
                    f"{n} active staff member{'s are' if n != 1 else ' is'} not assigned to any class",
                    ", ".join(r.name for r in idle[:4]) + ("…" if n > 4 else "."),
                    f"{reverse('staff_list')}?unassigned=1",
                    "Review staff",
                )
            )
        # Only subjects with enough complete results to stand for the subject (see Outcome.is_reliable).
        ranked = sorted((r for r in self.subject_rows if r.outcome.is_reliable), key=lambda r: r.outcome.average)
        if len(ranked) >= 2:
            low, high = ranked[0], ranked[-1]
            out.append(
                Finding(
                    "warning" if low.outcome.average < self.pass_mark else "neutral",
                    "bi-graph-down-arrow",
                    f"{low.name} has the lowest average: {low.outcome.average} ({low.outcome.grade.grade})",
                    f"{low.outcome.pass_rate}% of {low.outcome.scored} complete results at or above the pass mark "
                    f"of {_num(self.pass_mark)}, across {low.classes} class{'es' if low.classes != 1 else ''}.",
                )
            )
            out.append(
                Finding(
                    "success",
                    "bi-graph-up-arrow",
                    f"{high.name} has the highest average: {high.outcome.average} ({high.outcome.grade.grade})",
                    f"{high.outcome.pass_rate}% of {high.outcome.scored} complete results at or above the pass mark.",
                )
            )
        elif any(r.outcome.scored or r.outcome.in_progress for r in self.subject_rows):
            ready = len(ranked)
            out.append(
                Finding(
                    "neutral",
                    "bi-hourglass",
                    "Too early to compare subjects",
                    f"{ready} subject{'s have' if ready != 1 else ' has'} complete results for at least half "
                    f"{'their' if ready != 1 else 'its'} pupils; subjects are compared once two do.",
                )
            )
        loads = [r.subjects for r in self.staff_rows if r.subjects]
        if len(loads) >= 3:
            typical = median(loads)
            busiest = max(self.staff_rows, key=lambda r: r.subjects)
            if busiest.subjects >= 2 * typical:
                out.append(
                    Finding(
                        "neutral",
                        "bi-briefcase",
                        f"{busiest.name} teaches {busiest.subjects} class subjects",
                        f"Twice the typical load of {typical:g}, across {len(busiest.classes)} "
                        f"class{'es' if len(busiest.classes) != 1 else ''}.",
                    )
                )
        return out
