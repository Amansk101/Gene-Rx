# Data sources

GeneRx AI imports only from **public, legally accessible** biomedical providers. Every row created
by the importer records its provenance (`source`, `source_url`, and the provider's own score where
available). The canonical catalogue lives in `apps/datasets/sources.py` and is registered in the
database with:

```bash
python manage.py register_sources
```

| Slug | Provider | Provides | Licence |
|---|---|---|---|
| `openfda-faers` | OpenFDA | FAERS adverse-event report counts per drug/reaction | Public domain (US FDA) |
| `openfda-drug-labels` | OpenFDA | Structured product labels (SPL) — interaction & safety text | Public domain (US FDA) |
| `open-targets` | Open Targets Platform | Disease–target associations, drug mechanisms, indications | CC0 1.0 |
| `rxnorm` | RxNorm / RxNav (NLM) | Normalised drug concepts (RxCUI) | Public domain (US NLM) |
| `pubchem` | PubChem | Compound identity & computed properties (SMILES, MW, formula) | Public domain (NIH) |
| `cpic` | CPIC | Gene/drug pairs, guidelines and diplotype–phenotype tables | CC BY-SA 4.0 |
| `pubmed` | PubMed (NCBI E-utilities) | Literature citations for evidence provenance | NCBI E-utilities terms |

No key is required. `OPENFDA_API_KEY` and `NCBI_API_KEY` only raise rate limits.

---

## What each source maps to

| Source | Destination models |
|---|---|
| `open-targets` | `Drug`, `Disease`, `Gene`, `DrugTarget`, `DrugDiseaseAssociation`, `DiseaseGeneAssociation` |
| `cpic` | `PharmacogeneGuideline`, `DiplotypeInterpretation` |
| `openfda-faers` | `AdverseDrugReaction` (with PRR/ROR signals) |
| `openfda-drug-labels` | `DrugInteraction` (label-stated interactions) |
| `pubchem` / `rxnorm` | chemistry + normalisation identifiers on `Drug` |
| `pubmed` | citation provenance (no domain rows) |

---

## Source-specific notes

### OpenFDA (FAERS + labels)
- The drug/event `count` endpoint is capped for anonymous use: a `limit` of **1000 is rejected**
  (`API_KEY_MISSING`), while **999 is accepted**. The importer requests 999 for background
  denominators.
- Counts are **reports** of a reaction term, not incidence and not causality.
- PRR and ROR are computed from the 2×2 contingency table. When any cell of the background
  denominators is unavailable the value is stored as `NULL` — a signal is never invented.

### Open Targets Platform
- Accessed via the GraphQL `api/v4/graphql` endpoint.
- Disease identifiers follow the platform's **EFO → MONDO** migration. The importer resolves the
  seeded ontology id first and falls back to a disease-name search, and records whether the
  resolved id is MONDO or EFO in `Disease.ontology_source`.
- Drug→target relationships are read from `mechanismsOfAction.rows[].targets[]` (with the action
  verb) and indications from `indications.rows[]` (`maxClinicalStage` + `disease{id name}`).

### CPIC
- Accessed via the CPIC PostgREST API.
- Gene/drug pairs carry the CPIC level (`cpiclevel`, A–D); diplotypes carry the published
  activity score (`totalactivityscore`) and the resulting phenotype (`generesult`), which the
  models use as features.
- Recommendations are stored **as published**, with their implication and citation.

### PubChem / RxNorm
- Cross-provider identifiers only (SMILES, molecular weight, formula, InChIKey, RxCUI). No
  therapeutic claims are derived from them.

---

## Idempotency & dry runs

The importer upserts on natural keys (or a documented composite key) so re-running never
duplicates rows. `--dry-run` executes the full retrieval and mapping but writes nothing:

```bash
python manage.py import_biomedical_data --source open-targets --dry-run
```

`Dataset` / `DatasetVersion` / `DatasetImportLog` rows record what was imported, when, how many
rows were created/skipped/failed, and any error — so the import is always auditable.
