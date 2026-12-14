"""Celery tasks for the AI engine.

Celery is optional.  When it is not installed (or when the project is configured
with ``CELERY_TASK_ALWAYS_EAGER``) the same callables run in-process, so the
platform always has a working training path.  Whichever route is taken, the run
is recorded on the :class:`~apps.ai_engine.models.TrainingJob` with the actual
``execution_mode``.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("generx.ai_engine.tasks")

try:  # pragma: no cover - depends on the optional celery install
    from celery import shared_task
except Exception:  # noqa: BLE001 - celery is optional
    shared_task = None


def _resolve_user(user_id):
    if not user_id:
        return None
    try:
        from apps.accounts.models import User

        return User.objects.filter(pk=user_id).first()
    except Exception:  # noqa: BLE001
        return None


def run_training_job(job_id: int, *, seed: int = 42, iterations: int = 12, cv_folds: int = 3, user_id=None) -> dict:
    """Execute an existing ``TrainingJob`` and return the runner result dict."""
    from ml.training.runner import train_task

    from apps.ai_engine.models import TrainingJob

    job = TrainingJob.objects.select_related("model").get(pk=job_id)
    return train_task(
        job.model.task_type,
        job=job,
        user=_resolve_user(user_id) or job.requested_by,
        seed=seed,
        search_iterations=iterations,
        cv_folds=cv_folds,
        execution_mode="celery",
    )


if shared_task is not None:  # pragma: no cover - exercised only with celery installed

    @shared_task(name="ai_engine.train_model", bind=True)
    def train_model_task(self, job_id, **options):  # noqa: ANN001
        logger.info("Celery task %s running training job %s", getattr(self.request, "id", "?"), job_id)
        return run_training_job(job_id, **options)

else:

    def train_model_task(job_id, **options):  # noqa: ANN001
        """Synchronous fallback with the same signature as the Celery task."""
        return run_training_job(job_id, **options)
