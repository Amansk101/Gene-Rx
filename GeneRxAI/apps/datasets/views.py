"""Dataset registry views: source browsing and import-history inspection.

These views are read-mostly.  Dataset content is only ever produced by the
operator-run management commands (``register_sources`` and
``import_biomedical_data``); the web layer can trigger source *registration*
but never fabricates data.
"""
from __future__ import annotations

import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.management import call_command
from django.db.models import Count, Prefetch, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from .models import Dataset, DatasetVersion

logger = logging.getLogger("generx.datasets")


def _register_sources(request):
    """Run ``register_sources`` for operators holding the manage capability."""
    if not request.user.has_capability("manage_datasets"):
        return HttpResponseForbidden("You do not have the manage_datasets capability.")
    try:
        call_command("register_sources")
    except Exception as exc:  # command may fail if the upstream catalogue is unreachable
        logger.exception("register_sources management command failed")
        messages.error(request, f"Could not register dataset sources: {exc}")
    else:
        messages.success(request, "Dataset source registration completed.")
    return redirect("datasets:list")


@login_required
def dataset_list(request):
    if request.method == "POST":
        return _register_sources(request)

    kind = request.GET.get("kind", "").strip()

    versions_prefetch = Prefetch(
        "versions", queryset=DatasetVersion.objects.order_by("-version")
    )
    datasets = Dataset.objects.prefetch_related(versions_prefetch)
    if kind in dict(Dataset.Kind.choices):
        datasets = datasets.filter(kind=kind)

    rows = []
    for dataset in datasets:
        versions = list(dataset.versions.all())
        rows.append({"dataset": dataset, "latest": versions[0] if versions else None})

    kind_counts = {
        row["kind"]: row["n"]
        for row in Dataset.objects.values("kind").annotate(n=Count("id")).order_by()
    }
    kind_tabs = [
        {"value": value, "label": label, "count": kind_counts.get(value, 0)}
        for value, label in Dataset.Kind.choices
    ]

    total_datasets = Dataset.objects.count()
    ready_versions = DatasetVersion.objects.filter(
        status__in=[DatasetVersion.Status.READY, DatasetVersion.Status.PARTIAL]
    ).count()
    total_records = (
        DatasetVersion.objects.aggregate(total=Sum("record_count"))["total"] or 0
    )
    unavailable = (
        Dataset.objects.filter(versions__status=DatasetVersion.Status.UNAVAILABLE)
        .distinct()
        .count()
    )

    providers = []
    for key, config in getattr(settings, "EXTERNAL_APIS", {}).items():
        providers.append(
            {
                "key": key,
                "label": config.get("label", key),
                "endpoint": config.get("url") or config.get("base_url") or "",
                "api_key_set": bool(config.get("api_key")),
            }
        )

    context = {
        "rows": rows,
        "kinds": kind_tabs,
        "kind": kind,
        "total_datasets": total_datasets,
        "ready_versions": ready_versions,
        "total_records": total_records,
        "unavailable": unavailable,
        "providers": providers,
        "can_manage": request.user.has_capability("manage_datasets"),
        "page_title": "Biomedical datasets",
        "page_subtitle": "Registry of public sources and import history",
    }
    return render(request, "datasets/list.html", context)


@login_required
def dataset_detail(request, slug):
    versions_prefetch = Prefetch(
        "versions",
        queryset=DatasetVersion.objects.order_by("-version").prefetch_related("import_logs"),
    )
    dataset = get_object_or_404(
        Dataset.objects.prefetch_related(versions_prefetch), slug=slug
    )

    versions = list(dataset.versions.all())
    for version in versions:
        version.schema_report_json = (
            json.dumps(version.schema_report, indent=2, sort_keys=True)
            if version.schema_report
            else ""
        )
        for log in version.import_logs.all():
            log.errors_json = (
                json.dumps(log.errors, indent=2, sort_keys=True) if log.errors else ""
            )
            log.missing_value_json = (
                json.dumps(log.missing_value_report, indent=2, sort_keys=True)
                if log.missing_value_report
                else ""
            )

    context = {
        "dataset": dataset,
        "versions": versions,
        "import_command": f"python manage.py import_biomedical_data --source {dataset.slug}",
        "page_title": dataset.name,
        "page_subtitle": dataset.get_kind_display(),
    }
    return render(request, "datasets/detail.html", context)
