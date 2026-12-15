"""Rotas do módulo de licenciamento VETTRYX Hub."""

from django.urls import path

from .views import LicenseStatusView, LicenseSyncView

app_name = "licensing"

urlpatterns = [
    path("", LicenseStatusView.as_view(), name="status"),
    path("sync/", LicenseSyncView.as_view(), name="sync"),
]
