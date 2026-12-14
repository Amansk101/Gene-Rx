"""Side-by-side comparison of two drug records.

Every value returned here is read straight from the GeneRx AI database for the
two selected compounds; missing values are reported as ``—`` and nothing is
inferred, imputed or scored.
"""
from __future__ import annotations

from apps.interactions.models import DrugInteraction


def _format_number(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def _drug_fields(drug) -> list[tuple[str, str]]:
    """Ordered (label, value) rows describing a single drug."""
    return [
        ("Generic name", drug.generic_name or "—"),
        ("Drug type", drug.get_drug_type_display()),
        ("Approved", "Yes" if drug.is_approved else "No"),
        ("Max clinical phase", str(drug.max_clinical_phase) if drug.max_clinical_phase is not None else "—"),
        ("ChEMBL ID", drug.chembl_id or "—"),
        ("DrugBank ID", drug.drugbank_id or "—"),
        ("PubChem CID", drug.pubchem_cid or "—"),
        ("RxCUI", drug.rxcui or "—"),
        ("UNII", drug.unii or "—"),
        ("InChIKey", drug.inchi_key or "—"),
        ("Molecular formula", drug.molecular_formula or "—"),
        ("Molecular weight", _format_number(drug.molecular_weight)),
        ("Half-life", drug.half_life or "—"),
        ("Protein binding", drug.protein_binding or "—"),
        ("Therapeutic categories", ", ".join(c.name for c in drug.categories.all()) or "—"),
        ("Protein targets", ", ".join(drug.target_symbols) or "—"),
        ("Disease associations", str(drug.disease_associations.count())),
        ("Pharmacogenomic guidance rows", str(drug.pgx_guidelines.count())),
        ("Adverse-reaction terms", str(drug.adverse_reactions.count())),
        ("Mechanism of action", drug.mechanism_of_action or "—"),
    ]


def _targets(drug) -> list[dict]:
    return [
        {
            "gene": target.gene.symbol,
            "action": target.get_action_type_display(),
            "affinity": target.affinity_value,
            "units": target.affinity_units,
            "affinity_type": target.affinity_type,
        }
        for target in drug.targets.select_related("gene").order_by("gene__symbol")
    ]


def _reactions(drug, limit: int = 15) -> list[dict]:
    return [
        {
            "term": row.reaction_term,
            "category": row.get_reaction_category_display(),
            "reports": row.report_count,
            "frequency": row.reporting_frequency,
            "prr": row.prr,
            "ror": row.ror,
            "is_signal": row.is_signal,
        }
        for row in drug.adverse_reactions.order_by("-report_count", "reaction_term")[:limit]
    ]


def _pgx(drug) -> list[dict]:
    return [
        {
            "gene": row.gene.symbol,
            "drug_name": row.drug_name,
            "phenotype": row.phenotype,
            "recommendation": row.recommendation,
            "evidence_level": row.get_evidence_level_display(),
            "source": row.source,
        }
        for row in drug.pgx_guidelines.select_related("gene").order_by("gene__symbol", "drug_name")
    ]


def _interactions(drug_a, drug_b) -> list[dict]:
    if drug_a.pk == drug_b.pk:
        return []
    a, b = DrugInteraction.ordered_pair(drug_a, drug_b)
    return [
        {
            "severity_display": row.get_severity_display(),
            "severity_badge": row.severity_badge,
            "source_type_display": row.get_source_type_display(),
            "mechanism": row.mechanism,
            "description": row.description,
            "management": row.management,
            "evidence_level": row.evidence_level,
            "source": row.source,
            "source_url": row.source_url,
        }
        for row in DrugInteraction.lookup(a, b)
    ]


def compare_drugs(drug_a, drug_b) -> dict:
    """Return a comparison payload shared by the HTML page and the PDF report."""
    fields_a = dict(_drug_fields(drug_a))
    labels = [label for label, _ in _drug_fields(drug_a)]
    fields_b = dict(_drug_fields(drug_b))

    return {
        "rows": [(label, fields_a.get(label, "—"), fields_b.get(label, "—")) for label in labels],
        "targets": {"a": _targets(drug_a), "b": _targets(drug_b)},
        "reactions": {"a": _reactions(drug_a), "b": _reactions(drug_b)},
        "pgx": {"a": _pgx(drug_a), "b": _pgx(drug_b)},
        "interactions": _interactions(drug_a, drug_b),
    }


def _reaction_mix(drug) -> dict:
    """Doughnut spec: spontaneous reports per reaction category (real counts)."""
    buckets: dict[str, int] = {}
    has_rows = False
    for row in drug.adverse_reactions.all():
        has_rows = True
        label = row.get_reaction_category_display()
        buckets[label] = buckets.get(label, 0) + (row.report_count or 0)
    labels = list(buckets.keys())
    return {
        "type": "doughnut",
        "labels": labels,
        "datasets": [{"label": "Reports", "data": [buckets[label] for label in labels]}],
        "empty": not has_rows,
        "empty_message": "No adverse-reaction records for this drug.",
    }


def comparison_charts(drug_a, drug_b) -> dict[str, dict]:
    """Chart.js specs (labelled as they are shown on the page) for the comparison view.

    Every series is derived from real database counts; nothing is scored or estimated.
    """
    merged: dict[str, dict] = {}
    for row in _reactions(drug_a):
        merged.setdefault(row["term"], {"a": 0, "b": 0})["a"] = row["reports"] or 0
    for row in _reactions(drug_b):
        merged.setdefault(row["term"], {"a": 0, "b": 0})["b"] = row["reports"] or 0
    ordered = sorted(merged.items(), key=lambda item: max(item[1]["a"], item[1]["b"]), reverse=True)[:8]

    reactions_chart = {
        "type": "bar",
        "labels": [term for term, _ in ordered],
        "datasets": [
            {"label": drug_a.name, "data": [values["a"] for _, values in ordered]},
            {"label": drug_b.name, "data": [values["b"] for _, values in ordered]},
        ],
        "options": {"indexAxis": "y"},
        "empty": not ordered,
        "empty_message": "No adverse-reaction terms recorded for either drug.",
    }

    return {
        "reactions": reactions_chart,
        "mix_a": _reaction_mix(drug_a),
        "mix_b": _reaction_mix(drug_b),
    }
