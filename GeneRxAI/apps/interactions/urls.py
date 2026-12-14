"""Drug interaction URL routes."""
from django.urls import path

from . import views

app_name = "interactions"

urlpatterns = [
    path("", views.checker, name="checker"),
    path("api/check/", views.api_check, name="api_check"),
]
