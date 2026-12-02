from django.conf import settings

from .calendar import current_session, current_term_label


def school(request):
    from .rollover import session_alert

    return {
        "SESSION_ALERT": session_alert(request),
        "SCHOOL_NAME": settings.SCHOOL_NAME,
        "CURRENT_SESSION": current_session(),
        "CURRENT_TERM_LABEL": current_term_label(),
    }
