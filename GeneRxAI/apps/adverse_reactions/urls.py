"""Adverse reaction URL routes."""
from django.urls import path

from . import views

app_name = "adverse_reactions"

urlpatterns = [
    path("", views.analyzer, name="analyzer"),
    path("api/analyze/", views.api_analyze, name="api_analyze"),
]
