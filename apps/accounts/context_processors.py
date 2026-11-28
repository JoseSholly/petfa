"""Lets templates hide controls the user can't use: ``{% if can.enter_scores %}``.

This is presentation only. Every view enforces the same rules on the server."""

from .capabilities import Capability


class _Can:
    def __init__(self, request):
        self._request = request

    def __getitem__(self, codename: str) -> bool:
        try:
            cap = Capability.from_codename(codename)
        except KeyError:
            return False
        return self._request.access.can(cap)


def access(request):
    if not hasattr(request, "access"):
        return {}
    return {"access": request.access, "can": _Can(request)}
