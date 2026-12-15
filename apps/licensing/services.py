"""Serviços de sincronização de licença, carência, módulos e telemetria."""

import logging
import sys
import traceback
from datetime import date, timedelta
from typing import Any

import django
import requests
from django.conf import settings
from django.utils import timezone

from .client import VettryxAuthError, VettryxHubClient, VettryxHubError
from .models import LicenseState

logger = logging.getLogger(__name__)

MAX_TRACEBACK_LENGTH = 4000
MAX_MESSAGE_LENGTH = 500


def is_hub_configured() -> bool:
    """Retorna True se URL e chave de licença da VETTRYX Hub estiverem definidas."""
    hub_url = getattr(settings, "VETTRYX_HUB_URL", "")
    license_key = getattr(settings, "VETTRYX_LICENSE_KEY", "")
    return bool(hub_url and license_key)


def is_licensing_enforced() -> bool:
    """Indica se o bloqueio por licença/módulos está ativo."""
    return bool(getattr(settings, "VETTRYX_LICENSING_ENFORCED", False))


def _build_client() -> VettryxHubClient:
    return VettryxHubClient(
        base_url=getattr(settings, "VETTRYX_HUB_URL", ""),
        api_key=getattr(settings, "VETTRYX_LICENSE_KEY", ""),
    )


def _parse_expiration_date(raw_value: Any) -> date | None:
    if not raw_value:
        return None
    if isinstance(raw_value, date):
        return raw_value
    if isinstance(raw_value, str):
        try:
            return date.fromisoformat(raw_value[:10])
        except ValueError:
            logger.warning("Data de validade inválida recebida da VETTRYX Hub: %s", raw_value)
    return None


def _extract_license_data(payload: dict[str, Any]) -> dict[str, Any]:
    license_data = payload.get("license")
    return license_data if isinstance(license_data, dict) else {}


def _normalize_status(payload: dict[str, Any]) -> str:
    license_data = _extract_license_data(payload)
    raw_status = str(license_data.get("status") or payload.get("status") or "").strip().lower()
    if raw_status in {"valid", LicenseState.Status.ACTIVE}:
        return LicenseState.Status.ACTIVE
    if raw_status in set(LicenseState.Status.values):
        return raw_status
    if raw_status in {"revoked", "suspended", "blocked", "cancelled", "canceled"}:
        return LicenseState.Status.INACTIVE

    for key, false_status in (
        ("valid", LicenseState.Status.INVALID),
        ("is_active", LicenseState.Status.INACTIVE),
    ):
        if key in license_data:
            return LicenseState.Status.ACTIVE if license_data[key] else false_status
        if key in payload:
            return LicenseState.Status.ACTIVE if payload[key] else false_status

    return LicenseState.Status.INVALID


def _extract_client_fields(payload: dict[str, Any]) -> tuple[str, str]:
    client_data = payload.get("client")
    if isinstance(client_data, dict):
        uid = str(client_data.get("uid") or client_data.get("client_uid") or "")
        name = str(client_data.get("name") or client_data.get("client_name") or "")
    else:
        uid = ""
        name = ""

    client_uid = str(payload.get("client_uid") or uid)[:50]
    client_name = str(payload.get("client_name") or name)[:255]
    return client_uid, client_name


def _extract_module_slug(item: Any) -> str:
    if isinstance(item, str):
        return item.strip().lower()
    if isinstance(item, dict):
        return str(item.get("slug") or item.get("code") or "").strip().lower()
    return ""


def _send_instance_heartbeat(client: VettryxHubClient, state: LicenseState) -> None:
    installed_version = getattr(settings, "VETTRYX_APP_VERSION", "1.0.0")
    platform_version = f"Django {django.get_version()} / Python {sys.version.split()[0]}"
    environment = getattr(
        settings,
        "VETTRYX_ENVIRONMENT",
        "development" if settings.DEBUG else "production",
    )

    try:
        client.send_heartbeat(
            installed_version=installed_version,
            platform_version=platform_version,
            environment=environment,
        )
    except (VettryxHubError, requests.RequestException) as exc:
        logger.warning("Falha ao enviar heartbeat para a VETTRYX Hub: %s", exc)
    else:
        state.last_heartbeat_at = timezone.now()


def _should_sync(state: LicenseState, force_sync: bool) -> bool:
    if force_sync or state.last_synced_at is None:
        return True
    interval_hours = int(getattr(settings, "VETTRYX_SYNC_INTERVAL_HOURS", 6))
    return (timezone.now() - state.last_synced_at) >= timedelta(hours=interval_hours)


def get_license_state(force_sync: bool = False) -> LicenseState:
    """Retorna o LicenseState persistido, sincronizando com a Hub quando necessário."""
    state = LicenseState.get_solo()

    if not is_hub_configured():
        if state.status != LicenseState.Status.UNCONFIGURED or state.last_error:
            state.status = LicenseState.Status.UNCONFIGURED
            state.last_error = ""
            state.save()
        return state

    if not _should_sync(state, force_sync):
        return state

    client = _build_client()
    now = timezone.now()

    try:
        payload = client.sync_license()
    except VettryxAuthError as exc:
        state.status = LicenseState.Status.INACTIVE
        state.last_synced_at = now
        state.last_error = str(exc)
        state.save()
        logger.warning("Licença marcada como inativa após erro de autenticação: %s", exc)
        return state
    except (VettryxHubError, requests.RequestException) as exc:
        state.last_error = str(exc)
        state.save(update_fields=["last_error", "updated_at"])
        logger.warning("Falha ao sincronizar licença (mantendo grace period): %s", exc)
        return state

    client_uid, client_name = _extract_client_fields(payload)
    license_data = _extract_license_data(payload)
    raw_expiration = (
        license_data["expiration_date"]
        if "expiration_date" in license_data
        else payload.get("expiration_date")
    )
    modules_enabled = payload.get("modules_enabled")
    modules_available = payload.get("modules_available")

    state.status = _normalize_status(payload)
    state.client_uid = client_uid
    state.client_name = client_name
    state.expiration_date = _parse_expiration_date(raw_expiration)
    state.modules_enabled = modules_enabled if isinstance(modules_enabled, list) else []
    state.modules_available = modules_available if isinstance(modules_available, list) else []
    state.last_synced_at = now
    state.last_error = ""

    _send_instance_heartbeat(client, state)
    state.save()
    return state


def is_in_grace_period(state: LicenseState) -> bool:
    """Verifica se o último sync bem-sucedido ainda está dentro da carência."""
    if state.last_synced_at is None:
        return False
    grace_hours = int(getattr(settings, "VETTRYX_GRACE_PERIOD_HOURS", 72))
    return (timezone.now() - state.last_synced_at) <= timedelta(hours=grace_hours)


def is_license_valid(state: LicenseState) -> bool:
    """Valida se a licença está ativa, não vencida e dentro do período de carência."""
    if state.status != LicenseState.Status.ACTIVE:
        return False
    if state.expiration_date is not None and state.expiration_date < timezone.localdate():
        return False
    return is_in_grace_period(state)


def get_enabled_module_slugs(state: LicenseState) -> set[str]:
    """Extrai o conjunto normalizado de slugs de módulos habilitados."""
    modules = state.modules_enabled or []
    return {slug for item in modules if (slug := _extract_module_slug(item))}


def is_module_enabled(module_slug: str, state: LicenseState | None = None) -> bool:
    """Retorna True se o módulo estiver liberado (ou se o enforcement estiver desativado)."""
    if not is_licensing_enforced():
        return True
    current_state = state if state is not None else get_license_state()
    if not is_license_valid(current_state):
        return False
    return module_slug.strip().lower() in get_enabled_module_slugs(current_state)


def report_exception(exc: Exception, request: Any = None) -> None:
    """Envia telemetria de erro (nível ERR) de forma segura e não bloqueante."""
    if not is_hub_configured():
        return

    module_slug = "vettryx-os-core"
    payload: dict[str, Any] = {
        "exception_type": type(exc).__name__,
        "environment": getattr(settings, "VETTRYX_ENVIRONMENT", "production"),
        "app_version": getattr(settings, "VETTRYX_APP_VERSION", "1.0.0"),
        "traceback": traceback.format_exc()[-MAX_TRACEBACK_LENGTH:],
    }

    if request is not None:
        resolver_match = getattr(request, "resolver_match", None)
        if resolver_match and getattr(resolver_match, "app_name", None):
            module_slug = resolver_match.app_name
        user = getattr(request, "user", None)
        payload["path"] = getattr(request, "path", "")
        payload["method"] = getattr(request, "method", "")
        payload["user"] = (
            getattr(user, "username", "authenticated")
            if user is not None and getattr(user, "is_authenticated", False)
            else "anonymous"
        )

    message = f"{type(exc).__name__}: {exc}"[:MAX_MESSAGE_LENGTH]

    try:
        client = _build_client()
        client.send_telemetry(
            message=message,
            level="ERR",
            module_slug=module_slug,
            payload=payload,
        )
    except Exception as telemetry_exc:
        logger.warning(
            "Não foi possível enviar telemetria de erro para a VETTRYX Hub: %s",
            telemetry_exc,
        )
