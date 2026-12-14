"""Genomics URL routes."""
from django.urls import path

from . import views

app_name = "genomics"

urlpatterns = [
    path("", views.profile_list, name="profile_list"),
    path("upload/", views.profile_upload, name="profile_upload"),
    path("api/coverage/", views.api_coverage, name="api_coverage"),
    path("<int:pk>/", views.profile_detail, name="profile_detail"),
    path("<int:pk>/delete/", views.profile_delete, name="profile_delete"),
]
