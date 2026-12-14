"""Adverse-reaction / pharmacovigilance analysis service.

Everything reported here is derived from imported ``AdverseDrugReaction`` records
(report counts from spontaneous reporting systems such as FAERS).  Counts are
*reports*, not incidence, and the disproportionality statistics (PRR / ROR)
describe reporting patterns only — they never establish causation.

An optional model signal estimates reporting disproportionality from drug
features and is always labelled as a model estimate.
"""
from __future__ import annotations

import logging

from .models import AdverseDrugReaction

logger = logging.getLogger("generx.adverse_reactions")

IMPORT_HINT = "python manage.py import_biomedical_data --source openfda"

METHOD_NOTE = (
    "Reaction rows, report counts and the PRR / ROR statistics are reproduced directly from the "
    "imported pharmacovigilance records. Where present, the model signal is an estimate of "
    "reporting disproportionality derived from drug features — it is not a measured frequency and "
    "does not prove that the drug caused any event."
)

BASE_WARNINGS = [
    "Counts are numbers of spontaneous reports, not incidence or patient risk.",
    "PRR and ROR describe reporting disproportionality; they do not establish causation.",
    "Spontaneous reporting is subject to under-reporting, stimulated reporting and reporting bias.",
]


def _drug_brief(drug) -> dict:
    return {
        "id": drug.pk,
        "name": drug.name,
        "generic_name": drug.generic_name,
        "drug_type": drug.drug_type,
        "drug_type_display": drug.get_drug_type_display(),
        "is_approved": drug.is_approved,
    }


def _serialize_reaction(row) -> dict:
    return {
        "id": row.pk,
        "reaction_term": row.reaction_term,
        "reaction_category": row.reaction_category,
        "reaction_category_display": row.get_reaction_category_display(),
        "source_type": row.source_type,
        "source_type_display": row.get_source_type_display(),
        "report_count": row.report_count,
        "serious_count": row.serious_count,
        "total_reports_for_drug": row.total_reports_for_drug,
        "frequency": row.reporting_frequency,
        "prr": row.prr,
        "ror": row.ror,
        "chi_square": row.chi_square,
        "is_signal": row.is_signal,
        "prediction_score": row.prediction_score,
        "source": row.source,
        "source_url": row.source_url,
        "notes": row.notes,
        "retrieved_at": row.retrieved_at.isoformat() if row.retrieved_at else None,
    }


def _category_stats(rows) -> list[dict]:
    """Aggregate report counts per reaction category (descending)."""
    labels = dict(AdverseDrugReaction.ReactionCategory.choices)
    buckets: dict[str, dict] = {}
    for row in rows:
        bucket = buckets.setdefault(
            row.reaction_category, {"count": 0, "report_count": 0, "signal_count": 0}
        )
        bucket["count"] += 1
        bucket["report_count"] += row.report_count or 0
        if row.is_signal:
            bucket["signal_count"] += 1
    stats = [
        {
            "category": category,
            "label": labels.get(category, category),
            "count": values["count"],
            "report_count": values["report_count"],
            "signal_count": values["signal_count"],
        }
        for category, values in buckets.items()
    ]
    stats.sort(key=lambda item: (item["report_count"], item["count"]), reverse=True)
    return stats


def _positive_probability(proba, artifact) -> float:
    values = list(proba)
    if len(values) == 1:
        return round(float(values[0]), 4)
    positive_index = len(values) - 1
    classes = artifact.get("model_classes") if isinstance(artifact, dict) else None
    for index, label in enumerate(classes or []):
        if index >= len(values):
            break
        if str(label).strip().lower() in {"1", "1.0", "true", "positive"}:
            positive_index = index
            break
    return round(float(values[positive_index]), 4)


def _model_signal(drug, rows) -> dict | None:
    """Estimate reporting disproportionality per reaction category, when a model exists."""
    if not rows:
        return None
    try:
        from ml.features.engineering import ADR_CATEGORICAL, ADR_NUMERIC
        from ml.models.registry import load_pipeline
    except Exception:
        return None

    try:
        version, artifact = load_pipeline("adverse_reaction")
    except Exception:  # no active model registered — omit the signal entirely
        logger.info("No active adverse_reaction model; omitting model signal")
        return None

    try:
        import numpy as np
        import pandas as pd

        # Mirror build_adverse_reaction_dataset's category index (global, sorted).
        categories = sorted(
            set(AdverseDrugReaction.objects.values_list("reaction_category", flat=True))
        )
        category_index = {name: index for index, name in enumerate(categories)}
        target_count = float(drug.targets.count())
        present = sorted({row.reaction_category for row in rows})

        records = [
            {
                "drug_molecular_weight": drug.molecular_weight or np.nan,
                "drug_target_count": target_count,
                "drug_category_count": float(drug.categories.count()),
                "drug_max_phase": (
                    float(drug.max_clinical_phase) if drug.max_clinical_phase is not None else np.nan
                ),
                "reaction_category_encoded": float(category_index.get(category, -1)),
                "drug_cross_shared_targets": target_count,
                "drug_type": drug.drug_type or "unknown",
                "reaction_category": category,
            }
            for category in present
        ]
        frame = pd.DataFrame(records)[ADR_NUMERIC + ADR_CATEGORICAL]
        pipeline = artifact.get("pipeline") if isinstance(artifact, dict) else artifact
        proba = pipeline.predict_proba(frame)
    except Exception:  # pragma: no cover - inference failure must not break the analysis
        logger.exception("Adverse-reaction model signal failed for drug %s", drug.pk)
        return None

    labels = dict(AdverseDrugReaction.ReactionCategory.choices)
    estimates = [
        {
            "category": category,
            "label": labels.get(category, category),
            "probability": _positive_probability(proba[i], artifact),
        }
        for i, category in enumerate(present)
    ]
    estimates.sort(key=lambda item: item["probability"], reverse=True)
    top = estimates[0]["probability"] if estimates else None
    return {
        "label": "model estimate of reporting disproportionality — not causation",
        "estimates": estimates,
        "max_probability": top,
        "version": getattr(version, "version", None),
        "algorithm": getattr(version, "algorithm", None),
        "score_interpretation": getattr(version, "score_interpretation", "") or "",
    }


def analyse_drug(drug, user=None) -> dict:
    """Summarise a drug's adverse-reaction reports, signals and optional model signal."""
    rows = list(drug.adverse_reactions.select_related("drug").all())

    reactions = [_serialize_reaction(row) for row in rows]
    signal_count = sum(1 for row in rows if row.is_signal)
    total_reports = sum(row.report_count or 0 for row in rows)
    prrs = [row.prr for row in rows if row.prr is not None]
    rors = [row.ror for row in rows if row.ror is not None]
    frequencies = [row.reporting_frequency for row in rows if row.reporting_frequency is not None]
    top_categories = _category_stats(rows)

    summary = {
        "total_reactions": len(rows),
        "signal_count": signal_count,
        "total_reports": total_reports,
        "max_prr": round(max(prrs), 3) if prrs else None,
        "max_ror": round(max(rors), 3) if rors else None,
        "max_frequency": round(max(frequencies), 3) if frequencies else None,
        "category_count": len(top_categories),
        "top_categories": top_categories,
    }

    warnings = list(BASE_WARNINGS)
    if not rows:
        warnings.append(
            "No adverse-reaction records are imported for this drug yet. "
            f"Import FAERS/OpenFDA data first: {IMPORT_HINT}"
        )

    return {
        "drug": _drug_brief(drug),
        "reactions": reactions,
        "summary": summary,
        "model_signal": _model_signal(drug, rows),
        "warnings": warnings,
        "method_note": METHOD_NOTE,
        "import_hint": IMPORT_HINT,
    }


def category_breakdown(drug) -> dict:
    """Return a Chart.js doughnut spec of reports grouped by reaction category."""
    rows = list(drug.adverse_reactions.all())
    stats = _category_stats(rows)
    if not stats:
        return {
            "type": "doughnut",
            "labels": [],
            "datasets": [{"data": [], "label": "Reports by category"}],
            "empty": True,
            "empty_message": "No adverse-reaction records are imported for this drug yet.",
        }
    return {
        "type": "doughnut",
        "labels": [item["label"] for item in stats],
        "datasets": [
            {"data": [item["report_count"] for item in stats], "label": "Reports by category"}
        ],
        "empty": False,
        "empty_message": "",
    }
