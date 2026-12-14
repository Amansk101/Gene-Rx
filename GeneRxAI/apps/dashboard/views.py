"""Dashboard: role-aware landing surface backed entirely by real records."""
from __future__ import annotations

import logging

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import render

from apps.ai_engine.models import AnalysisResult, MLModel, MLModelVersion, TrainingJob
from apps.datasets.models import Dataset, DatasetVersion
from apps.diseases.models import Disease, Gene
from apps.drugs.models import Drug, DrugDiseaseAssociation, DrugTarget
from apps.interactions.models import DrugInteraction
from apps.adverse_reactions.models import AdverseDrugReaction
from apps.pharmacogenomics.models import PharmacogeneGuideline
from apps.reports.models import GeneratedReport
from apps.research.models import ResearchProject

logger = logging.getLogger("generx.dashboard")


def _kpis(user) -> list[dict]:
    """Collect headline counts.  Every value is a real queryset count."""
    return [
        {"key": "drugs", "label": "Drugs", "value": Drug.objects.count(), "icon": "bi-capsule", "url": "drugs:list", "meta": "Curated compound records"},
        {"key": "diseases", "label": "Diseases", "value": Disease.objects.count(), "icon": "bi-activity", "url": "diseases:list", "meta": "Indexed disease entities"},
        {"key": "genes", "label": "Genes", "value": Gene.objects.count(), "icon": "bi-diagram-2", "url": "diseases:list", "meta": "Gene entities"},
        {"key": "targets", "label": "Drug–target links", "value": DrugTarget.objects.count(), "icon": "bi-bullseye", "url": "drugs:list", "meta": "Target evidence links"},
        {"key": "associations", "label": "Drug–disease links", "value": DrugDiseaseAssociation.objects.count(), "icon": "bi-link-45deg", "url": "drugs:list", "meta": "Indication evidence"},
        {"key": "interactions", "label": "Interactions", "value": DrugInteraction.objects.count(), "icon": "bi-shuffle", "url": "interactions:checker", "meta": "Curated interaction pairs"},
        {"key": "adr", "label": "Reaction records", "value": AdverseDrugReaction.objects.count(), "icon": "bi-exclamation-diamond", "url": "adverse_reactions:analyzer", "meta": "Adverse-event reports"},
        {"key": "pgx", "label": "PGx guidelines", "value": PharmacogeneGuideline.objects.count(), "icon": "bi-clipboard2-pulse", "url": "pharmacogenomics:analyzer", "meta": "Gene–drug guidance"},
        {"key": "datasets", "label": "Datasets", "value": Dataset.objects.count(), "icon": "bi-database", "url": "datasets:list", "meta": "Registered sources"},
        {"key": "models", "label": "Trained models", "value": MLModelVersion.objects.filter(is_active=True).count(), "icon": "bi-cpu", "url": "ai_engine:model_list", "meta": "Active model versions"},
        {"key": "analyses", "label": "My analyses", "value": AnalysisResult.objects.filter(user=user).count(), "icon": "bi-graph-up", "url": "research:project_list", "meta": "Run by you"},
        {"key": "projects", "label": "My projects", "value": ResearchProject.objects.filter(owner=user).count(), "icon": "bi-journal-medical", "url": "research:project_list", "meta": "Owned by you"},
    ]


def _readiness() -> list[dict]:
    """Data + model readiness checklist so gaps are visible, never hidden."""
    active_models = set(
        MLModelVersion.objects.filter(is_active=True).values_list("model__task_type", flat=True)
    )
    checks = [
        ("Drugs & targets imported", DrugTarget.objects.exists(), "drugs:list", "Run `import_biomedical_data` to load Open Targets / PubChem evidence."),
        ("Diseases & genes imported", Disease.objects.exists() and Gene.objects.exists(), "diseases:list", "Import Open Targets disease–target evidence."),
        ("Drug–disease associations", DrugDiseaseAssociation.objects.exists(), "drugs:list", "Import approved indications from Open Targets."),
        ("Adverse event records", AdverseDrugReaction.objects.exists(), "adverse_reactions:analyzer", "Import FAERS counts from OpenFDA."),
        ("Pharmacogenomic guidance", PharmacogeneGuideline.objects.exists(), "pharmacogenomics:analyzer", "Import CPIC guidelines and diplotypes."),
        ("Interaction records", DrugInteraction.objects.exists(), "interactions:checker", "Import label-derived interactions from OpenFDA."),
        ("Drug repurposing model trained", "drug_repurposing" in active_models, "ai_engine:model_list", "Train the repurposing engine from the AI Models console."),
        ("Drug response model trained", "drug_response" in active_models, "ai_engine:model_list", "Train the drug-response engine."),
        ("Adverse reaction model trained", "adverse_reaction" in active_models, "ai_engine:model_list", "Train the adverse-reaction engine."),
        ("Interaction model trained", "drug_interaction" in active_models, "ai_engine:model_list", "Train the interaction engine."),
    ]
    return [{"label": label, "done": done, "url": url, "hint": hint} for label, done, url, hint in checks]


@login_required
def home(request):
    user = request.user
    recent_analyses = (
        AnalysisResult.objects.filter(user=user).select_related("model_version", "project")[:8]
    )
    recent_jobs = TrainingJob.objects.select_related("model").order_by("-created_at")[:6]
    recent_reports = GeneratedReport.objects.filter(user=user).order_by("-created_at")[:5]
    active_version = MLModelVersion.objects.filter(is_active=True).select_related("model").order_by("-trained_at").first()

    readiness = _readiness()
    context = {
        "kpis": _kpis(user),
        "readiness": readiness,
        "readiness_done": sum(1 for c in readiness if c["done"]),
        "readiness_total": len(readiness),
        "recent_analyses": recent_analyses,
        "recent_jobs": recent_jobs,
        "recent_reports": recent_reports,
        "active_version": active_version,
        "page_title": f"Welcome, {user.display_name}",
        "page_subtitle": user.get_role_display(),
    }
    return render(request, "dashboard/home.html", context)


# --------------------------------------------------------------------------
# Chart data endpoints (Chart.js specifications)
# --------------------------------------------------------------------------
@login_required
def api_records_by_source(request):
    rows = (
        Dataset.objects.values("kind")
        .annotate(n=Count("id"))
        .order_by("-n")
    )
    labels = [dict(Dataset.Kind.choices).get(r["kind"], r["kind"]) for r in rows]
    data = [r["n"] for r in rows]
    return JsonResponse(
        {
            "type": "doughnut",
            "labels": labels,
            "datasets": [{"label": "Datasets", "data": data}],
            "empty": not rows,
            "empty_message": "No datasets registered yet.",
        }
    )


@login_required
def api_dataset_records(request):
    versions = (
        DatasetVersion.objects.select_related("dataset").order_by("-record_count")[:10]
    )
    labels = [f"{v.dataset.name} v{v.version}" for v in versions]
    data = [v.record_count for v in versions]
    return JsonResponse(
        {
            "type": "bar",
            "labels": labels,
            "datasets": [{"label": "Records imported", "data": data}],
            "options": {"indexAxis": "y"},
            "empty": not versions,
            "empty_message": "No dataset versions imported yet.",
        }
    )


@login_required
def api_model_metrics(request):
    versions = (
        MLModelVersion.objects.filter(is_active=True).select_related("model").order_by("model__name")
    )
    labels, roc, pr = [], [], []
    for version in versions:
        metrics = version.metrics or {}
        labels.append(version.model.name.replace(" Engine", ""))
        roc.append(metrics.get("test_roc_auc"))
        pr.append(metrics.get("test_pr_auc"))
    return JsonResponse(
        {
            "type": "bar",
            "labels": labels,
            "datasets": [
                {"label": "ROC-AUC", "data": roc},
                {"label": "PR-AUC", "data": pr},
            ],
            "empty": not versions,
            "empty_message": "No models trained yet — train a model to populate metrics.",
        }
    )


@login_required
def api_activity(request):
    from apps.accounts.models import UserActivity

    labels, counts = [], []
    activity = (
        UserActivity.objects.filter(user=request.user)
        .values("action")
        .annotate(n=Count("id"))
        .order_by("-n")
    )
    for row in activity:
        labels.append(dict(UserActivity.Action.choices).get(row["action"], row["action"]))
        counts.append(row["n"])
    return JsonResponse(
        {
            "type": "polarArea",
            "labels": labels,
            "datasets": [{"label": "My activity", "data": counts}],
            "empty": not activity,
            "empty_message": "No activity recorded yet.",
        }
    )
