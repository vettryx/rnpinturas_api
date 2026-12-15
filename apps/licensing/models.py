"""Models de persistência local do estado de licença VETTRYX Hub."""

from __future__ import annotations

from django.db import models


class LicenseState(models.Model):
    """Singleton de estado da licença compartilhado entre workers Gunicorn."""

    SINGLETON_PK = 1

    class Status(models.TextChoices):
        ACTIVE = "active", "Ativa"
        EXPIRED = "expired", "Expirada"
        INACTIVE = "inactive", "Inativa"
        INVALID = "invalid", "Inválida"
        UNCONFIGURED = "unconfigured", "Não configurada"

    status = models.CharField(
        "Status",
        max_length=20,
        choices=Status.choices,
        default=Status.UNCONFIGURED,
    )
    client_uid = models.CharField("UID do Cliente", max_length=50, blank=True)
    client_name = models.CharField("Empresa / Cliente", max_length=255, blank=True)
    expiration_date = models.DateField("Data de Validade", null=True, blank=True)
    modules_enabled = models.JSONField("Módulos Ativos", default=list, blank=True)
    modules_available = models.JSONField("Módulos Disponíveis", default=list, blank=True)
    last_synced_at = models.DateTimeField("Última Sincronização", null=True, blank=True)
    last_heartbeat_at = models.DateTimeField("Último Heartbeat", null=True, blank=True)
    last_error = models.TextField("Último Erro", blank=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        db_table = "vettryx_license_state"
        verbose_name = "Estado da Licença"
        verbose_name_plural = "Estado da Licença"

    def __str__(self) -> str:
        label = self.client_name or self.client_uid or "Instância Local"
        return f"{label} ({self.get_status_display()})"

    def save(self, *args, **kwargs) -> None:
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls) -> LicenseState:
        state, _ = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return state
