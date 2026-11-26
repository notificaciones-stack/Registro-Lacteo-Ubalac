from rest_framework.permissions import SAFE_METHODS, BasePermission
from apps.accounts.module_access import API, DRIVERS, EDIT, VIEW, access_for


class ModuleAPIPermission(BasePermission):
    message = "No tiene permiso para esta operación."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or user.must_change_password:
            return False
        if user.is_superuser:
            return True
        access = access_for(user)
        match = request.resolver_match
        basename = getattr(view, "basename", None) or (match.url_name if match else "")
        action = getattr(view, "action", "")
        module = "reopen" if action == "reopen_request" else API.get(basename)
        if module and access.explicit(module):
            return access.allows(module, VIEW if request.method in SAFE_METHODS else EDIT)
        if user.role == "SST":
            return request.method in SAFE_METHODS and getattr(view, "sst_readable", False)
        if action == "reopen_request" and user.role in DRIVERS:
            return True
        return not (not module and access.restricted)


class RoleWritePermission(ModuleAPIPermission):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if request.method in SAFE_METHODS or request.user.is_superuser:
            return True
        module = "reopen" if getattr(view, "action", "") == "reopen_request" else API.get(getattr(view, "basename", ""))
        if module and access_for(request.user).explicit(module):
            return access_for(request.user).allows(module, EDIT)
        return request.user.role in set(getattr(view, "write_roles", ()))
