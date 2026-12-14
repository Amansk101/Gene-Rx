"""Tests for feature engineering: chemistry descriptors and dataset builders."""
from __future__ import annotations

from django.test import SimpleTestCase, TestCase

from ml.features import engineering


class SmilesDescriptorTests(SimpleTestCase):
    def test_empty_input_returns_no_descriptors(self):
        self.assertEqual(engineering.smiles_descriptors(""), {})
        self.assertEqual(engineering.smiles_descriptors(None), {})

    def test_ethanol_heavy_atom_and_ring_counts(self):
        # True for both the RDKit path and the dependency-free fallback parser.
        descriptors = engineering.smiles_descriptors("CCO")
        self.assertEqual(descriptors["heavy_atoms"], 3.0)
        self.assertEqual(descriptors["ring_count"], 0.0)

    def test_fallback_is_deterministic(self):
        first = engineering._fallback_descriptors("c1ccccc1")
        second = engineering._fallback_descriptors("c1ccccc1")
        self.assertEqual(first, second)


class DatasetBundleTests(TestCase):
    def test_empty_database_blocks_repurposing_with_a_reason(self):
        bundle = engineering.build_repurposing_dataset()
        self.assertEqual(bundle.rows, 0)
        self.assertTrue(bundle.notes)

    def test_empty_database_blocks_adverse_reaction_with_a_reason(self):
        bundle = engineering.build_adverse_reaction_dataset()
        self.assertEqual(bundle.rows, 0)
        self.assertTrue(bundle.notes)

    def test_empty_database_blocks_interaction_with_a_reason(self):
        bundle = engineering.build_interaction_dataset()
        self.assertEqual(bundle.rows, 0)
        self.assertTrue(bundle.notes)

    def test_empty_database_blocks_response_with_a_reason(self):
        bundle = engineering.build_response_dataset()
        self.assertEqual(bundle.rows, 0)
        self.assertTrue(bundle.notes)

    def test_dedup_keys_are_declared(self):
        # Guard against a dataset de-duplicating on a key that is not unique per row.
        self.assertEqual(engineering.build_repurposing_dataset().dedup_key, ["drug_id", "disease_id"])
        self.assertEqual(engineering.build_adverse_reaction_dataset().dedup_key, ["drug_id", "reaction_term"])
        self.assertEqual(engineering.build_interaction_dataset().dedup_key, ["drug_a_id", "drug_b_id"])


class RepurposingFeatureRowTests(TestCase):
    def test_feature_row_matches_training_schema(self):
        from apps.diseases.models import Disease
        from apps.drugs.models import Drug

        drug = Drug.objects.create(name="Test Drug", smiles="CCO", molecular_weight=46.07)
        disease = Disease.objects.create(name="Test Disease")
        context = engineering._repurposing_indexes(set())

        row = engineering.repurposing_feature_row(drug, disease, context, label=0)

        for column in engineering.DRUG_DISEASE_NUMERIC + engineering.DRUG_DISEASE_CATEGORICAL:
            self.assertIn(column, row)
        self.assertEqual(row["label"], 0)
        self.assertEqual(row["drug_id"], drug.pk)
        self.assertEqual(row["disease_id"], disease.pk)
