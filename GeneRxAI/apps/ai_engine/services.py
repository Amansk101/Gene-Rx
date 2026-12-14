"""Application services for the AI engine.

The views stay thin: every model call, every saved analysis and every training
run goes through this module.  The rules it enforces are the ones the platform
promises to its users:

* only *registered* artifacts are used for scoring (no ad-hoc fits),
* every saved result carries the model version, its held-out metrics, the
  documented score interpretation and the documented limitations,
* a missing artifact produces a clear, actionable error instead of a fake
  prediction.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from django.utils import timezone

logger = logging.getLogger("generx.ai_engine")

TASK_ORDER = ["drug_repurposing", "drug_response", "adverse_reaction", "drug_interaction"]

TASK_PURPOSE = {
    "drug_repurposing": "Ranks candidate drugs for a disease from chemistry, target and disease–gene evidence.",
    "drug_response": "Classifies CPIC actionability evidence from pharmacogene, phenotype and activity features.",
    "adverse_reaction": "Estimates FAERS reporting-disproportionality signals per drug / reaction category.",
    "drug_interaction": "Estimates whether interaction evidence is documented for a drug pair.",
}

IMPORT_HINT = "python manage.py import_biomedical_data --source all"
REGISTER_HINT = "python manage.py register_sources"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def task_command(task: str) -> str:
    from ml.models.registry import TASK_COMMANDS

    return TASK_COMMANDS.get(task, "")


def active_version(task: str):
    """The active ``MLModelVersion`` for a task, or ``None``."""
    from ml.models import registry

    try:
        return registry.get_active_version(task)
    except Exception:  # noqa: BLE001 - registry unavailable before migrations
        return None


def model_status(task: str) -> dict[str, Any]:
    """Availability summary used by every AI page."""
    from ml.inference import active_model

    return active_model(task)


# ---------------------------------------------------------------------------
# ML console (models + training jobs)
# ---------------------------------------------------------------------------
def model_console() -> dict[str, Any]:
    """Everything the AI Models console renders, from real records."""
    from ml.training.common import available_optional_engines
    from ml.training.runner import TASK_LABELS

    from apps.ai_engine.models import MLModel, MLModelVersion, TrainingJob

    models = {m.task_type: m for m in MLModel.objects.prefetch_related("versions")}
    rows = []
    for task in TASK_ORDER:
        model = models.get(task)
        active = model.active_version if model else None
        latest_job = (
            TrainingJob.objects.filter(model=model).order_by("-created_at").first() if model else None
        )
        rows.append(
            {
                "task": task,
                "label": TASK_LABELS.get(task, task),
                "purpose": TASK_PURPOSE.get(task, ""),
                "slug": model.slug if model else None,
                "name": model.name if model else TASK_LABELS.get(task, task),
                "target_label": model.target_label if model else "",
                "description": model.description if model else "",
                "available": bool(model and model.is_available),
                "version_count": model.version_count if model else 0,
                "active": active,
                "latest_job": latest_job,
                "command": task_command(task),
                "url": None,
            }
        )

    return {
        "rows": rows,
        "engines": available_optional_engines(),
        "active_count": sum(1 for row in rows if row["available"]),
        "total_count": len(rows),
        "version_count": MLModelVersion.objects.count(),
        "job_counts": {
            status: TrainingJob.objects.filter(status=status).count()
            for status in TrainingJob.Status.values
        },
        "total_jobs": TrainingJob.objects.count(),
        "import_hint": IMPORT_HINT,
    }


def job_rows(limit: int | None = None):
    from apps.ai_engine.models import TrainingJob

    queryset = TrainingJob.objects.select_related("model", "requested_by", "produced_version")
    return queryset[:limit] if limit else queryset


def model_console_payload(console: dict[str, Any] | None = None) -> dict[str, Any]:
    """JSON-safe rendering of :func:`model_console` for the REST API.

    ``model_console`` deliberately keeps the ``MLModelVersion`` / ``TrainingJob``
    instances so the HTML templates can call their model methods
    (``metric_summary``, ``get_status_display`` …).  The API must not leak model
    instances, so this flattens every row to plain, serialisable data.
    """
    console = model_console() if console is None else console
    rows = []
    for row in console["rows"]:
        active = row["active"]
        latest_job = row["latest_job"]
        rows.append(
            {
                **{k: v for k, v in row.items() if k not in {"active", "latest_job"}},
                "active": (
                    {
                        "id": active.pk,
                        "version": active.version,
                        "algorithm": active.algorithm,
                        "library": active.library,
                        "trained_at": active.trained_at,
                        "metric_summary": active.metric_summary,
                        "metrics": active.metrics,
                        "score_interpretation": active.score_interpretation,
                        "limitations": active.limitations,
                    }
                    if active
                    else None
                ),
                "latest_job": (
                    {
                        "id": latest_job.pk,
                        "status": latest_job.status,
                        "status_label": latest_job.get_status_display(),
                        "created_at": latest_job.created_at,
                    }
                    if latest_job
                    else None
                ),
            }
        )
    return {**{k: v for k, v in console.items() if k != "rows"}, "rows": rows}


def explainability_overview() -> dict[str, Any]:
    """Global and local explainability, assembled from registered artifacts.

    Everything returned here is real stored data — nothing is synthesised:

    * ``MLModelVersion.metrics['top_features']`` holds the out-of-sample
      permutation importances computed when the model was trained.
    * ``Prediction`` rows hold the per-inference SHAP / permutation
      attributions recorded at scoring time.

    When a model predates this instrumentation the corresponding section stays
    empty so the UI can show an honest empty state.
    """
    from apps.ai_engine.models import MLModelVersion, Prediction

    global_rows: list[dict[str, Any]] = []
    for version in (
        MLModelVersion.objects.filter(is_active=True)
        .select_related("model", "dataset_version")
        .order_by("model__name")
    ):
        raw = list((version.metrics or {}).get("top_features") or [])[:12]
        peak = max((float(f.get("importance_mean") or 0) for f in raw), default=0.0)
        features = [
            {
                "feature": f.get("feature", "—"),
                "importance": float(f.get("importance_mean") or 0),
                "std": f.get("importance_std"),
                "pct": round(100 * max(float(f.get("importance_mean") or 0), 0) / peak, 1) if peak > 0 else 0,
            }
            for f in raw
        ]
        global_rows.append(
            {
                "model": version.model,
                "version": version,
                "features": features,
                "feature_total": len(version.feature_names or []),
                "metric": version.primary_metric,
                "metric_summary": version.metric_summary,
                "score_interpretation": version.score_interpretation,
                "limitations": version.limitations,
                # Real-node network for the 3D viewer: the hub is the model
                # version, every leaf is a measured permutation importance.
                "network": {
                    "center": f"{version.model.name} v{version.version}",
                    "nodes": [
                        {"label": f["feature"], "weight": f["importance"]}
                        for f in features
                    ],
                },
                "graph_id": f"explain-network-{len(global_rows)}",
            }
        )

    predictions = (
        Prediction.objects.select_related("model_version", "model_version__model", "requested_by")
        .order_by("-created_at")
    )
    explained = predictions.exclude(method="")
    return {
        "global_rows": global_rows,
        "global_total": len(global_rows),
        "predictions": list(predictions[:20]),
        "prediction_total": predictions.count(),
        "explained_total": explained.count(),
        "methods": sorted(set(explained.values_list("method", flat=True))),
    }


def train_now(
    task: str,
    *,
    user=None,
    seed: int | None = None,
    iterations: int = 12,
    cv_folds: int = 3,
    request=None,
) -> dict[str, Any]:
    """Run a training job synchronously and audit the outcome."""
    from ml import config
    from ml.training.runner import TASK_LABELS, train_task

    from apps.administration.models import AuditLog
    from apps.accounts.models import UserActivity

    if task not in TASK_ORDER:
        raise ValueError(f"Unknown task '{task}'.")

    result = train_task(
        task,
        user=user,
        seed=config.RANDOM_SEED if seed is None else seed,
        search_iterations=iterations,
        cv_folds=cv_folds,
        execution_mode="sync",
    )

    description = f"{TASK_LABELS.get(task, task)}: {result['status']}"
    if result.get("version"):
        description += f" ({result['version']})"
    AuditLog.record(
        AuditLog.Action.TRAINING,
        user=user,
        request=request,
        entity_type="TrainingJob",
        entity_id=result.get("job_id") or "",
        description=description[:255],
        task=task,
        status=result["status"],
        rows=result.get("rows"),
    )
    if getattr(user, "is_authenticated", False):
        UserActivity.record(
            user,
            UserActivity.Action.TRAINING,
            description=description,
            task=task,
            status=result["status"],
        )
    return result


# ---------------------------------------------------------------------------
# Saved analyses
# ---------------------------------------------------------------------------
def analysis_queryset(user):
    from apps.ai_engine.models import AnalysisResult

    queryset = AnalysisResult.objects.select_related("model_version", "model_version__model", "project")
    if user.has_capability("review_analyses"):
        return queryset
    return queryset.filter(user=user)


def save_analysis(
    *,
    analysis_type: str,
    title: str,
    user,
    output: dict,
    input_payload: dict | None = None,
    evidence: list | None = None,
    limitations: str = "",
    method_note: str = "",
    task: str | None = None,
    project=None,
) -> "object":
    """Persist an :class:`AnalysisResult` with full provenance."""
    from apps.ai_engine.models import AnalysisResult

    version = active_version(task) if task else None
    analysis = AnalysisResult.objects.create(
        analysis_type=analysis_type,
        title=title[:255],
        user=user,
        project=project,
        model_version=version,
        dataset_version=getattr(version, "dataset_version", None),
        input_payload=input_payload or {},
        output=output,
        evidence=evidence or [],
        limitations=limitations,
        method_note=method_note[:255],
    )
    from apps.accounts.models import UserActivity

    if getattr(user, "is_authenticated", False):
        UserActivity.record(
            user,
            UserActivity.Action.ANALYSIS,
            description=f"{analysis.get_analysis_type_display()}: {analysis.title}",
            analysis_id=analysis.pk,
        )
    return analysis


def _method_note(payload: dict) -> str:
    model = payload.get("model") or {}
    method = payload.get("explanation_method")
    base = f"Trained model {model.get('algorithm')} v{model.get('version')}"
    if method == "shap":
        return base + " with SHAP feature attributions"
    if method:
        return base + f" with {method.replace('_', ' ')} attributions"
    return base


# ---------------------------------------------------------------------------
# Drug repurposing
# ---------------------------------------------------------------------------
def repurposing_overview() -> dict[str, Any]:
    """Catalogue/coverage summary for the repurposing module."""
    from apps.diseases.models import Disease, DiseaseGeneAssociation
    from apps.drugs.models import Drug, DrugDiseaseAssociation, DrugTarget

    return {
        "drugs": Drug.objects.count(),
        "diseases": Disease.objects.count(),
        "targets": DrugTarget.objects.count(),
        "associations": DrugDiseaseAssociation.objects.count(),
        "disease_gene_links": DiseaseGeneAssociation.objects.count(),
        "model": model_status("drug_repurposing"),
        "import_hint": IMPORT_HINT,
    }


def run_repurposing(
    disease,
    *,
    user,
    top_k: int = 15,
    approved_only: bool = False,
    exclude_documented: bool = True,
    save: bool = True,
    project=None,
) -> dict[str, Any]:
    """Rank candidate drugs for a disease and (optionally) save the analysis."""
    from ml.inference import rank_drugs_for_disease

    payload = rank_drugs_for_disease(
        disease,
        top_k=top_k,
        approved_only=approved_only,
        exclude_documented=exclude_documented,
        explain=True,
    )

    explanations = {row["row"]: row for row in payload.get("explanations", [])}
    candidates = []
    for prediction in payload["predictions"]:
        explanation = explanations.get(prediction["row"], {})
        candidates.append(
            {
                "drug_id": prediction.get("drug_id"),
                "drug_name": prediction.get("drug_name"),
                "score": prediction.get("score"),
                "predicted_label": prediction.get("predicted_label"),
                "already_documented": prediction.get("already_documented"),
                "top_contributions": explanation.get("top_contributions", []),
                "explanation_method": explanation.get("method"),
            }
        )

    payload["candidates"] = candidates
    payload["analysis"] = None

    if save and candidates:
        output = {
            "disease": payload.get("disease"),
            "model": payload.get("model"),
            "candidates_scored": payload.get("candidates_scored"),
            "excluded_documented": payload.get("excluded_documented"),
            "candidates": candidates,
            "score_interpretation": payload.get("score_interpretation"),
            "explanation_method": payload.get("explanation_method"),
            "features_used": payload.get("features_used"),
        }
        evidence = [
            {
                "drug": candidate["drug_name"],
                "score": candidate["score"],
                "already_documented": candidate["already_documented"],
                "explanation": ", ".join(
                    f"{c['feature']} ({c['contribution']:+.3f})"
                    for c in (candidate.get("top_contributions") or [])[:4]
                ),
            }
            for candidate in candidates
        ]
        analysis = save_analysis(
            analysis_type="drug_repurposing",
            title=f"Candidate drugs for {disease.name}",
            user=user,
            output=output,
            input_payload={
                "disease_id": disease.pk,
                "disease_name": disease.name,
                "top_k": top_k,
                "approved_only": approved_only,
                "exclude_documented": exclude_documented,
            },
            evidence=evidence,
            limitations=payload.get("limitations", ""),
            method_note=_method_note(payload),
            task="drug_repurposing",
            project=project,
        )
        payload["analysis"] = analysis
    return payload


# ---------------------------------------------------------------------------
# Single-pair / single-context scoring (records a Prediction row)
# ---------------------------------------------------------------------------
def _record_prediction(task: str, payload: dict, *, user, input_payload: dict, duration_ms: int):
    from apps.ai_engine.models import Prediction
    from ml.io_utils import fingerprint

    version = active_version(task)
    if version is None:
        return None

    prediction = payload.get("prediction") or {}
    explanation = payload.get("explanation") or {}
    return Prediction.objects.create(
        model_version=version,
        requested_by=user if getattr(user, "is_authenticated", False) else None,
        input_payload=input_payload,
        input_fingerprint=fingerprint(input_payload),
        output={
            key: value
            for key, value in payload.items()
            if key not in {"explanations", "explanation"}
        },
        score=prediction.get("score"),
        predicted_label=str(prediction.get("predicted_label") or "")[:64],
        contributions=explanation.get("top_contributions", []),
        explanation=payload.get("explanation_note", ""),
        method=explanation.get("method", ""),
        duration_ms=max(0, int(duration_ms)),
    )


def score_pair(drug, disease, *, user, request=None) -> dict[str, Any]:
    """Score one drug–disease pair and record the prediction."""
    from ml.inference import score_drug_disease

    started = time.perf_counter()
    payload = score_drug_disease(drug, disease, explain=True)
    duration_ms = (time.perf_counter() - started) * 1000
    payload["prediction_record"] = _record_prediction(
        "drug_repurposing",
        payload,
        user=user,
        input_payload={"drug_id": drug.pk, "disease_id": disease.pk},
        duration_ms=duration_ms,
    )
    _audit_prediction(request, user, payload)
    return payload


def score_interaction_pair(drug_a, drug_b, *, user, request=None) -> dict[str, Any]:
    from ml.inference import score_interaction

    started = time.perf_counter()
    payload = score_interaction(drug_a, drug_b, explain=True)
    duration_ms = (time.perf_counter() - started) * 1000
    payload["prediction_record"] = _record_prediction(
        "drug_interaction",
        payload,
        user=user,
        input_payload={"drug_a_id": drug_a.pk, "drug_b_id": drug_b.pk},
        duration_ms=duration_ms,
    )
    _audit_prediction(request, user, payload)
    return payload


def score_reaction(drug, reaction_category: str, *, user, request=None) -> dict[str, Any]:
    from ml.inference import score_reaction_signal

    started = time.perf_counter()
    payload = score_reaction_signal(drug, reaction_category, explain=True)
    duration_ms = (time.perf_counter() - started) * 1000
    payload["prediction_record"] = _record_prediction(
        "adverse_reaction",
        payload,
        user=user,
        input_payload={"drug_id": drug.pk, "reaction_category": reaction_category},
        duration_ms=duration_ms,
    )
    _audit_prediction(request, user, payload)
    return payload


def score_response_context(
    gene_symbol: str,
    drug_name: str,
    phenotype: str,
    diplotypes: list[str] | None = None,
    *,
    user,
    request=None,
) -> dict[str, Any]:
    from ml.inference import score_response_context as _score

    started = time.perf_counter()
    payload = _score(gene_symbol, drug_name, phenotype, diplotypes or (), explain=True)
    duration_ms = (time.perf_counter() - started) * 1000
    payload["prediction_record"] = _record_prediction(
        "drug_response",
        payload,
        user=user,
        input_payload={
            "gene_symbol": gene_symbol,
            "drug_name": drug_name,
            "phenotype": phenotype,
            "diplotypes": list(diplotypes or []),
        },
        duration_ms=duration_ms,
    )
    _audit_prediction(request, user, payload)
    return payload


def _audit_prediction(request, user, payload: dict) -> None:
    from apps.administration.models import AuditLog

    record = payload.get("prediction_record")
    model = payload.get("model") or {}
    AuditLog.record(
        AuditLog.Action.PREDICTION,
        user=user,
        request=request,
        entity_type="Prediction",
        entity_id=getattr(record, "pk", ""),
        description=f"{payload.get('task')} prediction with {model.get('algorithm')} v{model.get('version')}"[:255],
        task=payload.get("task"),
        score=(payload.get("prediction") or {}).get("score"),
    )


# ---------------------------------------------------------------------------
# GenAI research assistant
# ---------------------------------------------------------------------------
def ask_assistant(
    question: str,
    *,
    user,
    extra_context: str = "",
    max_sources: int = 6,
    save: bool = False,
    project=None,
) -> dict[str, Any]:
    """Answer a research question from retrieved PubMed evidence."""
    from ml.rag import answer_question

    payload = answer_question(question, max_sources=max_sources, extra_context=extra_context)
    payload["analysis"] = None

    if save and payload.get("answer_mode") != "unavailable":
        analysis = save_analysis(
            analysis_type="assistant",
            title=f"Assistant: {question[:200]}",
            user=user,
            output={
                "question": payload.get("question"),
                "answer": payload.get("answer"),
                "answer_mode": payload.get("answer_mode"),
                "llm_provider": payload.get("llm_provider"),
                "sources": payload.get("sources"),
                "retrieved_documents": payload.get("retrieved_documents"),
                "retrieved_chunks": payload.get("retrieved_chunks"),
            },
            input_payload={"question": question, "max_sources": max_sources},
            evidence=payload.get("sources") or [],
            limitations=(
                "Answers are limited to the retrieved PubMed records for this question and to the "
                "configured language model. They are not clinical advice."
            ),
            method_note=(
                "LLM answer grounded in retrieved sources"
                if payload.get("answer_mode") == "llm"
                else "Retrieval-only evidence digest (no LLM configured)"
            ),
            task=None,
            project=project,
        )
        payload["analysis"] = analysis
    return payload


def assistant_overview() -> dict[str, Any]:
    """Configuration summary so the UI can state exactly how answers are produced."""
    from django.conf import settings

    from ml.rag.llm import llm_available
    from ml.rag.assistant import MAX_QUESTION_LENGTH

    config = getattr(settings, "RAG_CONFIG", {}) or {}
    llm_config = getattr(settings, "LLM_CONFIG", {}) or {}
    provider = llm_config.get("provider", "none")
    return {
        "llm_configured": bool(llm_available()),
        "llm_provider": provider if provider != "none" else "none",
        "llm_model": llm_config.get("model", ""),
        "top_k": config.get("top_k", 6),
        "chunk_size": config.get("chunk_size"),
        "max_question_length": MAX_QUESTION_LENGTH,
        "pubmed_url": (getattr(settings, "EXTERNAL_APIS", {}) or {}).get("pubmed", {}).get("url", ""),
    }


# ---------------------------------------------------------------------------
# Analysis detail
# ---------------------------------------------------------------------------
def serialize_analysis(analysis) -> dict[str, Any]:
    """Flatten a stored analysis for the HTML detail page."""
    output = analysis.output if isinstance(analysis.output, dict) else {"output": analysis.output}
    return {
        "analysis": analysis,
        "output": output,
        "candidates": output.get("candidates") or [],
        "sources": output.get("sources") or [],
        "evidence": analysis.evidence or [],
        "created_at": analysis.created_at,
        "generated_at": timezone.now(),
    }
