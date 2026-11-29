from decimal import Decimal

import pytest

from apps.assessments.calculations import AssessmentCalculator, GradingScale

calc = AssessmentCalculator()


@pytest.mark.parametrize("tests, exam", [([15, 10, 5], 70), ([10, 10, 10], 70), ([40, 45], 15), ([1], 99)])
def test_exam_takes_the_remainder(tests, exam):
    assert calc.exam_max(tests) == exam
    assert calc.validate_test_maxes(tests) == []


@pytest.mark.parametrize("tests", [[50, 50], [60, 50], [0, 10], [-5, 10], [], list(range(1, 12))])
def test_invalid_configurations_are_rejected(tests):
    assert calc.validate_test_maxes(tests)


def test_tests_using_all_marks_message():
    errors = calc.validate_test_maxes([50, 50])
    assert any("examination" in e for e in errors)


def test_total_is_plain_sum_ignoring_blanks():
    assert calc.total_score([Decimal(8), Decimal(7), Decimal(9), Decimal(56)]) == Decimal(80)
    assert calc.total_score([Decimal("7.5"), None]) == Decimal("7.5")
    assert calc.total_score([]) == 0


@pytest.mark.parametrize(
    "total, grade",
    [
        (100, "A"),
        (70, "A"),
        ("69.99", "B"),
        (60, "B"),
        ("59.5", "C"),
        (50, "C"),
        ("49.99", "D"),
        (45, "D"),
        ("44.5", "E"),
        (40, "E"),
        ("39.5", "F"),
        (0, "F"),
    ],
)
def test_grade_boundaries(total, grade):
    assert GradingScale.default().grade_for(Decimal(total)).grade == grade


def test_grade_remarks_and_ranges():
    scale = GradingScale.default()
    assert scale.grade_for(85).remark == "Excellent"
    assert scale.ranges() == [
        ("70–100", "A", "Excellent"),
        ("60–69", "B", "Very Good"),
        ("50–59", "C", "Credit"),
        ("45–49", "D", "Pass"),
        ("40–44", "E", "Fair"),
        ("0–39", "F", "Fail"),
    ]
