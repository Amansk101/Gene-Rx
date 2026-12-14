# GeneRx AI

**AI-Driven Drug Repurposing & Personalized Pharmacogenomics Platform** — Hackathon 27, problem statement **PS-10**.

GeneRx AI ingests open biomedical data, trains real machine-learning models on it, and serves the results through a Django web platform: drug-repurposing ranking, pharmacogenomic guidance, adverse-reaction signal analysis, interaction evidence, an AI research assistant and PDF reporting.

> **Scientific-integrity policy.** Every number shown by the platform comes from a database record or a trained artifact. No prediction, metric, dataset source or citation is hard-coded or invented. When data is missing or insufficient the platform says so explicitly (a training job is marked **BLOCKED**, a page shows a "not loaded" state, a model returns *model unavailable*) instead of displaying a fabricated result.

---

## Contents

- [Architecture](#architecture)
- [Quick start (local, SQLite)](#quick-start-local-sqlite)
- [Loading real data](#loading-real-data)
- [Training the ML models](#training-the-ml-models)
- [Running the tests](#running-the-tests)
- [Deployment (Docker / PostgreSQL)](#deployment-docker--postgresql)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Honest limitations](#honest-limitations)

---

## Architecture

| Layer | Technology |
|---|---|
| Web UI | Django templates, Bootstrap 5, Chart.js, Plotly.js |
| API | Django REST Framework (session auth, throttled) |
| Backend | Django 5, 14 modular apps |
| ML | scikit-learn (XGBoost / SHAP / RDKit optional), joblib artifacts |
| Data | OpenFDA, Open Targets, RxNorm/RxNav, PubChem, CPIC, PubMed |
| Jobs | Celery + Redis (optional — falls back to synchronous execution) |
| Reporting | ReportLab PDF generation |
| Database | PostgreSQL in production, SQLite in development |

**Applications** (`apps/`): `core`, `accounts`, `dashboard`, `drugs`, `diseases`, `genomics`,
`pharmacogenomics`, `interactions`, `adverse_reactions`, `datasets`, `ai_engine`, `research`,
`reports`, `administration`.

**ML package** (`ml/`): `data/` (providers), `features/` (feature engineering), `preprocessing/`
(leakage-safe splitting), `training/` (runners + CLIs), `evaluation/` (metrics), `models/`
(registry + artifacts), `inference/` (scoring + explanation), `rag/` (research assistant).

---

## Quick start (local, SQLite)

Requires **Python 3.11+** (verified on 3.14).

```bash
# 1. Environment
python -m venv .venv
# Windows: .venv\Scripts\activate    |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then set DJANGO_SECRET_KEY

# 2. Database
python manage.py migrate

# 3. Register the data-source catalogue (no network calls)
python manage.py register_sources

# 4. Create an admin user
python manage.py createsuperuser

# 5. Run
python manage.py runserver
```

Open <http://127.0.0.1:8000/> for the landing page and <http://127.0.0.1:8000/django-admin/>
for the admin. A readiness probe is served at `/healthz/`.

---

## Loading real data

The importer pulls from **live public providers** and records provenance (source URL,
license, provider score) on every row. It is idempotent — re-running does not duplicate data.

```bash
# Every source
python manage.py import_biomedical_data --source all --limit 200

# A single source
python manage.py import_biomedical_data --source open-targets
python manage.py import_biomedical_data --source cpic
python manage.py import_biomedical_data --source openfda-faers

# Inspect without writing anything
python manage.py import_biomedical_data --source all --dry-run
```

Available slugs: `openfda-faers`, `openfda-drug-labels`, `open-targets`, `rxnorm`, `pubchem`,
`cpic`, `pubmed` (see `apps/datasets/sources.py`). No API key is required; supplying
`OPENFDA_API_KEY` / `NCBI_API_KEY` only raises rate limits.

See [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) for the licence and semantics of each source.

---

## Training the ML models

Every task has a CLI. Training builds the feature frame **from the imported database records**,
splits without leakage, tunes candidate estimators, evaluates on a held-out set and registers a
versioned artifact with its full provenance.

```bash
python -m ml.training.train_drug_repurposing      # drug–disease link prediction
python -m ml.training.train_drug_response         # CPIC actionability class (A/B/C/D)
python -m ml.training.train_adverse_reaction      # FAERS reporting-signal classification
python -m ml.training.train_interaction_model     # documented interaction presence
```

Useful flags: `--seed`, `--iterations`, `--cv-folds`, `--version`, `--no-register`.

If a task has fewer rows than its minimum (`ml/config.py → MIN_TRAIN_ROWS`) the run is recorded
as **BLOCKED** with the reason, rather than producing an unvalidatable model. You can also train
from the web console (**AI › Models**) once signed in with a role that has the `train_models`
capability.

Held-out metrics from the reference import (re-run training to reproduce; values vary with the
data snapshot):

| Task | Label | Held-out metric |
|---|---|---|
| Drug repurposing | documented/plausible drug–disease association | ROC-AUC ≈ 0.77 |
| Drug response | CPIC evidence class | macro-F1 ≈ 0.38 |
| Adverse reaction | FAERS disproportionality signal | ROC-AUC ≈ 0.56 |
| Drug interaction | documented interaction presence | ROC-AUC ≈ 0.69 (small sample) |

See [docs/ML_TRAINING.md](docs/ML_TRAINING.md) for the full methodology.

---

## Running the tests

The suite uses Django's built-in runner (no extra dependency) and runs without network access:

```bash
python manage.py test tests
```

It covers the preprocessing/splitting logic, feature engineering, the model registry, the
inference facade (including the "model unavailable" path), the data-source registry, the
pharmacovigilance PRR/ROR maths and the public-site smoke tests.

---

## Deployment (Docker / PostgreSQL)

```bash
cp .env.example .env            # set DJANGO_SECRET_KEY, POSTGRES_*, DJANGO_DEBUG=False
docker compose up --build

docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py register_sources
docker compose exec web python manage.py import_biomedical_data --source all
```

The stack runs `web` (gunicorn + WhiteNoise), `db` (PostgreSQL 16), `redis` (broker) and a
`worker` (Celery). Training jobs are dispatched to Celery in this setup. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for production hardening notes.

---

## Project layout

```
GeneRxAI/
├── apps/                 # 14 Django applications
├── config/               # settings, urls, wsgi/asgi, celery
├── ml/                   # data providers, features, training, inference, registry, artifacts
├── templates/ static/    # Bootstrap 5 UI
├── tests/                # Django test suite
├── docs/                 # data sources, ML training, deployment
├── requirements.txt
├── Dockerfile  docker-compose.yml  .env.example
└── manage.py
```

---

## Documentation

- [Data sources](docs/DATA_SOURCES.md) — providers, licences, semantics.
- [ML training](docs/ML_TRAINING.md) — features, labels, validation, limitations.
- [Deployment](docs/DEPLOYMENT.md) — Docker, PostgreSQL, environment variables.

---

## Honest limitations

- **Associations, not causation.** FAERS and drug–disease records describe *reported* or
  *documented* relationships. Model outputs rank hypotheses for research prioritisation; they
  are not calibrated probabilities of clinical effect and must never be used for patient care.
- **Open-world negatives.** Link-prediction tasks sample negatives from unobserved pairs; some
  may be undiscovered relationships. This is stated on every relevant page and in the artifact
  metadata.
- **Small interaction dataset.** The documented-interaction task has a small positive set, so
  its metrics are unstable and reported with that caveat.
- **Optional engines.** SHAP, XGBoost, RDKit and PyTorch are used when installed; otherwise the
  platform degrades gracefully and reports which attribution/inference method was actually used.
- **Not a medical device.** This is a research prototype.
