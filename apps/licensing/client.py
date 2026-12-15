"""Cliente HTTP para comunicação com a API v1 da VETTRYX Hub."""

from http import HTTPStatus
from typing import Any

import requests


class VettryxHubError(Exception):
    """Erro genérico de comunicação ou resposta da VETTRYX Hub."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class VettryxAuthError(VettryxHubError):
    """Erro de autenticação/autorização (401/403) — licença inválida ou revogada."""


class VettryxHubClient:
    """Cliente HTTP síncrono (baseado em requests.Session) para a VETTRYX Hub."""

    DEFAULT_TIMEOUT = 10

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.session = requests.Session()

    def _build_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        response = self.session.request(
            method=method,
            url=url,
            headers=self._build_headers(),
            params=params,
            json=json,
            timeout=self.timeout,
        )

        if response.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            raise VettryxAuthError(
                f"Licença rejeitada pela VETTRYX Hub (HTTP {response.status_code}).",
                status_code=response.status_code,
            )

        if response.status_code >= HTTPStatus.BAD_REQUEST:
            raise VettryxHubError(
                f"Erro na VETTRYX Hub (HTTP {response.status_code}).",
                status_code=response.status_code,
            )

        if not response.content:
            return {}

        try:
            data = response.json()
        except ValueError as exc:
            raise VettryxHubError(
                "Resposta inválida (não-JSON) recebida da VETTRYX Hub.",
                status_code=response.status_code,
            ) from exc

        return data if isinstance(data, dict) else {"data": data}

    def sync_license(self) -> dict[str, Any]:
        """Consulta o estado atualizado da licença e módulos contratados."""
        return self._request("GET", "/api/v1/licenses/sync/")

    def send_heartbeat(
        self,
        installed_version: str,
        platform_version: str,
        environment: str,
    ) -> dict[str, Any]:
        """Envia o heartbeat operacional da instância para a Hub."""
        payload = {
            "installed_version": installed_version,
            "platform_version": platform_version,
            "environment": environment,
        }
        return self._request("POST", "/api/v1/licenses/heartbeat/", json=payload)

    def send_telemetry(
        self,
        message: str,
        level: str = "ERR",
        module_slug: str = "vettryx-os-core",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Envia registro de telemetria/erro para a VETTRYX Hub."""
        body: dict[str, Any] = {
            "message": message,
            "level": level,
            "module_slug": module_slug,
            "payload": payload or {},
        }
        return self._request("POST", "/api/v1/telemetry/logs/", json=body)

    def check_update(
        self,
        module_slug: str = "vettryx-os-core",
        current_version: str = "1.0.0",
        channel: str = "stable",
    ) -> dict[str, Any]:
        """Verifica se há novas versões disponíveis para o módulo na Hub."""
        params = {
            "module_slug": module_slug,
            "current_version": current_version,
            "channel": channel,
        }
        return self._request("GET", "/api/v1/releases/check/", params=params)
