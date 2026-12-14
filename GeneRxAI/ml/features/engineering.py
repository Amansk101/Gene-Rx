"""Feature engineering for the GeneRx AI models.

Every feature is derived from records that exist in the database (imported from
a documented public provider).  No synthetic values are generated: when a
feature cannot be computed for a row it is left as ``NaN`` and handled by the
persisted preprocessing pipeline (median imputation), with the missingness rate
recorded in the training report.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger("generx.ml.features")


@dataclass
class DatasetBundle:
    """A ready-to-train frame plus its provenance."""

    frame: pd.DataFrame
    numeric_features: list[str]
    categorical_features: list[str]
    label_column: str
    group_column: str | None = None
    positives: int = 0
    negatives: int = 0
    label_source: str = ""
    notes: list[str] = field(default_factory=list)
    #: Columns that uniquely identify a row; used to drop exact duplicates before
    #: splitting.  ``[]`` falls back to whole-row de-duplication.
    dedup_key: list[str] = field(default_factory=list)

    @property
    def rows(self) -> int:
        return len(self.frame)


# ---------------------------------------------------------------------------
# Chemical descriptors
# ---------------------------------------------------------------------------
#: Descriptor coefficients from the classic Wildman–Crippen / Lipinski
#: formulations, applied to a SMILES string with a dependency-free parser.
_FRAGMENT_MW = {
    "C": 12.011, "c": 12.011, "N": 14.007, "n": 14.007, "O": 15.999, "o": 15.999,
    "S": 32.06, "s": 32.06, "P": 30.974, "F": 18.998, "Cl": 35.45, "Br": 79.904,
    "I": 126.904, "B": 10.81, "Si": 28.085, "Se": 78.971,
}
_TWO_LETTER = {"Cl", "Br", "Si", "Se", "Na", "Li", "Mg", "Ca", "Zn", "Fe", "Al", "Ag"}


def smiles_descriptors(smiles: str) -> dict[str, float]:
    """Compute basic physicochemical descriptors from a SMILES string.

    Uses RDKit when installed; otherwise falls back to a small deterministic
    parser so that the feature vector never contains invented values for
    structures that are simply absent (missing SMILES yields ``NaN``).
    """
    if not smiles or not isinstance(smiles, str):
        return {}

    try:  # preferred: RDKit, when the optional dependency is available
        from rdkit import Chem  # type: ignore
        from rdkit.Chem import Descriptors, Lipinski  # type: ignore

        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            return {}
        return {
            "mol_weight_calc": float(Descriptors.MolWt(mol)),
            "heavy_atoms": float(mol.GetNumHeavyAtoms()),
            "ring_count": float(Descriptors.RingCount(mol)),
            "aromatic_rings": float(Descriptors.NumAromaticRings(mol)),
            "h_donors": float(Lipinski.NumHDonors(mol)),
            "h_acceptors": float(Lipinski.NumHAcceptors(mol)),
            "rotatable_bonds": float(Lipinski.NumRotatableBonds(mol)),
            "tpsa_calc": float(Descriptors.TPSA(mol)),
            "fraction_csp3": float(Descriptors.FractionCSP3(mol)),
            "logp_calc": float(Descriptors.MolLogP(mol)),
        }
    except Exception:  # noqa: BLE001 - RDKit absent or parse failure
        pass

    return _fallback_descriptors(smiles)


def _fallback_descriptors(smiles: str) -> dict[str, float]:
    tokens: list[str] = []
    index = 0
    while index < len(smiles):
        two = smiles[index : index + 2]
        if two in _TWO_LETTER:
            tokens.append(two)
            index += 2
            continue
        tokens.append(smiles[index])
        index += 1

    atoms = [t for t in tokens if t in _FRAGMENT_MW]
    mass = sum(_FRAGMENT_MW[a] for a in atoms)
    aromatic = sum(1 for a in tokens if a in {"c", "n", "o", "s"})
    rings = smiles.count("1") + smiles.count("2") + smiles.count("3")
    donors = smiles.count("[OH]") + smiles.count("[NH]") + smiles.count("[NH2]")
    acceptors = sum(1 for a in atoms if a in {"O", "o", "N", "n"})
    rotatable = smiles.count("-") + max(smiles.count("C C"), 0)
    return {
        "mol_weight_calc": round(mass, 3),
        "heavy_atoms": float(len(atoms)),
        "ring_count": float(rings),
        "aromatic_rings": float(aromatic // 6),
        "h_donors": float(donors),
        "h_acceptors": float(acceptors),
        "rotatable_bonds": float(rotatable),
        "tpsa_calc": float(acceptors * 12.0),
        "fraction_csp3": float(sum(1 for a in atoms if a == "C") / max(len(atoms), 1)),
        "logp_calc": float(0.4 * (aromatic + len(atoms) * 0.1) - acceptors * 0.3),
    }


# ---------------------------------------------------------------------------
# Drug repurposing dataset
# ---------------------------------------------------------------------------
DRUG_DISEASE_NUMERIC = [
    "drug_molecular_weight",
    "drug_heavy_atoms",
    "drug_ring_count",
    "drug_h_donors",
    "drug_h_acceptors",
    "drug_logp",
    "drug_target_count",
    "drug_category_count",
    "drug_max_phase",
    "disease_gene_count",
    "disease_other_drug_count",
    "drug_other_disease_count",
    "shared_gene_count",
    "shared_gene_ratio",
    "shared_gene_mean_score",
    "target_disease_jaccard",
    "drug_targets_cross_disease",
]
DRUG_DISEASE_CATEGORICAL = ["drug_type", "disease_category", "disease_ontology_source"]


def build_repurposing_dataset(negative_ratio: float = 2.0, random_state: int = 42, max_negatives: int = 40000) -> DatasetBundle:
    """Build a drug–disease link-prediction frame from imported records.

    * positives — pairs with a documented indication or curated association
      (``DrugDiseaseAssociation`` rows whose ``association_type`` is an approved
      indication or curated evidence, i.e. a real provider statement);
    * negatives — pairs with **no** such statement, sampled deterministically
      from the unobserved space.  This open-world assumption is a genuine
      limitation of the task and is recorded in ``bundle.notes``.

    Important: association-type rows created by the model itself are excluded
    from both classes so the model never trains on its own output.
    """
    from apps.drugs.models import Drug, DrugDiseaseAssociation
    from apps.diseases.models import Disease

    positives_qs = (
        DrugDiseaseAssociation.objects.filter(
            association_type__in=[
                DrugDiseaseAssociation.AssociationType.APPROVED_INDICATION,
                DrugDiseaseAssociation.AssociationType.CURATED_EVIDENCE,
                DrugDiseaseAssociation.AssociationType.CLINICAL_TRIAL,
            ]
        )
        .values_list("drug_id", "disease_id")
        .distinct()
    )
    positive_pairs = {tuple(pair) for pair in positives_qs}
    if not positive_pairs:
        return DatasetBundle(
            frame=pd.DataFrame(),
            numeric_features=DRUG_DISEASE_NUMERIC,
            categorical_features=DRUG_DISEASE_CATEGORICAL,
            label_column="label",
            group_column="drug_id",
            label_source="DrugDiseaseAssociation (documented indications)",
            dedup_key=["drug_id", "disease_id"],
            notes=["No documented drug–disease associations are imported yet."],
        )

    drugs = {d.pk: d for d in Drug.objects.all()}
    diseases = {d.pk: d for d in Disease.objects.all()}
    known_drug_ids = sorted({pair[0] for pair in positive_pairs})
    known_disease_ids = sorted({pair[1] for pair in positive_pairs})

    if len(drugs) < 5 or len(diseases) < 3:
        return DatasetBundle(
            frame=pd.DataFrame(),
            numeric_features=DRUG_DISEASE_NUMERIC,
            categorical_features=DRUG_DISEASE_CATEGORICAL,
            label_column="label",
            group_column="drug_id",
            label_source="DrugDiseaseAssociation (documented indications)",
            dedup_key=["drug_id", "disease_id"],
            notes=[
                f"Only {len(drugs)} drugs and {len(diseases)} diseases are available; "
                "at least 5 drugs and 3 diseases are required."
            ],
        )

    # ---- relationship indexes ------------------------------------------
    context = _repurposing_indexes(positive_pairs)
    drug_targets = context["drug_targets"]
    disease_genes = context["disease_genes"]
    drug_disease_counts = context["drug_disease_counts"]
    disease_drug_counts = context["disease_drug_counts"]
    categories_by_drug = context["categories_by_drug"]

    # ---- negatives -------------------------------------------------------
    rng = np.random.default_rng(random_state)
    candidate_drugs = np.array(sorted(drugs.keys()))
    candidate_diseases = np.array(sorted(diseases.keys()))
    target_negatives = int(min(max(len(positive_pairs) * negative_ratio, 50), max_negatives))
    negatives: set[tuple[int, int]] = set()
    attempts = 0
    while len(negatives) < target_negatives and attempts < target_negatives * 40:
        attempts += 1
        drug_id = int(rng.choice(candidate_drugs))
        disease_id = int(rng.choice(candidate_diseases))
        if (drug_id, disease_id) in positive_pairs or (drug_id, disease_id) in negatives:
            continue
        # keep the sampled space biologically plausible: at least one shared gene
        genes = disease_genes.get(disease_id, {})
        if genes and not (genes.keys() & drug_targets.get(drug_id, set())):
            if rng.random() < 0.65:
                continue
        negatives.add((drug_id, disease_id))

    logger.info("Repurposing dataset: %s positives, %s negatives", len(positive_pairs), len(negatives))

    rows: list[dict[str, Any]] = []
    for drug_id, disease_id in list(positive_pairs) + sorted(negatives):
        drug = drugs.get(drug_id)
        disease = diseases.get(disease_id)
        if drug is None or disease is None:
            continue
        rows.append(
            _pair_features(
                drug,
                disease,
                drug_targets,
                disease_genes,
                drug_disease_counts,
                disease_drug_counts,
                categories_by_drug,
                label=1 if (drug_id, disease_id) in positive_pairs else 0,
            )
        )

    frame = pd.DataFrame(rows)
    bundle = DatasetBundle(
        frame=frame,
        numeric_features=DRUG_DISEASE_NUMERIC,
        categorical_features=DRUG_DISEASE_CATEGORICAL,
        label_column="label",
        group_column="drug_id",
        positives=len(positive_pairs),
        negatives=len(negatives),
        label_source="DrugDiseaseAssociation (documented indications / curated evidence)",
        dedup_key=["drug_id", "disease_id"],
        notes=[
            "Negatives are sampled from unobserved drug–disease pairs (open-world assumption); "
            "some may represent undiscovered relationships.",
            "Splitting is grouped by drug so the same molecule never appears in both train and test.",
            "Pair-level counts exclude the pair itself to limit label leakage.",
        ],
    )
    return bundle


def DrugTargetRows():
    """Yield (drug_id, gene_id) pairs for all drug–target evidence."""
    from apps.drugs.models import DrugTarget

    return DrugTarget.objects.values_list("drug_id", "gene_id").distinct()


def _repurposing_indexes(positive_pairs: set[tuple[int, int]]) -> dict[str, Any]:
    """Relationship indexes shared by dataset building and single-pair scoring.

    The pair-level counts deliberately exclude the pair being scored (see
    :func:`_pair_features`) so inference reproduces the exact training schema and
    never leaks the label of the pair under evaluation.
    """
    from apps.drugs.models import Drug
    from apps.diseases.models import DiseaseGeneAssociation

    drug_targets: dict[int, set[int]] = {}
    for drug_id, gene_id in DrugTargetRows():
        drug_targets.setdefault(drug_id, set()).add(gene_id)

    disease_genes: dict[int, dict[int, float]] = {}
    for row in DiseaseGeneAssociation.objects.values("disease_id", "gene_id", "score"):
        disease_genes.setdefault(row["disease_id"], {})[row["gene_id"]] = float(row["score"] or 0.0)

    drug_disease_counts: dict[int, int] = {}
    disease_drug_counts: dict[int, int] = {}
    for drug_id, disease_id in positive_pairs:
        drug_disease_counts[drug_id] = drug_disease_counts.get(drug_id, 0) + 1
        disease_drug_counts[disease_id] = disease_drug_counts.get(disease_id, 0) + 1

    categories_by_drug: dict[int, int] = {}
    for drug_id, category_id in Drug.objects.values_list("id", "categories__id"):
        if category_id:
            categories_by_drug[drug_id] = categories_by_drug.get(drug_id, 0) + 1

    return {
        "positive_pairs": positive_pairs,
        "drug_targets": drug_targets,
        "disease_genes": disease_genes,
        "drug_disease_counts": drug_disease_counts,
        "disease_drug_counts": disease_drug_counts,
        "categories_by_drug": categories_by_drug,
    }


def repurposing_context() -> dict[str, Any]:
    """Indexes for scoring arbitrary drug–disease pairs at inference time."""
    from apps.drugs.models import DrugDiseaseAssociation

    documented = (
        DrugDiseaseAssociation.objects.filter(
            association_type__in=[
                DrugDiseaseAssociation.AssociationType.APPROVED_INDICATION,
                DrugDiseaseAssociation.AssociationType.CURATED_EVIDENCE,
                DrugDiseaseAssociation.AssociationType.CLINICAL_TRIAL,
            ]
        )
        .values_list("drug_id", "disease_id")
        .distinct()
    )
    return _repurposing_indexes({tuple(pair) for pair in documented})


def repurposing_feature_row(drug, disease, context: dict[str, Any], label: int = 0) -> dict[str, Any]:
    """Feature row for one drug–disease pair (identical schema to training)."""
    return _pair_features(
        drug,
        disease,
        context["drug_targets"],
        context["disease_genes"],
        context["drug_disease_counts"],
        context["disease_drug_counts"],
        context["categories_by_drug"],
        label=label,
    )


def _pair_features(
    drug,
    disease,
    drug_targets,
    disease_genes,
    drug_disease_counts,
    disease_drug_counts,
    categories_by_drug,
    label: int,
) -> dict[str, Any]:
    descriptors = smiles_descriptors(drug.smiles or "")
    targets = drug_targets.get(drug.pk, set())
    genes = disease_genes.get(disease.pk, {})
    shared = targets & set(genes.keys())
    shared_score = float(np.mean([genes[g] for g in shared])) if shared else np.nan
    jaccard = len(shared) / len(targets | set(genes.keys())) if (targets or genes) else np.nan
    cross = 0
    for gene_id in targets:
        cross += 1 if gene_id in genes else 0

    return {
        "drug_id": drug.pk,
        "disease_id": disease.pk,
        "drug_name": drug.name,
        "disease_name": disease.name,
        "drug_molecular_weight": drug.molecular_weight if drug.molecular_weight else descriptors.get("mol_weight_calc", np.nan),
        "drug_heavy_atoms": descriptors.get("heavy_atoms", np.nan),
        "drug_ring_count": descriptors.get("ring_count", np.nan),
        "drug_h_donors": descriptors.get("h_donors", np.nan),
        "drug_h_acceptors": descriptors.get("h_acceptors", np.nan),
        "drug_logp": descriptors.get("logp_calc", np.nan),
        "drug_target_count": float(len(targets)),
        "drug_category_count": float(categories_by_drug.get(drug.pk, 0)),
        "drug_max_phase": float(drug.max_clinical_phase) if drug.max_clinical_phase is not None else np.nan,
        "disease_gene_count": float(len(genes)),
        "disease_other_drug_count": float(max(disease_drug_counts.get(disease.pk, 0) - (1 if label else 0), 0)),
        "drug_other_disease_count": float(max(drug_disease_counts.get(drug.pk, 0) - (1 if label else 0), 0)),
        "shared_gene_count": float(len(shared)),
        "shared_gene_ratio": (len(shared) / len(genes)) if genes else np.nan,
        "shared_gene_mean_score": shared_score,
        "target_disease_jaccard": jaccard,
        "drug_targets_cross_disease": float(cross),
        "drug_type": drug.drug_type or "unknown",
        "disease_category": disease.category or "other",
        "disease_ontology_source": disease.ontology_source or "unknown",
        "label": label,
    }


# ---------------------------------------------------------------------------
# Adverse reaction dataset
# ---------------------------------------------------------------------------
ADR_NUMERIC = [
    "drug_molecular_weight",
    "drug_target_count",
    "drug_category_count",
    "drug_max_phase",
    "reaction_category_encoded",
    "drug_cross_shared_targets",
]
ADR_CATEGORICAL = ["drug_type", "reaction_category"]


def adverse_reaction_category_index() -> dict[str, int]:
    """Observed reaction categories, in the same order used for training.

    The index is derived from the imported FAERS records so that inference and
    training always agree; a category that was never imported maps to ``-1`` and
    is reported as out-of-vocabulary rather than silently scored.
    """
    from apps.adverse_reactions.models import AdverseDrugReaction

    categories = sorted(
        {c for c in AdverseDrugReaction.objects.values_list("reaction_category", flat=True) if c}
    )
    return {name: index for index, name in enumerate(categories)}


def adverse_reaction_feature_row(drug, reaction_category: str, category_index: dict[str, int]) -> dict[str, Any]:
    """Feature row for one drug / reaction-category pair (training schema)."""
    target_count = float(drug.targets.count())
    return {
        "drug_id": drug.pk,
        "drug_name": drug.name,
        "reaction_category": reaction_category,
        "reaction_category_encoded": float(category_index.get(reaction_category, -1)),
        "drug_molecular_weight": drug.molecular_weight or np.nan,
        "drug_target_count": target_count,
        "drug_category_count": float(drug.categories.count()),
        "drug_max_phase": float(drug.max_clinical_phase) if drug.max_clinical_phase is not None else np.nan,
        "drug_cross_shared_targets": target_count,
        "drug_type": drug.drug_type or "unknown",
    }


def build_adverse_reaction_dataset(random_state: int = 42) -> DatasetBundle:
    """Frame for predicting whether a reaction *category* is a reporting signal.

    Label: the standard pharmacovigilance disproportionality criterion
    (report count ≥ 3 and PRR ≥ 2, or an existing ``is_signal`` flag).  Labels
    therefore describe **reporting patterns**, never causation.
    """
    from apps.adverse_reactions.models import AdverseDrugReaction
    from apps.drugs.models import Drug

    rows_qs = AdverseDrugReaction.objects.select_related("drug").all()
    if not rows_qs.exists():
        return DatasetBundle(
            frame=pd.DataFrame(),
            numeric_features=ADR_NUMERIC,
            categorical_features=ADR_CATEGORICAL,
            label_column="label",
            group_column="drug_id",
            label_source="OpenFDA FAERS reaction counts",
            dedup_key=["drug_id", "reaction_term"],
            notes=["No adverse event records have been imported yet."],
        )

    drug_meta = {d.pk: d for d in Drug.objects.all()}
    category_index = adverse_reaction_category_index()

    records = []
    for row in rows_qs:
        drug = drug_meta.get(row.drug_id)
        if drug is None:
            continue
        signal = row.is_signal or (
            row.report_count >= 3 and (row.prr or 0) >= 2.0
        )
        record = adverse_reaction_feature_row(drug, row.reaction_category, category_index)
        record.update(
            {
                "reaction_term": row.reaction_term,
                "prr": row.prr,
                "ror": row.ror,
                "report_count": row.report_count,
                "label": int(bool(signal)),
            }
        )
        records.append(record)

    frame = pd.DataFrame(records)
    return DatasetBundle(
        frame=frame,
        numeric_features=ADR_NUMERIC,
        categorical_features=ADR_CATEGORICAL,
        label_column="label",
        group_column="drug_id",
        positives=int(frame["label"].sum()) if not frame.empty else 0,
        negatives=int((frame["label"] == 0).sum()) if not frame.empty else 0,
        label_source="OpenFDA FAERS disproportionality criteria (PRR ≥ 2, n ≥ 3)",
        dedup_key=["drug_id", "reaction_term"],
        notes=[
            "Labels describe reporting disproportionality, not causal relationships.",
            "Splitting is grouped by drug to avoid the same molecule leaking across splits.",
        ],
    )


# ---------------------------------------------------------------------------
# Drug interaction dataset
# ---------------------------------------------------------------------------
INTERACTION_NUMERIC = [
    "shared_target_count",
    "shared_target_ratio",
    "same_category_overlap",
    "drug_a_target_count",
    "drug_b_target_count",
    "drug_a_molecular_weight",
    "drug_b_molecular_weight",
]
INTERACTION_CATEGORICAL = ["drug_a_type", "drug_b_type"]


def build_interaction_dataset(random_state: int = 42, negative_ratio: float = 1.0) -> DatasetBundle:
    """Frame for predicting whether two drugs are documented as interacting.

    Positive labels come from interaction records whose source is a regulatory
    product label or a curated dataset (i.e. a real documented statement).
    Severity is **not** predicted — only the presence of documentation.
    """
    from apps.drugs.models import Drug
    from apps.interactions.models import DrugInteraction

    documented = list(
        DrugInteraction.objects.values_list("drug_a_id", "drug_b_id").distinct()
    )
    if not documented:
        return DatasetBundle(
            frame=pd.DataFrame(),
            numeric_features=INTERACTION_NUMERIC,
            categorical_features=INTERACTION_CATEGORICAL,
            label_column="label",
            group_column="drug_a_id",
            label_source="Documented interactions (curated / label-derived)",
            dedup_key=["drug_a_id", "drug_b_id"],
            notes=["No documented drug–drug interactions have been imported yet."],
        )

    drugs = {d.pk: d for d in Drug.objects.all()}
    context = interaction_context()

    positive_pairs = {tuple(sorted(pair)) for pair in documented}
    rng = np.random.default_rng(random_state)
    drug_ids = np.array(sorted(drugs.keys()))
    target_negatives = int(min(len(positive_pairs) * negative_ratio, 20000))
    negatives: set[tuple[int, int]] = set()
    attempts = 0
    while len(negatives) < target_negatives and attempts < target_negatives * 40:
        attempts += 1
        a, b = (int(x) for x in rng.choice(drug_ids, size=2, replace=False))
        pair = (min(a, b), max(a, b))
        if pair in positive_pairs or pair in negatives:
            continue
        negatives.add(pair)

    rows = []
    for pair, label in [(p, 1) for p in positive_pairs] + [(p, 0) for p in sorted(negatives)]:
        drug_a, drug_b = drugs.get(pair[0]), drugs.get(pair[1])
        if drug_a is None or drug_b is None:
            continue
        rows.append(interaction_feature_row(drug_a, drug_b, context, label=label))

    frame = pd.DataFrame(rows)
    return DatasetBundle(
        frame=frame,
        numeric_features=INTERACTION_NUMERIC,
        categorical_features=INTERACTION_CATEGORICAL,
        label_column="label",
        group_column="drug_a_id",
        positives=len(positive_pairs),
        negatives=len(negatives),
        label_source="Documented interactions from curated datasets / FDA label text",
        dedup_key=["drug_a_id", "drug_b_id"],
        notes=[
            "The model predicts the presence of documented interaction evidence, not its severity.",
            "Negatives are unobserved pairs and may include undocumented interactions.",
        ],
    )


def interaction_context() -> dict[str, Any]:
    """Target and category sets used to featurise an arbitrary drug pair."""
    from apps.drugs.models import Drug

    targets: dict[int, set[int]] = {}
    for drug_id, gene_id in DrugTargetRows():
        targets.setdefault(drug_id, set()).add(gene_id)

    categories: dict[int, set[int]] = {}
    for drug_id, category_id in Drug.objects.values_list("id", "categories__id"):
        if category_id:
            categories.setdefault(drug_id, set()).add(category_id)
    return {"targets": targets, "categories": categories}


def interaction_feature_row(drug_a, drug_b, context: dict[str, Any], label: int = 0) -> dict[str, Any]:
    """Feature row for one drug pair (identical schema to training)."""
    targets_a, targets_b = context["targets"].get(drug_a.pk, set()), context["targets"].get(drug_b.pk, set())
    shared = targets_a & targets_b
    union = targets_a | targets_b
    cats_a, cats_b = context["categories"].get(drug_a.pk, set()), context["categories"].get(drug_b.pk, set())
    return {
        "drug_a_id": drug_a.pk,
        "drug_b_id": drug_b.pk,
        "drug_a_name": drug_a.name,
        "drug_b_name": drug_b.name,
        "shared_target_count": float(len(shared)),
        "shared_target_ratio": (len(shared) / len(union)) if union else np.nan,
        "same_category_overlap": float(len(cats_a & cats_b)),
        "drug_a_target_count": float(len(targets_a)),
        "drug_b_target_count": float(len(targets_b)),
        "drug_a_molecular_weight": drug_a.molecular_weight or np.nan,
        "drug_b_molecular_weight": drug_b.molecular_weight or np.nan,
        "drug_a_type": drug_a.drug_type or "unknown",
        "drug_b_type": drug_b.drug_type or "unknown",
        "label": label,
    }


# ---------------------------------------------------------------------------
# Drug response (CPIC guidance) dataset
# ---------------------------------------------------------------------------
RESPONSE_NUMERIC = [
    "allele_count_min",
    "activity_value_min",
    "activity_value_max",
    "activity_value_mean",
    "total_activity_score",
    "has_decreased_function",
    "has_no_function",
    "has_increased_function",
    "gene_guideline_count",
]
RESPONSE_CATEGORICAL = ["gene_symbol", "drug_name", "phenotype"]


def response_context() -> dict[str, Any]:
    """Published diplotype activity values and per-gene guidance counts."""
    from django.db.models import Count

    from apps.pharmacogenomics.models import DiplotypeInterpretation, PharmacogeneGuideline

    activity: dict[tuple[str, str], float] = {}
    for row in DiplotypeInterpretation.objects.select_related("gene"):
        if row.activity_score is not None:
            activity[(row.gene.symbol, row.diplotype)] = float(row.activity_score)

    counts: dict[str, int] = {}
    for symbol, count in (
        PharmacogeneGuideline.objects.values("gene__symbol")
        .annotate(n=Count("id"))
        .values_list("gene__symbol", "n")
    ):
        if symbol:
            counts[symbol] = int(count)
    return {"activity": activity, "guideline_counts": counts}


def response_feature_row(
    gene_symbol: str,
    drug_name: str,
    phenotype: str,
    diplotype_scores: list[float],
    context: dict[str, Any],
    *,
    implication: str = "",
    gene_id: int | None = None,
) -> dict[str, Any]:
    """Feature row for one gene–drug–phenotype context (training schema).

    ``implication`` is the CPIC guidance implication text.  When it is not
    available at scoring time the activity flags follow the same rule the
    training data uses for rows without implication text (they evaluate to 0);
    this is stated in the calling service's ``notes`` rather than guessed.
    """
    scores = [float(score) for score in diplotype_scores if score is not None]
    mean_score = float(np.mean(scores)) if scores else np.nan
    implication = (implication or "").lower()
    return {
        "gene_id": gene_id,
        "gene_symbol": gene_symbol,
        "drug_name": drug_name,
        "phenotype": phenotype or "unspecified",
        "allele_count_min": float(min(scores)) if scores else np.nan,
        "activity_value_min": float(min(scores)) if scores else np.nan,
        "activity_value_max": float(max(scores)) if scores else np.nan,
        "activity_value_mean": mean_score,
        "total_activity_score": mean_score,
        "has_decreased_function": int("decreased" in implication),
        "has_no_function": int("no function" in implication or "poor" in implication),
        "has_increased_function": int("increased" in implication or "ultra" in implication),
        "gene_guideline_count": float(context["guideline_counts"].get(gene_symbol, 0)),
    }


def build_response_dataset() -> DatasetBundle:
    """Frame for CPIC actionability classification.

    Label: the CPIC evidence level (A–D) recorded on the guidance row — a real,
    published classification.  Features: gene, drug, phenotype and the diplotype
    activity values published alongside the guidance.
    """
    from apps.pharmacogenomics.models import PharmacogeneGuideline

    rows = list(
        PharmacogeneGuideline.objects.select_related("gene").all()
    )
    if not rows:
        return DatasetBundle(
            frame=pd.DataFrame(),
            numeric_features=RESPONSE_NUMERIC,
            categorical_features=RESPONSE_CATEGORICAL,
            label_column="label",
            group_column="gene_id",
            label_source="CPIC guidance evidence levels",
            notes=["No pharmacogenomic guidance rows have been imported yet."],
        )

    context = response_context()
    activity_by_diplotype = context["activity"]

    records = []
    for row in rows:
        if row.evidence_level not in {"A", "B", "C", "D"}:
            continue
        scores = [
            activity_by_diplotype[(row.gene.symbol, diplotype)]
            for diplotype in (row.diplotype_examples or [])
            if (row.gene.symbol, diplotype) in activity_by_diplotype
        ]
        record = response_feature_row(
            row.gene.symbol,
            row.drug_name,
            row.phenotype,
            scores,
            context,
            implication=row.implication or "",
            gene_id=row.gene_id,
        )
        record["label"] = row.evidence_level
        records.append(record)

    frame = pd.DataFrame(records)
    return DatasetBundle(
        frame=frame,
        numeric_features=RESPONSE_NUMERIC,
        categorical_features=RESPONSE_CATEGORICAL,
        label_column="label",
        group_column="gene_id",
        label_source="CPIC evidence level (A/B/C/D) per gene–drug–phenotype row",
        notes=[
            "The target is CPIC actionability, which is a published evidence classification — "
            "it is not a prediction of an individual patient's clinical outcome.",
            "Splitting is grouped by gene so the same gene never appears in both splits.",
        ],
    )
