"""Drug catalogue URL routes."""
from django.urls import path

from . import views

app_name = "drugs"

urlpatterns = [
    path("", views.drug_list, name="list"),
    path("compare/charts/", views.compare_charts, name="compare_charts"),
    path("compare/", views.compare_drugs, name="compare"),
    path("molecular/", views.molecular_analysis, name="molecular"),
    path("<int:pk>/", views.drug_detail, name="detail"),
]
