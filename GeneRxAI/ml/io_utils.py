"""IO helpers: hashing, JSON snapshots and artifact persistence."""
from __future__ import annotations

import hashlib
import json
import logging
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib

from . import config

logger = logging.getLogger("generx.ml.io")


def sha256_of_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(payload: Any) -> str:
    """Stable hash of a prediction input (used to de-duplicate inference calls)."""
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def write_json_snapshot(name: str, payload: Any) -> Path:
    """Persist a provider response so an import is auditable and repeatable."""
    path = config.SNAPSHOT_DIR / f"{name}.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1, default=str)
    return path


def read_json_snapshot(name: str) -> Any:
    path = config.SNAPSHOT_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"No snapshot named '{name}' at {path}")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_artifact(obj: Any, name: str, version: str) -> Path:
    path = config.artifact_path(name, version)
    joblib.dump(obj, path)
    logger.info("Saved artifact %s", path)
    return path


def load_artifact(path: str | Path) -> Any:
    resolved = Path(path)
    if not resolved.is_absolute():
        resolved = config.PROJECT_ROOT / resolved
    if not resolved.exists():
        raise FileNotFoundError(f"Model artifact not found: {resolved}")
    return joblib.load(resolved)


def environment_fingerprint() -> dict:
    """Runtime provenance stored with every trained model version."""
    info = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    try:
        import sklearn

        info["scikit_learn"] = sklearn.__version__
    except Exception:  # pragma: no cover
        pass
    try:
        import numpy

        info["numpy"] = numpy.__version__
    except Exception:  # pragma: no cover
        pass
    try:
        import pandas

        info["pandas"] = pandas.__version__
    except Exception:  # pragma: no cover
        pass
    try:
        import xgboost

        info["xgboost"] = xgboost.__version__
    except Exception:
        info["xgboost"] = None
    try:
        import shap

        info["shap"] = shap.__version__
    except Exception:
        info["shap"] = None
    try:
        import rdkit

        info["rdkit"] = rdkit.__version__
    except Exception:
        info["rdkit"] = None
    return info
