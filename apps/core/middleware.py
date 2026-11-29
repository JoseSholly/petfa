from .models import SchoolSettings


class SchoolSettingsMiddleware:
    """Start every request with a fresh read of the school settings (then reuse it within the request)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        SchoolSettings.forget()
        try:
            return self.get_response(request)
        finally:
            SchoolSettings.forget()
