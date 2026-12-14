"""Drug–drug interaction records."""
from __future__ import annotations

from django.db import models


class InteractionSeverity(models.TextChoices):
    CONTRAINDICATED = "contraindicated", "Contraindicated"
    MAJOR = "major", "Major"
    MODERATE = "moderate", "Moderate"
    MINOR = "minor", "Minor"
    UNKNOWN = "unknown", "Unknown"


class DrugInteraction(models.Model):
    """A documented interaction between two drugs.

    Severity is only stored where a source actually states it; otherwise the
    row is classified ``unknown`` so that the UI never invents a severity.
    """

    class SourceType(models.TextChoices):
        CURATED = "curated", "Curated dataset"
        LABEL = "label", "Regulatory product label"
        DERIVED = "derived", "Derived from shared mechanism"
        MODEL = "model", "Model prediction"

    drug_a = models.ForeignKey("drugs.Drug", on_delete=models.CASCADE, related_name="interactions_as_a")
    drug_b = models.ForeignKey("drugs.Drug", on_delete=models.CASCADE, related_name="interactions_as_b")
    severity = models.CharField(
        max_length=20, choices=InteractionSeverity.choices, default=InteractionSeverity.UNKNOWN, db_index=True
    )
    source_type = models.CharField(
        max_length=16, choices=SourceType.choices, default=SourceType.CURATED, db_index=True
    )
    mechanism = models.TextField(blank=True)
    description = models.TextField(blank=True)
    management = models.TextField(blank=True, help_text="Management guidance quoted from the source")
    evidence_level = models.CharField(max_length=60, blank=True, help_text="e.g. 'Established', 'Theoretical'")
    source = models.CharField(max_length=160, blank=True)
    source_url = models.URLField(blank=True)
    pubmed_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["drug_a__name", "drug_b__name"]
        constraints = [
            models.UniqueConstraint(fields=["drug_a", "drug_b", "source"], name="uniq_interaction_pair_source"),
            models.CheckConstraint(
                condition=~models.Q(drug_a=models.F("drug_b")), name="interaction_distinct_drugs"
            ),
        ]
        indexes = [models.Index(fields=["severity"])]

    def __str__(self) -> str:
        return f"{self.drug_a.name} + {self.drug_b.name} ({self.get_severity_display()})"

    @property
    def severity_badge(self) -> str:
        return {
            InteractionSeverity.CONTRAINDICATED: "badge-danger",
            InteractionSeverity.MAJOR: "badge-danger",
            InteractionSeverity.MODERATE: "badge-warn",
            InteractionSeverity.MINOR: "badge-info",
            InteractionSeverity.UNKNOWN: "badge-muted",
        }.get(self.severity, "badge-muted")

    @staticmethod
    def ordered_pair(drug_a, drug_b):
        """Return the pair in canonical (id-ascending) order."""
        return (drug_a, drug_b) if drug_a.pk <= drug_b.pk else (drug_b, drug_a)

    @classmethod
    def lookup(cls, drug_a, drug_b):
        a, b = cls.ordered_pair(drug_a, drug_b)
        return cls.objects.filter(drug_a=a, drug_b=b).select_related("drug_a", "drug_b").order_by("severity")
