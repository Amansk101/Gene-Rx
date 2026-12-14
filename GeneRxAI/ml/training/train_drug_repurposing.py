"""Train the drug repurposing engine from the imported biomedical records.

The frame is built by :func:`ml.features.engineering.build_repurposing_dataset`:
positives are documented drug-disease indications/curated evidence, negatives are
deterministically sampled unobserved pairs, and the split is grouped by drug so
the same molecule never appears in both the training and the test set.

Usage::

    python -m ml.training.train_drug_repurposing
    python -m ml.training.train_drug_repurposing --seed 42 --iterations 20
    python -m ml.training.train_drug_repurposing --version v2 --no-register
"""
from __future__ import annotations

import sys

from .runner import cli_train

TASK = "drug_repurposing"


def main(argv: list[str] | None = None) -> int:
    return cli_train(TASK, argv)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
