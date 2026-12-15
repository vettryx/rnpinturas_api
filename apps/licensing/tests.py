"""Testes automatizados da integração com a VETTRYX Hub."""

import json
from datetime import date, timedelta
from http import HTTPStatus
from io import StringIO
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from licensing.client import VettryxAuthError, VettryxHubClient
from licensing.middleware import VettryxLicenseMiddleware
from licensing.models import LicenseState
from licensing.services import (
    get_license_state,
    is_license_valid,
    is_module_enabled,
    report_exception,
)

User = get_user_model()

TEST_HUB_URL = "https://hub.vettryx.test"
TEST_LICENSE_KEY = "vettryx-test-key-001"
TEST_USER_CREDENTIAL = "TestPass!2026"
EXPECTED_SYNC_AND_HEARTBEAT_CALLS = 2
GRACE_WITHIN_HOURS = 24
GRACE_EXCEEDED_HOURS = 80
STALE_SYNC_HOURS = 12


def _make_mock_response(
    status_code: int = HTTPStatus.OK,
    payload: dict | None = None,
) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    if payload is None:
        response.content = b""
        response.json.return_value = {}
    else:
        response.content = json.dumps(payload).encode("utf-8")
        response.json.return_value = payload
    return response


@override_settings(
    VETTRYX_HUB_URL=TEST_HUB_URL,
    VETTRYX_LICENSE_KEY=TEST_LICENSE_KEY,
    VETTRYX_APP_VERSION="1.2.3",
    VETTRYX_ENVIRONMENT="production",
    VETTRYX_LICENSING_ENFORCED=True,
    VETTRYX_SYNC_INTERVAL_HOURS=6,
    VETTRYX_GRACE_PERIOD_HOURS=72,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
)
class VettryxHubIntegrationTests(TestCase):
    """Cobre cliente HTTP, sync, carência, middleware, AppsHubView, telemetria e UI."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="tester",
            email="tester@rnpinturas.test",
            password=TEST_USER_CREDENTIAL,
            first_name="Tester",
        )
        self.factory = RequestFactory()

    @patch("requests.Session.request")
    def test_sync_license_updates_state_and_sends_heartbeat(self, mock_request) -> None:
        sync_payload = {
            "status": "active",
            "client_uid": "CLI-001",
            "client_name": "RN Pinturas Ltda",
            "expiration_date": (date.today() + timedelta(days=30)).isoformat(),
            "modules_enabled": ["clients", "orders"],
            "modules_available": ["clients", "orders", "materials", "rooms", "services"],
        }
        mock_request.side_effect = [
            _make_mock_response(HTTPStatus.OK, sync_payload),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
        ]

        state = get_license_state(force_sync=True)

        self.assertEqual(state.status, LicenseState.Status.ACTIVE)
        self.assertEqual(state.client_uid, "CLI-001")
        self.assertEqual(state.client_name, "RN Pinturas Ltda")
        self.assertEqual(state.modules_enabled, ["clients", "orders"])
        self.assertIsNotNone(state.last_synced_at)
        self.assertIsNotNone(state.last_heartbeat_at)
        self.assertEqual(state.last_error, "")
        self.assertTrue(is_license_valid(state))

        self.assertEqual(mock_request.call_count, EXPECTED_SYNC_AND_HEARTBEAT_CALLS)
        first_call = mock_request.call_args_list[0].kwargs
        second_call = mock_request.call_args_list[1].kwargs
        self.assertEqual(first_call["method"], "GET")
        self.assertTrue(first_call["url"].endswith("/api/v1/licenses/sync/"))
        self.assertEqual(
            first_call["headers"]["Authorization"],
            f"Bearer {TEST_LICENSE_KEY}",
        )
        self.assertEqual(second_call["method"], "POST")
        self.assertTrue(second_call["url"].endswith("/api/v1/licenses/heartbeat/"))
        self.assertEqual(second_call["json"]["installed_version"], "1.2.3")
        self.assertEqual(second_call["json"]["environment"], "production")
        self.assertIn("Django", second_call["json"]["platform_version"])

    @patch("requests.Session.request")
    def test_revoked_license_marks_inactive_blocks_routes_but_allows_licensing_page(
        self,
        mock_request,
    ) -> None:
        mock_request.return_value = _make_mock_response(
            HTTPStatus.UNAUTHORIZED,
            {"detail": "Invalid token"},
        )

        self.client.force_login(self.user)
        blocked_response = self.client.get(reverse("home"))
        state = LicenseState.get_solo()

        self.assertEqual(state.status, LicenseState.Status.INACTIVE)
        self.assertFalse(is_license_valid(state))
        self.assertEqual(blocked_response.status_code, HTTPStatus.FORBIDDEN)
        self.assertTemplateUsed(blocked_response, "licensing/blocked.html")

        licensing_response = self.client.get(reverse("licensing:status"))
        self.assertEqual(licensing_response.status_code, HTTPStatus.OK)
        self.assertTemplateUsed(licensing_response, "licensing/status.html")

    @patch("requests.Session.request")
    def test_revoked_license_403_raises_auth_error_in_client(self, mock_request) -> None:
        mock_request.return_value = _make_mock_response(
            HTTPStatus.FORBIDDEN,
            {"detail": "Revoked"},
        )
        client = VettryxHubClient(base_url=TEST_HUB_URL, api_key=TEST_LICENSE_KEY)

        with self.assertRaises(VettryxAuthError):
            client.sync_license()

    @patch("requests.Session.request")
    def test_grace_period_allows_access_within_72h_and_blocks_after_72h(
        self,
        mock_request,
    ) -> None:
        mock_request.side_effect = requests.ConnectionError("Hub offline")
        self.client.force_login(self.user)

        state = LicenseState.get_solo()
        state.status = LicenseState.Status.ACTIVE
        state.client_name = "RN Pinturas"
        state.modules_enabled = ["clients", "orders"]
        state.expiration_date = date.today() + timedelta(days=15)
        state.last_synced_at = timezone.now() - timedelta(hours=GRACE_WITHIN_HOURS)
        state.save()

        allowed_response = self.client.get(reverse("home"))
        state.refresh_from_db()
        self.assertEqual(allowed_response.status_code, HTTPStatus.OK)
        self.assertEqual(state.status, LicenseState.Status.ACTIVE)
        self.assertIn("Hub offline", state.last_error)

        state.last_synced_at = timezone.now() - timedelta(hours=GRACE_EXCEEDED_HOURS)
        state.save()

        blocked_response = self.client.get(reverse("home"))
        self.assertEqual(blocked_response.status_code, HTTPStatus.FORBIDDEN)
        self.assertTemplateUsed(blocked_response, "licensing/blocked.html")

    def test_disabled_module_returns_403_and_is_hidden_in_apps_hub(self) -> None:
        state = LicenseState.get_solo()
        state.status = LicenseState.Status.ACTIVE
        state.client_name = "RN Pinturas"
        state.modules_enabled = ["clients"]
        state.expiration_date = date.today() + timedelta(days=30)
        state.last_synced_at = timezone.now()
        state.save()

        self.client.force_login(self.user)

        self.assertTrue(is_module_enabled("clients", state=state))
        self.assertFalse(is_module_enabled("orders", state=state))

        allowed_response = self.client.get(reverse("clients:home"))
        self.assertEqual(allowed_response.status_code, HTTPStatus.OK)

        blocked_response = self.client.get(reverse("orders:home"))
        self.assertEqual(blocked_response.status_code, HTTPStatus.FORBIDDEN)
        self.assertTemplateUsed(blocked_response, "licensing/module_blocked.html")

        hub_response = self.client.get(reverse("apps_hub"))
        self.assertEqual(hub_response.status_code, HTTPStatus.OK)
        rendered_names = [mod["app_name"] for mod in hub_response.context["modules"]]
        self.assertIn("Clientes", rendered_names)
        self.assertNotIn("Pedidos", rendered_names)
        self.assertNotIn("Licenciamento VETTRYX Hub", rendered_names)

    @patch("requests.Session.request")
    def test_report_exception_sends_telemetry_and_never_raises_on_failure(
        self,
        mock_request,
    ) -> None:
        mock_request.return_value = _make_mock_response(HTTPStatus.CREATED, {"id": 1})
        request = self.factory.get("/orders/list/")
        request.user = self.user

        report_exception(RuntimeError("Falha de teste 500"), request=request)

        self.assertEqual(mock_request.call_count, 1)
        call_kwargs = mock_request.call_args.kwargs
        self.assertEqual(call_kwargs["method"], "POST")
        self.assertTrue(call_kwargs["url"].endswith("/api/v1/telemetry/logs/"))
        self.assertEqual(call_kwargs["json"]["level"], "ERR")
        self.assertIn("Falha de teste 500", call_kwargs["json"]["message"])
        self.assertEqual(call_kwargs["json"]["payload"]["path"], "/orders/list/")

        mock_request.reset_mock()
        mock_request.side_effect = requests.Timeout("Timeout na Hub")
        report_exception(ValueError("Erro secundário não pode estourar"), request=request)
        self.assertEqual(mock_request.call_count, 1)

    @override_settings(DEBUG=False)
    @patch("licensing.middleware.report_exception")
    def test_middleware_process_exception_reports_when_debug_false(
        self,
        mock_report,
    ) -> None:
        middleware = VettryxLicenseMiddleware(lambda req: None)
        request = self.factory.get("/clients/")
        exc = RuntimeError("Erro 500 simulado")

        middleware.process_exception(request, exc)
        mock_report.assert_called_once_with(exc, request=request)

    @patch("requests.Session.request")
    def test_licensing_status_get_and_manual_sync_post(self, mock_request) -> None:
        sync_payload = {
            "status": "active",
            "client_uid": "CLI-999",
            "client_name": "RN Pinturas Matriz",
            "expiration_date": (date.today() + timedelta(days=60)).isoformat(),
            "modules_enabled": ["clients", "orders", "services"],
            "modules_available": ["clients", "orders", "services", "materials", "rooms"],
        }
        mock_request.side_effect = [
            _make_mock_response(HTTPStatus.OK, sync_payload),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
            _make_mock_response(HTTPStatus.OK, sync_payload),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
        ]

        self.client.force_login(self.user)

        get_response = self.client.get(reverse("licensing:status"))
        self.assertEqual(get_response.status_code, HTTPStatus.OK)
        self.assertContains(get_response, "RN Pinturas Matriz")
        self.assertContains(get_response, "Sincronizar Agora")

        post_response = self.client.post(reverse("licensing:sync"))
        self.assertEqual(post_response.status_code, HTTPStatus.FOUND)
        self.assertEqual(post_response["Location"], reverse("licensing:status"))

        state = LicenseState.get_solo()
        self.assertEqual(state.client_uid, "CLI-999")
        self.assertEqual(state.status, LicenseState.Status.ACTIVE)

    @patch("requests.Session.request")
    def test_vettryx_sync_management_command(self, mock_request) -> None:
        mock_request.side_effect = [
            _make_mock_response(
                HTTPStatus.OK,
                {
                    "status": "active",
                    "client_uid": "CLI-CLI",
                    "client_name": "RN Pinturas CLI",
                    "modules_enabled": ["clients"],
                },
            ),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
        ]
        stdout = StringIO()

        call_command("vettryx_sync", stdout=stdout)

        output = stdout.getvalue()
        self.assertIn("Licença sincronizada", output)
        self.assertIn("RN Pinturas CLI", output)

    @patch("requests.Session.request")
    def test_client_check_update_endpoint(self, mock_request) -> None:
        mock_request.return_value = _make_mock_response(
            HTTPStatus.OK,
            {"update_available": False, "latest_version": "1.2.3"},
        )
        client = VettryxHubClient(base_url=TEST_HUB_URL, api_key=TEST_LICENSE_KEY)

        result = client.check_update(
            module_slug="vettryx-os-core",
            current_version="1.2.3",
            channel="stable",
        )

        self.assertFalse(result["update_available"])
        call_kwargs = mock_request.call_args.kwargs
        self.assertEqual(call_kwargs["method"], "GET")
        self.assertTrue(call_kwargs["url"].endswith("/api/v1/releases/check/"))
        self.assertEqual(call_kwargs["params"]["current_version"], "1.2.3")

    @override_settings(
        VETTRYX_HUB_URL="",
        VETTRYX_LICENSE_KEY="",
        VETTRYX_LICENSING_ENFORCED=False,
    )
    def test_unconfigured_dev_mode_does_not_block(self) -> None:
        self.client.force_login(self.user)
        state = get_license_state(force_sync=True)

        self.assertEqual(state.status, LicenseState.Status.UNCONFIGURED)
        self.assertTrue(is_module_enabled("orders", state=state))

        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, HTTPStatus.OK)

    @patch("requests.Session.request")
    def test_stale_sync_triggers_refresh_automatically(self, mock_request) -> None:
        state = LicenseState.get_solo()
        state.status = LicenseState.Status.ACTIVE
        state.last_synced_at = timezone.now() - timedelta(hours=STALE_SYNC_HOURS)
        state.save()

        mock_request.side_effect = [
            _make_mock_response(
                HTTPStatus.OK,
                {"status": "active", "client_name": "Atualizado", "modules_enabled": ["clients"]},
            ),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
        ]

        refreshed = get_license_state(force_sync=False)
        self.assertEqual(refreshed.client_name, "Atualizado")
        self.assertEqual(mock_request.call_count, EXPECTED_SYNC_AND_HEARTBEAT_CALLS)

    @patch("requests.Session.request")
    def test_sync_license_normalizes_valid_status_to_active(self, mock_request) -> None:
        for hub_status in ("valid", "VALID", "Active"):
            with self.subTest(hub_status=hub_status):
                mock_request.reset_mock()
                mock_request.side_effect = [
                    _make_mock_response(
                        HTTPStatus.OK,
                        {
                            "status": hub_status,
                            "client_uid": "CLI-VALID",
                            "client_name": "RN Pinturas",
                            "expiration_date": (date.today() + timedelta(days=30)).isoformat(),
                            "modules_enabled": ["clients", "orders"],
                        },
                    ),
                    _make_mock_response(HTTPStatus.OK, {"ok": True}),
                ]

                state = get_license_state(force_sync=True)

                self.assertEqual(state.status, LicenseState.Status.ACTIVE)
                self.assertTrue(is_license_valid(state))
                self.assertTrue(is_module_enabled("clients", state=state))

    @patch("requests.Session.request")
    def test_sync_license_reads_nested_license_object_from_real_hub_payload(
        self,
        mock_request,
    ) -> None:
        future_date = date.today() + timedelta(days=45)
        nested_payload_with_date = {
            "client": {"uid": "CLI-HUB-01", "name": "RN Pinturas Oficial"},
            "license": {
                "status": "active",
                "site_url": "https://rnpinturas.com.br",
                "expiration_date": future_date.isoformat(),
            },
            "modules_enabled": ["clients", "orders", "services"],
            "modules_available": ["clients", "orders", "services", "materials", "rooms"],
        }
        nested_payload_no_expiration = {
            "client": {"uid": "CLI-HUB-01", "name": "RN Pinturas Oficial"},
            "license": {
                "status": "active",
                "site_url": "https://rnpinturas.com.br",
                "expiration_date": None,
            },
            "modules_enabled": ["clients"],
            "modules_available": ["clients", "orders"],
        }
        mock_request.side_effect = [
            _make_mock_response(HTTPStatus.OK, nested_payload_with_date),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
            _make_mock_response(HTTPStatus.OK, nested_payload_no_expiration),
            _make_mock_response(HTTPStatus.OK, {"ok": True}),
        ]

        state = get_license_state(force_sync=True)
        self.assertEqual(state.status, LicenseState.Status.ACTIVE)
        self.assertEqual(state.client_uid, "CLI-HUB-01")
        self.assertEqual(state.client_name, "RN Pinturas Oficial")
        self.assertEqual(state.expiration_date, future_date)
        self.assertTrue(is_license_valid(state))

        state_perpetual = get_license_state(force_sync=True)
        self.assertEqual(state_perpetual.status, LicenseState.Status.ACTIVE)
        self.assertIsNone(state_perpetual.expiration_date)
        self.assertTrue(is_license_valid(state_perpetual))
