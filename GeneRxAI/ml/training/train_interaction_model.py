"""Train the drug interaction engine from the imported interaction records.

Only the *existence* of documented interaction evidence is modelled (from FDA
product-label text and curated datasets).  Severity and clinical management are
never predicted.

Usage::

    python -m ml.training.train_interaction_model
    python -m ml.training.train_interaction_model --seed 7 --version v2
"""
from __future__ import annotations

import sys

from .runner import cli_train

TASK = "drug_interaction"


def main(argv: list[str] | None = None) -> int:
    return cli_train(TASK, argv)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
