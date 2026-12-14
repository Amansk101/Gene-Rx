"""Train the drug response engine from the imported CPIC guidance records.

The label is the published CPIC evidence level (A/B/C/D) recorded on each
gene-drug-phenotype guidance row; features are the gene, drug, phenotype and the
diplotype activity values published alongside that guidance.  The target is a
published evidence classification — it is *not* a prediction of any individual
patient's clinical outcome.

Usage::

    python -m ml.training.train_drug_response
    python -m ml.training.train_drug_response --seed 42 --cv-folds 5
"""
from __future__ import annotations

import sys

from .runner import cli_train

TASK = "drug_response"


def main(argv: list[str] | None = None) -> int:
    return cli_train(TASK, argv)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
