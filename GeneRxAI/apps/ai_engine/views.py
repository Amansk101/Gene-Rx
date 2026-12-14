"""AI-engine web views: repurposing, assistant, model console, jobs, analyses.

The views are deliberately thin.  Every prediction, every saved analysis and
every training run is delegated to :mod:`.services`, which in turn only ever
uses artifacts that are registered in the model registry.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.permissions import capability_required
from apps.diseases.models import Disease

from . import services
from .forms import AssistantForm, RepurposingForm, TrainForm
from .models import AnalysisResult, MLModel, TrainingJob

logger = logging.getLogger("generx.ai_engine.views")

PAGE_SIZE = 25


def _reaction_choices() -> list[tuple[str, str]]:
    """Reaction categories that actually exist in the imported records."""
    from apps.adverse_reactions.models import AdverseDrugReaction

    values = (
        AdverseDrugReaction.objects.exclude(reaction_category="")
        .values_list("reaction_category", flat=True)
        .distinct()
        .order_by("reaction_category")
    )
    seen: list[tuple[str, str]] = []
    for value in values:
        label = value.replace("_", " ").strip().capitalize()
        seen.append((value, label))
    return seen


def _attach_pubchem_cids(candidates: list[dict]) -> None:
    """Attach each candidate's real PubChem CID (empty when none recorded)."""
    from apps.drugs.models import Drug

    ids = [c.get("drug_id") for c in candidates if c.get("drug_id")]
    cid_map = dict(
        Drug.objects.filter(pk__in=ids).values_list("pk", "pubchem_cid")
    )
    for candidate in candidates:
        candidate["pubchem_cid"] = cid_map.get(candidate.get("drug_id"), "") or ""


# ---------------------------------------------------------------------------
# Drug repurposing
# ---------------------------------------------------------------------------
@login_required
@capability_required("run_analysis")
def repurposing(request):
    overview = services.repurposing_overview()
    form = RepurposingForm(request.POST or None)
    result = None
    error = None

    if request.method == "POST" and form.is_valid():
        try:
            result = services.run_repurposing(
                form.cleaned_data["disease"],
                user=request.user,
                top_k=form.cleaned_data["top_k"],
                approved_only=form.cleaned_data["approved_only"],
                exclude_documented=form.cleaned_data["exclude_documented"],
                save=True,
            )
        except Exception as exc:  # noqa: BLE001 - surface the real reason
            logger.warning("Repurposing run failed: %s", exc)
            error = str(exc)

    if result and result.get("candidates"):
        _attach_pubchem_cids(result["candidates"])

    context = {
        "form": form,
        "result": result,
        "error": error,
        "overview": overview,
        "import_hint": services.IMPORT_HINT,
        "page_title": "Drug repurposing",
        "page_subtitle": "Rank candidate drugs for a disease from the trained repurposing model",
    }
    return render(request, "ai_engine/repurposing.html", context)


# ---------------------------------------------------------------------------
# GenAI research assistant
# ---------------------------------------------------------------------------
@login_required
@capability_required("use_assistant")
def assistant(request):
    overview = services.assistant_overview()
    form = AssistantForm(request.POST or None)
    result = None
    error = None

    if request.method == "POST" and form.is_valid():
        try:
            result = services.ask_assistant(
                form.cleaned_data["question"],
                user=request.user,
                save=True,
            )
        except Exception as exc:  # noqa: BLE001 - surface the real reason
            logger.warning("Assistant query failed: %s", exc)
            error = str(exc)

    context = {
        "form": form,
        "result": result,
        "error": error,
        "overview": overview,
        "page_title": "GenAI research assistant",
        "page_subtitle": "Source-grounded answers from retrieved PubMed evidence",
    }
    return render(request, "ai_engine/assistant.html", context)


# ---------------------------------------------------------------------------
# Model console
# ---------------------------------------------------------------------------
@login_required
@capability_required("view_model_registry")
def model_list(request):
    console = services.model_console()
    train_form = TrainForm(request.POST or None)

    if request.method == "POST":
        if not request.user.has_capability("train_models"):
            raise PermissionDenied(
                f"Your role ({request.user.get_role_display()}) does not include the "
                "'train_models' capability."
            )
        if train_form.is_valid():
            task = train_form.cleaned_data["task"]
            try:
                outcome = services.train_now(
                    task,
                    user=request.user,
                    seed=train_form.cleaned_data["seed"],
                    iterations=train_form.cleaned_data["iterations"],
                    cv_folds=train_form.cleaned_data["cv_folds"],
                    request=request,
                )
            except Exception as exc:  # noqa: BLE001 - surface the real reason
                logger.exception("Training run failed for %s", task)
                messages.error(request, f"Training failed: {exc}")
            else:
                if outcome["status"] == "succeeded":
                    messages.success(request, outcome["message"])
                elif outcome["status"] == "blocked":
                    messages.warning(request, f"Training blocked: {outcome['message']}")
                else:
                    messages.error(request, f"Training failed: {outcome['message']}")
            return redirect("ai_engine:model_list")

    context = {
        "console": console,
        "train_form": train_form,
        "can_train": request.user.has_capability("train_models"),
        "page_title": "ML models",
        "page_subtitle": "Registered artifacts, held-out metrics and training controls",
    }
    return render(request, "ai_engine/model_list.html", context)


@login_required
@capability_required("view_model_registry")
def model_detail(request, slug):
    model = get_object_or_404(MLModel, slug=slug)
    versions = model.versions.select_related("dataset_version", "trained_by").order_by("-trained_at")
    jobs = model.training_jobs.select_related("requested_by", "produced_version").order_by("-created_at")[:20]
    active = model.active_version
    context = {
        "model": model,
        "versions": versions,
        "jobs": jobs,
        "active": active,
        "status": services.model_status(model.task_type),
        "page_title": model.name,
        "page_subtitle": model.target_label or model.get_task_type_display(),
    }
    return render(request, "ai_engine/model_detail.html", context)


@login_required
@capability_required("view_model_registry")
def job_list(request):
    job_type = (request.GET.get("status") or "").strip()
    queryset = services.job_rows()
    if job_type in TrainingJob.Status.values:
        queryset = queryset.filter(status=job_type)
    paginator = Paginator(queryset, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    context = {
        "page_obj": page_obj,
        "jobs": page_obj.object_list,
        "statuses": TrainingJob.Status.choices,
        "active_status": job_type,
        "total_count": paginator.count,
        "page_title": "Training jobs",
        "page_subtitle": "Every training run, its configuration and outcome",
    }
    return render(request, "ai_engine/job_list.html", context)


@login_required
@capability_required("view_model_registry")
def job_detail(request, pk):
    job = get_object_or_404(
        TrainingJob.objects.select_related("model", "requested_by", "produced_version", "dataset_version"),
        pk=pk,
    )
    context = {
        "job": job,
        "page_title": f"Training job #{job.pk}",
        "page_subtitle": job.model.name,
    }
    return render(request, "ai_engine/job_detail.html", context)


# ---------------------------------------------------------------------------
# Explainable AI
# ---------------------------------------------------------------------------
@login_required
@capability_required("view_model_registry")
def explainability(request):
    context = {
        **services.explainability_overview(),
        "page_title": "Explainable AI",
        "page_subtitle": "Global feature importance and per-prediction attributions",
    }
    return render(request, "ai_engine/explainability.html", context)


# ---------------------------------------------------------------------------
# Saved analyses
# ---------------------------------------------------------------------------
@login_required
@capability_required("run_analysis")
def analysis_detail(request, pk):
    analysis = get_object_or_404(
        AnalysisResult.objects.select_related("model_version", "model_version__model", "project", "user", "dataset_version"),
        pk=pk,
    )
    if analysis.user_id != request.user.pk and not request.user.has_capability("review_analyses"):
        raise PermissionDenied("You can only view your own saved analyses.")

    context = {
        **services.serialize_analysis(analysis),
        "page_title": analysis.title,
        "page_subtitle": analysis.get_analysis_type_display(),
    }
    return render(request, "ai_engine/analysis_detail.html", context)


# ---------------------------------------------------------------------------
# JSON helpers for the pages (charts, single-pair scoring)
# ---------------------------------------------------------------------------
@login_required
@capability_required("view_model_registry")
def api_model_chart(request):
    """Doughnut of registered vs. untrained tasks (real registry counts)."""
    console = services.model_console()
    trained = console["active_count"]
    untrained = console["total_count"] - trained
    return JsonResponse(
        {
            "type": "doughnut",
            "labels": ["Trained", "Not trained"],
            "datasets": [{"label": "Tasks", "data": [trained, untrained]}],
            "title": "Model availability",
            "legend": True,
        }
    )


@login_required
@capability_required("run_analysis")
def api_repurposing_chart(request):
    """Bar chart of candidate scores for a disease (live model output)."""
    disease_id = (request.GET.get("disease") or "").strip()
    if not disease_id.isdigit():
        return JsonResponse({"error": "A numeric ?disease=<id> is required."}, status=400)
    disease = Disease.objects.filter(pk=int(disease_id)).first()
    if disease is None:
        return JsonResponse({"error": "Disease not found."}, status=404)
    try:
        payload = services.run_repurposing(
            disease,
            user=request.user,
            top_k=15,
            exclude_documented=True,
            save=False,
        )
    except Exception as exc:  # noqa: BLE001 - surface the real reason
        return JsonResponse({"error": str(exc)}, status=409)

    candidates = payload["candidates"]
    return JsonResponse(
        {
            "type": "bar",
            "labels": [c["drug_name"] for c in candidates],
            "datasets": [
                {
                    "label": "Model score",
                    "data": [c["score"] for c in candidates],
                }
            ],
            "title": f"Candidate scores — {disease.name}",
        }
    )


@login_required
@capability_required("run_analysis")
def api_reaction_categories(request):
    """Reaction-category vocabulary present in the imported records."""
    return JsonResponse({"categories": [{"value": v, "label": l} for v, l in _reaction_choices()]})
