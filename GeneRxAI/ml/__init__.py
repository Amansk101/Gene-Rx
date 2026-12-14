"""GeneRx AI machine-learning package.

Everything under ``ml/`` is dataset-driven and reproducible:

* no fabricated training data — every row traces back to a provider snapshot
  recorded in the ``Dataset`` / ``DatasetVersion`` tables;
* no fabricated metrics — every number is produced by an actual evaluation on a
  held-out split and stored with the model version;
* provider outages are surfaced as errors, never filled with invented values.

Scripts can be launched directly (``python ml/training/train_drug_repurposing.py``)
or through the Django management commands under ``apps/datasets`` and
``apps/ai_engine``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ML_ROOT.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def bootstrap_django() -> None:
    """Configure Django so standalone scripts can use the ORM."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
