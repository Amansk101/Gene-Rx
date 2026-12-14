"""Public site views (landing page, contact, health probe, error handlers)."""
from __future__ import annotations

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.conf import settings
from django.db import DatabaseError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms import ContactForm
from .models import ContactMessage

logger = logging.getLogger("generx.core")


def _platform_stats() -> dict:
    """Collect real counts from the database.

    Every number rendered on the landing page originates from database
    records.  When the database is empty or not yet migrated the value is
    reported as ``None`` and the template renders an explicit "not loaded"
    state instead of a fabricated figure.
    """
    stats = {
        "drugs": None,
        "diseases": None,
        "genes": None,
        "datasets": None,
        "models": None,
        "active_model_versions": None,
        "analyses": None,
    }
    try:
        from apps.ai_engine.models import AnalysisResult, MLModel, MLModelVersion
        from apps.datasets.models import Dataset
        from apps.diseases.models import Disease, Gene
        from apps.drugs.models import Drug

        stats["drugs"] = Drug.objects.count()
        stats["diseases"] = Disease.objects.count()
        stats["genes"] = Gene.objects.count()
        stats["datasets"] = Dataset.objects.count()
        stats["models"] = MLModel.objects.count()
        stats["active_model_versions"] = MLModelVersion.objects.filter(is_active=True).count()
        stats["analyses"] = AnalysisResult.objects.count()
    except DatabaseError:  # pragma: no cover - un-migrated database
        logger.warning("Landing page stats unavailable: database not ready")
    except Exception:  # pragma: no cover - import safety
        logger.exception("Unexpected error collecting landing page stats")
    return stats


def _catalogue_rows(stats: dict) -> list[dict]:
    """Relative composition of the live catalogue for the hero bar chart.

    Percentages are computed against the largest category so the bars stay
    comparable, and the list is empty when no records exist so the template
    renders its explicit empty state rather than a fabricated chart.
    """
    rows = [
        {"label": "Drugs", "value": stats.get("drugs")},
        {"label": "Diseases", "value": stats.get("diseases")},
        {"label": "Genes", "value": stats.get("genes")},
        {"label": "Datasets", "value": stats.get("datasets")},
    ]
    values = [r["value"] for r in rows if isinstance(r["value"], int) and r["value"] > 0]
    if not values:
        return []
    top = max(values)
    for row in rows:
        value = row["value"] if isinstance(row["value"], int) else 0
        row["value"] = value
        row["pct"] = round(value / top * 100) if top else 0
    return rows


def _model_metrics() -> list[dict]:
    """Latest evaluation metrics per model for the landing page chart."""
    rows: list[dict] = []
    try:
        from apps.ai_engine.models import MLModelVersion

        qs = (
            MLModelVersion.objects.select_related("model")
            .filter(is_active=True)
            .order_by("model__name", "-trained_at")
        )
        seen: set[str] = set()
        for version in qs:
            if version.model.slug in seen:
                continue
            seen.add(version.model.slug)
            metrics = version.metrics or {}
            rows.append(
                {
                    "model": version.model.name,
                    "task": version.model.get_task_type_display(),
                    "algorithm": version.algorithm,
                    "version": version.version,
                    "metrics": metrics,
                }
            )
    except Exception:  # pragma: no cover
        logger.exception("Unable to collect model metrics for landing page")
    return rows


def _hero_metric() -> dict | None:
    """The best-performing active model version, for the hero integrity panel.

    Only real held-out metrics recorded on an ``MLModelVersion`` are used; when
    no version carries a ROC-AUC the panel renders an honest empty state.
    """
    try:
        from apps.ai_engine.models import MLModelVersion

        best = None
        for version in MLModelVersion.objects.select_related("model").filter(is_active=True):
            metrics = version.metrics or {}
            value = metrics.get("test_roc_auc")
            if isinstance(value, (int, float)) and (best is None or value > best["value"]):
                best = {"value": float(value), "version": version, "metrics": metrics}
        if best is None:
            return None

        metrics = best["metrics"]

        def pct(key):
            raw = metrics.get(key)
            return round(float(raw) * 100) if isinstance(raw, (int, float)) else None

        version = best["version"]
        return {
            "model": version.model.name,
            "algorithm": version.algorithm,
            "version": version.version,
            "roc_auc": best["value"],
            "roc_auc_pct": pct("test_roc_auc"),
            "pr_auc": metrics.get("test_pr_auc"),
            "pr_auc_pct": pct("test_pr_auc"),
            "f1": metrics.get("test_f1"),
            "f1_pct": pct("test_f1"),
            "accuracy": metrics.get("test_accuracy"),
            "accuracy_pct": pct("test_accuracy"),
            "test_rows": version.test_rows,
            "training_rows": version.training_rows,
        }
    except Exception:  # pragma: no cover - database not ready
        logger.exception("Unable to collect hero model metric")
        return None


def landing(request):
    stats = _platform_stats()
    context = {
        "stats": stats,
        "catalogue": _catalogue_rows(stats),
        "model_metrics": _model_metrics(),
        "hero_metric": _hero_metric(),
        "page_title": "GeneRx AI — AI-Driven Drug Repurposing & Personalized Pharmacogenomics",
    }
    return render(request, "core/landing.html", context)


@require_http_methods(["POST"])
def contact(request):
    form = ContactForm(request.POST)
    if form.is_valid():
        record = form.save()
        if settings.EMAIL_HOST:
            try:
                send_mail(
                    subject=f"[GeneRx AI] {record.subject}",
                    message=f"From: {record.name} <{record.email}>\n\n{record.message}",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[settings.DEFAULT_FROM_EMAIL],
                    fail_silently=True,
                )
            except Exception:  # pragma: no cover - SMTP misconfiguration
                logger.exception("Contact email delivery failed")
        messages.success(
            request,
            "Thank you — your message has been recorded. Our research team will follow up.",
        )
    else:
        messages.error(request, "Please correct the highlighted fields and try again.")
    return redirect("core:landing" + "#contact")


@login_required
@require_http_methods(["GET"])
def search(request):
    """Global catalogue search across drugs, diseases, genes and datasets."""
    query = (request.GET.get("q") or "").strip()
    groups: list[dict] = []
    if len(query) >= 2:
        from django.db.models import Q
        from django.urls import reverse

        from apps.datasets.models import Dataset
        from apps.diseases.models import Disease, Gene
        from apps.drugs.models import Drug

        drugs = Drug.objects.filter(
            Q(name__icontains=query) | Q(generic_name__icontains=query)
        ).order_by("name")[:8]
        diseases = Disease.objects.filter(name__icontains=query).order_by("name")[:8]
        genes = Gene.objects.filter(
            Q(symbol__icontains=query) | Q(name__icontains=query)
        ).order_by("symbol")[:8]
        datasets = Dataset.objects.filter(name__icontains=query).order_by("name")[:8]

        if drugs:
            groups.append({
                "label": "Drugs",
                "icon": "bi-capsule",
                "items": [
                    {"title": d.name, "subtitle": d.generic_name or d.get_drug_type_display(),
                     "url": reverse("drugs:detail", args=[d.pk])}
                    for d in drugs
                ],
            })
        if diseases:
            groups.append({
                "label": "Diseases",
                "icon": "bi-activity",
                "items": [
                    {"title": d.name, "subtitle": d.get_category_display() if hasattr(d, "get_category_display") else "",
                     "url": reverse("diseases:detail", args=[d.pk])}
                    for d in diseases
                ],
            })
        if genes:
            groups.append({
                "label": "Genes",
                "icon": "bi-diagram-2",
                "items": [
                    {"title": g.symbol, "subtitle": g.name, "url": reverse("diseases:gene_detail", args=[g.pk])}
                    for g in genes
                ],
            })
        if datasets:
            groups.append({
                "label": "Datasets",
                "icon": "bi-database",
                "items": [
                    {"title": d.name, "subtitle": d.get_category_display() if hasattr(d, "get_category_display") else "",
                     "url": reverse("datasets:detail", args=[d.slug])}
                    for d in datasets
                ],
            })
    total = sum(len(g["items"]) for g in groups)
    return render(
        request,
        "core/search.html",
        {"query": query, "groups": groups, "total": total, "page_title": f"Search: {query}" if query else "Search"},
    )


def healthz(request):
    """Lightweight readiness probe used by deployment platforms."""
    from django.db import connection

    db_ok = True
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:  # pragma: no cover
        db_ok = False
    payload = {
        "status": "ok" if db_ok else "degraded",
        "database": "up" if db_ok else "down",
        "llm_provider": settings.LLM_CONFIG.get("provider", "none"),
    }
    return JsonResponse(payload, status=200 if db_ok else 503)


# --------------------------------------------------------------------------
# Error handlers
# --------------------------------------------------------------------------
def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
