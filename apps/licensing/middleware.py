"""Middleware de proteção por licença/módulos e telemetria de exceções."""

from http import HTTPStatus

from django.conf import settings
from django.shortcuts import render
from django.urls import Resolver404, resolve

from .services import (
    get_license_state,
    is_hub_configured,
    is_license_valid,
    is_licensing_enforced,
    is_module_enabled,
    report_exception,
)


class VettryxLicenseMiddleware:
    """Protege rotas de negócio conforme licença VETTRYX Hub e reporta erros 500."""

    EXEMPT_PREFIXES = (
        "/account/",
        "/logout/",
        "/static/",
        "/admin/",
        "/licensing/",
    )

    BUSINESS_APPS = frozenset(
        {
            "clients",
            "orders",
            "services",
            "materials",
            "rooms",
        }
    )

    MODULE_LABELS = {
        "clients": "Clientes",
        "orders": "Pedidos",
        "services": "Serviços",
        "materials": "Materiais",
        "rooms": "Cômodos",
    }

    def __init__(self, get_response) -> None:
        self.get_response = get_response

    def _is_exempt_path(self, path: str) -> bool:
        return any(path.startswith(prefix) for prefix in self.EXEMPT_PREFIXES)

    def _resolve_app_name(self, path_info: str) -> str:
        try:
            match = resolve(path_info)
        except Resolver404:
            return ""
        return match.app_name or ""

    def __call__(self, request):
        if is_licensing_enforced() and not self._is_exempt_path(request.path_info):
            state = get_license_state()
            if not is_license_valid(state):
                return render(
                    request,
                    "licensing/blocked.html",
                    {
                        "license_state": state,
                        "hub_url": getattr(settings, "VETTRYX_HUB_URL", ""),
                    },
                    status=HTTPStatus.FORBIDDEN,
                )

            app_name = self._resolve_app_name(request.path_info)
            if app_name in self.BUSINESS_APPS and not is_module_enabled(app_name, state=state):
                return render(
                    request,
                    "licensing/module_blocked.html",
                    {
                        "license_state": state,
                        "module_slug": app_name,
                        "module_label": self.MODULE_LABELS.get(app_name, app_name.title()),
                        "hub_url": getattr(settings, "VETTRYX_HUB_URL", ""),
                    },
                    status=HTTPStatus.FORBIDDEN,
                )

        return self.get_response(request)

    def process_exception(self, request, exception: Exception) -> None:
        """Envia erros 500 não tratados para a telemetria da VETTRYX Hub em produção."""
        if not settings.DEBUG and is_hub_configured():
            report_exception(exception, request=request)
