"""Configuração do app licensing (VETTRYX Hub)."""

from django.apps import AppConfig


class LicensingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "licensing"
    verbose_name = "Licenciamento VETTRYX Hub"
