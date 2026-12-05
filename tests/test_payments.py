"""School fees: fees per class and term, cash payments, balances, arrears, the pages and who may use them."""

import datetime
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.capabilities import Capability
from apps.accounts.models import AuditEvent
from apps.accounts.services import CapabilityService
from apps.core.calendar import current_session, current_term
from apps.core.terms import FIRST, SECOND, THIRD
from apps.payments.models import Payment, TermFee
from apps.payments.services import (
    NO_FEE,
    PAID,
    PART,
    UNPAID,
    BalanceReport,
    FeeService,
    PaymentService,
    previous_term,
    statement,
    term_key,
)
from apps.students.models import Enrollment

pytestmark = pytest.mark.django_db

YESTERDAY = timezone.localdate() - datetime.timedelta(days=1)


@pytest.fixture
def term():
    return current_session(), current_term()


@pytest.fixture
def pupils(primary2, make_students):
    return make_students(primary2, 3, prefix="Kabiru")


@pytest.fixture
def fee(primary2, term):
    return TermFee.objects.create(school_class=primary2, academic_year=term[0], term=term[1], amount=Decimal(10000))


def pay(student, term, amount, actor=None):
    return PaymentService(actor).record(student, term[0], term[1], Decimal(amount), YESTERDAY)


def backdate(student, session, term_code):
    """Make a pupil look registered in an earlier term, so earlier fees apply to them."""
    year = int(session[:4])
    month = {FIRST: 10, SECOND: 2, THIRD: 6}[term_code]
    when = datetime.datetime(year + (0 if term_code == FIRST else 1), month, 1, tzinfo=datetime.UTC)
    type(student).objects.filter(pk=student.pk).update(created_at=when)
    student.refresh_from_db()


# ----- Services -----


def test_partial_then_full_payment(pupils, fee, term, user):
    kabiru = pupils[0]
    first = pay(kabiru, term, 2000, user)
    row = BalanceReport(*term).row_for(kabiru)
    assert (row.fee, row.paid, row.balance, row.status) == (Decimal(10000), Decimal(2000), Decimal(8000), PART)
    assert first.receipt_number.startswith(f"RCT/{term[0][:4]}/")
    assert first.school_class == fee.school_class
    pay(kabiru, term, 8000, user)
    row = BalanceReport(*term).row_for(kabiru)
    assert (row.balance, row.status) == (0, PAID)
    assert AuditEvent.objects.filter(action="payment.recorded").count() == 2


def test_overpayment_and_paid_in_full_are_refused(pupils, fee, term):
    with pytest.raises(ValidationError, match="more than the balance"):
        pay(pupils[0], term, 10001)
    pay(pupils[0], term, 10000)
    with pytest.raises(ValidationError, match="already paid the full fee"):
        pay(pupils[0], term, 1)


def test_payment_refused_without_fee_or_class(pupils, term, primary2):
    with pytest.raises(ValidationError, match="No fee is set"):
        pay(pupils[0], term, 100)
    other_session = f"{int(term[0][:4]) - 5}/{int(term[0][:4]) - 4}"
    with pytest.raises(ValidationError, match="wasn't in any class"):
        PaymentService().record(pupils[0], other_session, FIRST, Decimal(100), YESTERDAY)


def test_future_dates_and_zero_amounts_refused(pupils, fee, term):
    with pytest.raises(ValidationError):
        PaymentService().record(pupils[0], *term, Decimal(100), timezone.localdate() + datetime.timedelta(days=1))
    with pytest.raises(ValidationError):
        pay(pupils[0], term, 0)


def test_receipt_numbers_are_sequential(pupils, fee, term):
    numbers = [pay(p, term, 1000).receipt_number for p in pupils]
    tails = [int(n.rsplit("/", 1)[1]) for n in numbers]
    assert tails == [1, 2, 3]


def test_changing_the_fee_updates_balances(pupils, fee, term, user):
    pay(pupils[0], term, 4000)
    FeeService(user).save(*term, {fee.school_class: Decimal(12000)})
    assert BalanceReport(*term).row_for(pupils[0]).balance == Decimal(8000)
    assert AuditEvent.objects.filter(action="fees.updated").exists()


def test_fee_with_payments_cannot_be_removed(pupils, fee, term, user):
    pay(pupils[0], term, 1000)
    with pytest.raises(ValidationError, match="already has payments"):
        FeeService(user).save(*term, {fee.school_class: None})
    assert TermFee.objects.filter(pk=fee.pk).exists()


def test_void_removes_payment_from_totals(pupils, fee, term, user):
    payment = pay(pupils[0], term, 3000)
    PaymentService(user).void(payment, "Wrong pupil")
    row = BalanceReport(*term).row_for(pupils[0])
    assert (row.paid, row.status) == (0, UNPAID)
    assert Payment.objects.filter(pk=payment.pk).exists()  # kept on record
    with pytest.raises(ValidationError):
        PaymentService(user).void(payment, "again")
    assert AuditEvent.objects.filter(action="payment.voided").exists()


def test_summary_and_by_class(pupils, fee, term, primary2, primary3, make_students):
    make_students(primary3, 2)  # no fee for Basic 3
    pay(pupils[0], term, 10000)
    pay(pupils[1], term, 2500)
    report = BalanceReport(*term)
    s = report.summary
    assert (s.expected, s.collected, s.outstanding) == (Decimal(30000), Decimal(12500), Decimal(17500))
    assert s.counts == {PAID: 1, PART: 1, UNPAID: 1, NO_FEE: 2}
    assert s.rate == 42 and s.owing == 2 and s.billed == 3
    rows = {r.school_class.code: r for r in report.by_class([primary2, primary3])}
    assert rows["PRI2"].summary.collected == Decimal(12500)
    assert rows["PRI3"].fee is None and rows["PRI3"].summary.pupils == 2


def test_arrears_from_earlier_terms(pupils, primary2, term):
    session, now = term
    prev_session, prev_term = previous_term(session, now)
    kabiru = pupils[0]
    backdate(kabiru, prev_session, prev_term)
    if prev_session != session:
        Enrollment.objects.create(student=kabiru, school_class=primary2, academic_year=prev_session)
    TermFee.objects.create(school_class=primary2, academic_year=prev_session, term=prev_term, amount=Decimal(9000))
    TermFee.objects.create(school_class=primary2, academic_year=session, term=now, amount=Decimal(10000))
    PaymentService().record(kabiru, prev_session, prev_term, Decimal(4000), YESTERDAY)
    row = BalanceReport(session, now).row_for(kabiru)
    assert row.arrears == Decimal(5000)
    assert row.total_owing == Decimal(15000)
    # A pupil registered this term isn't charged for last term.
    assert BalanceReport(session, now).row_for(pupils[1]).arrears == 0
    terms = statement(kabiru)
    assert [(t.session, t.term) for t in terms] == [(session, now), (prev_session, prev_term)]
    assert terms[1].balance == Decimal(5000)


def test_pupils_who_left_are_not_billed(pupils, fee, term):
    gone = pupils[2]
    gone.active = False
    gone.save()
    ids = {r.student.id for r in BalanceReport(*term).rows}
    assert gone.id not in ids and pupils[0].id in ids


def test_suggested_fees_come_from_the_previous_term(primary2, term):
    prev = previous_term(*term)
    TermFee.objects.create(school_class=primary2, academic_year=prev[0], term=prev[1], amount=Decimal(7000))
    amounts, label = FeeService.suggested(*term)
    assert amounts == {primary2.id: Decimal(7000)}
    assert prev[0] in label
    assert term_key("2026/2027", FIRST) < term_key("2026/2027", SECOND) < term_key("2027/2028", FIRST)


# ----- Pages -----


def test_admin_end_to_end(auth_client, pupils, primary2, term):
    session, now = term
    response = auth_client.post(
        reverse("payments:fees"), {"session": session, "term": now, f"fee_{primary2.uuid.hex}": "10,000"}
    )
    assert response.status_code == 302
    assert TermFee.objects.get(school_class=primary2, academic_year=session, term=now).amount == 10000

    kabiru = pupils[0]
    response = auth_client.post(
        reverse("payments:record"),
        {
            "student": kabiru.uuid,
            "session": session,
            "term": now,
            "amount": "2000",
            "paid_on": YESTERDAY.isoformat(),
            "method": "CASH",
            "note": "Brought by his mother",
        },
    )
    payment = Payment.objects.get()
    assert response.status_code == 302 and str(payment.uuid) in response.url
    receipt = auth_client.get(response.url)
    assert b"8,000" in receipt.content and payment.receipt_number.encode() in receipt.content

    owing = auth_client.get(reverse("payments:students"), {"session": session, "term": now, "status": "owing"})
    assert owing.status_code == 200 and kabiru.full_name.encode() in owing.content
    paid_only = auth_client.get(reverse("payments:students"), {"session": session, "term": now, "status": "paid"})
    assert kabiru.full_name.encode() not in paid_only.content

    overview = auth_client.get(reverse("payments:overview"), {"session": session, "term": now})
    assert overview.status_code == 200
    assert overview.context["summary"].collected == Decimal(2000)

    statement_page = auth_client.get(reverse("payments:statement", args=[kabiru.uuid]))
    assert payment.receipt_number.encode() in statement_page.content


def test_record_form_shows_errors_for_overpayment(auth_client, pupils, fee, term):
    response = auth_client.post(
        reverse("payments:record"),
        {
            "student": pupils[0].uuid,
            "session": term[0],
            "term": term[1],
            "amount": "50000",
            "paid_on": YESTERDAY.isoformat(),
            "method": "CASH",
        },
    )
    assert response.status_code == 200
    assert "more than the balance" in str(response.context["form"].errors)
    assert not Payment.objects.exists()


def test_void_through_the_page(auth_client, pupils, fee, term):
    payment = pay(pupils[0], term, 1000)
    response = auth_client.post(reverse("payments:void", args=[payment.uuid]), {"reason": "Typed twice"})
    assert response.status_code == 302
    payment.refresh_from_db()
    assert payment.is_void and payment.void_reason == "Typed twice"


def test_htmx_partials(auth_client, pupils, fee, term):
    lookup = auth_client.get(reverse("payments:lookup"), {"q": "Kabiru"})
    assert pupils[0].full_name.encode() in lookup.content
    card = auth_client.get(
        reverse("payments:balance"), {"student": pupils[0].uuid, "session": term[0], "term": term[1]}
    )
    assert card.status_code == 200 and b"10,000" in card.content
    empty = auth_client.get(reverse("payments:balance"), {"student": "not-a-uuid"})
    assert empty.status_code == 200


def test_csv_exports_only_filtered_rows(auth_client, pupils, fee, term):
    pay(pupils[0], term, 10000)
    response = auth_client.get(
        reverse("payments:students"), {"session": term[0], "term": term[1], "status": "paid", "format": "csv"}
    )
    body = response.content.decode("utf-8-sig")
    assert response["Content-Type"].startswith("text/csv")
    assert pupils[0].student_id in body and pupils[1].student_id not in body
    log = auth_client.get(reverse("payments:log"), {"q": pupils[0].student_id, "format": "csv"}).content.decode()
    assert "RCT/" in log


def test_log_search_and_filters(auth_client, pupils, fee, term):
    first = pay(pupils[0], term, 1000)
    second = pay(pupils[1], term, 2000)
    by_receipt = auth_client.get(reverse("payments:log"), {"q": second.receipt_number})
    assert list(by_receipt.context["page"].object_list) == [second]
    PaymentService().void(first, "mistake")
    hidden = auth_client.get(reverse("payments:log"))
    assert first not in hidden.context["page"].object_list
    shown = auth_client.get(reverse("payments:log"), {"show_void": "on"})
    assert first in shown.context["page"].object_list
    bad = auth_client.get(reverse("payments:log"), {"date_from": "2026-05-01", "date_to": "2026-01-01"})
    assert bad.status_code == 200 and bad.context["form"].errors


def test_balances_sort(auth_client, pupils, fee, term):
    pay(pupils[1], term, 9000)
    response = auth_client.get(reverse("payments:students"), {"session": term[0], "term": term[1], "sort": "paid"})
    assert response.context["page"].object_list[0].student == pupils[1]


def test_staff_need_the_permission(client, world, term):
    client.force_login(world["ct"])
    for name in ("payments:overview", "payments:students", "payments:log", "payments:record"):
        assert client.get(reverse(name)).status_code == 403
    CapabilityService(None).set(Capability.RECORD_PAYMENTS, True)
    for name in ("payments:overview", "payments:students", "payments:log", "payments:record"):
        assert client.get(reverse(name)).status_code == 200, name
    # Admin-only even with the permission: fees and voiding.
    assert client.get(reverse("payments:fees")).status_code == 403
    pupil = world["pupils"]["PRI2"][0]  # outside the teacher's classes: payments are school-wide
    TermFee.objects.create(school_class=pupil.school_class, academic_year=term[0], term=term[1], amount=5000)
    payment = pay(pupil, term, 500)
    assert client.get(reverse("payments:statement", args=[pupil.uuid])).status_code == 200
    assert client.post(reverse("payments:void", args=[payment.uuid]), {"reason": "x"}).status_code == 403


def test_receipts_in_global_search_need_the_permission(client, world, term):
    pupil = world["pupils"]["PRI3"][0]
    TermFee.objects.create(school_class=pupil.school_class, academic_year=term[0], term=term[1], amount=5000)
    payment = pay(pupil, term, 500)
    client.force_login(world["ct"])
    headers = {"HX-Request": "true"}
    assert (
        "Receipt ·".encode()
        not in client.get(reverse("search"), {"q": payment.receipt_number}, headers=headers).content
    )
    CapabilityService(None).set(Capability.RECORD_PAYMENTS, True)
    assert "Receipt ·".encode() in client.get(reverse("search"), {"q": payment.receipt_number}, headers=headers).content


def test_profile_and_dashboard_show_fees_only_with_permission(auth_client, client, world, term):
    pupil = world["pupils"]["PRI3"][0]
    TermFee.objects.create(school_class=pupil.school_class, academic_year=term[0], term=term[1], amount=5000)
    assert b"School fees" in auth_client.get(pupil.get_absolute_url()).content
    assert b"School fees this term" in auth_client.get(reverse("dashboard")).content
    client.force_login(world["ct"])
    assert b"School fees" not in client.get(pupil.get_absolute_url()).content
    assert b"School fees this term" not in client.get(reverse("dashboard")).content


@pytest.mark.parametrize("size", [1, 25])
def test_payment_pages_have_flat_query_counts(
    auth_client, primary2, make_students, term, size, django_assert_max_num_queries
):
    TermFee.objects.create(school_class=primary2, academic_year=term[0], term=term[1], amount=5000)
    for s in make_students(primary2, size, prefix="Bulk"):
        pay(s, term, 1000)
    for url, limit in {
        reverse("payments:overview"): 22,
        reverse("payments:students"): 14,
        reverse("payments:log"): 14,
    }.items():
        with django_assert_max_num_queries(limit):
            assert auth_client.get(url).status_code == 200, url
