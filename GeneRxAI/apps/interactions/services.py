"""Drug–drug interaction checking service.

The service combines two strictly separated sources of information:

* **documented** interaction records (``DrugInteraction``) — the *only* place a
  severity is ever taken from, and
* an optional machine-learning *signal* that estimates how likely documentation
  of an interaction is to exist.  The model never produces (and must never be
  read as) a severity.

When no document exists for a pair the signal is clearly labelled
"model signal — documentation likelihood, not severity"; when the model is not
available the signal is simply omitted rather than fabricated.
"""
from __future__ import annotations

import logging

from apps.drugs.models import Drug

from .models import DrugInteraction, InteractionSeverity

logger = logging.getLogger("generx.interactions")

#: Higher rank == more clinically significant.  Only ever applied to *documented*
#: rows that already carry a severity in the database.
_SEVERITY_RANK = {
    InteractionSeverity.CONTRAINDICATED: 4,
    InteractionSeverity.MAJOR: 3,
    InteractionSeverity.MODERATE: 2,
    InteractionSeverity.MINOR: 1,
    InteractionSeverity.UNKNOWN: 0,
}

#: Above this many drugs no model signal is computed (combinatorial blow-up).
_MAX_DRUGS_FOR_MODEL = 10

METHOD_NOTE = (
    "Each unordered drug pair is checked against documented interaction records first. "
    "Severity is only ever reproduced from a documented row. Where no documentation exists an "
    "optional model signal estimates the likelihood that documentation exists — it is not a "
    "severity, not a clinical recommendation, and does not establish that an interaction is real."
)


def _resolve(item):
    """Resolve a name (or a ``Drug``) to a database record.

    Resolution order: exact name → exact generic name → name substring.
    """
    if isinstance(item, Drug):
        return item
    if item is None:
        return None
    name = str(item).strip()
    if not name:
        return None
    drug = Drug.objects.filter(name__iexact=name).first()
    if drug is not None:
        return drug
    drug = Drug.objects.filter(generic_name__iexact=name).first()
    if drug is not None:
        return drug
    return Drug.objects.filter(name__icontains=name).order_by("name").first()


def _drug_brief(drug) -> dict:
    return {
        "id": drug.pk,
        "name": drug.name,
        "generic_name": drug.generic_name,
        "drug_type": drug.drug_type,
        "drug_type_display": drug.get_drug_type_display(),
        "is_approved": drug.is_approved,
        "pubchem_cid": drug.pubchem_cid or "",
    }


def _serialize_interaction(row) -> dict:
    return {
        "id": row.pk,
        "severity": row.severity,
        "severity_display": row.get_severity_display(),
        "severity_badge": row.severity_badge,
        "source_type": row.source_type,
        "source_type_display": row.get_source_type_display(),
        "mechanism": row.mechanism,
        "description": row.description,
        "management": row.management,
        "evidence_level": row.evidence_level,
        "source": row.source,
        "source_url": row.source_url,
        "pubmed_ids": row.pubmed_ids or [],
    }


def _max_severity(documented: list[dict]) -> dict:
    """Highest severity among documented rows; ``None`` when there are none."""
    if not documented:
        return {"severity": None, "display": None, "badge": "badge-muted"}
    top = max(documented, key=lambda row: _SEVERITY_RANK.get(row["severity"], 0))
    return {
        "severity": top["severity"] if top["severity"] != InteractionSeverity.UNKNOWN else None,
        "display": top["severity_display"],
        "badge": top["severity_badge"],
    }


def _positive_probability(proba, artifact) -> float:
    """Return the probability of the positive (documented) class."""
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


def _model_signal(drug_a, drug_b) -> dict | None:
    """Best-effort documentation-likelihood signal, or ``None`` if unavailable.

    Feature construction mirrors :func:`ml.features.engineering.build_interaction_dataset`
    so the persisted preprocessing pipeline sees the same schema it was trained on.
    """
    try:
        from ml.features.engineering import (
            INTERACTION_CATEGORICAL,
            INTERACTION_NUMERIC,
        )
        from ml.models.registry import load_pipeline
    except Exception:  # ml package not importable in this deployment
        return None

    try:
        version, artifact = load_pipeline("drug_interaction")
    except Exception:  # no active model registered — omit the signal entirely
        logger.info("No active drug_interaction model; omitting model signal")
        return None

    try:
        import numpy as np
        import pandas as pd

        targets_a = set(drug_a.targets.values_list("gene_id", flat=True))
        targets_b = set(drug_b.targets.values_list("gene_id", flat=True))
        shared = targets_a & targets_b
        union = targets_a | targets_b
        cats_a = set(drug_a.categories.values_list("id", flat=True))
        cats_b = set(drug_b.categories.values_list("id", flat=True))

        row = {
            "shared_target_count": float(len(shared)),
            "shared_target_ratio": (len(shared) / len(union)) if union else np.nan,
            "same_category_overlap": float(len(cats_a & cats_b)),
            "drug_a_target_count": float(len(targets_a)),
            "drug_b_target_count": float(len(targets_b)),
            "drug_a_molecular_weight": drug_a.molecular_weight or np.nan,
            "drug_b_molecular_weight": drug_b.molecular_weight or np.nan,
            "drug_a_type": drug_a.drug_type or "unknown",
            "drug_b_type": drug_b.drug_type or "unknown",
        }
        frame = pd.DataFrame([row])[INTERACTION_NUMERIC + INTERACTION_CATEGORICAL]
        pipeline = artifact.get("pipeline") if isinstance(artifact, dict) else artifact
        proba = pipeline.predict_proba(frame)[0]
    except Exception:  # pragma: no cover - inference failure must not break the check
        logger.exception("Interaction model signal failed for %s + %s", drug_a.pk, drug_b.pk)
        return None

    return {
        "label": "model signal — documentation likelihood, not severity",
        "probability": _positive_probability(proba, artifact),
        "shared_target_count": int(len(shared)),
        "shared_category_count": int(len(cats_a & cats_b)),
        "version": getattr(version, "version", None),
        "algorithm": getattr(version, "algorithm", None),
        "score_interpretation": getattr(version, "score_interpretation", "") or "",
    }


def check_interactions(items, user=None) -> dict:
    """Check a list of drug names/objects for pairwise interactions.

    ``items`` may contain drug names (``str``) and/or :class:`~apps.drugs.models.Drug`
    instances.  Returns a JSON-serialisable dict describing the resolved drugs,
    the unresolved inputs, and every unordered pair with its documented rows
    (the only source of severity) and an optional model signal.
    """
    items = list(items or [])

    resolved: list[Drug] = []
    unresolved: list[str] = []
    seen: set[int] = set()
    for item in items:
        drug = _resolve(item)
        if drug is None:
            name = str(item).strip()
            if name:
                unresolved.append(name)
            continue
        if drug.pk in seen:
            continue
        seen.add(drug.pk)
        resolved.append(drug)

    resolved.sort(key=lambda d: d.name)
    total_pairs = len(resolved) * (len(resolved) - 1) // 2
    use_model = len(resolved) <= _MAX_DRUGS_FOR_MODEL

    pairs = []
    for i in range(len(resolved)):
        for j in range(i + 1, len(resolved)):
            drug_a, drug_b = DrugInteraction.ordered_pair(resolved[i], resolved[j])
            documented = [
                _serialize_interaction(row) for row in DrugInteraction.lookup(drug_a, drug_b)
            ]
            severity_max = _max_severity(documented)
            model_signal = None
            if not documented and use_model:
                model_signal = _model_signal(drug_a, drug_b)
            pairs.append(
                {
                    "drug_a": _drug_brief(drug_a),
                    "drug_b": _drug_brief(drug_b),
                    "documented": documented,
                    "has_documented": bool(documented),
                    "model_signal": model_signal,
                    "severity_max": severity_max["severity"],
                    "severity_max_display": severity_max["display"],
                    "severity_max_badge": severity_max["badge"],
                    "badges": sorted({row["severity_badge"] for row in documented}),
                }
            )

    # Documented first, then by descending severity, then alphabetically.
    pairs.sort(
        key=lambda p: (
            0 if p["has_documented"] else 1,
            -_SEVERITY_RANK.get(p["severity_max"], 0),
            p["drug_a"]["name"],
            p["drug_b"]["name"],
        )
    )

    warnings: list[str] = []
    if not items:
        warnings.append("Provide at least two drugs to check.")
    if unresolved:
        warnings.append("Unresolved drug names: " + ", ".join(unresolved))
    if len(resolved) < 2:
        warnings.append("At least two resolved drugs are required to build interaction pairs.")
    if not use_model and resolved:
        warnings.append(
            f"Model signal skipped because more than {_MAX_DRUGS_FOR_MODEL} drugs were supplied."
        )

    documented_pairs = sum(1 for p in pairs if p["has_documented"])
    return {
        "resolved": [_drug_brief(d) for d in resolved],
        "unresolved": unresolved,
        "pairs": pairs,
        "warnings": warnings,
        "method_note": METHOD_NOTE,
        "counts": {
            "total_pairs": total_pairs,
            "documented_pairs": documented_pairs,
            "undocumented_pairs": total_pairs - documented_pairs,
        },
    }
