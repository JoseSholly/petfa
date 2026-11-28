from django.conf import settings
from django.utils import timezone

from .terms import TERM_CHOICES, academic_year_for, term_for


def school(request):
    today = timezone.localdate()
    return {
        "SCHOOL_NAME": settings.SCHOOL_NAME,
        "CURRENT_SESSION": academic_year_for(today),
        "CURRENT_TERM_LABEL": dict(TERM_CHOICES)[term_for(today)],
    }
