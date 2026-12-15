"""Comando CLI para forçar sincronização de licença e heartbeat com a VETTRYX Hub."""

from django.core.management.base import BaseCommand

from licensing.services import get_license_state, is_hub_configured


class Command(BaseCommand):
    help = "Força a sincronização de licença e envio de heartbeat com a VETTRYX Hub."

    def handle(self, *args, **options) -> None:
        if not is_hub_configured():
            self.stdout.write(
                self.style.WARNING(
                    "VETTRYX Hub não configurada (defina VETTRYX_HUB_URL e VETTRYX_LICENSE_KEY)."
                )
            )
            return

        state = get_license_state(force_sync=True)
        modules_count = len(state.modules_enabled or [])

        if state.last_error:
            self.stdout.write(
                self.style.ERROR(
                    f"Sincronização concluída com erro | status={state.status} | erro={state.last_error}"
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Licença sincronizada | cliente={state.client_name or state.client_uid or '-'} "
                f"| status={state.status} | módulos ativos={modules_count}"
            )
        )
