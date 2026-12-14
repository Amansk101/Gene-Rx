"""Root URL configuration for GeneRx AI."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("drugs/", include("apps.drugs.urls")),
    path("diseases/", include("apps.diseases.urls")),
    path("genomics/", include("apps.genomics.urls")),
    path("pharmacogenomics/", include("apps.pharmacogenomics.urls")),
    path("interactions/", include("apps.interactions.urls")),
    path("adverse-reactions/", include("apps.adverse_reactions.urls")),
    path("datasets/", include("apps.datasets.urls")),
    path("ai/", include("apps.ai_engine.urls")),
    path("research/", include("apps.research.urls")),
    path("reports/", include("apps.reports.urls")),
    path("administration/", include("apps.administration.urls")),
    path("api/v1/", include("apps.ai_engine.api_urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
handler500 = "apps.core.views.error_500"
