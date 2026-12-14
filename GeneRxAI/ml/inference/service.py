"""Inference + explanation service.

The web layer never scores anything by hand: every model output on the platform
flows through this module, which guarantees that

* scoring uses the **registered artifact** (never an ad-hoc fit on the fly),
* the feature frame is built with the same code that produced the training data,
  so schema drift is impossible,
* every prediction is accompanied by the model version, its held-out metrics, the
  documented score interpretation and the documented limitations, and
* feature attributions are labelled with the method that produced them — SHAP
  when it is installed, otherwise an explicitly-named deterministic surrogate.

When no artifact is registered the caller receives a :class:`ModelUnavailable`
error carrying the exact training command to run.  Nothing is ever invented.
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger("generx.ml.inference")

TASK_LABELS = {
    "drug_repurposing": "Drug Repurposing Engine",
    "drug_response": "Drug Response Engine",
    "adverse_reaction": "Adverse Reaction Engine",
    "drug_interaction": "Drug Interaction Engine",
}

#: Human-readable explanation of each attribution method this service can return.
METHOD_NOTES = {
    "shap": (
        "SHAP values computed with the installed `shap` package. Additive feature attributions in the "
        "model's output score; positive values push the score up."
    ),
    "linear_contribution": (
        "Exact contribution of each transformed feature to the linear decision function "
        "(coefficient x transformed value). Computed by GeneRx because `shap` is not installed."
    ),
    "importance_weighted_activation": (
        "Surrogate attribution: the model's own global feature importance multiplied by the row's "
        "standardised feature value. This is NOT a SHAP value — it is a directional heuristic that "
        "shows which of the globally important features this row activates. Install `shap` for exact "
        "additive attributions."
    ),
}


class ModelUnavailable(LookupError):
    """Raised when a task has no registered, usable model artifact."""


# ---------------------------------------------------------------------------
# Registry helpers
# ---------------------------------------------------------------------------
def active_model(task: str) -> dict[str, Any]:
    """Describe the active artifact for ``task`` without raising."""
    from ..models import registry

    info: dict[str, Any] = {
        "task": task,
        "label": TASK_LABELS.get(task, task),
        "available": False,
        "version": None,
        "algorithm": None,
        "library": None,
        "trained_at": None,
        "metrics": {},
        "score_interpretation": "",
        "limitations": "",
        "message": "",
        "train_command": registry.TASK_COMMANDS.get(task, ""),
    }
    try:
        version = registry.get_active_version(task)
    except Exception as exc:  # noqa: BLE001 - registry unavailable (e.g. before migrations)
        info["message"] = f"Model registry is unavailable: {exc}"
        return info

    if version is None:
        info["message"] = (
            f"No trained model is registered for '{task}'. Train one first with "
            f"`{info['train_command']}` or from the AI Models console."
        )
        return info

    info.update(
        {
            "available": True,
            "version": version.version,
            "algorithm": version.algorithm,
            "library": version.library,
            "trained_at": version.trained_at.isoformat(timespec="seconds") if version.trained_at else None,
            "metrics": dict(version.metrics or {}),
            "score_interpretation": version.score_interpretation,
            "limitations": version.limitations,
            "training_rows": version.training_rows,
            "test_rows": version.test_rows,
        }
    )
    return info


def available_tasks() -> dict[str, dict[str, Any]]:
    return {task: active_model(task) for task in TASK_LABELS}


def _load(task: str):
    from ..models import registry

    try:
        return registry.load_pipeline(task)
    except LookupError as exc:
        raise ModelUnavailable(str(exc)) from exc


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def score_frame(task: str, frame: pd.DataFrame, *, explain: bool = True, top_features: int = 8) -> dict[str, Any]:
    """Score a feature frame that already matches the training schema.

    ``frame`` must be produced by the matching ``ml.features.engineering``
    builder so that column names and semantics are identical to training.
    """
    if frame is None or len(frame) == 0:
        raise ValueError("No rows were supplied to score.")

    version, artifact = _load(task)
    pipeline = artifact["pipeline"]
    model = pipeline.named_steps.get("clf") if hasattr(pipeline, "named_steps") else pipeline

    numeric = list(artifact.get("numeric_features") or [])
    categorical = list(artifact.get("categorical_features") or [])
    columns = [c for c in numeric + categorical if c in frame.columns]
    missing = [c for c in numeric + categorical if c not in frame.columns]
    if not columns:
        raise ValueError(
            "The supplied frame does not contain any of the columns the model was trained on "
            f"({numeric + categorical})."
        )

    X = frame[columns]
    notes: list[str] = []
    if missing:
        notes.append(
            "The following training features were absent from the input and were imputed by the "
            f"persisted preprocessing pipeline: {', '.join(missing)}."
        )

    proba = None
    if hasattr(pipeline, "predict_proba"):
        proba = np.asarray(pipeline.predict_proba(X))
    predictions_raw = np.asarray(pipeline.predict(X))
    classes = [str(c) for c in getattr(model, "classes_", [])]

    predictions: list[dict[str, Any]] = []
    for index in range(len(X)):
        entry: dict[str, Any] = {"row": index, "predicted_label": str(predictions_raw[index])}
        if proba is not None:
            if proba.ndim == 2 and proba.shape[1] == 2:
                entry["score"] = float(proba[index, 1])
                entry["positive_class"] = classes[1] if len(classes) > 1 else "1"
                entry["class_probabilities"] = {
                    classes[i] if i < len(classes) else str(i): float(proba[index, i])
                    for i in range(proba.shape[1])
                }
            elif proba.ndim == 2:
                entry["score"] = float(np.max(proba[index]))
                entry["class_probabilities"] = {
                    classes[i] if i < len(classes) else str(i): float(proba[index, i])
                    for i in range(proba.shape[1])
                }
        else:
            entry["score"] = float(predictions_raw[index])
        predictions.append(entry)

    payload: dict[str, Any] = {
        "task": task,
        "model": {
            "version": version.version,
            "algorithm": version.algorithm,
            "library": version.library,
            "trained_at": version.trained_at.isoformat(timespec="seconds") if version.trained_at else None,
            "training_rows": version.training_rows,
            "test_rows": version.test_rows,
            "metrics": dict(version.metrics or {}),
            "dataset_version": str(version.dataset_version) if version.dataset_version_id else None,
        },
        "score_interpretation": version.score_interpretation,
        "limitations": version.limitations,
        "predictions": predictions,
        "features_used": columns,
        "features_imputed": missing,
        "explanations": [],
        "explanation_method": None,
        "explanation_note": "",
        "notes": notes,
    }

    if explain and len(frame) > 0:
        explanations, method = explain_predictions(
            artifact, frame[columns], top_features=top_features
        )
        payload["explanations"] = explanations
        payload["explanation_method"] = method
        payload["explanation_note"] = METHOD_NOTES.get(method, "")
    return payload


def explain_predictions(artifact: dict[str, Any], frame: pd.DataFrame, *, top_features: int = 8) -> tuple[list[dict], str]:
    """Per-row feature attributions using SHAP when available, else a surrogate."""
    pipeline = artifact["pipeline"]
    prep = pipeline.named_steps.get("prep") if hasattr(pipeline, "named_steps") else None
    model = pipeline.named_steps.get("clf") if hasattr(pipeline, "named_steps") else pipeline
    if prep is None:
        return [], ""

    from ..preprocessing.pipeline import feature_names_out

    try:
        transformed = np.asarray(prep.transform(frame), dtype=float)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not transform frame for explanation: %s", exc)
        return [], ""

    names = list(artifact.get("feature_names") or []) or feature_names_out(
        prep, list(artifact.get("numeric_features") or []), list(artifact.get("categorical_features") or [])
    )
    if len(names) != transformed.shape[1]:
        names = [f"feature_{i}" for i in range(transformed.shape[1])]

    matrix, method = _attribution_matrix(model, transformed)

    explanations: list[dict[str, Any]] = []
    for index in range(transformed.shape[0]):
        contributions = [
            {
                "feature": names[i],
                "value": float(transformed[index, i]),
                "contribution": float(matrix[index, i]),
            }
            for i in range(transformed.shape[1])
        ]
        contributions.sort(key=lambda row: -abs(row["contribution"]))
        explanations.append(
            {
                "row": index,
                "method": method,
                "top_contributions": contributions[:top_features],
                "total_contribution": float(np.sum(matrix[index])),
            }
        )
    return explanations, method


def _attribution_matrix(model, transformed: np.ndarray) -> tuple[np.ndarray, str]:
    """Return an (n_rows, n_features) attribution matrix plus its method name."""
    shap_matrix = _try_shap(model, transformed)
    if shap_matrix is not None:
        return shap_matrix, "shap"

    coef = getattr(model, "coef_", None)
    if coef is not None:
        coef = np.asarray(coef, dtype=float)
        weights = coef[0] if coef.ndim == 2 and coef.shape[0] == 1 else np.mean(coef, axis=0)
        return transformed * weights, "linear_contribution"

    importances = getattr(model, "feature_importances_", None)
    if importances is not None:
        importances = np.asarray(importances, dtype=float)
        if importances.shape[0] == transformed.shape[1]:
            return transformed * importances, "importance_weighted_activation"

    # Last resort: a constant-zero attribution is reported honestly as unavailable.
    return np.zeros_like(transformed), "unavailable"


def _try_shap(model, transformed: np.ndarray) -> np.ndarray | None:
    try:
        import shap  # type: ignore
    except Exception:  # noqa: BLE001 - optional dependency
        return None

    try:
        if hasattr(model, "coef_"):
            explainer = shap.LinearExplainer(model, transformed)
        else:
            explainer = shap.TreeExplainer(model)
        raw = explainer.shap_values(transformed)
    except Exception as exc:  # noqa: BLE001
        logger.info("SHAP could not explain this model (%s); using the surrogate attribution", exc)
        return None

    return _normalise_shap(raw)


def _normalise_shap(raw) -> np.ndarray | None:
    if raw is None:
        return None
    array = np.asarray(raw, dtype=float)
    if array.ndim == 3:  # (n_rows, n_features, n_classes)
        array = array[..., -1]
    if array.ndim != 2:
        return None
    return array


# ---------------------------------------------------------------------------
# Task-specific convenience wrappers
# ---------------------------------------------------------------------------
def _single_row_payload(task: str, row: dict[str, Any], *, explain: bool, context: dict[str, Any] | None = None) -> dict[str, Any]:
    frame = pd.DataFrame([row])
    payload = score_frame(task, frame, explain=explain)
    if payload["predictions"]:
        payload["prediction"] = payload["predictions"][0]
    if payload["explanations"]:
        payload["explanation"] = payload["explanations"][0]
    if context:
        payload.update(context)
    return payload


def score_drug_disease(drug, disease, *, explain: bool = True) -> dict[str, Any]:
    """Score one candidate drug–disease pair for research prioritisation."""
    from ..features.engineering import repurposing_context, repurposing_feature_row

    context = repurposing_context()
    row = repurposing_feature_row(drug, disease, context, label=0)
    documented = (drug.pk, disease.pk) in context["positive_pairs"]
    payload = _single_row_payload(
        "drug_repurposing",
        row,
        explain=explain,
        context={
            "drug": {"id": drug.pk, "name": drug.name},
            "disease": {"id": disease.pk, "name": disease.name},
            "already_documented": documented,
            "shared_target_count": row["shared_gene_count"],
        },
    )
    if documented:
        payload["notes"].append(
            "This drug–disease pair already has a documented indication or curated association in the "
            "database, so the model score is a consistency check rather than a novel prediction."
        )
    return payload


def rank_drugs_for_disease(
    disease,
    *,
    top_k: int = 20,
    exclude_documented: bool = True,
    approved_only: bool = False,
    explain: bool = True,
) -> dict[str, Any]:
    """Rank candidate drugs for a disease using the registered repurposing model."""
    from apps.drugs.models import Drug
    from ..features.engineering import repurposing_context, repurposing_feature_row

    context = repurposing_context()
    queryset = Drug.objects.all().order_by("name")
    if approved_only:
        queryset = queryset.filter(is_approved=True)

    rows: list[dict[str, Any]] = []
    meta: list[dict[str, Any]] = []
    skipped_documented = 0
    for drug in queryset.iterator():
        documented = (drug.pk, disease.pk) in context["positive_pairs"]
        if documented and exclude_documented:
            skipped_documented += 1
            continue
        rows.append(repurposing_feature_row(drug, disease, context, label=0))
        meta.append({"drug_id": drug.pk, "drug_name": drug.name, "already_documented": documented})

    if not rows:
        raise ModelUnavailable(
            "No candidate drugs are available to rank for this disease. Import drug and association "
            "records first (`python manage.py import_biomedical_data --source all`)."
        )

    frame = pd.DataFrame(rows)
    payload = score_frame("drug_repurposing", frame, explain=explain, top_features=6)

    ranked = []
    for prediction, entry in zip(payload["predictions"], meta):
        ranked.append({**entry, **prediction})
    ranked.sort(key=lambda item: -(item.get("score") or 0.0))

    payload["candidates_scored"] = len(ranked)
    payload["excluded_documented"] = skipped_documented
    payload["disease"] = {"id": disease.pk, "name": disease.name}
    payload["predictions"] = ranked[:top_k]
    if explain:
        explanation_by_row = {e["row"]: e for e in payload["explanations"]}
        payload["explanations"] = [
            {**explanation_by_row[p["row"]], "drug_name": p["drug_name"], "drug_id": p["drug_id"]}
            for p in payload["predictions"]
            if p["row"] in explanation_by_row
        ]
    return payload


def score_interaction(drug_a, drug_b, *, explain: bool = True) -> dict[str, Any]:
    """Estimate whether interaction evidence is documented for a drug pair."""
    from ..features.engineering import interaction_context, interaction_feature_row

    context = interaction_context()
    row = interaction_feature_row(drug_a, drug_b, context, label=0)
    return _single_row_payload(
        "drug_interaction",
        row,
        explain=explain,
        context={
            "drug_a": {"id": drug_a.pk, "name": drug_a.name},
            "drug_b": {"id": drug_b.pk, "name": drug_b.name},
            "shared_target_count": row["shared_target_count"],
        },
    )


def score_reaction_signal(drug, reaction_category: str, *, explain: bool = True) -> dict[str, Any]:
    """Estimate the FAERS reporting-signal likelihood for a drug / reaction category."""
    from ..features.engineering import (
        adverse_reaction_category_index,
        adverse_reaction_feature_row,
    )

    category_index = adverse_reaction_category_index()
    in_vocabulary = reaction_category in category_index
    row = adverse_reaction_feature_row(drug, reaction_category, category_index)
    payload = _single_row_payload(
        "adverse_reaction",
        row,
        explain=explain,
        context={
            "drug": {"id": drug.pk, "name": drug.name},
            "reaction_category": reaction_category,
            "category_in_training_vocabulary": in_vocabulary,
        },
    )
    if not in_vocabulary:
        payload["notes"].append(
            f"The reaction category '{reaction_category}' never appeared in the imported FAERS records, so "
            "the categorical feature is out-of-vocabulary and the score is extrapolating. Treat it as "
            "indicative only."
        )
    payload["notes"].append(
        "The target is reporting disproportionality in FAERS, not a causal relationship or a clinical risk "
        "estimate for any individual."
    )
    return payload


def score_response_context(
    gene_symbol: str,
    drug_name: str,
    phenotype: str,
    diplotypes: list[str] | tuple[str, ...] = (),
    *,
    implication: str = "",
    explain: bool = True,
) -> dict[str, Any]:
    """Estimate the CPIC evidence class for a gene–drug–phenotype context."""
    from ..features.engineering import response_context, response_feature_row

    context = response_context()
    scores = [
        context["activity"][(gene_symbol, diplotype)]
        for diplotype in (diplotypes or [])
        if (gene_symbol, diplotype) in context["activity"]
    ]
    row = response_feature_row(
        gene_symbol, drug_name, phenotype, scores, context, implication=implication
    )
    payload = _single_row_payload(
        "drug_response",
        row,
        explain=explain,
        context={
            "gene_symbol": gene_symbol,
            "drug_name": drug_name,
            "phenotype": phenotype,
            "diplotypes": list(diplotypes or []),
            "diplotypes_with_activity_scores": len(scores),
        },
    )
    if not scores:
        payload["notes"].append(
            "No published diplotype activity scores matched this context; the activity features were "
            "imputed by the persisted preprocessing pipeline."
        )
    if not implication:
        payload["notes"].append(
            "The CPIC implication text was not supplied, so the function-status flags follow the same rule "
            "the training data uses for rows without implication text (they evaluate to 0)."
        )
    payload["notes"].append(
        "The target is the published CPIC actionability evidence class, not an individual patient's "
        "clinical outcome."
    )
    return payload
