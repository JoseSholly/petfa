"""The two roles: Admin (runs the school) and Staff (teachers)."""

ADMIN_GROUP = "Admin"
STAFF_GROUP = "Staff"
ROLE_CHOICES = [("STAFF", "Staff"), ("ADMIN", "Admin")]


def is_admin(user) -> bool:
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    cached = getattr(user, "_petfa_is_admin", None)
    if cached is None:
        cached = user.groups.filter(name=ADMIN_GROUP).exists()
        user._petfa_is_admin = cached
    return cached


def role_of(user) -> str:
    return "ADMIN" if is_admin(user) else "STAFF"
