"""Dashboard URL routes."""
from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("api/records-by-source/", views.api_records_by_source, name="api_records_by_source"),
    path("api/dataset-records/", views.api_dataset_records, name="api_dataset_records"),
    path("api/model-metrics/", views.api_model_metrics, name="api_model_metrics"),
    path("api/activity/", views.api_activity, name="api_activity"),
]
