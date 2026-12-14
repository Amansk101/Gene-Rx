"""Tests for the model registry helpers and the inference facade."""
from __future__ import annotations

from django.test import TestCase

from apps.ai_engine.models import MLModel, MLModelVersion
from ml.inference import service
from ml.models import registry


class RegistryTests(TestCase):
    def test_ensure_model_is_idempotent(self):
        first = registry.ensure_model("drug_repurposing")
        second = registry.ensure_model("drug_repurposing")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(MLModel.objects.filter(slug="drug-repurposing-engine").count(), 1)
        self.assertFalse(first.is_available)

    def test_next_version_increments(self):
        model = registry.ensure_model("adverse_reaction")
        self.assertEqual(registry.next_version(model), "v1")
        MLModelVersion.objects.create(
            model=model,
            version="v1",
            algorithm="RandomForestClassifier",
            library="scikit-learn",
            artifact_path="unused.joblib",
        )
        self.assertEqual(registry.next_version(model), "v2")


class InferenceFacadeTests(TestCase):
    def test_active_model_reports_unavailable_without_raising(self):
        info = service.active_model("drug_repurposing")
        self.assertFalse(info["available"])
        self.assertIsNone(info["version"])
        self.assertIn("train_drug_repurposing", info["train_command"])
        self.assertTrue(info["message"])

    def test_available_tasks_covers_every_task(self):
        tasks = service.available_tasks()
        self.assertEqual(
            set(tasks),
            {"drug_repurposing", "drug_response", "adverse_reaction", "drug_interaction"},
        )

    def test_score_frame_raises_when_no_artifact_is_registered(self):
        import pandas as pd

        with self.assertRaises(service.ModelUnavailable):
            service.score_frame("drug_repurposing", pd.DataFrame([{"drug_id": 1}]))
