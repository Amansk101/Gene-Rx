"""Pharmacogenomics URL routes."""
from django.urls import path

from . import views

app_name = "pharmacogenomics"

urlpatterns = [
    path("", views.analyzer, name="analyzer"),
    path("history/", views.history, name="history"),
    path("api/analyze/", views.api_analyze, name="api_analyze"),
    path("<int:pk>/", views.analysis_detail, name="analysis_detail"),
]
