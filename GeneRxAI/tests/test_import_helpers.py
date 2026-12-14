"""Tests for the data-source registry and the disproportionality maths."""
from __future__ import annotations

from django.test import SimpleTestCase, TestCase

from apps.datasets.management.commands.import_biomedical_data import _disproportionality
from apps.datasets.models import Dataset
from apps.datasets.sources import SOURCE_REGISTRY, register_sources, source_slugs


class DisproportionalityTests(SimpleTestCase):
    def test_prr_and_ror_from_a_known_two_by_two_table(self):
        # a=10, drug_total=100, background=1000, term_total=50
        # b=90, c=40, d=860 -> PRR 2.25, ROR 2.389
        prr, ror = _disproportionality(10, 100, 1000, 50)
        self.assertEqual(prr, 2.25)
        self.assertEqual(ror, 2.389)

    def test_missing_denominator_yields_no_signal(self):
        self.assertEqual(_disproportionality(10, None, 1000, 50), (None, None))
        self.assertEqual(_disproportionality(0, 100, 1000, 50), (None, None))

    def test_non_positive_cell_yields_no_signal(self):
        # b would be zero (every report of the drug is the term) -> undefined.
        self.assertEqual(_disproportionality(100, 100, 1000, 50), (None, None))


class SourceRegistryTests(TestCase):
    def test_slugs_are_unique_and_stable(self):
        slugs = source_slugs()
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertIn("openfda-faers", slugs)
        self.assertIn("open-targets", slugs)
        self.assertIn("cpic", slugs)

    def test_register_sources_is_idempotent(self):
        created, updated = register_sources()
        self.assertEqual(created, len(SOURCE_REGISTRY))
        self.assertEqual(updated, 0)
        created_again, updated_again = register_sources()
        self.assertEqual(created_again, 0)
        self.assertEqual(updated_again, len(SOURCE_REGISTRY))
        self.assertEqual(Dataset.objects.count(), len(SOURCE_REGISTRY))
