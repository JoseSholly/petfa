"""PETFA student IDs, in the style of a university matric number: PET/2026/0001.

``2026`` is the admission year, which is the start year of the session the
student joined (2026/2027 -> 2026). The 4-digit number restarts at 0001 each
year. An ID is assigned once and never changes, even when the student moves class.
"""

import re
from dataclasses import dataclass

PREFIX = "PET"
SEQUENCE_DIGITS = 4
STUDENT_ID_RE = re.compile(rf"^{PREFIX}/(\d{{4}})/(\d{{{SEQUENCE_DIGITS},}})$")


@dataclass(frozen=True)
class StudentId:
    year: int
    sequence: int

    def __str__(self) -> str:
        return f"{PREFIX}/{self.year}/{self.sequence:0{SEQUENCE_DIGITS}d}"

    @classmethod
    def parse(cls, value: str) -> "StudentId | None":
        match = STUDENT_ID_RE.match((value or "").strip().upper())
        if not match:
            return None
        return cls(year=int(match.group(1)), sequence=int(match.group(2)))

    @staticmethod
    def prefix_for(year: int) -> str:
        return f"{PREFIX}/{year}/"


def next_sequence(existing_ids, year: int) -> int:
    """The next free sequence number for ``year``, given the IDs already issued that year."""
    numbers = [parsed.sequence for value in existing_ids if (parsed := StudentId.parse(value)) and parsed.year == year]
    return max(numbers, default=0) + 1
