"""Fees, payments and balances.

Who is billed for a term: pupils enrolled in a class that session who are still active (or graduated
that session), from the term they were registered in onwards. A pupil who already paid something for
a term is always billed for it. Balances are worked out here from the class fee and the valid
payments, never stored, so a fee change shows up everywhere at once.

Every report reads a fixed number of queries, however many pupils there are.
"""

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import cached_property

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Sum
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.accounts.services import AuditService
from apps.core.terms import FIRST, SECOND, TERM_CHOICES, THIRD, academic_year_for, term_for
from apps.students.models import Enrollment, Student

from .models import Payment, TermFee

ZERO = Decimal("0")
TERMS = dict(TERM_CHOICES)
TERM_ORDER = {FIRST: 0, SECOND: 1, THIRD: 2}
RECEIPT_PREFIX = "RCT"

PAID, PART, UNPAID, NO_FEE = "paid", "part", "unpaid", "no_fee"
STATUS_LABELS = {PAID: "Paid", PART: "Part-paid", UNPAID: "Not paid", NO_FEE: "No fee set"}


def term_key(session: str, term: str) -> tuple[int, int]:
    """Sort key for a (session, term): (2026, 0) for First Term 2026/2027."""
    return int(session[:4]), TERM_ORDER[term]


def previous_term(session: str, term: str) -> tuple[str, str]:
    start, index = term_key(session, term)
    if index == 0:
        return f"{start - 1}/{start}", THIRD
    return session, [FIRST, SECOND, THIRD][index - 1]


def term_label(session: str, term: str) -> str:
    return f"{TERMS[term]} {session}"


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


def percent(part: Decimal, whole: Decimal) -> int:
    if not whole:
        return 0
    return int((Decimal(100) * part / whole).quantize(Decimal("1"), ROUND_HALF_UP))


def _start_key(student: Student) -> tuple[int, int]:
    """The first term a pupil is billed for: the term their record was created in."""
    created = timezone.localdate(student.created_at) if student.created_at else timezone.localdate()
    return term_key(academic_year_for(created), term_for(created))


def status_for(fee: Decimal | None, paid: Decimal) -> str:
    if fee is None:
        return NO_FEE
    if paid >= fee:
        return PAID
    return PART if paid > 0 else UNPAID


# ----- Fees -----


class FeeService:
    def __init__(self, actor=None):
        self.actor = actor

    @staticmethod
    def fees_for(session: str, term: str) -> dict[int, TermFee]:
        return {f.school_class_id: f for f in TermFee.objects.filter(academic_year=session, term=term)}

    @staticmethod
    def suggested(session: str, term: str) -> tuple[dict[int, Decimal], str]:
        """The most recent earlier term's fees ({class id: amount}, label), to pre-fill an empty term."""
        target = term_key(session, term)
        earlier = sorted(
            {(f.academic_year, f.term) for f in TermFee.objects.only("academic_year", "term")},
            key=lambda st: term_key(*st),
            reverse=True,
        )
        for year, t in earlier:
            if term_key(year, t) < target:
                fees = TermFee.objects.filter(academic_year=year, term=t)
                return {f.school_class_id: f.amount for f in fees}, term_label(year, t)
        return {}, ""

    @staticmethod
    def history(school_class: SchoolClass) -> list[TermFee]:
        fees = list(TermFee.objects.filter(school_class=school_class))
        return sorted(fees, key=lambda f: term_key(f.academic_year, f.term), reverse=True)

    @staticmethod
    def all_fees():
        return TermFee.objects.only("school_class_id", "academic_year", "term", "amount")

    @staticmethod
    def table(classes, terms: list[tuple[str, str]]) -> list[dict]:
        """Each class's fee in each of ``terms`` (None where none was set), for the fee history table."""
        if not terms:
            return []
        years = {year for year, _ in terms}
        amounts = {
            (cid, year, t): amount
            for cid, year, t, amount in TermFee.objects.filter(academic_year__in=years).values_list(
                "school_class_id", "academic_year", "term", "amount"
            )
        }
        return [{"school_class": c, "amounts": [amounts.get((c.id, year, t)) for year, t in terms]} for c in classes]

    @transaction.atomic
    def save(self, session: str, term: str, amounts: dict[SchoolClass, Decimal | None]) -> list[dict]:
        """Set (or clear, with None) each class's fee for a term. Returns the changes made."""
        existing = self.fees_for(session, term)
        changes = []
        for school_class, amount in amounts.items():
            fee = existing.get(school_class.id)
            before = fee.amount if fee else None
            if amount is None:
                if fee is not None:
                    if Payment.objects.filter(school_class=school_class, academic_year=session, term=term).exists():
                        raise ValidationError(
                            f"{school_class.name} already has payments for this term, so its fee can't be removed. "
                            "Change the amount instead."
                        )
                    fee.delete()
                    changes.append({"class": school_class.name, "from": str(before), "to": "none"})
                continue
            amount = money(amount)
            if fee is None:
                TermFee.objects.create(
                    school_class=school_class, academic_year=session, term=term, amount=amount, updated_by=self.actor
                )
                changes.append({"class": school_class.name, "from": "none", "to": str(amount)})
            elif fee.amount != amount:
                fee.amount, fee.updated_by = amount, self.actor
                fee.save(update_fields=["amount", "updated_by", "updated_at"])
                changes.append({"class": school_class.name, "from": str(before), "to": str(amount)})
        if changes:
            AuditService.record(self.actor, "fees.updated", term_label(session, term), changes=changes)
        return changes


# ----- Balances -----


@dataclass
class BalanceRow:
    student: Student
    school_class: SchoolClass
    fee: Decimal | None
    paid: Decimal
    arrears: Decimal
    last_paid_on: datetime.date | None

    @property
    def balance(self) -> Decimal:
        return max(ZERO, (self.fee or ZERO) - self.paid)

    @property
    def total_owing(self) -> Decimal:
        return self.balance + self.arrears

    @property
    def status(self) -> str:
        return status_for(self.fee, self.paid)

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def paid_pct(self) -> int:
        return min(100, percent(self.paid, self.fee)) if self.fee else 0


@dataclass
class Summary:
    expected: Decimal = ZERO
    collected: Decimal = ZERO
    outstanding: Decimal = ZERO
    arrears: Decimal = ZERO
    pupils: int = 0
    counts: dict = field(default_factory=lambda: {PAID: 0, PART: 0, UNPAID: 0, NO_FEE: 0})

    @property
    def rate(self) -> int:
        return percent(self.collected, self.expected)

    @property
    def owing(self) -> int:
        return self.counts[PART] + self.counts[UNPAID]

    @property
    def billed(self) -> int:
        return self.pupils - self.counts[NO_FEE]

    def add(self, row: BalanceRow) -> None:
        self.pupils += 1
        self.counts[row.status] += 1
        self.collected += row.paid
        self.arrears += row.arrears
        if row.fee is not None:
            self.expected += row.fee
            self.outstanding += row.balance

    def status_mix(self) -> list[dict]:
        """Paid / part-paid / not paid, with each one's share of pupils who have a fee."""
        billed = self.billed
        return [
            {
                "key": key,
                "label": STATUS_LABELS[key],
                "count": self.counts[key],
                "pct": percent(self.counts[key], billed),
            }
            for key in (PAID, PART, UNPAID)
        ]


@dataclass
class ClassRow:
    school_class: SchoolClass
    fee: Decimal | None
    summary: Summary


class BalanceReport:
    """Every billed pupil's fee, payments and balance for one term (optionally one class or pupil)."""

    def __init__(self, session: str, term: str, school_class: SchoolClass | None = None, student=None):
        self.session, self.term = session, term
        self.school_class, self.student = school_class, student

    @property
    def label(self) -> str:
        return term_label(self.session, self.term)

    def _enrollments(self):
        qs = Enrollment.objects.filter(academic_year=self.session)
        if self.school_class is not None:
            qs = qs.filter(school_class=self.school_class)
        if self.student is not None:
            qs = qs.filter(student=self.student)
        return qs

    @cached_property
    def fees(self) -> dict[tuple[int, str, str], Decimal]:
        return {
            (cid, year, t): amount
            for cid, year, t, amount in TermFee.objects.values_list(
                "school_class_id", "academic_year", "term", "amount"
            )
        }

    @cached_property
    def rows(self) -> list[BalanceRow]:
        enrollments = list(self._enrollments().select_related("student", "school_class"))
        student_ids = self._enrollments().values("student_id")
        paid = defaultdict(lambda: ZERO)  # (student, year, term) -> total
        last_paid = {}
        for row in (
            Payment.objects.valid()
            .filter(student_id__in=student_ids)
            .values("student_id", "academic_year", "term")
            .annotate(total=Sum("amount"), last=Max("paid_on"))
        ):
            key = (row["student_id"], row["academic_year"], row["term"])
            paid[key] = row["total"]
            last_paid[key] = row["last"]
        history = defaultdict(list)  # student -> [(year, class id)]
        for sid, year, cid in Enrollment.objects.filter(student_id__in=student_ids).values_list(
            "student_id", "academic_year", "school_class_id"
        ):
            history[sid].append((year, cid))

        selected = term_key(self.session, self.term)
        rows = []
        for enrollment in enrollments:
            student = enrollment.student
            key = (student.id, self.session, self.term)
            has_paid = key in paid
            current = student.active or student.graduated_session == self.session
            start = _start_key(student)
            if not has_paid and (not current or selected < start):
                continue
            arrears = ZERO
            for year, cid in history[student.id]:
                for t in TERM_ORDER:
                    k = term_key(year, t)
                    if k >= selected:
                        continue
                    fee = self.fees.get((cid, year, t))
                    if fee is None:
                        continue
                    earlier_paid = paid.get((student.id, year, t), ZERO)
                    if k < start and (student.id, year, t) not in paid:
                        continue
                    arrears += max(ZERO, fee - earlier_paid)
            rows.append(
                BalanceRow(
                    student=student,
                    school_class=enrollment.school_class,
                    fee=self.fees.get((enrollment.school_class_id, self.session, self.term)),
                    paid=paid.get(key, ZERO),
                    arrears=arrears,
                    last_paid_on=last_paid.get(key),
                )
            )
        rows.sort(key=lambda r: (r.school_class.level_order, r.student.last_name, r.student.first_name))
        return rows

    @cached_property
    def summary(self) -> Summary:
        total = Summary()
        for row in self.rows:
            total.add(row)
        return total

    def by_class(self, classes) -> list[ClassRow]:
        per_class = defaultdict(Summary)
        for row in self.rows:
            per_class[row.school_class.id].add(row)
        return [
            ClassRow(c, self.fees.get((c.id, self.session, self.term)), per_class.get(c.id, Summary())) for c in classes
        ]

    def row_for(self, student) -> BalanceRow | None:
        return next((r for r in self.rows if r.student.id == student.id), None)


# ----- Statement for one pupil -----


@dataclass
class StatementTerm:
    session: str
    term: str
    school_class: SchoolClass | None
    fee: Decimal | None
    payments: list[Payment]

    @property
    def label(self) -> str:
        return term_label(self.session, self.term)

    @property
    def paid(self) -> Decimal:
        return sum((p.amount for p in self.payments if not p.is_void), ZERO)

    @property
    def balance(self) -> Decimal:
        return max(ZERO, (self.fee or ZERO) - self.paid)

    @property
    def status(self) -> str:
        return status_for(self.fee, self.paid)

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def paid_pct(self) -> int:
        return min(100, percent(self.paid, self.fee)) if self.fee else 0


def statement(student: Student, up_to: tuple[str, str] | None = None) -> list[StatementTerm]:
    """Every term the pupil is billed for or paid something in, newest first."""
    classes = {
        e.academic_year: e.school_class
        for e in Enrollment.objects.filter(student=student).select_related("school_class")
    }
    fees = {
        (f.school_class_id, f.academic_year, f.term): f.amount
        for f in TermFee.objects.filter(school_class_id__in=[c.id for c in classes.values()])
    }
    payments = defaultdict(list)
    for p in Payment.objects.filter(student=student).select_related("recorded_by", "school_class"):
        payments[(p.academic_year, p.term)].append(p)
    start = _start_key(student)
    limit = term_key(*up_to) if up_to else None
    terms = []
    for year, school_class in classes.items():
        for t in TERM_ORDER:
            k = term_key(year, t)
            fee = fees.get((school_class.id, year, t))
            paid_here = payments.get((year, t), [])
            if not paid_here and (fee is None or k < start or (limit and k > limit)):
                continue
            terms.append(StatementTerm(year, t, school_class, fee, paid_here))
    for (year, t), paid_here in payments.items():  # payments in a session with no class record (shouldn't happen)
        if year not in classes:
            terms.append(StatementTerm(year, t, None, None, paid_here))
    terms.sort(key=lambda s: term_key(s.session, s.term), reverse=True)
    return terms


# ----- Recording payments -----


def _receipt_numbers_for(year: int) -> int:
    prefix = f"{RECEIPT_PREFIX}/{year}/"
    numbers = [
        int(n.rsplit("/", 1)[1])
        for n in Payment.objects.filter(receipt_number__startswith=prefix).values_list("receipt_number", flat=True)
        if n.rsplit("/", 1)[1].isdigit()
    ]
    return max(numbers, default=0) + 1


class PaymentService:
    RETRIES = 3

    def __init__(self, actor=None):
        self.actor = actor

    @staticmethod
    def balance(student: Student, session: str, term: str) -> tuple[SchoolClass | None, Decimal | None, Decimal]:
        """(class that session, fee, amount already paid) for one pupil and term."""
        enrollment = (
            Enrollment.objects.filter(student=student, academic_year=session).select_related("school_class").first()
        )
        if enrollment is None:
            return None, None, ZERO
        fee = TermFee.objects.filter(school_class=enrollment.school_class, academic_year=session, term=term).first()
        paid = (
            Payment.objects.valid()
            .filter(student=student, academic_year=session, term=term)
            .aggregate(total=Sum("amount"))["total"]
        )
        return enrollment.school_class, (fee.amount if fee else None), paid or ZERO

    def record(
        self,
        student: Student,
        session: str,
        term: str,
        amount: Decimal,
        paid_on: datetime.date,
        method: str = Payment.Method.CASH,
        note: str = "",
    ) -> Payment:
        amount = money(amount)
        if amount <= 0:
            raise ValidationError({"amount": "Enter an amount above zero."})
        if paid_on > timezone.localdate():
            raise ValidationError({"paid_on": "The date can't be in the future."})
        for attempt in range(self.RETRIES):
            try:
                with transaction.atomic():
                    Student.objects.select_for_update().filter(pk=student.pk).first()
                    school_class, fee, paid = self.balance(student, session, term)
                    if school_class is None:
                        raise ValidationError(f"{student.full_name} wasn't in any class in {session}.")
                    if fee is None:
                        raise ValidationError(
                            f"No fee is set for {school_class.name} in {term_label(session, term)}. "
                            "An Admin sets fees in Settings → Fees."
                        )
                    balance = fee - paid
                    if balance <= 0:
                        raise ValidationError(
                            f"{student.full_name} has already paid the full fee for {term_label(session, term)}."
                        )
                    if amount > balance:
                        raise ValidationError({"amount": f"That's more than the balance of ₦{balance:,.2f}."})
                    year = int(session[:4])
                    payment = Payment.objects.create(
                        student=student,
                        school_class=school_class,
                        academic_year=session,
                        term=term,
                        amount=amount,
                        paid_on=paid_on,
                        method=method,
                        note=note.strip(),
                        receipt_number=f"{RECEIPT_PREFIX}/{year}/{_receipt_numbers_for(year):05d}",
                        recorded_by=self.actor,
                    )
            except IntegrityError:
                if attempt == self.RETRIES - 1:
                    raise
                continue
            AuditService.record(
                self.actor,
                "payment.recorded",
                f"{payment.receipt_number} {student.full_name}",
                amount=str(amount),
                term=term_label(session, term),
                balance=str(balance - amount),
            )
            return payment
        raise AssertionError("unreachable")

    def void(self, payment: Payment, reason: str) -> Payment:
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError("Give a reason for voiding this payment.")
        if payment.is_void:
            raise ValidationError("This payment was already voided.")
        payment.voided_at, payment.voided_by, payment.void_reason = timezone.now(), self.actor, reason[:200]
        payment.save(update_fields=["voided_at", "voided_by", "void_reason", "updated_at"])
        AuditService.record(
            self.actor,
            "payment.voided",
            f"{payment.receipt_number} {payment.student.full_name}",
            amount=str(payment.amount),
            reason=payment.void_reason,
        )
        return payment


# ----- Analytics extras -----


@dataclass
class WeekBar:
    start: datetime.date
    total: Decimal
    count: int
    height: int
    is_current: bool

    @property
    def label(self) -> str:
        return f"{self.start:%-d %b}"


def weekly_collections(session: str, term: str, weeks: int = 14) -> list[WeekBar]:
    """Money received per week (Monday to Sunday) for a term, up to the last ``weeks`` weeks with payments."""
    totals = defaultdict(lambda: [ZERO, 0])
    for paid_on, amount in Payment.objects.valid().for_term(session, term).values_list("paid_on", "amount"):
        monday = paid_on - datetime.timedelta(days=paid_on.weekday())
        totals[monday][0] += amount
        totals[monday][1] += 1
    if not totals:
        return []
    today = timezone.localdate()
    this_monday = today - datetime.timedelta(days=today.weekday())
    first, last = min(totals), max(max(totals), min(this_monday, max(totals) + datetime.timedelta(weeks=4)))
    starts = []
    cursor = last
    while cursor >= first and len(starts) < weeks:
        starts.append(cursor)
        cursor -= datetime.timedelta(weeks=1)
    starts.reverse()
    peak = max((totals[s][0] for s in starts), default=ZERO)
    return [
        WeekBar(
            start=s,
            total=totals[s][0],
            count=totals[s][1],
            height=percent(totals[s][0], peak) if peak else 0,
            is_current=s == this_monday,
        )
        for s in starts
    ]


def method_split(session: str, term: str) -> list[dict]:
    rows = {
        r["method"]: r
        for r in Payment.objects.valid()
        .for_term(session, term)
        .values("method")
        .annotate(total=Sum("amount"), count=Count("id"))
    }
    grand = sum((r["total"] for r in rows.values()), ZERO)
    return [
        {
            "label": label,
            "total": rows[value]["total"] if value in rows else ZERO,
            "count": rows[value]["count"] if value in rows else 0,
            "pct": percent(rows[value]["total"], grand) if value in rows else 0,
        }
        for value, label in Payment.Method.choices
    ]
