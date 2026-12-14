"""Train the adverse reaction engine from the imported FAERS records.

The label is the standard pharmacovigilance disproportionality criterion
(report count >= 3 and PRR >= 2, or an existing signal flag) computed on OpenFDA
FAERS reaction counts.  Labels therefore describe *reporting patterns*; the model
never asserts causation.

Usage::

    python -m ml.training.train_adverse_reaction
    python -m ml.training.train_adverse_reaction --iterations 24
"""
from __future__ import annotations

import sys

from .runner import cli_train

TASK = "adverse_reaction"


def main(argv: list[str] | None = None) -> int:
    return cli_train(TASK, argv)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
