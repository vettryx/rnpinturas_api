"""Registro administrativo do estado da licença VETTRYX Hub."""

from django.contrib import admin

from .models import LicenseState


@admin.register(LicenseState)
class LicenseStateAdmin(admin.ModelAdmin):
    list_display = (
        "client_name",
        "client_uid",
        "status",
        "expiration_date",
        "last_synced_at",
        "last_heartbeat_at",
    )
    readonly_fields = (
        "status",
        "client_uid",
        "client_name",
        "expiration_date",
        "modules_enabled",
        "modules_available",
        "last_synced_at",
        "last_heartbeat_at",
        "last_error",
        "updated_at",
    )

    def has_add_permission(self, request) -> bool:
        return not LicenseState.objects.exists()

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
