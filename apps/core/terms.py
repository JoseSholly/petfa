"""Academic calendar helpers (Nigerian three-term calendar)."""

import datetime

FIRST, SECOND, THIRD = "FIRST", "SECOND", "THIRD"
TERM_CHOICES = [
    (FIRST, "First Term"),
    (SECOND, "Second Term"),
    (THIRD, "Third Term"),
]


def academic_year_for(date: datetime.date) -> str:
    """The session runs September to July: Nov 2026 -> '2026/2027'."""
    start = date.year if date.month >= 9 else date.year - 1
    return f"{start}/{start + 1}"


def term_for(date: datetime.date) -> str:
    """Sep-Dec: First, Jan-Apr: Second, May-Aug: Third."""
    if date.month >= 9:
        return FIRST
    if date.month <= 4:
        return SECOND
    return THIRD


def academic_year_choices(today: datetime.date, back: int = 2, forward: int = 1) -> list[tuple[str, str]]:
    current_start = int(academic_year_for(today)[:4])
    years = [f"{y}/{y + 1}" for y in range(current_start + forward, current_start - back - 1, -1)]
    return [(y, y) for y in years]
