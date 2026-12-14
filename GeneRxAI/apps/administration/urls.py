"""Administration console URL routes."""
from django.urls import path

from . import views

app_name = "administration"

urlpatterns = [
    path("", views.home, name="home"),
    path("users/", views.users, name="users"),
    path("audit-log/", views.audit_log, name="audit_log"),
    path("config/", views.config, name="config"),
    path("retention/", views.retention, name="retention"),
]
