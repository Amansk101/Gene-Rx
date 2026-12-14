"""Shared training runner used by the CLI scripts and the AI Models console.

Every run is recorded as a :class:`~apps.ai_engine.models.TrainingJob` so the
platform can always explain *why* a model is (or is not) available.  When the
imported data cannot support a defensible model, the job is marked ``BLOCKED``
with an actionable reason instead of producing an unvalidatable artifact.
"""
from __future__ import annotations

import logging

from .. import config

logger = logging.getLogger("generx.ml.runner")

TASK_LABELS = {
    "drug_repurposing": "Drug Repurposing Engine",
    "drug_response": "Drug Response Engine",
    "adverse_reaction": "Adverse Reaction Engine",
    "drug_interaction": "Drug Interaction Engine",
}

#: Which registered dataset best documents each task (used to link a version).
TASK_DATASET_SLUG = {
    "drug_repurposing": "open-targets",
    "drug_response": "cpic",
    "adverse_reaction": "openfda-faers",
    "drug_interaction": "openfda-drug-labels",
}


def bundle_for(task: str, **options):
    """Build the training frame for a task from the imported database records."""
    from ..features import engineering

    seed = options.get("seed", config.RANDOM_SEED)
    if task == "drug_repurposing":
        return engineering.build_repurposing_dataset(
            negative_ratio=options.get("negative_ratio", config.NEGATIVE_RATIO),
            random_state=seed,
        )
    if task == "adverse_reaction":
        return engineering.build_adverse_reaction_dataset(random_state=seed)
    if task == "drug_interaction":
        return engineering.build_interaction_dataset(random_state=seed)
    if task == "drug_response":
        return engineering.build_response_dataset()
    raise ValueError(f"Unknown task '{task}'")


def latest_dataset_version(task: str):
    """Most recent registered dataset version relevant to a task (or ``None``)."""
    try:
        from apps.datasets.models import DatasetVersion
    except Exception:  # pragma: no cover - apps not ready
        return None
    slug = TASK_DATASET_SLUG.get(task)
    if not slug:
        return None
    return DatasetVersion.objects.filter(dataset__slug=slug).order_by("-created_at").first()


def _finish_job(job, *, status: str, message: str = "", metrics: dict | None = None, log: str = "") -> None:
    if job is None:
        return
    from django.utils import timezone

    from apps.ai_engine.models import TrainingJob

    job.status = status
    job.finished_at = timezone.now()
    if metrics:
        job.metrics = metrics
    if status in {TrainingJob.Status.FAILED, TrainingJob.Status.BLOCKED}:
        job.error_message = message[:5000]
    if log:
        job.log = log[:20000]
    job.save(update_fields=["status", "finished_at", "metrics", "error_message", "log"])


def train_task(
    task: str,
    *,
    user=None,
    version: str | None = None,
    seed: int = config.RANDOM_SEED,
    job=None,
    register: bool = True,
    create_job: bool = True,
    execution_mode: str = "sync",
    dataset_version="auto",
    **trainer_kwargs,
) -> dict:
    """Train, evaluate and (optionally) register a model for ``task``.

    Returns a result dict; never raises for expected data problems.
    """
    from django.utils import timezone

    from ..models import registry
    from .common import InsufficientData, train_and_save

    result: dict = {
        "task": task,
        "label": TASK_LABELS.get(task, task),
        "status": "failed",
        "version": None,
        "artifact_path": None,
        "metrics": {},
        "message": "",
        "job_id": None,
        "rows": 0,
    }

    model = registry.ensure_model(task)
    resolved_version = version or registry.next_version(model)

    if job is None and create_job:
        from apps.ai_engine.models import TrainingJob

        job = TrainingJob.objects.create(
            model=model,
            requested_by=user if getattr(user, "is_authenticated", False) else None,
            status=TrainingJob.Status.RUNNING,
            execution_mode=execution_mode,
            random_seed=seed,
            started_at=timezone.now(),
        )
    elif job is not None:
        from apps.ai_engine.models import TrainingJob

        job.status = TrainingJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.execution_mode = execution_mode
        job.save(update_fields=["status", "started_at", "execution_mode"])

    if job is not None:
        result["job_id"] = job.pk

    try:
        bundle = bundle_for(task, seed=seed)
        result["rows"] = int(bundle.rows)
        outcome, path = train_and_save(bundle, task, resolved_version, seed=seed, **trainer_kwargs)
    except InsufficientData as exc:
        message = str(exc)
        logger.warning("Training blocked for %s: %s", task, message)
        result.update(status="blocked", message=message, version=resolved_version)
        _finish_job(
            job,
            status="blocked",
            message=message,
            metrics={"available_rows": exc.rows, "required_rows": exc.required},
            log="\n".join(bundle.notes) if "bundle" in locals() else "",
        )
        return result
    except Exception as exc:  # noqa: BLE001 - surface any training failure clearly
        logger.exception("Training failed for %s", task)
        message = f"{type(exc).__name__}: {exc}"
        result.update(status="failed", message=message, version=resolved_version)
        _finish_job(job, status="failed", message=message)
        return result

    from ..evaluation import metrics as eval_metrics

    summary = eval_metrics.summarize(outcome.metrics)
    log_lines = list(outcome.notes) + [
        f"candidates: " + ", ".join(c.get("name", "?") for c in outcome.candidate_scores),
        f"selected: {outcome.algorithm} ({outcome.library})",
        f"metrics: {summary}",
    ]

    if register:
        dv = latest_dataset_version(task) if dataset_version == "auto" else dataset_version
        model_version = registry.register_training_result(
            task,
            outcome,
            path,
            dataset_version=dv,
            trained_by=user,
            job=job,
            version=resolved_version,
        )
        result["model_version_id"] = model_version.pk

    result.update(
        status="succeeded",
        version=resolved_version,
        artifact_path=path,
        metrics=outcome.metrics,
        message=f"{outcome.algorithm} trained on {outcome.train_rows} rows — {summary}",
    )
    _finish_job(job, status="succeeded", message=result["message"], metrics=outcome.as_metrics_payload(), log="\n".join(log_lines))

    logger.info("Training succeeded for %s v%s: %s", task, resolved_version, summary)
    return result


def cli_train(task: str, argv: list[str] | None = None) -> int:
    """Command-line entry point shared by the four ``train_*.py`` scripts."""
    import argparse
    import json
    import os
    import sys

    parser = argparse.ArgumentParser(description=f"Train the {TASK_LABELS.get(task, task)}.")
    parser.add_argument("--seed", type=int, default=config.RANDOM_SEED, help="Random seed (default 42)")
    parser.add_argument("--version", default=None, help="Explicit version label (default: auto-increment)")
    parser.add_argument("--iterations", type=int, default=12, help="Randomized-search iterations per candidate")
    parser.add_argument("--cv-folds", type=int, default=3, help="Cross-validation folds")
    parser.add_argument("--no-register", action="store_true", help="Train and save the artifact without touching the DB registry")
    args = parser.parse_args(argv)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        import django

        django.setup()
    except Exception as exc:  # pragma: no cover
        print(f"Could not initialise Django: {exc}", file=sys.stderr)
        return 2

    result = train_task(
        task,
        version=args.version,
        seed=args.seed,
        register=not args.no_register,
        search_iterations=args.iterations,
        cv_folds=args.cv_folds,
        execution_mode="cli",
    )
    print(json.dumps({k: v for k, v in result.items() if k != "metrics"}, indent=2, default=str))
    metrics = result.get("metrics") or {}
    for key in (
        "test_roc_auc", "test_pr_auc", "test_f1", "test_accuracy", "test_balanced_accuracy",
        "precision@10", "ndcg@10", "cv_score",
    ):
        if isinstance(metrics.get(key), (int, float)):
            print(f"  {key:>18}: {metrics[key]:.4f}")
    return 0 if result["status"] in {"succeeded", "blocked"} else 1
