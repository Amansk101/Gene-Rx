"""GeneRx AI project configuration package."""

# Make the Celery application available on Django import so that
# ``shared_task`` decorators bind to it (only when celery is installed).
try:  # pragma: no cover - optional dependency
    from .celery import app as celery_app  # noqa: F401

    __all__ = ("celery_app",)
except Exception:  # pragma: no cover - celery not installed / not configured
    __all__ = ()
