"""Deterministic tests for the leakage-safe preprocessing pipeline."""
from __future__ import annotations

import numpy as np
import pandas as pd
from django.test import SimpleTestCase

from ml.preprocessing.pipeline import (
    clean_frame,
    split_frame,
    validate_dataframe,
)


class ValidateDataFrameTests(SimpleTestCase):
    def test_flags_missing_required_columns(self):
        df = pd.DataFrame({"a": [1, 2, 3]})
        report = validate_dataframe(df, required_columns=["a", "b"], label_column="label")
        self.assertFalse(report.is_valid)
        self.assertIn("b", report.missing_required)

    def test_reports_duplicates_on_required_subset(self):
        df = pd.DataFrame(
            {
                "drug_id": [1, 1, 2],
                "feature": [0.1, 0.1, 0.2],
                "label": [1, 1, 0],
            }
        )
        report = validate_dataframe(
            df, required_columns=["drug_id", "feature", "label"], label_column="label"
        )
        self.assertTrue(report.is_valid)
        self.assertEqual(report.duplicate_rows, 1)

    def test_blocks_when_below_min_rows(self):
        df = pd.DataFrame({"a": [1], "label": [1]})
        report = validate_dataframe(df, required_columns=["a", "label"], label_column="label", min_rows=5)
        self.assertFalse(report.is_valid)


class CleanFrameTests(SimpleTestCase):
    def test_dedup_on_subset_keeps_one_row_per_key(self):
        df = pd.DataFrame(
            {
                "drug_id": [1, 1, 2],
                "reaction_term": ["NAUSEA", "NAUSEA", "RASH"],
                "value": [0.1, 0.2, 0.3],
            }
        )
        cleaned = clean_frame(df, subset=["drug_id", "reaction_term"])
        # Two rows share (1, NAUSEA) and are collapsed; (2, RASH) survives.
        self.assertEqual(len(cleaned), 2)

    def test_dedup_on_drug_only_would_over_collapse(self):
        # Guards the regression that collapsed the adverse-reaction frame to one
        # row per drug: de-duplicating on drug_id alone is not a valid key.
        df = pd.DataFrame(
            {
                "drug_id": [1, 1, 1],
                "reaction_term": ["A", "B", "C"],
            }
        )
        self.assertEqual(len(clean_frame(df, subset=["drug_id", "reaction_term"])), 3)


class SplitFrameTests(SimpleTestCase):
    def test_grouped_split_has_no_overlapping_groups(self):
        rows = []
        for drug_id in range(10):
            for disease_id in range(3):
                rows.append({"drug_id": drug_id, "disease_id": disease_id, "feature": drug_id * 3 + disease_id, "label": disease_id % 2})
        df = pd.DataFrame(rows)
        train, test = split_frame(df, label_column="label", group_column="drug_id", random_state=42)
        self.assertTrue(set(train["drug_id"]).isdisjoint(set(test["drug_id"])))
        self.assertGreater(len(train), 0)
        self.assertGreater(len(test), 0)

    def test_stratified_fallback_when_few_groups(self):
        df = pd.DataFrame({"x": np.arange(20), "label": [0, 1] * 10})
        train, test = split_frame(df, label_column="label", group_column=None, random_state=42)
        self.assertEqual(len(train) + len(test), 20)
