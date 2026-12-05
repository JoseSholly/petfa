"""Staff capabilities the Admin can switch on or off for every Staff member.

Each capability is a Django permission on ``accounts.StaffAccess``. Switching one on
adds the permission to the Staff group. Admins always have every capability.
"""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class CapabilityInfo:
    codename: str
    label: str
    description: str
    default: bool


class Capability(Enum):
    ENTER_SCORES = CapabilityInfo(
        "enter_scores", "Enter scores", "Open score sheets and save scores for their classes and subjects.", True
    )
    VIEW_RESULTS = CapabilityInfo(
        "view_results", "View results", "See results pages for their classes and subjects.", True
    )
    VIEW_STUDENTS = CapabilityInfo(
        "view_students", "View students", "See the student list and profiles of pupils in their classes.", True
    )
    REGISTER_STUDENTS = CapabilityInfo(
        "register_students", "Register students", "Register new pupils into one of their classes.", False
    )
    EDIT_STUDENTS = CapabilityInfo("edit_students", "Edit students", "Edit details of pupils in their classes.", False)
    SETUP_ASSESSMENTS = CapabilityInfo(
        "setup_assessments", "Set up assessments", "Create and change tests and exams for their subjects.", False
    )
    WRITE_TEACHER_REMARKS = CapabilityInfo(
        "write_teacher_remarks", "Write teacher remarks", "Write class-teacher remarks on report cards.", True
    )
    PRINT_REPORT_CARDS = CapabilityInfo(
        "print_report_cards", "Print report cards", "View and print report cards for their classes.", True
    )
    RECORD_PAYMENTS = CapabilityInfo(
        "record_payments",
        "Record payments",
        "See school-fee balances for every pupil and record cash payments. Fees are set by Admins.",
        False,
    )

    @property
    def codename(self) -> str:
        return self.value.codename

    @property
    def perm(self) -> str:
        return f"accounts.{self.value.codename}"

    @property
    def label(self) -> str:
        return self.value.label

    @property
    def description(self) -> str:
        return self.value.description

    @property
    def default(self) -> bool:
        return self.value.default

    @classmethod
    def from_codename(cls, codename: str) -> "Capability":
        for cap in cls:
            if cap.codename == codename:
                return cap
        raise KeyError(codename)
