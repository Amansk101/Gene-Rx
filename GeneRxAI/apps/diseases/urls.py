"""Diseases & genes URL routes."""
from django.urls import path

from . import views

app_name = "diseases"

urlpatterns = [
    path("", views.disease_list, name="list"),
    path("disease/<int:pk>/", views.disease_detail, name="detail"),
    path("gene/<int:pk>/", views.gene_detail, name="gene_detail"),
]
