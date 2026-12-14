"""AI-engine REST API (mounted under ``/api/v1/ai/``).

Read endpoints expose the model registry, training jobs, predictions and saved
analyses.  Write endpoints run the *same* service layer the HTML views use, so
the API and the UI can never diverge: only registered artifacts are ever used
and a missing model returns ``409`` with the exact command needed to train it.
"""
from __future__ import annotations

import logging

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.diseases.models import Disease
from apps.drugs.models import Drug

from . import serializers, services
from .models import AnalysisResult, MLModel, MLModelVersion, Prediction, TrainingJob

logger = logging.getLogger("generx.ai_engine.api")

PAGE_SIZE = 25


def _require(user, capability: str) -> None:
    if not user.has_capability(capability):
        raise PermissionDenied(
            f"Your role ({user.get_role_display()}) does not include the '{capability}' capability."
        )


def _paginated(request, queryset, serializer_class):
    paginator = Paginator(queryset, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    return Response(
        {
            "count": paginator.count,
            "page": page_obj.number,
            "pages": paginator.num_pages,
            "results": serializer_class(page_obj.object_list, many=True).data,
        }
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def model_list(request):
    _require(request.user, "view_model_registry")
    queryset = MLModel.objects.prefetch_related("versions")
    return Response(
        {
            "console": services.model_console_payload(),
            "results": serializers.MLModelSerializer(queryset, many=True).data,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def model_detail(request, slug):
    _require(request.user, "view_model_registry")
    model = get_object_or_404(MLModel, slug=slug)
    return Response(
        {
            "model": serializers.MLModelSerializer(model).data,
            "status": services.model_status(model.task_type),
            "versions": serializers.MLModelVersionSerializer(
                model.versions.order_by("-trained_at"), many=True
            ).data,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def version_list(request):
    _require(request.user, "view_model_registry")
    return _paginated(
        request, MLModelVersion.objects.select_related("model").order_by("-trained_at"),
        serializers.MLModelVersionSerializer,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def job_list(request):
    _require(request.user, "view_model_registry")
    queryset = services.job_rows()
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter in TrainingJob.Status.values:
        queryset = queryset.filter(status=status_filter)
    return _paginated(request, queryset, serializers.TrainingJobSerializer)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def job_detail(request, pk):
    _require(request.user, "view_model_registry")
    job = get_object_or_404(TrainingJob, pk=pk)
    return Response(serializers.TrainingJobSerializer(job).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def prediction_list(request):
    _require(request.user, "view_model_registry")
    return _paginated(
        request, Prediction.objects.select_related("model_version", "model_version__model"),
        serializers.PredictionSerializer,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def analysis_list(request):
    _require(request.user, "run_analysis")
    return _paginated(
        request, services.analysis_queryset(request.user), serializers.AnalysisResultSerializer
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def analysis_detail(request, pk):
    _require(request.user, "run_analysis")
    analysis = get_object_or_404(AnalysisResult, pk=pk)
    if analysis.user_id != request.user.pk and not request.user.has_capability("review_analyses"):
        raise PermissionDenied("You can only view your own saved analyses.")
    return Response(serializers.AnalysisResultSerializer(analysis).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def task_status(request, task):
    """Availability of the artifact backing a task, with the command to train it."""
    _require(request.user, "run_analysis")
    return Response(services.model_status(task))


# ---------------------------------------------------------------------------
# Write endpoints (score / train / ask)
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def repurposing(request):
    _require(request.user, "run_analysis")
    form = serializers.RepurposingRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    disease = get_object_or_404(Disease, pk=data["disease"])
    try:
        payload = services.run_repurposing(
            disease,
            user=request.user,
            top_k=data["top_k"],
            approved_only=data["approved_only"],
            exclude_documented=data["exclude_documented"],
            save=data["save"],
        )
    except Exception as exc:  # noqa: BLE001 - a missing model must not be a 500
        logger.warning("Repurposing API run failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    analysis = payload.get("analysis")
    payload["analysis"] = (
        serializers.AnalysisResultSerializer(analysis).data if analysis is not None else None
    )
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def score_pair(request):
    _require(request.user, "run_analysis")
    form = serializers.PairScoreRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    drug = get_object_or_404(Drug, pk=form.validated_data["drug"])
    disease = get_object_or_404(Disease, pk=form.validated_data["disease"])
    try:
        payload = services.score_pair(drug, disease, user=request.user, request=request)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Pair scoring failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    payload.pop("prediction_record", None)
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def score_interaction(request):
    _require(request.user, "run_analysis")
    form = serializers.InteractionScoreRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    drug_a = get_object_or_404(Drug, pk=form.validated_data["drug_a"])
    drug_b = get_object_or_404(Drug, pk=form.validated_data["drug_b"])
    try:
        payload = services.score_interaction_pair(drug_a, drug_b, user=request.user, request=request)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Interaction scoring failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    payload.pop("prediction_record", None)
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def score_reaction(request):
    _require(request.user, "run_analysis")
    form = serializers.ReactionSignalRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    drug = get_object_or_404(Drug, pk=form.validated_data["drug"])
    try:
        payload = services.score_reaction(
            drug, form.validated_data["reaction_category"], user=request.user, request=request
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Reaction-signal scoring failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    payload.pop("prediction_record", None)
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def score_response(request):
    _require(request.user, "run_analysis")
    form = serializers.ResponseContextRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    try:
        payload = services.score_response_context(
            data["gene_symbol"],
            data["drug_name"],
            data["phenotype"],
            data["diplotypes"],
            user=request.user,
            request=request,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Response-context scoring failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    payload.pop("prediction_record", None)
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def assistant(request):
    _require(request.user, "use_assistant")
    form = serializers.AssistantRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    try:
        payload = services.ask_assistant(
            data["question"],
            user=request.user,
            max_sources=data["max_sources"],
            save=data["save"],
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Assistant API query failed: %s", exc)
        return Response({"error": str(exc)}, status=409)
    if payload.get("analysis"):
        payload["analysis"] = serializers.AnalysisResultSerializer(payload["analysis"]).data
    return Response(payload)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def train(request):
    _require(request.user, "train_models")
    form = serializers.TrainRequestSerializer(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    try:
        outcome = services.train_now(
            data["task"],
            user=request.user,
            seed=data["seed"],
            iterations=data["iterations"],
            cv_folds=data["cv_folds"],
            request=request,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Training API run failed for %s", data["task"])
        return Response({"error": str(exc)}, status=409)
    return Response(outcome, status=200 if outcome["status"] == "succeeded" else 202)


app_name = "ai_engine_api"

urlpatterns = [
    path("ai/models/", model_list, name="model_list"),
    path("ai/models/<slug:slug>/", model_detail, name="model_detail"),
    path("ai/versions/", version_list, name="version_list"),
    path("ai/jobs/", job_list, name="job_list"),
    path("ai/jobs/<int:pk>/", job_detail, name="job_detail"),
    path("ai/predictions/", prediction_list, name="prediction_list"),
    path("ai/analyses/", analysis_list, name="analysis_list"),
    path("ai/analyses/<int:pk>/", analysis_detail, name="analysis_detail"),
    path("ai/status/<str:task>/", task_status, name="task_status"),
    path("ai/repurposing/", repurposing, name="repurposing"),
    path("ai/score/pair/", score_pair, name="score_pair"),
    path("ai/score/interaction/", score_interaction, name="score_interaction"),
    path("ai/score/reaction/", score_reaction, name="score_reaction"),
    path("ai/score/response/", score_response, name="score_response"),
    path("ai/assistant/", assistant, name="assistant"),
    path("ai/train/", train, name="train"),
]
