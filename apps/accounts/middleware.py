from __future__ import annotations

import secrets

from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse


class SecurityHeadersMiddleware:
    """Adds a restrictive browser policy to the user-facing application."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = request.headers.get("X-Request-ID") or secrets.token_hex(12)
        response = self.get_response(request)
        response.headers.setdefault("X-Request-ID", request.request_id)
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        if not request.path.startswith("/admin/"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
                "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
            )
        return response


class NoStoreAuthenticatedMiddleware:
    """Prevents shared browsers and proxies from caching authenticated HTML."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        content_type = response.headers.get("Content-Type", "")
        if request.path.startswith("/api/") or (
            request.user.is_authenticated and "text/html" in content_type
        ):
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
        return response


class ForcePasswordChangeMiddleware:
    """Blocks normal use until a provisioned temporary password is replaced."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user and user.is_authenticated and user.must_change_password:
            allowed_paths = {
                reverse("accounts:password_change"),
                reverse("accounts:password_change_done"),
                reverse("accounts:logout"),
            }
            if request.path not in allowed_paths and not request.path.startswith("/static/"):
                if request.path.startswith("/api/"):
                    return JsonResponse(
                        {"detail": "Debe cambiar la contraseña antes de continuar."},
                        status=403,
                    )
                return redirect("accounts:password_change")
        return self.get_response(request)


class ModuleAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        from django.core.exceptions import PermissionDenied
        from django.shortcuts import render
        from .module_access import access_for, request_rule

        user = request.user
        match = request.resolver_match
        if not user.is_authenticated or user.is_superuser or not match or "api-v1" in match.namespaces:
            return None
        access = access_for(user)
        # The operational matrix does not confer access to Django's administrative backend.
        if match.namespace == "admin" and (access.restricted or access.personal):
            if match.url_name not in {"logout", "password_change", "password_change_done", "login"}:
                raise PermissionDenied("El perfil por módulos opera en el portal UBALAC.")
            return None
        rule = request_rule(request)
        if rule and not access.allows(*rule):
            if match.view_name == "dashboard:index":
                target = access.first_destination(excluding="dashboard")
                return redirect(target) if target else render(request, "registration/no_modules.html", status=403)
            raise PermissionDenied("No tiene permiso para esta operación en el módulo.")
        if not rule and user.role == "SST" and match.namespace not in {"accounts"}:
            raise PermissionDenied("Este módulo no está habilitado para SST.")
        return None
