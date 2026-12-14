"""Celery application factory.

Celery is an *optional* dependency.  When it (or a broker) is unavailable the
platform still works: `apps.ai_engine.tasks` falls back to synchronous
execution and clearly records that in the TrainingJob record.
"""
from __future__ import annotations

import os

from celery import Celery  # type: ignore

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("generx")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@app.task(bind=True, ignore_result=True)
def debug_task(self):  # pragma: no cover
    print(f"Request: {self.request!r}")
