"""Views da tela interna de status da licença e sincronização manual."""

from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.views import View
from django.views.generic import TemplateView

from .models import LicenseState
from .services import (
    get_license_state,
    is_hub_configured,
    is_in_grace_period,
    is_license_valid,
    is_licensing_enforced,
)

MODULE_DISPLAY_NAMES = {
    "clients": "Clientes",
    "orders": "Pedidos",
    "services": "Serviços",
    "materials": "Materiais",
    "rooms": "Cômodos",
}

STATUS_BADGE_MAP = {
    LicenseState.Status.ACTIVE: "badge-aprovado",
    LicenseState.Status.EXPIRED: "badge-reprovado",
    LicenseState.Status.INACTIVE: "badge-reprovado",
    LicenseState.Status.INVALID: "badge-reprovado",
    LicenseState.Status.UNCONFIGURED: "badge-inativo",
}


def _normalize_modules(raw_modules: list[Any] | None) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in raw_modules or []:
        if isinstance(item, str):
            slug = item.strip().lower()
            if slug:
                normalized.append(
                    {
                        "slug": slug,
                        "name": MODULE_DISPLAY_NAMES.get(slug, slug.replace("-", " ").title()),
                        "description": "",
                    }
                )
        elif isinstance(item, dict):
            slug = str(item.get("slug") or item.get("code") or "").strip().lower()
            name = str(
                item.get("name") or MODULE_DISPLAY_NAMES.get(slug, slug.replace("-", " ").title())
            )
            description = str(item.get("description") or "")
            if slug or name:
                normalized.append(
                    {
                        "slug": slug,
                        "name": name,
                        "description": description,
                    }
                )
    return normalized


class LicenseStatusView(LoginRequiredMixin, TemplateView):
    """Exibe status da licença, validade, último sync/heartbeat e módulos."""

    template_name = "licensing/status.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        state = get_license_state()
        enabled_modules = _normalize_modules(state.modules_enabled)
        enabled_slugs = {mod["slug"] for mod in enabled_modules if mod["slug"]}
        available_modules = [
            mod
            for mod in _normalize_modules(state.modules_available)
            if not mod["slug"] or mod["slug"] not in enabled_slugs
        ]

        context.update(
            {
                "license_state": state,
                "is_valid": is_license_valid(state),
                "in_grace_period": is_in_grace_period(state),
                "is_enforced": is_licensing_enforced(),
                "is_configured": is_hub_configured(),
                "hub_url": getattr(settings, "VETTRYX_HUB_URL", ""),
                "app_version": getattr(settings, "VETTRYX_APP_VERSION", "1.0.0"),
                "environment": getattr(settings, "VETTRYX_ENVIRONMENT", "development"),
                "sync_interval_hours": getattr(settings, "VETTRYX_SYNC_INTERVAL_HOURS", 6),
                "grace_period_hours": getattr(settings, "VETTRYX_GRACE_PERIOD_HOURS", 72),
                "enabled_modules": enabled_modules,
                "available_modules": available_modules,
                "status_badge_class": STATUS_BADGE_MAP.get(state.status, "badge-inativo"),
            }
        )
        return context


class LicenseSyncView(LoginRequiredMixin, View):
    """Força sincronização manual de licença e heartbeat com a VETTRYX Hub."""

    def post(self, request, *args, **kwargs):
        if not is_hub_configured():
            messages.warning(
                request,
                "Integração com a VETTRYX Hub não configurada neste ambiente.",
            )
            return redirect("licensing:status")

        state = get_license_state(force_sync=True)
        if state.last_error:
            messages.error(
                request,
                f"Não foi possível concluir a sincronização: {state.last_error}",
            )
        else:
            messages.success(
                request,
                "Licença sincronizada com sucesso com a VETTRYX Hub.",
            )
        return redirect("licensing:status")
