from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.landing, name="landing"),
    path("search/", views.search, name="search"),
    path("contact/", views.contact, name="contact"),
    path("healthz/", views.healthz, name="healthz"),
]
