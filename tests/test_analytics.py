from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.policy import AccessPolicy
from apps.assessments.services import ScoreEntryService
from apps.core.analytics import TermAnalytics

pytestmark = pytest.mark.django_db


@pytest.fixture
def marked(world):
    """Basic 3 Maths: one pupil on full marks (100), one with a single test mark of 5, typed by the class teacher."""
    scheme = world["schemes"][("PRI3", "Mathematics")]
    top, low = world["pupils"]["PRI3"]
    components = list(scheme.components.all())
    data = {(top, c): Decimal(c.max_mark) for c in components}
    data[(low, components[0])] = Decimal(5)
    ScoreEntryService(scheme, world["ct"]).save(data)
    return world


def test_averages_count_complete_results_only(marked, user):
    data = TermAnalytics(AccessPolicy(user))
    maths = next(r for r in data.subject_rows if r.name == "Mathematics")
    assert (maths.classes, maths.set_up) == (3, 3)
    o = maths.outcome
    # 4 marks per pupil (3 tests + exam), 2 pupils in each of 3 classes; 4 + 1 marks are in.
    assert (o.entered, o.expected) == (5, 24)
    # The pupil with one test mark (5/10) is in progress, not an F that drags the average down.
    assert (o.scored, o.in_progress, o.possible) == (1, 1, 6)
    assert o.average == Decimal("100.0") and o.pass_rate == 100 and o.below_pass == 0
    assert [m["count"] for m in o.mix] == [1, 0, 0]
    assert not o.is_reliable  # 1 of 6 possible results


def test_reliability_needs_enough_complete_results():
    from apps.assessments.calculations import GradingScale
    from apps.core.analytics import Outcome

    def outcome(n, possible):
        return Outcome(0, 0, (Decimal(50),) * n, Decimal(40), GradingScale.default(), possible=possible)

    assert outcome(5, 10).is_reliable  # at least five, and half of what's possible
    assert not outcome(4, 4).is_reliable  # every result, but too few to compare
    assert not outcome(5, 11).is_reliable  # five is under half of eleven


def test_teaching_coverage_counts_class_teachers_for_every_subject(marked, user):
    rows = {r.name: r for r in TermAnalytics(AccessPolicy(user)).subject_rows}
    p2, p4 = marked["classes"]["PRI2"], marked["classes"]["PRI4"]
    assert rows["Mathematics"].teachers == 2 and rows["Mathematics"].uncovered == [p2]
    assert rows["English"].teachers == 1 and rows["English"].uncovered == [p2, p4]


def test_staff_rows(marked, user):
    rows = {r.email: r for r in TermAnalytics(AccessPolicy(user)).staff_rows}
    ct, mt = rows["ct@petfa.test"], rows["mt@petfa.test"]
    p3 = marked["classes"]["PRI3"]
    assert (ct.classes, ct.class_teacher_of, ct.subjects, ct.pupils) == ([p3], [p3], 2, 2)
    assert (ct.entered_term, ct.entered_recent) == (5, 5) and ct.last_entry is not None
    assert ct.status == ("warning", "Behind")  # 5 of 16 marks across Maths and English
    assert (mt.subjects, mt.status) == (1, ("error", "No marks yet"))
    assert user.email not in rows  # Admins aren't listed as teaching staff


def test_class_and_school_figures_use_pupil_averages(marked, user):
    data = TermAnalytics(AccessPolicy(user))
    p3 = next(r for r in data.class_rows if r.school_class == marked["classes"]["PRI3"])
    # One pupil has a complete subject (100); the other only has marks in progress.
    assert p3.outcome.average == Decimal("100.0") and p3.outcome.pass_rate == 100
    assert (p3.outcome.scored, p3.outcome.in_progress, p3.outcome.possible) == (1, 1, 2)
    assert (p3.subjects, p3.set_up, p3.scored, p3.staff) == (2, 2, 1, 1)  # "scored": subjects with any mark
    assert data.overview.scored == 1 and data.overview.entry_percent == round(100 * 5 / 48)


def test_findings_point_at_gaps(marked, user):
    findings = TermAnalytics(AccessPolicy(user)).findings()
    p2 = marked["classes"]["PRI2"]
    assert findings[0].tone == "error" and f"Mathematics ({p2.name})" in findings[0].detail
    assert findings[0].url == f"{p2.get_absolute_url()}#staff"
    assert any("Maths Teacher" in f.detail and f.tone == "warning" for f in findings)
    # One complete result isn't enough to call any subject the weakest.
    assert any(f.title == "Too early to compare subjects" for f in findings)
    assert not any("lowest average" in f.title for f in findings)


def test_subjects_are_compared_once_their_results_are_reliable(world, user, make_students):
    p3 = world["classes"]["PRI3"]
    pupils = world["pupils"]["PRI3"] + make_students(p3, 3, prefix="Extra")  # 5 in Basic 3
    for subject, mark_share in (("Mathematics", 1), ("English", Decimal("0.3"))):
        scheme = world["schemes"][("PRI3", subject)]
        data = {(p, c): Decimal(c.max_mark) * mark_share for p in pupils for c in scheme.components.all()}
        ScoreEntryService(scheme, user).save(data)
    # Each subject: 5 complete results of 9 possible (5 + 2 + 2 pupils), so both can be compared.
    findings = {f.icon: f for f in TermAnalytics(AccessPolicy(user)).findings()}
    low, high = findings["bi-graph-down-arrow"], findings["bi-graph-up-arrow"]
    assert low.title.startswith("English has the lowest average: 30.0 (F)") and low.tone == "warning"
    assert high.title.startswith("Mathematics has the highest average: 100.0 (A)")
    assert "of 5 complete results" in low.detail and "pass mark of 40," in low.detail


def test_staff_only_see_their_own_scope(marked):
    data = TermAnalytics(AccessPolicy(marked["mt"]))  # Maths in Basic 4 only
    assert [r.name for r in data.subject_rows] == ["Mathematics"]
    assert data.subject_rows[0].classes == 1 and data.staff_rows == [] and data.subject_rows[0].uncovered == []
    assert data.overview.expected == 2 * 4 and data.overview.entered == 0


def test_analytics_page_is_admin_only_and_linked_for_admins(client, marked, user):
    client.force_login(marked["ct"])
    assert client.get(reverse("analytics")).status_code == 403
    assert reverse("analytics") not in client.get(reverse("dashboard")).content.decode()
    client.force_login(user)
    html = client.get(reverse("analytics")).content.decode()
    assert "Key findings" in html and "Maths Teacher" in html and "No marks yet" in html
    assert reverse("analytics") in client.get(reverse("dashboard")).content.decode()


def test_dashboard_puts_action_required_first(client, marked, user):
    client.force_login(user)
    html = client.get(reverse("dashboard")).content.decode()
    assert html.index("Action required") < html.index("Key figures this term") < html.index("Progress by class")
    assert "Term average" in html and "Below the pass mark" in html
