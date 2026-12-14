"""Re-evaluate the registered models against a freshly rebuilt held-out split.

This is the audit tool for the model registry: for every task it loads the
*active* artifact, rebuilds the training frame from the currently imported
records, reproduces the deterministic grouped split and recomputes the held-out
metrics.  Because the splitter is seeded, the resulting test set matches the one
used at training time as long as the underlying data has not changed — any drift
between the two columns of output is therefore a genuine signal that the data (or
the artifact) moved.

Nothing is written to the database; this command only prints a report.

Usage::

    python -m ml.training.evaluate_models
    python -m ml.training.evaluate_models --task drug_interaction
"""
from __future__ import annotations

import argparse
import json
import os
import sys

TASKS = ["drug_repurposing", "drug_response", "adverse_reaction", "drug_interaction"]

COMPARED_KEYS = [
    "test_roc_auc",
    "test_pr_auc",
    "test_f1",
    "test_balanced_accuracy",
    "test_accuracy",
    "precision@10",
    "ndcg@10",
]


def _fmt(value) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.4f}"
    return "n/a" if value is None else str(value)


def evaluate_task(task: str, seed: int = 42) -> dict:
    """Return a comparison dict for a single task (never raises)."""
    from ml import config
    from ml.evaluation import metrics as eval_metrics
    from ml.models import registry
    from ml.preprocessing.pipeline import clean_frame, split_frame
    from ml.training.runner import TASK_LABELS, bundle_for

    report: dict = {"task": task, "label": TASK_LABELS.get(task, task), "status": "ok"}

    try:
        version, artifact = registry.load_pipeline(task)
    except LookupError as exc:
        report.update(status="not_registered", message=str(exc))
        return report

    report["version"] = version.version
    report["algorithm"] = version.algorithm
    report["stored_metrics"] = dict(version.metrics or {})

    try:
        bundle = bundle_for(task, seed=seed)
    except Exception as exc:  # noqa: BLE001
        report.update(status="bundle_failed", message=f"{type(exc).__name__}: {exc}")
        return report

    frame = bundle.frame
    if frame is None or frame.empty:
        report.update(status="no_data", message="No training rows can be built from the current database.")
        return report

    cleaned = clean_frame(
        frame,
        subset=[c for c in ("drug_id", "disease_id", "drug_a_id", "drug_b_id") if c in frame.columns],
    )
    _, test_df = split_frame(
        cleaned,
        label_column=bundle.label_column,
        test_size=config.TEST_SIZE,
        random_state=seed,
        group_column=bundle.group_column,
    )

    numeric = [c for c in artifact.get("numeric_features", []) if c in test_df.columns]
    categorical = [c for c in artifact.get("categorical_features", []) if c in test_df.columns]
    if not numeric and not categorical:
        report.update(status="feature_mismatch", message="No persisted feature columns are present in the rebuilt frame.")
        return report

    pipeline = artifact["pipeline"]
    X_test = test_df[numeric + categorical]
    y_test = test_df[bundle.label_column]
    try:
        y_pred = pipeline.predict(X_test)
        y_score = None
        if hasattr(pipeline, "predict_proba"):
            proba = pipeline.predict_proba(X_test)
            if getattr(proba, "shape", (0, 0))[1] == 2:
                y_score = proba[:, 1]
    except Exception as exc:  # noqa: BLE001
        report.update(status="prediction_failed", message=f"{type(exc).__name__}: {exc}")
        return report

    refreshed = eval_metrics.classification_metrics(
        y_test, y_pred, y_score, labels=sorted(set(y_test.unique()))
    )
    if task == "drug_repurposing" and y_score is not None and "disease_id" in test_df.columns:
        refreshed.update(
            eval_metrics.ranking_metrics(y_test.to_numpy(), y_score, group_keys=test_df["disease_id"].to_numpy())
        )

    report["refreshed_metrics"] = refreshed
    report["rows_rebuilt"] = int(len(frame))
    report["test_rows"] = int(len(y_test))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-evaluate the registered GeneRx AI models.")
    parser.add_argument("--task", choices=TASKS, default=None, help="Evaluate a single task only")
    parser.add_argument("--seed", type=int, default=42, help="Split seed (default 42, matching training)")
    parser.add_argument("--json", action="store_true", help="Emit the raw report as JSON")
    args = parser.parse_args(argv)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        import django

        django.setup()
    except Exception as exc:  # pragma: no cover
        print(f"Could not initialise Django: {exc}", file=sys.stderr)
        return 2

    tasks = [args.task] if args.task else TASKS
    reports = [evaluate_task(task, seed=args.seed) for task in tasks]

    if args.json:
        print(json.dumps(reports, indent=2, default=str))
        return 0

    for report in reports:
        print("=" * 78)
        print(f"{report['label']}  [{report['status']}]")
        if report["status"] != "ok":
            print(f"  {report.get('message', '')}")
            continue
        print(f"  active version : {report['version']} ({report['algorithm']})")
        print(f"  rebuilt rows   : {report['rows_rebuilt']} | test rows: {report['test_rows']}")
        stored = report["stored_metrics"]
        fresh = report["refreshed_metrics"]
        print(f"  {'metric':<26}{'stored':>12}{'re-evaluated':>15}")
        for key in COMPARED_KEYS:
            if key in stored or key in fresh:
                print(f"  {key:<26}{_fmt(stored.get(key)):>12}{_fmt(fresh.get(key)):>15}")
    print("=" * 78)
    print("Note: a deterministic seeded split is reproduced, so a large stored-vs-re-evaluated")
    print("difference means the imported data (or the registered artifact) has changed.")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
