"""``import_biomedical_data`` — ingest real records from public providers.

Every record written by this command originates from a live provider response.
Providers that cannot be reached leave the dataset version marked
``unavailable`` with the provider's own message, so an outage is visible instead
of being papered over with placeholder data.

Usage::

    python manage.py import_biomedical_data --source cpic --limit 200
    python manage.py import_biomedical_data --source all
    python manage.py import_biomedical_data --source openfda-faers --dry-run
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.adverse_reactions.models import AdverseDrugReaction
from apps.datasets import sources
from apps.datasets.models import Dataset, DatasetImportLog, DatasetVersion
from apps.diseases.models import Disease, DiseaseGeneAssociation, Gene
from apps.drugs.models import Drug, DrugDiseaseAssociation, DrugTarget
from apps.interactions.models import DrugInteraction, InteractionSeverity
from apps.pharmacogenomics.models import DiplotypeInterpretation, PharmacogeneGuideline
from ml.data.providers import (
    CPICProvider,
    OpenFDAProvider,
    OpenTargetsProvider,
    PubMedProvider,
    PubChemProvider,
    RxNormProvider,
)
from ml.http_client import ProviderError
from ml.io_utils import sha256_of_file, write_json_snapshot

# ---------------------------------------------------------------------------
# Built-in public facts used to *seed* retrieval (not imported data themselves)
# ---------------------------------------------------------------------------

#: Well-known drug names.  These are public facts used only to query the
#: providers; all stored attributes come from the provider responses.
SEED_DRUGS = [
    "warfarin",
    "clopidogrel",
    "simvastatin",
    "atorvastatin",
    "metformin",
    "aspirin",
    "ibuprofen",
    "omeprazole",
    "amoxicillin",
    "lisinopril",
    "sertraline",
    "codeine",
    "tamoxifen",
    "azathioprine",
    "phenytoin",
    "carbamazepine",
]

#: (display name, EFO identifier) — public ontology facts.
SEED_DISEASES = [
    ("breast carcinoma", "EFO_0000305"),
    ("type 2 diabetes mellitus", "EFO_0001360"),
    ("coronary artery disease", "EFO_0001645"),
    ("Alzheimer disease", "EFO_0000249"),
    ("asthma", "EFO_0000270"),
    ("rheumatoid arthritis", "EFO_0000685"),
    ("malaria", "EFO_0001068"),
    ("melanoma", "EFO_0000756"),
]

#: Topics used to pull a provenance-only literature snapshot.
SEED_LITERATURE_TERMS = [
    "pharmacogenomics clinical implementation",
    "adverse drug reaction reporting",
    "drug-drug interaction mechanism",
]

#: Sources that create/mutate Drug rows and must therefore be imported first.
_DRUG_SOURCES = ["pubchem", "rxnorm"]

#: Reaction term keyword → AdverseDrugReaction.ReactionCategory value.
_REACTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "cardiac": (
        "cardiac", "heart", "myocardial", "arrhythmi", "tachycard", "bradycard",
        "palpitation", "atrial fibrillation", "ventricular", "angina", "coronary",
    ),
    "gastrointestinal": (
        "nausea", "vomit", "diarrh", "abdominal", "gastro", "constipation",
        "dyspepsia", "colitis", "stomatitis", "mouth ulceration", "oesophagitis",
    ),
    "hepatic": ("hepat", "liver", "jaundice", "transaminase", "bilirubin"),
    "renal": ("renal", "kidney", "nephro", "creatinin", "urinary", "dysuria", "haematuria"),
    "neurological": (
        "neuropath", "headache", "dizzin", "seizure", "somnolen", "paraesthes",
        "tremor", "convulsion", "dysgeusia", "syncope", "neuropathy", "sedation",
    ),
    "psychiatric": (
        "depress", "anxiety", "insomnia", "confus", "hallucinat", "psych", "suicidal", "agitat",
    ),
    "immune": ("hypersensitiv", "anaphyla", "angioedema", "allergic", "immune"),
    "dermatologic": (
        "rash", "pruritus", "urticaria", "skin", "erythema", "alopecia", "dermat",
    ),
    "musculoskeletal": (
        "myalgia", "arthralgia", "muscular", "musculoskeletal", "rhabdomyolys",
        "back pain", "pain in extremity", "muscle",
    ),
    "respiratory": (
        "dyspnoea", "dyspnea", "cough", "respiratory", "pneumonia", "broncho",
        "pulmonary", "apnoea", "epistaxis",
    ),
    "haematologic": (
        "anaemia", "anemia", "thrombocytopen", "neutropen", "haemorrhage", "hemorrhage",
        "bleed", "coagulopath", "pancytopen", "leukopen", "inr increased",
    ),
    "metabolic": (
        "hypoglyc", "hyperglyc", "dehydrat", "electrolyte", "oedema", "edema",
        "hyperkala", "hypokala", "hyponatra", "weight", "metabolic", "gout",
    ),
    "general": (
        "fatigue", "pyrexia", "asthenia", "malaise", "oedeem", "drug ineffective",
        "condition aggravated", "fall", "pain", "drug hypersensitivity",
    ),
}

#: Disease name keyword → Disease.Category value.
_DISEASE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "neoplasm": (
        "carcinoma", "neoplasm", "cancer", "melanoma", "tumour", "tumor",
        "leukem", "lymphoma", "sarcoma", "glioma",
    ),
    "cardiovascular": ("coronary", "cardiac", "heart", "hypertension", "stroke", "athero", "vascular"),
    "neurological": ("alzheimer", "parkinson", "epilep", "sclerosis", "migraine", "neuro", "dementia"),
    "metabolic": ("diabetes", "obesity", "metabolic", "thyroid", "lipid", "hyperchol"),
    "infectious": ("malaria", "tuberculosis", "influenza", "covid", "infect", "hepatitis", "sepsis"),
    "immune": ("arthritis", "lupus", "psoriasis", "sclerosis", "autoimmune", "immune"),
    "respiratory": ("asthma", "copd", "pulmonary", "emphysema", "bronchitis"),
    "gastrointestinal": ("crohn", "colitis", "ulcer", "gastro", "irritable bowel", "hepat"),
    "psychiatric": ("depress", "schizophren", "bipolar", "anxiety", "psychiatric", "addiction"),
    "rare": ("cystic fibrosis", "huntington", "dystrophy", "genetic", "rare"),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
class _DryRunRollback(Exception):
    """Internal sentinel used to roll back a --dry-run handler invocation."""


@dataclass
class Outcome:
    """Mutable accumulator describing the result of importing one source."""

    status: str = DatasetVersion.Status.READY
    remote_url: str = ""
    snapshot_payload: Any = None
    record_count: int = 0
    schema_report: dict = field(default_factory=dict)
    rows_total: int = 0
    rows_imported: int = 0
    rows_skipped: int = 0
    rows_failed: int = 0
    duplicates: int = 0
    missing_value_report: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    notes: str = ""


def _first(mapping: Any, *keys: str, default: Any = "") -> Any:
    """Return the first non-empty value among ``keys`` in a provider record."""
    if not isinstance(mapping, dict):
        return default
    for key in keys:
        value = mapping.get(key)
        if value not in (None, "", [], {}):
            return value
    return default


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return ", ".join(part for part in (_as_text(v) for v in value) if part)
    if isinstance(value, dict):
        return "; ".join(
            f"{k}: {_as_text(v)}" for k, v in value.items() if v not in (None, "", [], {})
        )
    return str(value)


def _as_list(value: Any) -> list[str]:
    """Flatten a provider field that may be a string, list or nested object."""
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,;|/]", value) if part.strip()]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_as_list(item))
        return out
    if isinstance(value, dict):
        out = []
        for item in value.values():
            out.extend(_as_list(item))
        return out
    return [str(value)]


def _to_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _phase_to_int(value: Any) -> int | None:
    """Parse an Open Targets clinical-stage string (e.g. ``PHASE_3``) to an int."""
    if value in (None, ""):
        return None
    text = _as_text(value).strip().upper()
    if text.isdigit():
        return int(text)
    match = re.search(r"(\d+)", text)
    if match:
        return int(match.group(1))
    if text in {"APPROVAL", "APPROVED"}:
        return 4
    return None


def _drug_type(value: Any) -> str:
    """Map an Open Targets ``drugType`` string onto the Drug model's choices."""
    text = _as_text(value).lower()
    if "small molecule" in text:
        return Drug.DrugType.SMALL_MOLECULE
    if "antibody" in text or text in {
        "protein", "biotech", "biologic", "enzyme", "oligonucleotide", "gene therapy",
    }:
        return Drug.DrugType.BIOTECH
    return Drug.DrugType.UNKNOWN


#: Open Targets mechanism-of-action verbs → DrugTarget.ActionType values.
_ACTION_TYPE_MAP = {
    "INHIBITOR": DrugTarget.ActionType.INHIBITOR,
    "ANTAGONIST": DrugTarget.ActionType.ANTAGONIST,
    "AGONIST": DrugTarget.ActionType.AGONIST,
    "ACTIVATOR": DrugTarget.ActionType.AGONIST,
    "MODULATOR": DrugTarget.ActionType.MODULATOR,
    "SUBSTRATE": DrugTarget.ActionType.SUBSTRATE,
    "BINDER": DrugTarget.ActionType.BINDER,
}


def _action_type(value: Any) -> str:
    text = _as_text(value).strip().upper()
    for keyword, mapped in _ACTION_TYPE_MAP.items():
        if keyword in text:
            return mapped
    return DrugTarget.ActionType.UNKNOWN


def _cpic_level(value: Any) -> str:
    text = _as_text(value).strip().upper()
    for token in ("A", "B", "C", "D"):
        if text == token or text.startswith(f"LEVEL {token}") or text.startswith(f"{token} "):
            return token
    return PharmacogeneGuideline.EvidenceLevel.UNKNOWN


def _reaction_category(term: str) -> str:
    """Map a MedDRA-style reaction term onto the model's fixed category set."""
    text = (term or "").lower()
    for category, keywords in _REACTION_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return category
    return AdverseDrugReaction.ReactionCategory.OTHER


def _disease_category(name: str) -> str:
    text = (name or "").lower()
    for category, keywords in _DISEASE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return category
    return Disease.Category.OTHER


def _disproportionality(
    a: int, drug_total: int | None, all_reports_total: int | None, term_total: int | None
) -> tuple[float | None, float | None]:
    """PRR/ROR from the 2×2 contingency table.

    ``a``          = reports of this reaction for this drug
    ``drug_total`` = all reports for this drug
    ``all_reports_total`` = all reports in the source (background)
    ``term_total`` = reports of this reaction across all drugs

    The OpenFDA count endpoint does not expose the background denominators, so
    when any is missing this returns ``(None, None)`` rather than inventing a
    signal.
    """
    if not (a and drug_total and all_reports_total and term_total):
        return None, None
    b = drug_total - a
    c = term_total - a
    d = all_reports_total - drug_total - c
    if b <= 0 or c <= 0 or d <= 0:
        return None, None
    prr = (a / (a + b)) / (c / (c + d))
    ror = (a * d) / (b * c)
    return round(prr, 3), round(ror, 3)


def _upsert(model, lookup: dict, defaults: dict) -> tuple[Any, bool]:
    """Create or refresh a row, returning ``(obj, created)``.

    Used for models without a natural unique constraint.  Existing non-empty
    values are never blanked out by empty provider fields.
    """
    obj = model.objects.filter(**lookup).first()
    if obj is None:
        clean = {k: v for k, v in defaults.items() if v not in (None, "")}
        obj = model.objects.create(**lookup, **clean)
        return obj, True
    changed = False
    for field_name, value in defaults.items():
        if value in (None, ""):
            continue
        if getattr(obj, field_name) != value:
            setattr(obj, field_name, value)
            changed = True
    if changed:
        obj.save()
    return obj, False


def _tally(outcome: Outcome, model_name: str, created: bool) -> None:
    outcome.schema_report[model_name] = outcome.schema_report.get(model_name, 0) + 1
    if created:
        outcome.rows_imported += 1
    else:
        outcome.duplicates += 1


class Command(BaseCommand):
    help = "Import real biomedical records from the registered public data sources."

    #: slug → bound handler (populated below once methods are defined)
    HANDLERS: dict[str, str] = {
        "cpic": "_import_cpic",
        "pubchem": "_import_drug_identifiers",
        "rxnorm": "_import_drug_identifiers",
        "openfda-faers": "_import_openfda_faers",
        "openfda-drug-labels": "_import_openfda_labels",
        "open-targets": "_import_open_targets",
        "pubmed": "_import_pubmed",
    }

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default="all",
            choices=[*sources.source_slugs(), "all"],
            help="Source slug to import (default: all).",
        )
        parser.add_argument("--limit", type=int, default=200, help="Max rows per provider call.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Call providers and report, but write nothing to the database.",
        )
        parser.add_argument(
            "--seed-drugs",
            default="",
            help="Optional comma-separated drug names overriding the built-in seed list.",
        )

    # ------------------------------------------------------------------ entry
    def handle(self, *args, **options):
        limit = max(1, int(options["limit"]))
        dry_run = bool(options["dry_run"])
        raw_seed = (options.get("seed_drugs") or "").strip()
        seed_drugs = (
            [name.strip() for name in raw_seed.split(",") if name.strip()]
            if raw_seed
            else list(SEED_DRUGS)
        )

        if options["source"] == "all":
            slugs = sources.source_slugs()
            # Drug identity sources must run first: the interaction, adverse-event
            # and target/indication sources all match against existing Drug rows.
            slugs.sort(key=lambda s: _DRUG_SOURCES.index(s) if s in _DRUG_SOURCES else len(_DRUG_SOURCES))
        else:
            slugs = [options["source"]]

        created, updated = sources.register_sources()
        self.stdout.write(
            f"Source catalogue: {created} created, {updated} updated "
            f"({len(sources.SOURCE_REGISTRY)} registered)."
        )
        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN — no database writes will occur."))

        summary: list[tuple[str, Outcome]] = []
        for slug in slugs:
            outcome = self._run_slug(slug, limit, seed_drugs, dry_run)
            summary.append((slug, outcome))

        self._print_summary(summary, dry_run)
        for slug, outcome in summary:
            for error in outcome.errors:
                self.stdout.write(self.style.WARNING(f"  ! [{slug}] {error}"))

    # ------------------------------------------------------------- per-source
    def _run_slug(self, slug: str, limit: int, seed_drugs: list[str], dry_run: bool) -> Outcome:
        outcome = Outcome()
        dataset = Dataset.objects.filter(slug=slug).first()
        if dataset is None:
            outcome.status = DatasetVersion.Status.FAILED
            outcome.errors.append(f"No dataset registered for slug '{slug}'.")
            return outcome

        version_string = self._next_version(dataset)
        handler_name = self.HANDLERS.get(slug)
        if handler_name is None:
            outcome.status = DatasetVersion.Status.FAILED
            outcome.errors.append(f"No import handler for slug '{slug}'.")
            return outcome
        handler: Callable[[int, list[str], Outcome], Outcome] = getattr(self, handler_name)

        if dry_run:
            # Handlers write rows through the ORM; wrap the call in an atomic
            # block that is always rolled back so --dry-run never mutates data.
            try:
                with transaction.atomic():
                    outcome = self._safe_dispatch(slug, handler, limit, seed_drugs, outcome)
                    raise _DryRunRollback
            except _DryRunRollback:
                pass
            return outcome

        version = DatasetVersion.objects.create(
            dataset=dataset,
            version=version_string,
            status=DatasetVersion.Status.IMPORTING,
            remote_url=dataset.source_url,
        )
        log = DatasetImportLog.objects.create(
            dataset_version=version, status="running"
        )

        outcome = self._safe_dispatch(slug, handler, limit, seed_drugs, outcome)

        retrieved_at = timezone.now()
        if outcome.snapshot_payload is not None:
            try:
                snapshot_name = f"dataset_{slug}_{version_string.replace('.', '_')}"
                path = write_json_snapshot(snapshot_name, outcome.snapshot_payload)
                version.checksum_sha256 = sha256_of_file(path)
            except OSError as exc:  # snapshot directory not writable, etc.
                outcome.errors.append(f"Snapshot write failed: {exc}")

        outcome.status = self._finalise_status(outcome)
        version.status = outcome.status
        version.record_count = outcome.record_count
        version.retrieved_at = retrieved_at
        version.notes = outcome.notes
        version.schema_report = outcome.schema_report
        if outcome.remote_url:
            version.remote_url = outcome.remote_url
        version.save()

        log.finished_at = retrieved_at
        log.status = self._log_status(outcome.status)
        log.rows_total = outcome.rows_total
        log.rows_imported = outcome.rows_imported
        log.rows_skipped = outcome.rows_skipped
        log.rows_failed = outcome.rows_failed
        log.duplicates_detected = outcome.duplicates
        log.missing_value_report = outcome.missing_value_report
        log.errors = outcome.errors
        log.message = self._log_message(slug, outcome)
        log.save()

        return outcome

    def _safe_dispatch(
        self,
        slug: str,
        handler: Callable[[int, list[str], Outcome], Outcome],
        limit: int,
        seed_drugs: list[str],
        outcome: Outcome,
    ) -> Outcome:
        try:
            return handler(limit, seed_drugs, outcome)
        except ProviderError as exc:
            outcome.status = DatasetVersion.Status.UNAVAILABLE
            outcome.errors.append(str(exc))
            outcome.notes = str(exc)
            return outcome
        except Exception as exc:  # noqa: BLE001 — never let one source abort "all"
            outcome.status = DatasetVersion.Status.FAILED
            outcome.errors.append(f"Unexpected error: {exc}")
            return outcome

    @staticmethod
    def _finalise_status(outcome: Outcome) -> str:
        if outcome.status in (DatasetVersion.Status.FAILED, DatasetVersion.Status.UNAVAILABLE):
            return outcome.status
        if outcome.errors and outcome.rows_imported:
            return DatasetVersion.Status.PARTIAL
        if outcome.errors and not outcome.rows_imported:
            return DatasetVersion.Status.UNAVAILABLE if outcome.rows_total else DatasetVersion.Status.PARTIAL
        return DatasetVersion.Status.READY

    @staticmethod
    def _log_status(version_status: str) -> str:
        if version_status == DatasetVersion.Status.READY:
            return "succeeded"
        if version_status == DatasetVersion.Status.PARTIAL:
            return "partial"
        return "failed"

    @staticmethod
    def _log_message(slug: str, outcome: Outcome) -> str:
        parts = [
            f"{slug}: imported {outcome.rows_imported}, "
            f"duplicates {outcome.duplicates}, skipped {outcome.rows_skipped}, "
            f"failed {outcome.rows_failed}."
        ]
        if outcome.notes:
            parts.append(outcome.notes)
        return " ".join(parts)

    @staticmethod
    def _next_version(dataset: Dataset) -> str:
        parsed = []
        for value in dataset.versions.values_list("version", flat=True):
            match = re.match(r"^(\d+)\.(\d+)$", value or "")
            if match:
                parsed.append((int(match.group(1)), int(match.group(2))))
        if parsed:
            major, minor = max(parsed)
            return f"{major}.{minor + 1}"
        if dataset.versions.exists():
            return timezone.now().strftime("%Y.%m.%d.%H%M%S")
        return "1.0"

    # ------------------------------------------------------------- call guard
    def _call(
        self,
        func: Callable,
        outcome: Outcome,
        label: str,
        default: Any,
        *args,
        **kwargs,
    ) -> Any:
        """Call a provider method, recording (not raising) provider failures."""
        try:
            return func(*args, **kwargs)
        except ProviderError as exc:
            outcome.errors.append(f"{label}: {exc}")
            return default

    # ------------------------------------------------------------- strategies
    def _import_cpic(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://api.cpicpgx.org/v1"
        provider = CPICProvider()
        snapshot: dict[str, Any] = {"genes": [], "guidelines": [], "pairs": [], "diplotypes": {}}

        gene_by_symbol: dict[str, Gene] = {}
        genes = self._call(provider.genes, outcome, "CPIC gene list", [], limit=limit)
        snapshot["genes"] = genes
        for doc in genes:
            symbol = _as_text(_first(doc, "genesymbol", "gene_symbol", "symbol", "gene")).upper()
            if not symbol:
                outcome.rows_skipped += 1
                continue
            outcome.rows_total += 1
            gene, created = _upsert(
                Gene,
                {"symbol": symbol},
                {
                    "name": _as_text(_first(doc, "name", "fullname", "protein")),
                    "hgnc_id": _as_text(_first(doc, "hgncid", "hgnc_id")),
                    "description": _as_text(_first(doc, "description", "function")),
                    "is_pharmacogene": True,
                    "pgkb_id": _as_text(_first(doc, "pharmgkbaccession", "pgkb_id", "accession")),
                    "source": "CPIC",
                    "source_url": "https://cpicpgx.org/genes/",
                },
            )
            gene_by_symbol[symbol] = gene
            _tally(outcome, "Gene", created)

        # ---- drug id → name (CPIC pairs reference RxNorm drug ids)
        drug_name_by_id: dict[str, str] = {}
        drug_docs = self._call(provider.drugs, outcome, "CPIC drug list", [], limit=max(limit, 500))
        snapshot["drugs"] = drug_docs
        for doc in drug_docs:
            did = _as_text(_first(doc, "drugid", "drug_id", "id"))
            dname = _as_text(_first(doc, "name", "drugname", "drug"))
            if did and dname:
                drug_name_by_id[did] = dname

        # ---- guidelines (id → doc) used to enrich the pair rows
        guidelines = self._call(provider.guidelines, outcome, "CPIC guideline list", [], limit=max(limit, 500))
        snapshot["guidelines"] = guidelines
        guideline_by_id: dict[str, dict] = {}
        for doc in guidelines:
            gid = _as_text(_first(doc, "id", "guidelineid", "guideline_id"))
            if gid:
                guideline_by_id[gid] = doc

        # ---- pairs (gene × drug × CPIC evidence level) — the guidance rows
        pairs = self._call(provider.pairs, outcome, "CPIC pair list", [], limit=max(limit, 500))
        snapshot["pairs"] = pairs
        for doc in pairs:
            if str(_first(doc, "removed")).lower() == "true":
                continue
            symbol = _as_text(_first(doc, "genesymbol", "gene_symbol", "gene")).upper()
            if not symbol:
                outcome.rows_skipped += 1
                continue
            gene = gene_by_symbol.get(symbol)
            if gene is None:
                outcome.rows_total += 1
                gene, created = _upsert(
                    Gene,
                    {"symbol": symbol},
                    {"is_pharmacogene": True, "source": "CPIC", "source_url": "https://cpicpgx.org/genes/"},
                )
                gene_by_symbol[symbol] = gene
                _tally(outcome, "Gene", created)
            drug_id = _as_text(_first(doc, "drugid", "drug_id"))
            drug_name = drug_name_by_id.get(drug_id, "") or drug_id
            gid = _as_text(_first(doc, "guidelineid", "guideline_id"))
            guideline_doc = guideline_by_id.get(gid, {})
            recommendation = (
                _as_text(_first(guideline_doc, "name", "notesonusage", "recommendation"))
                or f"CPIC guideline {gid}"
            ).strip()
            url = _as_text(_first(guideline_doc, "url", "source_url")) or "https://cpicpgx.org/guidelines/"
            level = _cpic_level(_first(doc, "cpiclevel", "clinpgxlevel", "evidencelevel", "level"))
            outcome.rows_total += 1
            _, created = _upsert(
                PharmacogeneGuideline,
                {"gene": gene, "drug_name": drug_name, "phenotype": "", "source": "CPIC"},
                {
                    "recommendation": recommendation,
                    "implication": _as_text(_first(doc, "pgxtesting")),
                    "evidence_level": level,
                    "source_guideline_id": gid,
                    "source_url": url,
                    "citation": _as_text(_first(doc, "citations")),
                },
            )
            _tally(outcome, "PharmacogeneGuideline", created)

        # ---- diplotypes with the published total activity score
        max_genes = max(1, min(len(gene_by_symbol), limit))
        for symbol in list(gene_by_symbol)[:max_genes]:
            rows = self._call(
                provider.diplotypes, outcome, f"CPIC diplotypes ({symbol})", [], symbol, limit=limit
            )
            snapshot["diplotypes"][symbol] = rows
            for doc in rows:
                diplotype = _as_text(_first(doc, "diplotype"))
                if not diplotype:
                    outcome.rows_skipped += 1
                    continue
                outcome.rows_total += 1
                _, created = _upsert(
                    DiplotypeInterpretation,
                    {"gene": gene_by_symbol[symbol], "diplotype": diplotype, "source": "CPIC"},
                    {
                        "phenotype": _as_text(_first(doc, "generesult", "phenotype", "ehrpriority")),
                        "activity_score": _to_float(
                            _first(doc, "totalactivityscore", "activityscore", "activity_score")
                        ),
                        "source_url": "https://cpicpgx.org/",
                        "notes": _as_text(_first(doc, "description")),
                    },
                )
                _tally(outcome, "DiplotypeInterpretation", created)

        outcome.record_count = outcome.rows_imported
        if not outcome.rows_imported and not outcome.errors:
            outcome.notes = "CPIC returned no rows for the requested limit."
        return outcome

    def _import_drug_identifiers(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://pubchem.ncbi.nlm.nih.gov/"
        pubchem = PubChemProvider()
        rxnorm = RxNormProvider()
        snapshot: dict[str, Any] = {"drugs": []}

        for name in seed_drugs:
            outcome.rows_total += 1
            entry: dict[str, Any] = {"name": name}
            cid = self._call(pubchem.cid_for_name, outcome, f"PubChem CID for {name}", None, name)
            entry["cid"] = cid
            props = {}
            if cid:
                props = self._call(
                    pubchem.properties_for_cid, outcome, f"PubChem properties for {name}", {}, cid
                )
            rxcui = self._call(rxnorm.find_rxcui, outcome, f"RxNorm RxCUI for {name}", None, name)
            entry["rxcui"] = rxcui
            entry["properties"] = props
            snapshot["drugs"].append(entry)

            smiles = _as_text(_first(props, "CanonicalSMILES", "SMILES", "ConnectivitySMILES"))
            inchi_key = _as_text(_first(props, "InChIKey"))
            formula = _as_text(_first(props, "MolecularFormula"))
            weight = _to_float(_first(props, "MolecularWeight"))

            if not cid and not rxcui:
                outcome.rows_skipped += 1
                continue

            source = "PubChem" if cid else "RxNorm"
            source_url = (
                f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"
                if cid
                else f"https://rxnav.nlm.nih.gov/REST/rxcui/{rxcui}/properties.json"
            )
            defaults = {
                "pubchem_cid": cid or "",
                "rxcui": rxcui or "",
                "smiles": smiles,
                "inchi_key": inchi_key,
                "molecular_formula": formula,
                "molecular_weight": weight,
                "drug_type": (
                    Drug.DrugType.SMALL_MOLECULE if (inchi_key or smiles) else Drug.DrugType.UNKNOWN
                ),
                "source": source,
                "source_url": source_url,
                "source_id": cid or rxcui or "",
            }
            existing = Drug.objects.filter(name__iexact=name).first()
            if existing is None:
                clean = {k: v for k, v in defaults.items() if v not in (None, "")}
                Drug.objects.create(name=name, **clean)
                created = True
            else:
                changed = False
                for field_name, value in defaults.items():
                    if value in (None, ""):
                        continue
                    if getattr(existing, field_name) != value:
                        setattr(existing, field_name, value)
                        changed = True
                if changed:
                    existing.save()
                created = False
            _tally(outcome, "Drug", created)

        outcome.record_count = outcome.rows_imported
        if not outcome.rows_imported and not outcome.errors:
            outcome.notes = "No identifiers resolved for the requested drug names."
        return outcome

    def _import_openfda_faers(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://open.fda.gov/apis/drug/event/"
        provider = OpenFDAProvider(api_key=self._api_key("openfda"))
        snapshot: dict[str, Any] = {"reactions": {}, "totals": {}}
        now = timezone.now()
        matched = 0

        # Background denominators for the standard 2x2 disproportionality table:
        # the total number of reports in the source and each reaction term's
        # global count.  Both are read from the provider, never estimated.
        background_total = self._call(
            provider.all_reports_total, outcome, "OpenFDA total FAERS reports", 0
        )
        background_terms = self._call(
            provider.overall_reaction_counts, outcome, "OpenFDA background reaction counts", {}, limit=999
        )
        snapshot["background_total"] = background_total
        snapshot["background_terms"] = len(background_terms)

        for name in seed_drugs:
            drug = Drug.objects.filter(name__iexact=name).first()
            if drug is None:
                outcome.rows_skipped += 1
                continue
            matched += 1
            drug_total = self._call(
                provider.total_reports, outcome, f"OpenFDA total reports for {name}", 0, name
            )
            counts = self._call(
                provider.reaction_counts, outcome, f"OpenFDA reactions for {name}", [], name, limit=limit
            )
            snapshot["reactions"][name] = counts
            snapshot["totals"][name] = drug_total
            for row in counts:
                term = _as_text(row.get("term"))
                if not term:
                    outcome.rows_skipped += 1
                    continue
                report_count = int(row.get("count") or 0)
                # PRR/ROR from the 2x2 table using the drug total, the source
                # background total and the reaction term's global count.
                term_total = background_terms.get(term.upper())
                prr, ror = _disproportionality(report_count, drug_total, background_total, term_total)
                outcome.rows_total += 1
                _, created = _upsert(
                    AdverseDrugReaction,
                    {
                        "drug": drug,
                        "reaction_term": term,
                        "source_type": AdverseDrugReaction.SourceType.REPORTED,
                        "source": "OpenFDA FAERS",
                    },
                    {
                        "reaction_category": _reaction_category(term),
                        "report_count": report_count,
                        "total_reports_for_drug": int(drug_total or 0),
                        "prr": prr,
                        "ror": ror,
                        "is_signal": bool(report_count >= 3 and prr is not None and prr >= 2),
                        "retrieved_at": now,
                        "source_url": "https://open.fda.gov/apis/drug/event/",
                    },
                )
                _tally(outcome, "AdverseDrugReaction", created)

        outcome.record_count = outcome.rows_imported
        outcome.notes = (
            "PRR/ROR computed from the 2x2 table using the drug report total, the "
            f"source background total ({background_total}) and each reaction term's "
            "global count; terms outside the background top-999 are left null."
        )
        if matched == 0:
            outcome.notes += (
                " No seeded drugs were present in Drug; run --source pubchem first."
            )
        return outcome

    def _import_openfda_labels(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://open.fda.gov/apis/drug/label/"
        provider = OpenFDAProvider(api_key=self._api_key("openfda"))
        snapshot: dict[str, Any] = {"drug_interactions": {}}
        unmatched: list[dict] = []

        for name in seed_drugs:
            drug = Drug.objects.filter(name__iexact=name).first()
            if drug is None:
                outcome.rows_skipped += 1
                continue
            texts = self._call(
                provider.drug_interactions, outcome, f"OpenFDA label interactions for {name}", [], name
            )
            snapshot["drug_interactions"][name] = texts
            for text in texts:
                text = _as_text(text)
                if not text:
                    continue
                partners = self._mentioned_drugs(text, name, seed_drugs)
                if not partners:
                    if len(unmatched) < 20:
                        unmatched.append({"drug": name, "text": text[:400]})
                    continue
                for partner_name in partners:
                    partner = Drug.objects.filter(name__iexact=partner_name).first()
                    if partner is None or partner.pk == drug.pk:
                        outcome.rows_skipped += 1
                        continue
                    drug_a, drug_b = DrugInteraction.ordered_pair(drug, partner)
                    outcome.rows_total += 1
                    _, created = _upsert(
                        DrugInteraction,
                        {"drug_a": drug_a, "drug_b": drug_b, "source": "OpenFDA label"},
                        {
                            "severity": InteractionSeverity.UNKNOWN,
                            "source_type": DrugInteraction.SourceType.LABEL,
                            "description": text,
                            "source_url": "https://open.fda.gov/apis/drug/label/",
                        },
                    )
                    _tally(outcome, "DrugInteraction", created)

        if unmatched:
            outcome.missing_value_report["unmatched_interaction_label_texts"] = unmatched
        outcome.record_count = outcome.rows_imported
        outcome.notes = (
            "Pairs are only created when a second seeded drug name is explicitly "
            "mentioned in the label text; all other label text is retained as a note."
        )
        return outcome

    def _import_open_targets(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://platform.opentargets.org/"
        provider = OpenTargetsProvider()
        snapshot: dict[str, Any] = {"diseases": {}}

        for display_name, efo_id in SEED_DISEASES:
            resolved_id, data = self._resolve_disease(provider, display_name, outcome, efo_id, limit)
            if not data:
                outcome.rows_skipped += 1
                continue
            snapshot["diseases"][resolved_id] = data
            resolved = _as_text(_first(data, "name", default=display_name)) or display_name
            outcome.rows_total += 1
            disease, created = _upsert(
                Disease,
                {"ontology_id": resolved_id},
                {
                    "name": resolved,
                    "ontology_source": ("MONDO" if resolved_id.upper().startswith("MONDO") else "EFO"),
                    "category": _disease_category(resolved),
                    "description": _as_text(_first(data, "description")),
                    "source": "Open Targets Platform",
                    "source_url": f"https://platform.opentargets.org/disease/{resolved_id}",
                },
            )
            _tally(outcome, "Disease", created)

            rows = ((data.get("associatedTargets") or {}).get("rows")) or []
            for row in rows:
                target = row.get("target") or {}
                symbol = _as_text(_first(target, "approvedSymbol", "symbol")).upper()
                if not symbol:
                    outcome.rows_skipped += 1
                    continue
                outcome.rows_total += 1
                gene, gene_created = _upsert(
                    Gene,
                    {"symbol": symbol},
                    {
                        "name": _as_text(_first(target, "approvedName", "name")),
                        "source": "Open Targets Platform",
                        "source_url": f"https://platform.opentargets.org/target/{symbol}",
                    },
                )
                _tally(outcome, "Gene", gene_created)
                _, assoc_created = _upsert(
                    DiseaseGeneAssociation,
                    {"disease": disease, "gene": gene, "source": "Open Targets Platform"},
                    {
                        "score": _to_float(row.get("score")),
                        "association_type": "overall_association",
                        "source_url": f"https://platform.opentargets.org/disease/{resolved_id}",
                    },
                )
                _tally(outcome, "DiseaseGeneAssociation", assoc_created)

        # ---- drug → target and drug → indication (drives the repurposing model)
        self._import_open_targets_drugs(provider, limit, seed_drugs, outcome, snapshot)

        outcome.record_count = outcome.rows_imported
        if not outcome.rows_imported and not outcome.errors:
            outcome.notes = "No Open Targets disease rows returned."
        return outcome

    def _import_open_targets_drugs(
        self,
        provider: OpenTargetsProvider,
        limit: int,
        seed_drugs: list[str],
        outcome: Outcome,
        snapshot: dict[str, Any],
    ) -> None:
        """Resolve each seeded drug to a ChEMBL id, then store its targets and indications.

        Only values returned by the provider are written: a drug that cannot be
        resolved is skipped (and counted) rather than given invented identifiers.
        """
        snapshot["drugs"] = {}
        for name in seed_drugs:
            chembl_id = self._resolve_chembl_id(provider, name, outcome, limit)
            if not chembl_id:
                outcome.rows_skipped += 1
                continue
            data = self._call(
                provider.drug, outcome, f"Open Targets drug {chembl_id}", None, chembl_id
            )
            if not data:
                outcome.rows_skipped += 1
                continue
            snapshot["drugs"][name] = data

            drug = Drug.objects.filter(name__iexact=name).first()
            if drug is None:
                outcome.rows_skipped += 1
                continue

            phase = _phase_to_int(_first(data, "maximumClinicalStage", "maximumClinicalTrialPhase"))
            drug.chembl_id = chembl_id
            # Open Targets no longer exposes ``isApproved``; approval is inferred
            # from the maximum clinical stage (APPROVAL → phase 4).
            drug.is_approved = bool(phase is not None and phase >= 4)
            if phase is not None:
                drug.max_clinical_phase = phase
            inferred_type = _drug_type(_first(data, "drugType"))
            if inferred_type != Drug.DrugType.UNKNOWN:
                drug.drug_type = inferred_type
            description = _as_text(_first(data, "description"))
            if description and not drug.description:
                drug.description = description
            drug.source = "Open Targets Platform"
            drug.source_url = f"https://platform.opentargets.org/drug/{chembl_id}"
            drug.save(
                update_fields=[
                    "chembl_id", "is_approved", "max_clinical_phase", "drug_type",
                    "description", "source", "source_url",
                ]
            )
            outcome.rows_total += 1

            # ---- targets (drug → gene), derived from mechanisms of action
            moa_rows = ((data.get("mechanismsOfAction") or {}).get("rows")) or []
            for moa in moa_rows:
                action = _action_type(_first(moa, "actionType"))
                mechanism = _as_text(_first(moa, "actionType", "targetName"))
                for target in (moa.get("targets") or []):
                    symbol = _as_text(_first(target, "approvedSymbol", "symbol")).upper()
                    if not symbol:
                        continue
                    gene, _ = _upsert(
                        Gene,
                        {"symbol": symbol},
                        {
                            "name": _as_text(_first(target, "approvedName", "name")),
                            "source": "Open Targets Platform",
                            "source_url": f"https://platform.opentargets.org/target/{symbol}",
                        },
                    )
                    outcome.rows_total += 1
                    _, created = _upsert(
                        DrugTarget,
                        {"drug": drug, "gene": gene, "action_type": action},
                        {
                            "mechanism": mechanism,
                            "source": "Open Targets Platform",
                            "source_url": f"https://platform.opentargets.org/drug/{chembl_id}",
                        },
                    )
                    _tally(outcome, "DrugTarget", created)

            # ---- indications (drug → disease)
            indication_rows = ((data.get("indications") or {}).get("rows")) or []
            for row in indication_rows:
                disease_doc = row.get("disease") or {}
                ontology_id = _as_text(_first(disease_doc, "id", "efoId"))
                disease_name = _as_text(_first(disease_doc, "name"))
                if not ontology_id and not disease_name:
                    continue
                lookup = {"ontology_id": ontology_id} if ontology_id else {"name": disease_name}
                upper_id = ontology_id.upper()
                disease, _ = _upsert(
                    Disease,
                    lookup,
                    {
                        "name": disease_name or ontology_id,
                        "ontology_source": (
                            "EFO" if upper_id.startswith("EFO")
                            else "MONDO" if upper_id.startswith("MONDO")
                            else ""
                        ),
                        "category": _disease_category(disease_name),
                        "source": "Open Targets Platform",
                        "source_url": (
                            f"https://platform.opentargets.org/disease/{ontology_id}" if ontology_id else ""
                        ),
                    },
                )
                stage = _first(row, "maxClinicalStage", "maxPhaseForIndication")
                indication_phase = _phase_to_int(stage)
                approved = bool(indication_phase is not None and indication_phase >= 4)
                outcome.rows_total += 1
                _, created = _upsert(
                    DrugDiseaseAssociation,
                    {
                        "drug": drug,
                        "disease": disease,
                        "association_type": (
                            DrugDiseaseAssociation.AssociationType.APPROVED_INDICATION
                            if approved
                            else DrugDiseaseAssociation.AssociationType.CLINICAL_TRIAL
                        ),
                        "source": "Open Targets Platform",
                    },
                    {
                        "is_approved_indication": approved,
                        "score": _to_float(indication_phase),
                        "details": f"maxClinicalStage={_as_text(stage)}" if stage else "",
                        "source_url": f"https://platform.opentargets.org/drug/{chembl_id}",
                    },
                )
                _tally(outcome, "DrugDiseaseAssociation", created)

    def _resolve_disease(
        self,
        provider: OpenTargetsProvider,
        name: str,
        outcome: Outcome,
        fallback_id: str,
        limit: int,
    ) -> tuple[str, dict]:
        """Resolve a disease by seeded ontology id, falling back to name search.

        The Open Targets disease ontology has migrated from EFO to MONDO, so the
        seeded EFO identifiers no longer always resolve; when the id lookup comes
        back empty the name is resolved through the search endpoint and fetched
        by the identifier the provider actually returns.
        """
        data = self._call(
            provider.disease, outcome, f"Open Targets disease {fallback_id}", None,
            fallback_id, target_size=limit,
        )
        if data:
            return fallback_id, data
        hits = self._call(
            provider.search, outcome, f"Open Targets disease search '{name}'", [],
            name, ["disease"], 5,
        )
        for hit in hits:
            if (hit.get("entity") or "").lower() == "disease" and hit.get("id"):
                resolved_id = _as_text(hit.get("id"))
                data = self._call(
                    provider.disease, outcome, f"Open Targets disease {resolved_id}", None,
                    resolved_id, target_size=limit,
                )
                if data:
                    return resolved_id, data
        return fallback_id, {}

    def _resolve_chembl_id(
        self, provider: OpenTargetsProvider, name: str, outcome: Outcome, limit: int
    ) -> str | None:
        """Find a drug's ChEMBL id through the Open Targets search endpoint."""
        existing = (
            Drug.objects.filter(name__iexact=name)
            .exclude(chembl_id__isnull=True)
            .exclude(chembl_id="")
            .values_list("chembl_id", flat=True)
            .first()
        )
        if existing:
            return existing
        hits = self._call(
            provider.search, outcome, f"Open Targets search '{name}'", [], name, ["drug"], 5
        )
        for hit in hits:
            if (hit.get("entity") or "").lower() == "drug" and hit.get("id"):
                return _as_text(hit.get("id"))
        return None

    def _import_pubmed(self, limit: int, seed_drugs: list[str], outcome: Outcome) -> Outcome:
        outcome.remote_url = "https://pubmed.ncbi.nlm.nih.gov/"
        config = getattr(settings, "EXTERNAL_APIS", {}).get("pubmed", {})
        provider = PubMedProvider(
            api_key=config.get("api_key", ""),
            email=config.get("email", ""),
            base_url=config.get("base_url", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"),
        )
        snapshot: dict[str, Any] = {"queries": {}}
        pmids: list[str] = []
        for term in SEED_LITERATURE_TERMS:
            ids = self._call(provider.search_ids, outcome, f"PubMed search '{term}'", [], term, retmax=limit)
            snapshot["queries"][term] = ids
            pmids.extend(ids)
        pmids = list(dict.fromkeys(pmids))
        summaries = self._call(provider.summaries, outcome, "PubMed summaries", [], pmids)
        snapshot["records"] = summaries

        outcome.rows_total = len(summaries)
        outcome.rows_imported = len(summaries)
        if summaries:
            outcome.schema_report["PubMedRecord"] = len(summaries)
        outcome.record_count = len(summaries)
        outcome.notes = "Literature provenance only; no domain rows are written for this source."
        return outcome

    # ------------------------------------------------------------- utilities
    @staticmethod
    def _mentioned_drugs(text: str, self_name: str, seed_drugs: list[str]) -> list[str]:
        lowered = text.lower()
        matches: list[str] = []
        for other in seed_drugs:
            if other.lower() == self_name.lower():
                continue
            if re.search(r"\b" + re.escape(other.lower()) + r"\b", lowered):
                matches.append(other)
        return matches

    @staticmethod
    def _api_key(provider_key: str) -> str:
        config = getattr(settings, "EXTERNAL_APIS", {}).get(provider_key, {})
        return config.get("api_key", "") or ""

    def _print_summary(self, summary: list[tuple[str, Outcome]], dry_run: bool) -> None:
        label = "Import summary (dry run)" if dry_run else "Import summary"
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(label))
        header = (
            f"{'source':<22} {'status':<12} {'total':>7} {'imported':>9} "
            f"{'dupes':>7} {'skipped':>8} {'failed':>7}"
        )
        self.stdout.write(header)
        self.stdout.write("-" * len(header))
        for slug, outcome in summary:
            self.stdout.write(
                f"{slug:<22} {outcome.status:<12} {outcome.rows_total:>7} "
                f"{outcome.rows_imported:>9} {outcome.duplicates:>7} "
                f"{outcome.rows_skipped:>8} {outcome.rows_failed:>7}"
            )
        self.stdout.write("")
