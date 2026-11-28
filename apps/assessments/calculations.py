"""Pure assessment arithmetic. No database access here, so it is easy to test.

Component maximum marks already add up to 100, so the maximum marks *are* the
weights: a student's final score is the plain sum of their component scores.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class GradeBand:
    min_score: Decimal
    grade: str
    remark: str


@dataclass(frozen=True)
class GradeResult:
    grade: str
    remark: str


class GradingScale:
    """Maps a total score to a grade and remark.

    Kept separate from the score calculation so the scale can later be
    loaded from the database without changing any caller.
    """

    DEFAULT_BANDS = (
        (80, "A", "Excellent"),
        (70, "B", "Very Good"),
        (60, "C", "Good"),
        (50, "D", "Pass"),
        (40, "E", "Fair"),
        (0, "F", "Needs Improvement"),
    )

    def __init__(self, bands: Iterable[GradeBand]):
        self.bands = sorted(bands, key=lambda b: b.min_score, reverse=True)
        if not self.bands or self.bands[-1].min_score != 0:
            raise ValueError("A grading scale must include a band starting at 0.")

    @classmethod
    def default(cls) -> "GradingScale":
        return cls(GradeBand(Decimal(m), g, r) for m, g, r in cls.DEFAULT_BANDS)

    def grade_for(self, total) -> GradeResult:
        total = Decimal(total)
        for band in self.bands:
            if total >= band.min_score:
                return GradeResult(band.grade, band.remark)
        return GradeResult(self.bands[-1].grade, self.bands[-1].remark)

    def ranges(self) -> list[tuple[str, str, str]]:
        """(range label, grade, remark) for display, e.g. ('80–100', 'A', 'Excellent')."""
        rows, upper = [], None
        for band in self.bands:
            low = int(band.min_score)
            label = f"{low}–100" if upper is None else f"{low}–{upper - 1}"
            rows.append((label, band.grade, band.remark))
            upper = low
        return rows


class AssessmentCalculator:
    """Rules for distributing marks between tests and the examination."""

    MAX_TESTS = 10

    def __init__(self, total: int = 100):
        self.total = total

    def exam_max(self, test_maxes: Iterable[int]) -> int:
        return self.total - sum(test_maxes)

    def validate_test_maxes(self, test_maxes: list[int]) -> list[str]:
        errors: list[str] = []
        if not 1 <= len(test_maxes) <= self.MAX_TESTS:
            errors.append(f"Choose between 1 and {self.MAX_TESTS} tests.")
        for index, value in enumerate(test_maxes, start=1):
            if value is None or value <= 0:
                errors.append(f"Test {index} must have a maximum mark greater than 0.")
        valid = [v for v in test_maxes if v is not None]
        tests_total = sum(valid)
        if tests_total > self.total:
            errors.append(f"Tests add up to {tests_total}, which is more than {self.total}.")
        elif tests_total == self.total:
            errors.append(f"Tests use all {self.total} marks; leave some marks for the examination.")
        return errors

    @staticmethod
    def total_score(scores: Iterable[Decimal | None]) -> Decimal:
        return sum((Decimal(s) for s in scores if s is not None), Decimal("0"))
