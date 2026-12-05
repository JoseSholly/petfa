"""School fees and payments. Everyone with the Record payments ability works school-wide (a bursar
isn't tied to a class), but only sees names, classes, fees and payments, never results.
Only Admins set fees, edit the receipt note and void payments."""

import csv
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.academics.models import SchoolClass
from apps.accounts.capabilities import Capability
from apps.accounts.decorators import admin_required, capability_required
from apps.core.calendar import current_session, current_term
from apps.core.models import SchoolSettings
from apps.core.preferences import get_prefs, remember
from apps.core.templatetags.ui import naira
from apps.core.terms import TERM_CHOICES
from apps.students.models import Student

from .forms import BalanceFilterForm, PaymentForm, PaymentLogFilterForm, ReceiptNoteForm, TermPickerForm, VoidForm
from .models import Payment
from .services import (
    NO_FEE,
    PAID,
    PART,
    UNPAID,
    ZERO,
    BalanceReport,
    FeeService,
    PaymentService,
    method_split,
    percent,
    previous_term,
    statement,
    term_key,
    term_label,
    weekly_collections,
)

PER_PAGE = 50
TERMS = dict(TERM_CHOICES)
RECORD = Capability.RECORD_PAYMENTS


def _picker(request, form_class=TermPickerForm):
    """The session/term/class picker. Defaults to the last-used (or current) session and term."""
    prefs = get_prefs(request)
    data = request.GET.copy()
    data.setdefault("session", prefs["academic_year"])
    data.setdefault("term", prefs["term"])
    form = form_class(data, current_session=current_session())
    if form.is_valid():
        session, term = form.cleaned_data["session"], form.cleaned_data["term"]
        school_class = form.cleaned_data.get("school_class")
        remember(request, academic_year=session, term=term)
    else:
        session, term, school_class = current_session(), current_term(), None
        form = form_class({"session": session, "term": term}, current_session=session)
        form.is_valid()
    return form, session, term, school_class


def _active_classes():
    return list(SchoolClass.objects.filter(active=True).order_by("level_order"))


# ----- Analytics -----


@capability_required(RECORD)
def overview(request):
    form, session, term, school_class = _picker(request)
    report = BalanceReport(session, term, school_class)
    summary = report.summary
    classes = [school_class] if school_class else _active_classes()
    class_rows = report.by_class(classes)
    prev_session, prev_term = previous_term(session, term)
    previous = BalanceReport(prev_session, prev_term, school_class).summary
    recent = Payment.objects.valid().for_term(session, term).select_related("student", "school_class")
    if school_class:
        recent = recent.filter(school_class=school_class)
    debtors = sorted(
        (r for r in report.rows if r.total_owing > 0), key=lambda r: (-r.total_owing, r.student.last_name)
    )[:8]
    no_fee = [r.school_class for r in class_rows if r.fee is None and r.summary.pupils]
    findings = []
    if no_fee:
        findings.append(
            {
                "tone": "warn",
                "text": f"{len(no_fee)} class{'es' if len(no_fee) != 1 else ''} with pupils "
                f"{'have' if len(no_fee) != 1 else 'has'} no fee set for this term: "
                + ", ".join(c.name for c in no_fee[:5])
                + ("…" if len(no_fee) > 5 else ""),
            }
        )
    billed = [r for r in class_rows if r.fee is not None and r.summary.billed]
    if len(billed) > 1:
        low = min(billed, key=lambda r: r.summary.rate)
        high = max(billed, key=lambda r: r.summary.rate)
        if low.summary.rate < high.summary.rate:
            findings.append(
                {
                    "tone": "info",
                    "text": f"{low.school_class.name} has collected the least so far ({low.summary.rate}%); "
                    f"{high.school_class.name} the most ({high.summary.rate}%).",
                }
            )
    if summary.counts[UNPAID]:
        findings.append(
            {
                "tone": "warn",
                "text": f"{summary.counts[UNPAID]} pupil{'s have' if summary.counts[UNPAID] != 1 else ' has'} "
                "paid nothing yet this term.",
            }
        )
    if summary.arrears:
        findings.append(
            {"tone": "info", "text": f"₦{summary.arrears:,.0f} is still owed from earlier terms (arrears)."}
        )
    weeks = weekly_collections(session, term)
    change = None
    if previous.expected and summary.expected:
        change = summary.rate - previous.rate
    query = urlencode(
        {"session": session, "term": term, **({"school_class": school_class.uuid} if school_class else {})}
    )
    return render(
        request,
        "payments/overview.html",
        {
            "form": form,
            "session": session,
            "term": term,
            "label": term_label(session, term),
            "school_class": school_class,
            "summary": summary,
            "mix": summary.status_mix(),
            "class_rows": class_rows,
            "previous": previous,
            "previous_label": term_label(prev_session, prev_term),
            "rate_change": change,
            "weeks": weeks,
            "weeks_total": sum((w.total for w in weeks), ZERO),
            "methods": method_split(session, term),
            "recent": recent[:8],
            "debtors": debtors,
            "findings": findings,
            "query": query,
            "filtered": bool(school_class),
        },
    )


# ----- Balances list -----

BALANCE_SORTS = {
    "name": (lambda r: (r.student.last_name.lower(), r.student.first_name.lower()), False),
    "class": (lambda r: (r.school_class.level_order, r.student.last_name.lower()), False),
    "fee": (lambda r: (r.fee is None, r.fee or 0), True),
    "paid": (lambda r: r.paid, True),
    "balance": (lambda r: r.balance, True),
    "arrears": (lambda r: r.arrears, True),
}
STATUS_MATCH = {
    "owing": {PART, UNPAID},
    "unpaid": {UNPAID},
    "part": {PART},
    "paid": {PAID},
    "no_fee": {NO_FEE},
}


@capability_required(RECORD)
def student_balances(request):
    form, session, term, school_class = _picker(request, BalanceFilterForm)
    data = form.cleaned_data if form.is_valid() else {}
    q, status, arrears_only = data.get("q", ""), data.get("status") or "all", data.get("arrears", False)
    report = BalanceReport(session, term, school_class)
    rows = report.rows
    if q:
        matching = set(Student.objects.search(q).values_list("id", flat=True))
        rows = [r for r in rows if r.student.id in matching]
    if arrears_only:
        rows = [r for r in rows if r.arrears > 0]
    # Counts for the status chips: everything the other filters left, before the status filter.
    chip_counts = {key: sum(1 for r in rows if r.status in match) for key, match in STATUS_MATCH.items()}
    chip_counts["all"] = len(rows)
    if status in STATUS_MATCH:
        rows = [r for r in rows if r.status in STATUS_MATCH[status]]
    if arrears_only:
        rows = [r for r in rows if r.arrears > 0]
    sort = request.GET.get("sort")
    sort = sort if sort in BALANCE_SORTS else "class"
    key, descending = BALANCE_SORTS[sort]
    rows = sorted(rows, key=key, reverse=descending)

    totals = {
        "fee": sum((r.fee or ZERO for r in rows), ZERO),
        "paid": sum((r.paid for r in rows), ZERO),
        "balance": sum((r.balance for r in rows), ZERO),
        "arrears": sum((r.arrears for r in rows), ZERO),
    }
    if request.GET.get("format") == "csv":
        return _balances_csv(rows, session, term)

    query = request.GET.copy()
    for name in ("page", "sort", "format"):
        query.pop(name, None)
    query.setdefault("session", session)
    query.setdefault("term", term)
    page = Paginator(rows, PER_PAGE).get_page(request.GET.get("page"))
    chip_query = query.copy()
    chip_query.pop("status", None)
    chips = [
        {"key": key, "label": label, "count": chip_counts[key], "url": f"?{chip_query.urlencode()}&status={key}"}
        for key, label in (
            ("all", "Everyone"),
            ("owing", "Owing"),
            ("unpaid", "Not paid"),
            ("part", "Part-paid"),
            ("paid", "Paid"),
        )
    ]
    sort_links = {k: f"?{query.urlencode()}&sort={k}" for k in BALANCE_SORTS}
    return render(
        request,
        "payments/students.html",
        {
            "form": form,
            "page": page,
            "rows_count": len(rows),
            "totals": totals,
            "label": term_label(session, term),
            "session": session,
            "term": term,
            "sort": sort,
            "sort_dir": "descending" if descending else "ascending",
            "sort_links": sort_links,
            "querystring": f"{query.urlencode()}&sort={sort}",
            "csv_url": f"?{query.urlencode()}&sort={sort}&format=csv",
            "filtered": bool(q or school_class or status != "all" or arrears_only),
            "filters_open": bool(q or school_class or arrears_only),
            "status": status,
            "chips": chips,
        },
    )


def _csv_response(filename: str):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("﻿")  # so Excel reads the ₦ and names correctly
    return response


def _balances_csv(rows, session, term):
    response = _csv_response(f"fee-balances-{session.replace('/', '-')}-{term.lower()}.csv")
    writer = csv.writer(response)
    writer.writerow(["Student ID", "Pupil", "Class", "Fee", "Paid", "Balance", "Arrears", "Status", "Last payment"])
    for r in rows:
        writer.writerow(
            [
                r.student.student_id,
                r.student.full_name,
                r.school_class.name,
                "" if r.fee is None else r.fee,
                r.paid,
                r.balance,
                r.arrears,
                r.status_label,
                r.last_paid_on or "",
            ]
        )
    return response


# ----- Payments log -----


@capability_required(RECORD)
def payment_log(request):
    form = PaymentLogFilterForm(request.GET or None)
    payments = Payment.objects.select_related("student", "school_class", "recorded_by")
    filtered = False
    show_void = False
    if form.is_bound and form.is_valid():
        data = form.cleaned_data
        show_void = data["show_void"]
        if data["q"]:
            q = data["q"].strip()
            payments = payments.filter(
                Q(receipt_number__icontains=q) | Q(student__in=Student.objects.search(q).values("id"))
            )
        if data["session"]:
            payments = payments.filter(academic_year=data["session"])
        if data["term"]:
            payments = payments.filter(term=data["term"])
        if data["school_class"]:
            payments = payments.filter(school_class=data["school_class"])
        if data["method"]:
            payments = payments.filter(method=data["method"])
        if data["date_from"]:
            payments = payments.filter(paid_on__gte=data["date_from"])
        if data["date_to"]:
            payments = payments.filter(paid_on__lte=data["date_to"])
        filtered = any(v for k, v in data.items())
    if not show_void:
        payments = payments.valid()
    if request.GET.get("format") == "csv":
        return _log_csv(payments)
    totals = payments.filter(voided_at__isnull=True).aggregate(total=Sum("amount"), count=Count("id"))
    today = timezone.localdate()
    today_total = Payment.objects.valid().filter(paid_on=today).aggregate(total=Sum("amount"), count=Count("id"))
    page = Paginator(payments, PER_PAGE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    query.pop("format", None)
    return render(
        request,
        "payments/log.html",
        {
            "form": form,
            "page": page,
            "total": totals["total"] or ZERO,
            "count": totals["count"],
            "today_total": today_total["total"] or ZERO,
            "today_count": today_total["count"],
            "querystring": query.urlencode(),
            "csv_url": f"?{query.urlencode()}&format=csv" if query else "?format=csv",
            "filtered": filtered,
        },
    )


def _log_csv(payments):
    response = _csv_response(f"payments-{timezone.localdate():%Y-%m-%d}.csv")
    writer = csv.writer(response)
    writer.writerow(
        [
            "Receipt",
            "Date",
            "Student ID",
            "Pupil",
            "Class",
            "Session",
            "Term",
            "Amount",
            "Method",
            "Recorded by",
            "Note",
            "Voided",
        ]
    )
    for p in payments:
        writer.writerow(
            [
                p.receipt_number,
                p.paid_on,
                p.student.student_id,
                p.student.full_name,
                p.school_class.name,
                p.academic_year,
                TERMS[p.term],
                p.amount,
                p.get_method_display(),
                p.recorded_by.get_full_name() if p.recorded_by else "",
                p.note,
                f"Voided: {p.void_reason}" if p.is_void else "",
            ]
        )
    return response


# ----- Recording a payment -----


@capability_required(RECORD)
def record_payment(request):
    prefs = get_prefs(request)
    session_now = current_session()
    student = None
    if request.method == "POST":
        form = PaymentForm(request.POST, current_session=session_now)
        if form.is_valid():
            data = form.cleaned_data
            student = data["student"]
            try:
                payment = PaymentService(request.user).record(
                    student,
                    data["session"],
                    data["term"],
                    data["amount"],
                    data["paid_on"],
                    data["method"],
                    data["note"],
                )
            except ValidationError as exc:
                if hasattr(exc, "error_dict"):
                    for name, errors in exc.message_dict.items():
                        form.add_error(name if name in form.fields else None, errors)
                else:
                    form.add_error(None, exc)
            else:
                remember(request, academic_year=data["session"], term=data["term"])
                messages.success(
                    request,
                    f"{naira(payment.amount)} recorded for {student.full_name}. Receipt {payment.receipt_number}.",
                )
                return redirect(reverse("payments:receipt", args=[payment.uuid]) + "?new=1")
        else:
            student = form.cleaned_data.get("student") if hasattr(form, "cleaned_data") else None
    else:
        initial = {
            "session": request.GET.get("session") or prefs["academic_year"],
            "term": request.GET.get("term") if request.GET.get("term") in TERMS else prefs["term"],
            "paid_on": timezone.localdate(),
        }
        chosen = request.GET.get("student")
        if chosen:
            student = Student.objects.with_class().filter(uuid=chosen).first() if _is_uuid(chosen) else None
            if student:
                initial["student"] = student.uuid
        form = PaymentForm(initial=initial, current_session=session_now)
    return render(request, "payments/record.html", {"form": form, "student": student})


def _is_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


@capability_required(RECORD)
@require_GET
def student_lookup(request):
    q = request.GET.get("q", "").strip()
    results = []
    if len(q) >= 2:
        results = list(
            Student.objects.with_class()
            .filter(Q(active=True) | ~Q(graduated_session=""))
            .search(q)
            .order_by("last_name", "first_name")[:8]
        )
    return render(request, "payments/_lookup.html", {"results": results, "q": q})


@capability_required(RECORD)
@require_GET
def balance_card(request):
    chosen = request.GET.get("student", "")
    session = request.GET.get("session", "")
    term = request.GET.get("term", "")
    student = Student.objects.with_class().filter(uuid=chosen).first() if _is_uuid(chosen) else None
    context = {"student": student}
    if student and term in TERMS and session[:4].isdigit():
        school_class, fee, paid = PaymentService.balance(student, session, term)
        row = BalanceReport(session, term, student=student).row_for(student)
        context.update(
            {
                "label": term_label(session, term),
                "school_class": school_class,
                "fee": fee,
                "paid": paid,
                "balance": max(ZERO, (fee or ZERO) - paid),
                "half": ((fee or ZERO) - paid) / 2 if fee else ZERO,
                "arrears": row.arrears if row else ZERO,
                "paid_pct": min(100, percent(paid, fee)) if fee else 0,
            }
        )
    return render(request, "payments/_balance.html", context)


# ----- One pupil -----


@capability_required(RECORD)
def student_statement(request, uuid):
    student = get_object_or_404(Student.objects.with_class(), uuid=uuid)
    now = (current_session(), current_term())
    terms = statement(student, up_to=now)
    current = next((t for t in terms if (t.session, t.term) == now), None)
    earlier = [t for t in terms if term_key(t.session, t.term) < term_key(*now)]
    return render(
        request,
        "payments/statement.html",
        {
            "student": student,
            "terms": terms,
            "current": current,
            "current_label": term_label(*now),
            "arrears": sum((t.balance for t in earlier if t.fee is not None), ZERO),
            "total_paid": sum((t.paid for t in terms), ZERO),
            "void_form": VoidForm() if request.access.is_admin else None,
        },
    )


@capability_required(RECORD)
def receipt(request, uuid):
    payment = get_object_or_404(
        Payment.objects.select_related("student", "school_class", "recorded_by", "voided_by"), uuid=uuid
    )
    _, fee, _ = PaymentService.balance(payment.student, payment.academic_year, payment.term)
    paid_to_date = (
        Payment.objects.valid()
        .filter(student=payment.student, academic_year=payment.academic_year, term=payment.term)
        .filter(Q(created_at__lte=payment.created_at))
        .aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    return render(
        request,
        "payments/receipt.html",
        {
            "payment": payment,
            "fee": fee,
            "paid_to_date": paid_to_date,
            "balance_after": max(ZERO, (fee or ZERO) - paid_to_date),
            "label": term_label(payment.academic_year, payment.term),
            "school": SchoolSettings.load(),
            "just_recorded": request.GET.get("new") == "1",
            "void_form": VoidForm() if request.access.is_admin and not payment.is_void else None,
        },
    )


@admin_required
@require_POST
def void_payment(request, uuid):
    payment = get_object_or_404(Payment.objects.select_related("student"), uuid=uuid)
    form = VoidForm(request.POST)
    if form.is_valid():
        try:
            PaymentService(request.user).void(payment, form.cleaned_data["reason"])
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request, f"Receipt {payment.receipt_number} voided. It no longer counts towards the balance."
            )
    else:
        messages.error(request, "Give a reason for voiding this payment.")
    return redirect("payments:receipt", uuid=payment.uuid)


# ----- Fees (Settings → Fees) -----


def _parse_amount(raw: str) -> Decimal | None:
    raw = (raw or "").replace(",", "").replace("₦", "").strip()
    if not raw:
        return None
    value = Decimal(raw)
    if value < 0 or value != value.quantize(Decimal("0.01")) or value >= Decimal("10000000000"):
        raise InvalidOperation
    return value


@admin_required
def fees(request):
    form, session, term, _ = _picker(request) if request.method == "GET" else (None, None, None, None)
    if request.method == "POST":
        form = TermPickerForm(request.POST, current_session=current_session())
        if not form.is_valid():
            return redirect("payments:fees")
        session, term = form.cleaned_data["session"], form.cleaned_data["term"]
    classes = _active_classes()
    service = FeeService(request.user)
    current = service.fees_for(session, term)
    suggested, suggested_label = ({}, "") if current else service.suggested(session, term)
    school = SchoolSettings.load()
    note_form = ReceiptNoteForm(initial={"receipt_footer": school.receipt_footer})
    errors = {}
    values = {c.id: (current[c.id].amount if c.id in current else suggested.get(c.id)) for c in classes}

    if request.method == "POST" and request.POST.get("action") == "note":
        note_form = ReceiptNoteForm(request.POST)
        if note_form.is_valid():
            school.receipt_footer = note_form.cleaned_data["receipt_footer"]
            school.save(update_fields=["receipt_footer", "updated_at"])
            messages.success(request, "Receipt note saved.")
            return redirect(f"{reverse('payments:fees')}?session={session}&term={term}")
    elif request.method == "POST":
        amounts = {}
        for c in classes:
            raw = request.POST.get(f"fee_{c.uuid.hex}", "")
            try:
                amounts[c] = _parse_amount(raw)
            except (InvalidOperation, ValueError):
                errors[c.id] = "Enter an amount in naira, e.g. 15000."
            values[c.id] = raw
        if not errors:
            try:
                changes = service.save(session, term, amounts)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                if changes:
                    messages.success(
                        request,
                        f"Fees for {term_label(session, term)} saved ({len(changes)} class"
                        f"{'es' if len(changes) != 1 else ''} changed). Balances are updated.",
                    )
                else:
                    messages.info(request, "No fees changed.")
                return redirect(f"{reverse('payments:fees')}?session={session}&term={term}")

    # Fee history: the last few terms that have fees, one column each.
    history_terms = sorted(
        {(f.academic_year, f.term) for f in FeeService.all_fees()}, key=lambda st: term_key(*st), reverse=True
    )[:4]
    history = FeeService.table(classes, history_terms)
    paid_classes = set(Payment.objects.for_term(session, term).values_list("school_class_id", flat=True).distinct())
    return render(
        request,
        "payments/fees.html",
        {
            "form": form,
            "session": session,
            "term": term,
            "label": term_label(session, term),
            "rows": [
                {
                    "school_class": c,
                    "name": f"fee_{c.uuid.hex}",
                    "value": "" if values[c.id] is None else _plain(values[c.id]),
                    "saved": current.get(c.id),
                    "error": errors.get(c.id),
                    "has_payments": c.id in paid_classes,
                }
                for c in classes
            ],
            "is_new_term": not current,
            "suggested_label": suggested_label,
            "has_errors": bool(errors),
            "total_set": sum(1 for c in classes if c.id in current),
            "history_terms": [
                {"term": TERMS[t].removesuffix(" Term"), "session": f"{y[2:4]}/{y[7:9]}", "label": term_label(y, t)}
                for y, t in history_terms
            ],
            "history": history,
            "note_form": note_form,
            "settings_tab": "fees",
        },
    )


def _plain(value) -> str:
    """15000.00 -> '15000', 1500.50 -> '1500.50'; text is returned as typed."""
    if isinstance(value, Decimal):
        return f"{value:f}".removesuffix(".00")
    return str(value)
