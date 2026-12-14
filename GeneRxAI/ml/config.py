"""Shared configuration for the ML pipeline."""
from __future__ import annotations

import os
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ML_ROOT.parent
ARTIFACT_DIR = Path(os.environ.get("ML_ARTIFACT_DIR", PROJECT_ROOT / "ml" / "models" / "artifacts"))
SNAPSHOT_DIR = PROJECT_ROOT / "ml" / "data" / "snapshots"

#: Fixed seed used by every splitter, sampler and estimator (reproducibility).
RANDOM_SEED = 42

#: Test-set fraction used across all supervised tasks.
TEST_SIZE = 0.2
VALIDATION_SIZE = 0.15

#: Negative sampling ratio for the link-prediction task.
NEGATIVE_RATIO = 2.0

#: Minimum rows required before a task is considered trainable.  Below this the
#: job is recorded as BLOCKED with an actionable explanation instead of
#: producing a model that cannot be validated.
MIN_TRAIN_ROWS = {
    "drug_repurposing": 60,
    "drug_response": 40,
    "adverse_reaction": 40,
    "drug_interaction": 40,
}

HTTP_TIMEOUT = int(os.environ.get("GENERX_HTTP_TIMEOUT", "30"))
HTTP_RETRIES = int(os.environ.get("GENERX_HTTP_RETRIES", "3"))

ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)


def artifact_path(name: str, version: str, suffix: str = ".joblib") -> Path:
    """Deterministic artifact location for a model/version pair."""
    safe = f"{name}_{version}".replace("/", "_").replace(" ", "_")
    return ARTIFACT_DIR / f"{safe}{suffix}"
