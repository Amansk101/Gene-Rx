"""Registry of the public biomedical data sources GeneRx AI can ingest.

Each entry is a declarative description of one *real* external provider.  The
``slug`` is the stable identifier used by ``manage.py import_biomedical_data
--source <slug>`` and by the dataset detail page, so it must never change once
published.

Nothing here fabricates data: every field records where a source lives, who
publishes it and under which licence, mirroring :class:`apps.datasets.models.Dataset`.
"""
from __future__ import annotations

from .models import Dataset

#: The canonical source catalogue.  ``slug`` is the CLI import name.
SOURCE_REGISTRY: list[dict] = [
    {
        "name": "OpenFDA FAERS adverse events",
        "slug": "openfda-faers",
        "kind": Dataset.Kind.ADVERSE_EVENT,
        "provider": "OpenFDA",
        "description": (
            "Adverse event reports from the FDA Adverse Event Reporting System "
            "(FAERS) exposed through the OpenFDA drug/event endpoint. Counts are "
            "reports of a reaction term, not incidence or causality."
        ),
        "source_url": "https://open.fda.gov/apis/drug/event/",
        "license_name": "Public domain (US FDA)",
        "license_url": "https://open.fda.gov/terms/",
        "requires_credentials": False,
        "credential_env_var": "OPENFDA_API_KEY",
    },
    {
        "name": "OpenFDA drug product labels",
        "slug": "openfda-drug-labels",
        "kind": Dataset.Kind.DRUG,
        "provider": "OpenFDA",
        "description": (
            "Structured product labelling (SPL) documents published by the FDA, "
            "used here for label-stated drug interaction and safety text."
        ),
        "source_url": "https://open.fda.gov/apis/drug/label/",
        "license_name": "Public domain (US FDA)",
        "license_url": "https://open.fda.gov/terms/",
        "requires_credentials": False,
        "credential_env_var": "OPENFDA_API_KEY",
    },
    {
        "name": "Open Targets Platform",
        "slug": "open-targets",
        "kind": Dataset.Kind.DISEASE_GENE,
        "provider": "Open Targets Platform",
        "description": (
            "Disease–target associations with an integrated evidence score, "
            "retrieved from the Open Targets Platform GraphQL API."
        ),
        "source_url": "https://platform.opentargets.org/",
        "license_name": "CC0 1.0 Universal",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "requires_credentials": False,
        "credential_env_var": "",
    },
    {
        "name": "RxNorm / RxNav drug normalisation",
        "slug": "rxnorm",
        "kind": Dataset.Kind.DRUG,
        "provider": "RxNorm (RxNav)",
        "description": (
            "Normalised drug concept identifiers (RxCUI) and properties from the "
            "US National Library of Medicine RxNav REST service."
        ),
        "source_url": "https://rxnav.nlm.nih.gov/",
        "license_name": "Public domain (US NLM)",
        "license_url": "https://www.nlm.nih.gov/research/umls/rxnorm/index.html",
        "requires_credentials": False,
        "credential_env_var": "",
    },
    {
        "name": "PubChem compound properties",
        "slug": "pubchem",
        "kind": Dataset.Kind.DRUG,
        "provider": "PubChem",
        "description": (
            "Compound identity and computed properties (formula, molecular "
            "weight, canonical SMILES, InChIKey) from PubChem PUG REST."
        ),
        "source_url": "https://pubchem.ncbi.nlm.nih.gov/",
        "license_name": "Public domain (NIH)",
        "license_url": "https://pubchem.ncbi.nlm.nih.gov/docs/citation-communication",
        "requires_credentials": False,
        "credential_env_var": "",
    },
    {
        "name": "CPIC pharmacogenomic guidelines",
        "slug": "cpic",
        "kind": Dataset.Kind.PHARMACOGENOMICS,
        "provider": "CPIC",
        "description": (
            "Clinical Pharmacogenetics Implementation Consortium gene/drug "
            "pairings, guideline recommendations and diplotype–phenotype tables."
        ),
        "source_url": "https://cpicpgx.org/",
        "license_name": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "requires_credentials": False,
        "credential_env_var": "",
    },
    {
        "name": "PubMed literature",
        "slug": "pubmed",
        "kind": Dataset.Kind.LITERATURE,
        "provider": "PubMed",
        "description": (
            "Biomedical literature citations retrieved through NCBI E-utilities; "
            "imported for evidence provenance only (no domain rows)."
        ),
        "source_url": "https://pubmed.ncbi.nlm.nih.gov/",
        "license_name": "Public (NCBI E-utilities terms)",
        "license_url": "https://www.ncbi.nlm.nih.gov/home/about/policies/",
        "requires_credentials": False,
        "credential_env_var": "NCBI_API_KEY",
    },
]

#: Fast lookup for the import command and views.
SOURCE_BY_SLUG: dict[str, dict] = {entry["slug"]: entry for entry in SOURCE_REGISTRY}

#: Fields copied verbatim from a registry entry onto a :class:`Dataset` row.
_UPSERT_FIELDS = (
    "name",
    "kind",
    "provider",
    "description",
    "source_url",
    "license_name",
    "license_url",
    "requires_credentials",
    "credential_env_var",
)


def register_sources() -> tuple[int, int]:
    """Upsert every registry entry as a :class:`Dataset`.

    Returns ``(created, updated)`` where ``updated`` counts entries that already
    existed (and were refreshed from the registry).
    """
    created = 0
    updated = 0
    for entry in SOURCE_REGISTRY:
        defaults = {field: entry.get(field, "") for field in _UPSERT_FIELDS}
        _, was_created = Dataset.objects.update_or_create(
            slug=entry["slug"], defaults=defaults
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return created, updated


def source_slugs() -> list[str]:
    """Ordered list of every importable slug (used for CLI choices)."""
    return [entry["slug"] for entry in SOURCE_REGISTRY]
