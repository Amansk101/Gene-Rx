"""Model registry: keeps ``MLModel``/``MLModelVersion`` in sync with artifacts."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from django.db import transaction

from ..io_utils import load_artifact

logger = logging.getLogger("generx.ml.registry")

#: The command-line entry point that trains each task (used in error messages).
TASK_COMMANDS = {
    "drug_repurposing": "python -m ml.training.train_drug_repurposing",
    "drug_response": "python -m ml.training.train_drug_response",
    "adverse_reaction": "python -m ml.training.train_adverse_reaction",
    "drug_interaction": "python -m ml.training.train_interaction_model",
}

MODEL_DEFINITIONS = {
    "drug_repurposing": {
        "slug": "drug-repurposing-engine",
        "name": "Drug Repurposing Engine",
        "task_type": "drug_repurposing",
        "target_label": "Documented / plausible drug–disease association",
        "description": (
            "Link-prediction classifier over drug chemistry, drug–target and disease–gene evidence. "
            "Ranks candidate drugs for a disease for research prioritisation."
        ),
    },
    "drug_response": {
        "slug": "drug-response-engine",
        "name": "Drug Response Engine",
        "task_type": "drug_response",
        "target_label": "CPIC actionability evidence class (A/B/C/D)",
        "description": (
            "Supervised model over pharmacogene, phenotype and diplotype activity features used for "
            "drug-response guidance analysis."
        ),
    },
    "adverse_reaction": {
        "slug": "adverse-reaction-engine",
        "name": "Adverse Reaction Engine",
        "task_type": "adverse_reaction",
        "target_label": "Reporting-disproportionality signal in FAERS",
        "description": (
            "Classifies whether a drug–reaction-category pair shows a reporting signal in open "
            "pharmacovigilance data. Reporting patterns only — never causation."
        ),
    },
    "drug_interaction": {
        "slug": "interaction-engine",
        "name": "Drug Interaction Engine",
        "task_type": "drug_interaction",
        "target_label": "Documented drug–drug interaction",
        "description": (
            "Predicts the existence of documented interaction evidence from shared targets and drug "
            "class overlap. Severity is never predicted."
        ),
    },
}


def ensure_model(task: str):
    from apps.ai_engine.models import MLModel

    definition = MODEL_DEFINITIONS[task]
    model, created = MLModel.objects.get_or_create(
        slug=definition["slug"],
        defaults={
            "name": definition["name"],
            "task_type": definition["task_type"],
            "target_label": definition["target_label"],
            "description": definition["description"],
        },
    )
    if created:
        logger.info("Registered MLModel %s", model.slug)
    return model


def next_version(model) -> str:
    """Version as ``v<N>`` incremented from the highest existing version."""
    existing = list(model.versions.values_list("version", flat=True))
    numbers = []
    for value in existing:
        try:
            numbers.append(int(str(value).lstrip("v").split(".")[0]))
        except (TypeError, ValueError):
            continue
    return f"v{max(numbers) + 1 if numbers else 1}"


@transaction.atomic
def register_training_result(
    task: str,
    outcome,
    artifact_path: str,
    *,
    dataset_version=None,
    trained_by=None,
    job=None,
    version: str | None = None,
):
    """Persist a trained artifact as an active ``MLModelVersion``."""
    from apps.ai_engine.models import MLModelVersion

    model = ensure_model(task)
    version = version or next_version(model)

    with transaction.atomic():
        MLModelVersion.objects.filter(model=model, is_active=True).update(is_active=False)
        model_version = MLModelVersion.objects.create(
            model=model,
            version=version,
            algorithm=outcome.algorithm,
            library=outcome.library,
            artifact_path=artifact_path,
            feature_names=outcome.feature_names,
            hyperparameters=outcome.hyperparameters,
            training_config={
                "seed": 42,
                "split_strategy": outcome.metrics.get("split_strategy"),
                "train_rows": outcome.train_rows,
                "test_rows": outcome.test_rows,
                "features": {
                    "numeric": outcome.numeric_features,
                    "categorical": outcome.categorical_features,
                },
                "candidates_evaluated": outcome.candidate_scores,
                "label_source": outcome.label_source,
                "notes": outcome.notes,
                "environment": outcome.environment,
                "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            },
            metrics=outcome.as_metrics_payload(),
            dataset_version=dataset_version,
            training_rows=outcome.train_rows,
            test_rows=outcome.test_rows,
            is_active=True,
            score_interpretation=outcome.score_interpretation,
            limitations=outcome.limitations,
            trained_by=trained_by if getattr(trained_by, "is_authenticated", False) else None,
        )
        model.is_available = True
        model.save(update_fields=["is_available", "updated_at"])

    if job is not None:
        job.produced_version = model_version
        job.save(update_fields=["produced_version"])

    logger.info("Registered %s %s (%s)", model.slug, version, outcome.metrics.get("split_strategy"))
    return model_version


def get_active_version(task: str):
    from apps.ai_engine.models import MLModelVersion

    definition = MODEL_DEFINITIONS[task]
    return (
        MLModelVersion.objects.filter(model__slug=definition["slug"], is_active=True)
        .order_by("-trained_at")
        .first()
    )


def load_pipeline(task: str):
    """Load the active artifact, raising a clear error when none exists."""
    version = get_active_version(task)
    if version is None:
        raise LookupError(
            f"No trained model is registered for '{task}'. Train one first "
            f"({TASK_COMMANDS.get(task, 'python -m ml.training')} or the AI Models console)."
        )
    return version, load_artifact(version.artifact_path)


def registry_summary() -> list[dict]:
    from apps.ai_engine.models import MLModel

    rows = []
    for model in MLModel.objects.prefetch_related("versions"):
        active = model.active_version
        rows.append(
            {
                "name": model.name,
                "slug": model.slug,
                "task": model.get_task_type_display(),
                "available": model.is_available,
                "version": active.version if active else None,
                "algorithm": active.algorithm if active else None,
                "metrics": active.metrics if active else {},
            }
        )
    return rows
