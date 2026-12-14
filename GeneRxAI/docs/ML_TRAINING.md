# ML training

All models are trained on records that were **imported from public providers** into the database.
There are no synthetic rows, no hard-coded predictions and no pre-baked accuracy figures anywhere
in the pipeline. If the imported data cannot support a defensible model, the run is recorded as
**BLOCKED** with an actionable reason instead of producing an unvalidatable artifact.

---

## Package layout

```
ml/
├── config.py            # seed, split sizes, MIN_TRAIN_ROWS, artifact paths
├── io_utils.py          # save/load artifacts (.joblib), environment fingerprint
├── http_client.py       # shared HTTP client for the providers
├── data/providers.py    # OpenFDA / Open Targets / RxNorm / PubChem / CPIC / PubMed clients
├── features/engineering.py   # dataset builders + single-row featurisers
├── preprocessing/pipeline.py # validation, de-duplication, imputation, leakage-safe splitting
├── training/common.py        # candidate estimators, tuning, evaluation
├── training/runner.py        # job orchestration + registry integration
├── evaluation/metrics.py     # classification / regression / ranking metrics
├── models/registry.py        # MLModel / MLModelVersion <-> artifact sync
├── models/artifacts/         # trained .joblib pipelines
├── inference/service.py      # scoring + explanation facade used by the web layer
└── rag/                      # retrieval-augmented research assistant
```

---

## Configuration

Defined in `ml/config.py`:

| Constant | Value | Meaning |
|---|---|---|
| `RANDOM_SEED` | `42` | Seed for every sampler, splitter and estimator |
| `TEST_SIZE` | `0.2` | Held-out test fraction |
| `NEGATIVE_RATIO` | `2.0` | Negatives per positive for link prediction |
| `MIN_TRAIN_ROWS` | repurposing 60, response 40, adverse 40, interaction 40 | Below this a task is BLOCKED |

---

## The four tasks

### 1. Drug repurposing — drug–disease link prediction
* **Label.** `1` for a pair with a documented indication or curated association
  (`DrugDiseaseAssociation` of type approved indication / curated evidence / clinical trial);
  `0` for deterministically sampled unobserved pairs (open-world assumption).
* **Features.** Drug chemistry (molecular weight, heavy atoms, rings, donors/acceptors, logP),
  target count, category count, max clinical phase, drug type; disease gene count, category,
  ontology source; and cross features — shared gene count/ratio/mean score, target–disease
  Jaccard, drug targets crossing the disease.
* **Split.** Grouped by **drug** so the same molecule never appears in both splits.
* **Extra metrics.** Per-disease Precision@K / Recall@K / NDCG@K via `ranking_metrics`.

### 2. Drug response — CPIC actionability class
* **Label.** The published CPIC evidence class (`A`/`B`/`C`/`D`).
* **Features.** Gene symbol, drug name, phenotype; diplotype activity values (min/max/mean/total);
  implication-derived function flags; per-gene guideline count.
* **Split.** Grouped by **gene**.
* **Target metric.** macro-F1 (multi-class).

### 3. Adverse reaction — FAERS reporting signal
* **Label.** The pharmacovigilance disproportionality criterion (`is_signal`, or report count ≥ 3
  and PRR ≥ 2). Labels describe **reporting patterns**, never causation.
* **Features.** Drug molecular weight, target count, category count, max phase, drug type; the
  reaction category (encoded from the imported vocabulary).
* **Split.** Grouped by **drug**.
* **De-duplication key.** `(drug_id, reaction_term)` — de-duplicating on `drug_id` alone would
  collapse the frame to one row per drug.

### 4. Drug interaction — documented interaction presence
* **Label.** `1` for a pair with a documented interaction (curated dataset / FDA label text);
  `0` for sampled unobserved pairs.
* **Features.** Shared target count/ratio, category overlap, per-drug target count and molecular
  weight, drug types.
* **Split.** Grouped by `drug_a`.
* **Severity is never predicted** — only the presence of documentation.

---

## How a run proceeds

1. **Build the frame** from database records (`features/engineering.py`).
2. **Validate** (`preprocessing/pipeline.py`): schema, duplicate rows, missing-value counts,
   constant columns, class balance. Missing required columns or too few rows → BLOCKED.
3. **Clean & split**: drop duplicates on the dataset's declared `dedup_key`, then a
   leakage-safe grouped split.
4. **Tune candidates** with `GridSearchCV`/`RandomizedSearchCV` over `GroupKFold` when groups
   exist (scoring: average precision for the imbalanced binary tasks, macro-F1 for response).
5. **Evaluate on the held-out set**: accuracy, balanced accuracy, precision/recall/F1,
   ROC-AUC, PR-AUC, confusion matrix, and the baseline PR-AUC for context.
6. **Explain**: permutation importance (`n_repeats=6`) is stored as `top_features`.
7. **Persist**: the whole pipeline (preprocessing + estimator) is saved as a `.joblib` artifact
   and registered as an active `MLModelVersion` with its metrics, hyperparameters, feature list,
   split strategy, label source and an **environment fingerprint** (library versions) for
   reproducibility.

Candidate estimators (`training/common.py`): `LogisticRegression`, `RandomForestClassifier`,
`HistGradientBoostingClassifier`, `GradientBoostingClassifier`, and `XGBClassifier`/response
candidates when the optional libraries are installed. Only installed implementations are tried.

---

## Registry & the "no fabrication" contract

Models are never scored ad hoc. `ml/inference/service.py`:

- loads the **registered artifact** for a task;
- rebuilds the feature row with the *same* engineering code used in training, so schema drift is
  impossible;
- attaches the model version, its held-out metrics, the documented score interpretation and the
  documented limitations to every result;
- raises `ModelUnavailable` (with the exact training command) when no artifact exists — it never
  falls back to a guess;
- labels each explanation with the method that produced it: `shap` when installed, otherwise an
  explicitly named deterministic surrogate (`linear_contribution` or
  `importance_weighted_activation`).

`MLModel.is_available` stays `False` until a version is trained and registered. A `TrainingJob`
records every attempt with status `queued` / `running` / `succeeded` / `failed` / `blocked`.

---

## Optional engines

`xgboost`, `shap`, `rdkit`, `torch` are imported defensively. Install them to enable:

- **RDKit** — accurate physicochemical descriptors (otherwise a deterministic fallback parser is
  used, and missing SMILES yields `NaN` rather than a guessed value).
- **XGBoost** — an extra boosted-tree candidate.
- **SHAP** — exact additive feature attributions.
- **PyTorch** — reserved for future sequence/graph models.

`available_optional_engines()` reports which are present, and the platform tells the user which
method was actually used.

---

## Training commands

```bash
python -m ml.training.train_drug_repurposing [--seed 42] [--iterations 12] [--cv-folds 3] [--version v2] [--no-register]
python -m ml.training.train_drug_response
python -m ml.training.train_adverse_reaction
python -m ml.training.train_interaction_model
```

Training can also be triggered from the web console (`AI › Models`, POST `/api/v1/ai/train/`) by a
user whose role includes the `train_models` capability. With Celery configured the job runs in a
worker; otherwise it runs synchronously (subject to `ML_MAX_SYNC_TRAINING_SECONDS`).

---

## Limitations (stated with every artifact)

- Link-prediction negatives are sampled from unobserved pairs; some are likely undiscovered
  relationships.
- Scores rank hypotheses for research prioritisation; they are **not calibrated probabilities of
  clinical effect**.
- FAERS-derived labels reflect reporting behaviour, not causality.
- The documented-interaction task has a small positive set, so its metrics are unstable.
- CPIC actionability is a published evidence classification, not an individual patient outcome.
