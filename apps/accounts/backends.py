from .roles import is_admin


class AdminRoleBackend:
    """Grants every model permission to active members of the Admin role.

    It never authenticates anyone (sign-in stays with ModelBackend); it only answers
    permission checks, so the admin site works for Admins without per-model grants.
    ModelAdmin overrides (no adding users, read-only audit log) still apply.
    """

    def authenticate(self, request, **credentials):
        return None

    def get_user(self, user_id):
        return None

    def has_perm(self, user_obj, perm, obj=None):
        return is_admin(user_obj)

    def has_module_perms(self, user_obj, app_label):
        return is_admin(user_obj)
