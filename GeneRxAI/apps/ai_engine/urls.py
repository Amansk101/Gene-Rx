"""AI-engine URL routes (mounted under ``/ai/``)."""
from django.urls import path

from . import views

app_name = "ai_engine"

urlpatterns = [
    path("", views.repurposing, name="index"),
    path("repurposing/", views.repurposing, name="repurposing"),
    path("assistant/", views.assistant, name="assistant"),
    path("models/", views.model_list, name="model_list"),
    path("models/<slug:slug>/", views.model_detail, name="model_detail"),
    path("jobs/", views.job_list, name="job_list"),
    path("jobs/<int:pk>/", views.job_detail, name="job_detail"),
    path("explainability/", views.explainability, name="explainability"),
    path("analyses/<int:pk>/", views.analysis_detail, name="analysis_detail"),
    path("chart/models/", views.api_model_chart, name="api_model_chart"),
    path("chart/repurposing/", views.api_repurposing_chart, name="api_repurposing_chart"),
    path("reaction-categories/", views.api_reaction_categories, name="api_reaction_categories"),
]
